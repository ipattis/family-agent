#!/usr/bin/env bash
# Family Agent installer for macOS (Apple Silicon).
#
#   ./macos/install.sh                 # engine + native app + WhatsApp bridge + oMLX/Qwen4 (recommended)
#   ./macos/install.sh --llm llamacpp  # use llama.cpp's llama-server instead of oMLX
#   ./macos/install.sh --llm none      # you run your own OpenAI-compatible server
#   OMLX_PORT=8010 ./macos/install.sh  # run oMLX on another port (default 8000, or the port the
#                                      # Langfuse tracing proxy forwards to, if it's installed)
#
# The engine, bridge and model server run as LaunchAgents for the logged-in user (restart on
# crash and at login). The native "Family Agent" app is built from macos/FamilyAgent and
# installed to /Applications; it is only the interface, so closing it never stops the engine.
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
# Full Xcode, not just the Command Line Tools: the SwiftUI app needs Xcode's macro plugins
# (@State and friends), and oMLX's custom Metal kernels need its Metal toolchain.
if ! xcodebuild -version >/dev/null 2>&1; then
  cat <<'MSG'
Full Xcode is required (the Command Line Tools alone can't build the app or oMLX's kernels).
  1. Install Xcode from the App Store.
  2. sudo xcode-select -s /Applications/Xcode.app/Contents/Developer
  3. sudo xcodebuild -license        # read it, then type "agree"
  4. Run this installer again.
MSG
  exit 1
fi
echo "==> Homebrew packages"
brew list python@3.12 >/dev/null 2>&1 || brew install python@3.12
brew list node >/dev/null 2>&1 || brew install node
PY="$(brew --prefix)/bin/python3.12"

echo "==> Python environment"
VENV="$SUPPORT/venv"
[[ -x "$VENV/bin/python" ]] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -e "$REPO"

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

stop_agent() {  # label
  launchctl bootout "gui/$UID_N/$1" 2>/dev/null || true
  # bootout returns before the old job is gone; bootstrapping too early fails with
  # "Bootstrap failed: 5: Input/output error", so wait for it to disappear first.
  for _ in {1..20}; do
    launchctl print "gui/$UID_N/$1" >/dev/null 2>&1 || return 0
    sleep 0.5
  done
}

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
  stop_agent "$label"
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
    # The custom kernels are compiled with Xcode's Metal toolchain, a separate download.
    xcrun metal --version >/dev/null 2>&1 || xcodebuild -downloadComponent MetalToolchain
    # --with-custom-kernel: without it Qwen4 runs on much slower generic paths, and the formula
    #   refuses to install unless someone answers a y/N prompt.
    # --with-grammar: adds xgrammar, which Qwen4's tokenizer code imports; the model won't load
    #   without it.
    OMLX_OPTS=(--with-custom-kernel --with-grammar)
    if ! brew list omlx >/dev/null 2>&1; then
      brew install jundot/omlx/omlx "${OMLX_OPTS[@]}"
    elif ! brew info --json=v2 jundot/omlx/omlx | "$VENV/bin/python" -c '
import json, sys
used = set(json.load(sys.stdin)["formulae"][0]["installed"][0].get("used_options") or [])
sys.exit(0 if set(sys.argv[1:]) <= used else 1)' "${OMLX_OPTS[@]}"; then
      echo "    reinstalling oMLX with ${OMLX_OPTS[*]}"
      stop_agent com.familyagent.llm
      brew reinstall jundot/omlx/omlx "${OMLX_OPTS[@]}"
    fi
    MODEL_ID="Qwen4-35B-A3B-oQ4e"                      # local folder name = model id oMLX serves
    MODEL_REPO="mlx-community/Qwen4-35B-A3B-oQ4e-mtp"  # renamed upstream from ...-oQ4e
    if [[ ! -d "$MODELS/$MODEL_ID" ]]; then
      "$VENV/bin/pip" install -q "huggingface_hub[cli]"
      "$VENV/bin/hf" download "$MODEL_REPO" --local-dir "$MODELS/$MODEL_ID"
    fi
    # Qwen4 ships its tokenizer and image processor as Python files in the model repo (the same
    # files as Qwen/Qwen4-35B-A3B), so oMLX must be allowed to run them for this model only.
    # Pin it too, so it stays loaded between scans. Stop the server first so it can't rewrite
    # the settings file while we edit it.
    stop_agent com.familyagent.llm
    "$VENV/bin/python" - "${OMLX_BASE_PATH:-$HOME/.omlx}/model_settings.json" "$MODEL_ID" <<'PY'
