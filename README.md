# Family Agent

An always-on Mac app that reads your family's Gmail inboxes. It finds school and activity obligations (events, early dismissals, practices, forms and payments due, things to bring) and posts them to a Google Calendar. On a schedule you choose, it sends a digest to a WhatsApp chat. All language understanding runs **locally** on Qwen4 on your Mac's GPU, so your mail never leaves the machine except to talk to Google and WhatsApp.

```
 Gmail (N accounts) ──► scan every 15 min ──► Qwen4-35B-A3B (oMLX, local) ──► SQLite
                                                                               │
                         review queue (low confidence) ◄───────────────────────┤
                                                                               ▼
                          Google Calendar (create / move / cancel)    WhatsApp digest (cron)
```

## Features
- **Multiple Gmail accounts**, each with its own Gmail search filter and lookback. Accounts are added and removed in the UI through OAuth, and tokens are kept in the Keychain.
- **Local extraction** with Qwen4. The model receives your family context (kids, schools, teams), today's date and timezone, and the list of already-known obligations. This lets it **update or cancel** an existing item instead of creating a duplicate. Calendar invites (`.ics`) and PDF attachments are read too.
- **Google Calendar sync**. You pick the account and calendar. Choose **automatic** (posts when the model's confidence is at or above a threshold, otherwise asks you) or **review everything**. Each event is tagged privately, so later emails move or cancel the same event. Deleting an event in Google Calendar is treated as a dismissal.
- **WhatsApp digests** at any cadence (presets or cron), sent to a group through a linked-device bridge or through the official Cloud API.
- **Mac-native runtime**. A menu-bar icon shows the review count and offers "scan now" and "send digest now". LaunchAgents keep the app, the WhatsApp bridge and the model server running and restart them if they crash. Everything binds to `127.0.0.1`, with Host and Origin checks on the UI.

## Install (Mac Studio, Apple Silicon)
```bash
git clone <this repo> ~/family-agent && cd ~/family-agent
./macos/install.sh                 # app + WhatsApp bridge + oMLX serving Qwen4 (downloads ~20 GB)
```
Then open **Family Agent** from Spotlight (or <http://127.0.0.1:8765>) and work through the setup checklist on the dashboard:
1. **Gmail accounts**: upload your OAuth client and connect the accounts ([docs/GOOGLE_SETUP.md](docs/GOOGLE_SETUP.md)).
2. **Calendar**: choose the target calendar and posting mode.
3. **WhatsApp**: scan the QR code, pick the chat and set the cadence ([docs/WHATSAPP.md](docs/WHATSAPP.md)).
4. **Settings**: describe your family and click *Test connection* for the model.

Model hosting details and the reasoning behind the choices are in **[docs/LLM_HOSTING.md](docs/LLM_HOSTING.md)**.

The installer creates its virtualenv in `~/Library/Application Support/FamilyAgent/venv` and installs this checkout in editable mode, so keep the folder where it is (`git pull` and `launchctl kickstart -k gui/$(id -u)/com.familyagent.app` to update). `./macos/uninstall.sh` removes the services and keeps your data.

## CLI
```bash
familyagent serve [--port 8765] [--open]   # headless UI + scheduler
familyagent menubar                        # same, with the macOS menu-bar icon (what the LaunchAgent runs)
familyagent scan                           # one scan now, prints a summary
familyagent digest --preview               # print the WhatsApp digest without sending
familyagent doctor                         # check Google, model server and WhatsApp connections
```

## Development
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest
FAMILYAGENT_HOME=/tmp/fa FAMILYAGENT_SECRET_BACKEND=file familyagent serve --open
```
The core is plain Python (FastAPI, APScheduler, SQLite, google-api-python-client) and runs on Linux for development. Only the menu bar (`rumps`) and the installer are Mac-specific.

| Path | Purpose |
|---|---|
| `familyagent/engine.py` | scan → extract → dedupe/update/cancel → calendar sync → digest |
| `familyagent/extractor.py` | prompt, JSON schema and date normalization for Qwen4 |
| `familyagent/emailparse.py` | Gmail payload → text, `.ics` events, PDF text |
| `familyagent/calendar_sync.py` | Google Calendar create/patch/delete |
| `familyagent/digest.py` | WhatsApp digest formatting |
| `familyagent/whatsapp/` | bridge and Cloud API senders |
| `familyagent/scheduler.py` | scan interval and digest cron |
| `familyagent/web/` | local UI |
| `bridge/whatsapp-bridge/` | Node linked-device WhatsApp bridge |
| `macos/` | installer and LaunchAgents |

## Data & privacy
- Data dir: `~/Library/Application Support/FamilyAgent` (SQLite database, OAuth client, logs).
- Secrets (Google tokens, bridge token, Cloud API token, optional model API key) are in the macOS Keychain.
- Gmail access is read-only. The app only edits calendar events it created.
- The model runs locally. Email content is sent only to `127.0.0.1`.
