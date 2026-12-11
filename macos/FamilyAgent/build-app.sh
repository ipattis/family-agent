#!/usr/bin/env bash
# Builds "Family Agent.app" from this Swift package (needs full Xcode, macOS 14+; the Command Line
# Tools lack the SwiftUI macro plugins that @State and friends expand with).
#   ./build-app.sh            → build/Family Agent.app
#   ./build-app.sh --install  → also copies it to /Applications (or ~/Applications)
set -euo pipefail
cd "$(dirname "$0")"

swift build -c release --arch arm64
BIN="$(swift build -c release --arch arm64 --show-bin-path)/FamilyAgent"

APP="build/Family Agent.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/FamilyAgent"
cp Support/Info.plist "$APP/Contents/Info.plist"
cp Support/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
# Ad-hoc signature: enough for notifications and login items on your own Mac.
codesign --force --sign - --timestamp=none "$APP"
echo "Built $APP"

if [[ "${1:-}" == "--install" ]]; then
  DEST=/Applications
  [[ -w "$DEST" ]] || DEST="$HOME/Applications"
  mkdir -p "$DEST"
  pkill -x FamilyAgent 2>/dev/null || true
  rm -rf "$DEST/Family Agent.app"
  cp -R "$APP" "$DEST/"
  touch "$DEST/Family Agent.app"   # nudge Finder/Dock to pick up the new icon
  echo "Installed to $DEST/Family Agent.app"
  open "$DEST/Family Agent.app"
fi
