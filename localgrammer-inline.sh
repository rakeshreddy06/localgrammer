#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:/usr/share/omarchy/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
exec 2>>/tmp/localgrammer-inline.log

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$SCRIPT_DIR/localgrammer-check.py"
REVIEW_QML="$SCRIPT_DIR/localgrammer-review.qml"
REVIEW_JSON="/tmp/localgrammer-review.json"
DECISION_FILE="/tmp/localgrammer-decision.json"
LOCK_DIR="/tmp/localgrammer-inline.lock.d"
SENTINEL="__LOCALGRAMMER_SENTINEL_$$__"

# Atomic PID-guarded lock directory (never inherited by background wl-copy)
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  OLD_PID="$(cat "$LOCK_DIR/pid" 2>/dev/null || true)"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    exit 0
  fi
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR" 2>/dev/null || exit 0
fi
printf '%s' "$$" > "$LOCK_DIR/pid"
trap 'rm -rf "$LOCK_DIR"' EXIT

# Give the user a moment to release Alt+G so modifiers don't collide
sleep 0.12

ACTIVE_CLASS="$(hyprctl activewindow -j 2>/dev/null | jq -r '.class // ""' || true)"
IS_TERMINAL=0
case "${ACTIVE_CLASS,,}" in
  *foot*|*alacritty*|*kitty*|*ghostty*|*wezterm*|*konsole*|*xterm*)
    IS_TERMINAL=1
    ;;
esac