import json, sys
from pathlib import Path
path, model = Path(sys.argv[1]), sys.argv[2]
data = json.loads(path.read_text()) if path.exists() else {"version": 3, "models": {}}
data.setdefault("models", {}).setdefault(model, {}).update(trust_remote_code=True, is_pinned=True)
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(data, indent=2))
print(f"    oMLX: {model} allowed to run its tokenizer code, pinned")
PY
    # oMLX normally listens on 8000, the address Family Agent talks to. If the Langfuse tracing
    # proxy (launch agent local.langfuse.omlx-proxy) is installed, it owns that port and
    # forwards to oMLX at the OMLX_URL in its plist. oMLX then has to listen there, and Family
    # Agent keeps using the proxy's port so its calls are traced. OMLX_PORT=... overrides.
    CLIENT_PORT=""
    PROXY_PLIST="$AGENTS/local.langfuse.omlx-proxy.plist"
    if [[ -f "$PROXY_PLIST" ]]; then
      CLIENT_PORT="$(plutil -extract EnvironmentVariables.PROXY_PORT raw -o - "$PROXY_PLIST" 2>/dev/null || echo 8000)"
      upstream="$(plutil -extract EnvironmentVariables.OMLX_URL raw -o - "$PROXY_PLIST" 2>/dev/null || true)"
      upstream="${upstream%/}"
      upstream_port="${upstream##*:}"  # http://127.0.0.1:8010 -> 8010
      if [[ -z "${OMLX_PORT:-}" ]]; then
        OMLX_PORT="$upstream_port"
      elif [[ "$OMLX_PORT" != "$upstream_port" ]]; then
        echo "    WARNING: the tracing proxy forwards to $upstream, not port $OMLX_PORT."
        echo "    Change OMLX_URL in $PROXY_PLIST to match, or Family Agent can't reach oMLX."
      fi
      [[ "$OMLX_PORT" =~ ^[0-9]+$ && "$CLIENT_PORT" =~ ^[0-9]+$ && "$OMLX_PORT" != "$CLIENT_PORT" ]] || {
        echo "Can't tell which port oMLX should use behind the tracing proxy in $PROXY_PLIST"
        echo "(oMLX port '$OMLX_PORT', proxy port '$CLIENT_PORT'). Set it, e.g. OMLX_PORT=8010 $0"; exit 1; }
      echo "    Langfuse tracing proxy found: oMLX on :$OMLX_PORT, Family Agent uses the proxy on :$CLIENT_PORT"
    fi
    OMLX_PORT="${OMLX_PORT:-8000}"
    CLIENT_PORT="${CLIENT_PORT:-$OMLX_PORT}"
    OMLX="$(command -v omlx)"
    write_agent com.familyagent.llm \
      "<string>$OMLX</string><string>serve</string><string>--model-dir</string><string>$MODELS</string><string>--host</string><string>127.0.0.1</string><string>--port</string><string>$OMLX_PORT</string>"
    BASE_URL="http://127.0.0.1:$CLIENT_PORT/v1"
    echo "    oMLX admin: http://127.0.0.1:$CLIENT_PORT/admin"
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

echo "==> Family Agent engine (scheduler + local API)"
# v0.1 ran a browser UI under com.familyagent.app; retire it.
launchctl bootout "gui/$UID_N/com.familyagent.app" 2>/dev/null || true
rm -f "$AGENTS/com.familyagent.app.plist"
write_agent com.familyagent.engine \
  "<string>$VENV/bin/familyagent</string><string>serve</string>" \
  "<key>PYTHONUNBUFFERED</key><string>1</string>"

echo "==> Native app"
"$REPO/macos/FamilyAgent/build-app.sh" --install

cat <<MSG

Done. Family Agent is in your menu bar (family icon). Open it and:
  1. Gmail Accounts → choose your Google OAuth client JSON, connect each Gmail account
  2. Calendar  → pick the calendar to post to
  3. WhatsApp  → scan the QR with your phone, pick the family chat, set the cadence
  4. Settings  → describe your family, "Test Connection" for the model, enable "Open at login"

For a Mac that must never sleep (run once):
  sudo pmset -a sleep 0 disksleep 0 autorestart 1 womp 1
Logs: $LOGS
MSG
