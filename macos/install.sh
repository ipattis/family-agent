#!/usr/bin/env bash
# Family Agent installer for macOS (Apple Silicon).
#
#   ./macos/install.sh                 # app + WhatsApp bridge + oMLX/Qwen4 (recommended)
#   ./macos/install.sh --llm llamacpp  # use llama.cpp's llama-server instead of oMLX
#   ./macos/install.sh --llm none      # you run your own OpenAI-compatible server
#
# Everything runs as LaunchAgents for the logged-in user, restarts on crash and at login.
set -euo pipefail

LLM=omlx
while [[ $# -gt 0 ]]; do
  case "$1" in
    --llm) LLM="$2"; shift 2 ;;
    *) echo "unknown option $1"; exit 1 ;;
  esac
done

[[ "$(uname -s)" == "Darwin" && "$(uname -m)" == "arm64" ]] || { echo "Needs macOS on Apple Silicon."; exit 1; }
REPO="$(cd "$(dirname "$0")/.." && pwd)"
SUPPORT="$HOME/Library/Application Support/FamilyAgent"
LOGS="$SUPPORT/logs"
AGENTS="$HOME/Library/LaunchAgents"
MODELS="$HOME/models"
UID_N="$(id -u)"
mkdir -p "$SUPPORT" "$LOGS" "$AGENTS" "$MODELS"
chmod 700 "$SUPPORT"

command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }
echo "==> Homebrew packages"
brew list python@3.12 >/dev/null 2>&1 || brew install python@3.12
brew list node >/dev/null 2>&1 || brew install node
PY="$(brew --prefix)/bin/python3.12"

echo "==> Python environment"
VENV="$SUPPORT/venv"
[[ -x "$VENV/bin/python" ]] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -e "$REPO[mac]"

echo "==> WhatsApp bridge"
(cd "$REPO/bridge/whatsapp-bridge" && npm install --omit=dev --no-audit --no-fund --silent)
TOKEN="$("$VENV/bin/python" - <<'PY'
import secrets
from familyagent.secrets import get_secret, set_secret
t = get_secret("whatsapp_bridge_token")
if not t:
    t = secrets.token_urlsafe(32)
    set_secret("whatsapp_bridge_token", t)
print(t)
PY
)"
NODE="$(command -v node)"

write_agent() {  # label, program-args-xml, extra-xml
  local label="$1" args="$2" extra="${3:-}"
  local plist="$AGENTS/$label.plist"
  cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array>$args</array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$LOGS/$label.log</string>
  <key>StandardErrorPath</key><string>$LOGS/$label.log</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$(brew --prefix)/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    $extra
  </dict>
</dict></plist>
PLIST
  chmod 600 "$plist"
  launchctl bootout "gui/$UID_N/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$UID_N" "$plist"
  echo "    loaded $label"
}

write_agent com.familyagent.whatsapp-bridge \
  "<string>$NODE</string><string>$REPO/bridge/whatsapp-bridge/index.js</string>" \
  "<key>WA_BRIDGE_TOKEN</key><string>$TOKEN</string><key>WA_AUTH_DIR</key><string>$SUPPORT/whatsapp-auth</string>"

RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
echo "==> Local model server ($LLM) — this Mac has ${RAM_GB} GB unified memory"
case "$LLM" in
  omlx)
    brew tap jundot/omlx https://github.com/jundot/omlx >/dev/null 2>&1 || true
    if xcodebuild -version >/dev/null 2>&1; then
      brew list omlx >/dev/null 2>&1 || brew install jundot/omlx/omlx --with-custom-kernel
    else
      echo "    (full Xcode not found: installing without oMLX's custom Metal kernels; install Xcode and reinstall for best speed)"
      brew list omlx >/dev/null 2>&1 || brew install jundot/omlx/omlx
    fi
    MODEL_ID="Qwen4-35B-A3B-oQ4e"
    if [[ ! -d "$MODELS/$MODEL_ID" ]]; then
      "$VENV/bin/pip" install -q "huggingface_hub[cli]"
      "$VENV/bin/hf" download "mlx-community/$MODEL_ID" --local-dir "$MODELS/$MODEL_ID"
    fi
    OMLX="$(command -v omlx)"
    write_agent com.familyagent.llm \
      "<string>$OMLX</string><string>serve</string><string>--model-dir</string><string>$MODELS</string><string>--host</string><string>127.0.0.1</string><string>--port</string><string>8000</string>"
    BASE_URL="http://127.0.0.1:8000/v1"
    echo "    oMLX admin: http://127.0.0.1:8000/admin  (set chat template kwargs {\"reasoning_effort\": \"low\"} for the model, pin it so it never unloads)"
    ;;
  llamacpp)
    brew list llama.cpp >/dev/null 2>&1 || brew install llama.cpp
    QUANT=Q4_K_M; (( RAM_GB >= 64 )) && QUANT=Q8_0
    MODEL_ID="ggml-org/Qwen4-35B-A3B-GGUF:$QUANT"
    write_agent com.familyagent.llm \
      "<string>$(command -v llama-server)</string><string>-hf</string><string>$MODEL_ID</string><string>--host</string><string>127.0.0.1</string><string>--port</string><string>8080</string><string>--jinja</string><string>-c</string><string>65536</string><string>-ngl</string><string>999</string><string>-fa</string><string>on</string><string>--spec-type</string><string>draft-mtp</string><string>--spec-draft-n-max</string><string>3</string><string>--chat-template-kwargs</string><string>{\"reasoning_effort\":\"low\"}</string>"
    BASE_URL="http://127.0.0.1:8080/v1"
    ;;
  none) BASE_URL=""; MODEL_ID="" ;;
  *) echo "--llm must be omlx, llamacpp or none"; exit 1 ;;
esac

if [[ -n "$BASE_URL" ]]; then
  "$VENV/bin/python" - "$BASE_URL" "$MODEL_ID" <<'PY'
import sys
from familyagent.db import Database
db = Database(); s = db.get_settings()
s.llm.base_url, s.llm.model = sys.argv[1], sys.argv[2]
db.save_settings(s)
PY
fi

echo "==> Family Agent (menu bar + scheduler)"
write_agent com.familyagent.app \
  "<string>$VENV/bin/familyagent</string><string>menubar</string>" \
  "<key>PYTHONUNBUFFERED</key><string>1</string>"

echo "==> Launcher in ~/Applications"
APP="$HOME/Applications/Family Agent.app"
mkdir -p "$APP/Contents/MacOS"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Family Agent</string>
  <key>CFBundleIdentifier</key><string>com.familyagent.launcher</string>
  <key>CFBundleExecutable</key><string>launch</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST
cat > "$APP/Contents/MacOS/launch" <<SH
#!/bin/sh
launchctl kickstart "gui/$UID_N/com.familyagent.app" 2>/dev/null
sleep 1
open "http://127.0.0.1:8765"
SH
chmod +x "$APP/Contents/MacOS/launch"

cat <<MSG

Done. Open http://127.0.0.1:8765 (or "Family Agent" in Spotlight) and:
  1. Accounts  → upload your Google OAuth client JSON, connect each Gmail account
  2. Calendar  → pick the calendar to post to
  3. WhatsApp  → scan the QR with your phone, pick the family chat, set the cadence
  4. Settings  → describe your family; "Test connection" for the model

For a Mac that must never sleep (run once):
  sudo pmset -a sleep 0 disksleep 0 autorestart 1 womp 1
Logs: $LOGS
MSG