# Capture cursor & focused monitor dimensions to place the review chip right near the cursor
CURSOR_RAW="$(hyprctl cursorpos 2>/dev/null || echo '480, 270')"
CUR_X="$(printf '%s' "$CURSOR_RAW" | awk -F',' '{gsub(/[^0-9-]/,"",$1); print ($1==""?480:$1)}')"
CUR_Y="$(printf '%s' "$CURSOR_RAW" | awk -F',' '{gsub(/[^0-9-]/,"",$2); print ($2==""?270:$2)}')"
MON_INFO="$(hyprctl monitors -j 2>/dev/null | jq -r '(map(select(.focused == true))[0] // .[0]) | "\(.x // 0) \(.y // 0) \((.width // 1920) / (.scale // 1) | floor) \((.height // 1080) / (.scale // 1) | floor)"' 2>/dev/null || echo '0 0 1920 1080')"
read -r MON_X MON_Y MON_W MON_H <<< "$MON_INFO"
REL_X=$((CUR_X - MON_X))
REL_Y=$((CUR_Y - MON_Y))

# Back up current clipboard so we don't clobber what the user had copied
OLD_CLIP=""
HAD_OLD_CLIP=0
if OLD_CLIP="$(wl-paste --no-newline 2>/dev/null)"; then
  HAD_OLD_CLIP=1
fi

restore_clipboard() {
  if [[ "$HAD_OLD_CLIP" -eq 1 ]]; then
    printf '%s' "$OLD_CLIP" | wl-copy >/dev/null 2>&1 || true
  else
    wl-copy --clear >/dev/null 2>&1 || true
  fi
}

# Copy currently highlighted text (works for both mouse & keyboard selection)
printf '%s' "$SENTINEL" | wl-copy >/dev/null 2>&1 || true
sleep 0.02
if [[ "$IS_TERMINAL" -eq 1 ]]; then
  wtype -M ctrl -M shift -k c -m shift -m ctrl 2>/dev/null || true
else
  wtype -M ctrl -k c -m ctrl 2>/dev/null || true
fi
sleep 0.06

TEXT="$(wl-paste --no-newline 2>/dev/null || true)"
if [[ "$TEXT" == "$SENTINEL" || -z "${TEXT//[[:space:]]/}" ]]; then
  TEXT="$(wl-paste --primary --no-newline 2>/dev/null || true)"
fi

if [[ "$TEXT" == "$SENTINEL" || -z "${TEXT//[[:space:]]/}" ]]; then
  restore_clipboard
  omarchy-osd -i "󰓆" -m "Highlight text to fix" -d 1500 >/dev/null 2>&1 || true
  exit 0
fi

# Preserve leading/trailing whitespace so inline replacement stays tidy
LEAD_WS=""
TRAIL_WS=""
if [[ "$TEXT" =~ ^([[:space:]]*) ]]; then
  LEAD_WS="${BASH_REMATCH[1]}"
fi
if [[ "$TEXT" =~ ([[:space:]]*)$ ]]; then
  TRAIL_WS="${BASH_REMATCH[1]}"
fi

RESULT="$(printf '%s' "$TEXT" | python3 "$HELPER" --source stdin --mode fix)"
OK="$(printf '%s' "$RESULT" | jq -r '.ok')"
OUTPUT="$(printf '%s' "$RESULT" | jq -r '.output // ""')"
ERROR="$(printf '%s' "$RESULT" | jq -r '.error // ""')"

if [[ "$OK" != "true" || -z "${OUTPUT//[[:space:]]/}" ]]; then
  restore_clipboard
  omarchy-osd -i "󰓆" -m "${ERROR:-Model offline}" -d 2000 >/dev/null 2>&1 || true
  exit 0
fi

ORIG_TRIM="$(printf '%s' "$TEXT" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
OUT_TRIM="$(printf '%s' "$OUTPUT" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"

if [[ "$ORIG_TRIM" == "$OUT_TRIM" ]]; then
  # Log no-op ("Looks good") checks locally so false negatives can be audited for v3
  jq -nc \
    --arg mode "fix" \
    --arg input "$ORIG_TRIM" \
    --arg suggested "$OUT_TRIM" \
    --arg final "$ORIG_TRIM" \
    '{mode: $mode, input: $input, suggested: $suggested, final: $final, decision: "looks_good", accepted_hunks: [], rejected_hunks: []}' \
    | python3 "$HELPER" --log-feedback >/dev/null 2>&1 || true
  restore_clipboard
  omarchy-osd -i "󰓆" -m "Looks good" -d 1200 >/dev/null 2>&1 || true
  exit 0
fi

# Show compact inline per-hunk Accept / Reject review chip right near cursor
rm -f "$DECISION_FILE"
DIFF_JSON="$(printf '%s' "$RESULT" | jq -c '.diff // []')"
HUNKS_JSON="$(printf '%s' "$RESULT" | jq -c '.hunks // []')"
CHANGES_COUNT="$(printf '%s' "$RESULT" | jq -r '.changesCount // 0')"
jq -nc \
  --arg orig "$ORIG_TRIM" \
  --arg fixed "$OUT_TRIM" \
  --arg mode "fix" \
  --argjson diff "$DIFF_JSON" \
  --argjson hunks "$HUNKS_JSON" \
  --argjson changesCount "$CHANGES_COUNT" \
  --argjson x "$REL_X" \
  --argjson y "$REL_Y" \
  --argjson monW "$MON_W" \
  --argjson monH "$MON_H" \
  '{orig: $orig, fixed: $fixed, mode: $mode, diff: $diff, hunks: $hunks, changesCount: $changesCount, x: $x, y: $y, monW: $monW, monH: $monH}' > "$REVIEW_JSON"

qs -p "$REVIEW_QML" >/dev/null 2>&1 || true

DECISION="$(jq -r '.decision // "decline"' "$DECISION_FILE" 2>/dev/null || echo 'decline')"
SELECTED_TEXT="$(jq -r '.text // ""' "$DECISION_FILE" 2>/dev/null || echo '')"
rm -f "$DECISION_FILE" "$REVIEW_JSON"

if [[ "$DECISION" != "accept" || -z "$SELECTED_TEXT" ]]; then
  restore_clipboard
  exit 0
fi

# Accepted -> wait a brief beat for focus to return to the editor, then replace inline
FIXED="${LEAD_WS}${SELECTED_TEXT}${TRAIL_WS}"
printf '%s' "$FIXED" | wl-copy >/dev/null 2>&1
sleep 0.05

if [[ "$IS_TERMINAL" -eq 1 ]]; then
  wtype -M ctrl -M shift -k v -m shift -m ctrl 2>/dev/null || true
else
  wtype -M ctrl -k v -m ctrl 2>/dev/null || true
fi

# Wait briefly for target app to read clipboard, then restore original clipboard
sleep 0.15
restore_clipboard
