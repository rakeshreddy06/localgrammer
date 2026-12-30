#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_SRC="$REPO_DIR/omarchy-plugin"
PLUGIN_ID="rakesh.localgrammer"
PLUGIN_DST="$HOME/.config/omarchy/plugins/$PLUGIN_ID"
MODEL_DIR="$HOME/Models"
MODEL_PATH="$MODEL_DIR/localgrammer-gemma-v2-Q4_K_M.gguf"
BINDINGS_FILE="$HOME/.config/hypr/bindings.lua"
ADD_BIND=0

if [[ "${1:-}" == "--bind" ]]; then
  ADD_BIND=1
fi

echo "=== localgrammer installer ==="
echo "Repo: $REPO_DIR"

# 1. Check required CLI dependencies
missing=()
for cmd in python3 jq wl-paste wl-copy wtype qs hyprctl; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    missing+=("$cmd")
  fi
done
if ((${#missing[@]} > 0)); then
  echo "Warning: missing dependencies: ${missing[*]}"
else
  echo "Dependencies: OK"
fi

# 2. Check llama-server
if command -v llama-server >/dev/null 2>&1 || [[ -x "$HOME/.local/bin/llama-server" ]]; then
  echo "llama-server: OK"
else
  echo "Warning: llama-server not found (expected in PATH or ~/.local/bin/llama-server)."
fi

# 3. Ensure executable bits on helper scripts
chmod +x \
  "$REPO_DIR/localgrammer-check.py" \
  "$REPO_DIR/localgrammer-inline.sh" \
  "$REPO_DIR/localgrammer-tip.sh" \
  "$REPO_DIR/localgrammer-server.py" \
  "$REPO_DIR/prepare_v3_dataset.py"

# 4. Install Omarchy bar widget plugin (stores repo path inside helperPath fallback)
if command -v omarchy >/dev/null 2>&1; then
  mkdir -p "$PLUGIN_DST/i18n"
  cp "$PLUGIN_SRC/manifest.json" "$PLUGIN_DST/manifest.json"
  cp "$PLUGIN_SRC/i18n/en.json" "$PLUGIN_DST/i18n/en.json"
  sed "s|__LOCALGRAMMER_HOME__|$REPO_DIR|g" "$PLUGIN_SRC/BarWidget.qml" > "$PLUGIN_DST/BarWidget.qml"
  omarchy plugin validate "$PLUGIN_DST"
  omarchy bar put "$PLUGIN_ID" --section right >/dev/null 2>&1 || true
  echo "Omarchy plugin installed: $PLUGIN_DST"
else
  echo "Skipping Omarchy plugin install ('omarchy' CLI not found)."
fi

# 5. Remind about model weights
mkdir -p "$MODEL_DIR"
if [[ -f "$MODEL_PATH" ]]; then
  echo "Model found: $MODEL_PATH"
else
  echo "Model not found at: $MODEL_PATH"
  echo "  Download from the GitHub Release (or train via train_gemma_localgrammer_v2_l4.ipynb)"
  echo "  and save it to: $MODEL_PATH"
fi

# 6. Hyprland binding
BIND_LINE="o.bind(\"ALT + G\", \"localgrammer inline fix\", \"$REPO_DIR/localgrammer-inline.sh\")"
if [[ "$ADD_BIND" -eq 1 && -f "$BINDINGS_FILE" ]]; then
  if grep -Fq "$REPO_DIR/localgrammer-inline.sh" "$BINDINGS_FILE"; then
    echo "Hyprland binding already present in $BINDINGS_FILE"
  else
    printf '\n-- localgrammer inline fix (shows Accept/Decline chip near cursor)\n%s\n' "$BIND_LINE" >> "$BINDINGS_FILE"
    hyprctl reload >/dev/null 2>&1 || true
    echo "Added Alt+G binding to $BINDINGS_FILE and reloaded Hyprland."
  fi
else
  echo ""
  echo "Add this line to ~/.config/hypr/bindings.lua and run 'hyprctl reload' (or re-run ./install.sh --bind):"
  echo "  $BIND_LINE"
fi

echo ""
echo "Done! Highlight any sentence and press Alt+G (llama-server auto-starts and unloads after 5 min idle)."
