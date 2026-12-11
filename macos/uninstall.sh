#!/usr/bin/env bash
# Stops and removes the LaunchAgents. Your data in ~/Library/Application Support/FamilyAgent is kept.
set -euo pipefail
for label in com.familyagent.engine com.familyagent.app com.familyagent.whatsapp-bridge com.familyagent.llm; do
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$label.plist"
done
pkill -x FamilyAgent 2>/dev/null || true
rm -rf "/Applications/Family Agent.app" "$HOME/Applications/Family Agent.app"
echo "Removed. Delete ~/Library/Application Support/FamilyAgent to erase data (tokens stay in Keychain under com.familyagent)."
