#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:/usr/share/omarchy/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
exec 2>>/tmp/localgrammer-tip.log

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$SCRIPT_DIR/localgrammer-check.py"
LAST_FIX_FILE="/tmp/localgrammer-last-fix.txt"

if [[ "${1:-}" == "--copy-last" ]]; then
  if [[ -f "$LAST_FIX_FILE" ]]; then
    wl-copy < "$LAST_FIX_FILE"
    omarchy-notification-send --app-name "localgrammer" -g "󰓆" -u normal -t 2500 \
      "Copied fix" "$(cat "$LAST_FIX_FILE")"
  fi
  exit 0
fi

# Prefer currently highlighted text (primary selection), fallback to clipboard
TEXT="$(wl-paste --primary --no-newline 2>/dev/null || true)"
if [[ -z "${TEXT//[[:space:]]/}" ]]; then
  TEXT="$(wl-paste --no-newline 2>/dev/null || true)"
fi

if [[ -z "${TEXT//[[:space:]]/}" ]]; then
  omarchy-notification-send --app-name "localgrammer" -g "󰓆" -u normal -t 4000 \
    "localgrammer" "Select or copy some text first."
  exit 0
fi

# Show a quick replacing notification while the local model runs
NOTIF_ID="$(omarchy-notification-send --app-name "localgrammer" -g "󰓆" -u normal -t 15000 -p \
  "Checking grammar…" "Running local Gemma…")"

RESULT="$(printf '%s' "$TEXT" | python3 "$HELPER" --source stdin --mode fix)"
OK="$(printf '%s' "$RESULT" | jq -r '.ok')"
OUTPUT="$(printf '%s' "$RESULT" | jq -r '.output // ""')"
ERROR="$(printf '%s' "$RESULT" | jq -r '.error // ""')"

if [[ "$OK" != "true" ]]; then
  omarchy-notification-send --app-name "localgrammer" -g "󰓆" -u normal -r "$NOTIF_ID" -t 6000 \
    "localgrammer" "${ERROR:-Could not check text.}"
  exit 0
fi

ORIG_TRIM="$(printf '%s' "$TEXT" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
OUT_TRIM="$(printf '%s' "$OUTPUT" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"

if [[ "$ORIG_TRIM" == "$OUT_TRIM" ]]; then
  omarchy-notification-send --app-name "localgrammer" -g "󰓆" -u normal -r "$NOTIF_ID" -t 4000 \
    "Looks good!" "$OUT_TRIM"
else
  printf '%s' "$OUT_TRIM" > "$LAST_FIX_FILE"
  omarchy-notification-send --app-name "localgrammer" -g "󰓆" -u normal -r "$NOTIF_ID" -t 12000 \
    "Suggested fix" "$OUT_TRIM" \
    --action "Copy Fix" "$SCRIPT_DIR/localgrammer-tip.sh" --copy-last
fi
