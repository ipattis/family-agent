# Family Agent

A native, always-on Mac app that reads your family's Gmail inboxes. It finds school and activity obligations (events, early dismissals, practices, forms and payments due, things to bring) and posts them to a Google Calendar. On a schedule you choose, it sends a digest to a WhatsApp chat. All language understanding runs **locally** on Qwen4 on your Mac's GPU, so your mail never leaves the machine except to talk to Google and WhatsApp.

```
 ┌──────────────── Family Agent.app (SwiftUI) ────────────────┐
 │ menu bar: review count, upcoming, scan / digest now        │
 │ window: dashboard · obligations · accounts · calendar ·    │
 │         WhatsApp · settings · activity                     │
 └───────────────▲────────────────────────────────────────────┘
                 │ JSON API on 127.0.0.1:8765 (bearer token)
 ┌───────────────┴──── engine (LaunchAgent, Python) ──────────┐
 │ Gmail (N accounts) ─► Qwen4-35B-A3B (oMLX, local) ─► SQLite │
 │        review queue ◄─┘          │                         │
 │                 Google Calendar ◄┴► WhatsApp digest (cron) │
 └────────────────────────────────────────────────────────────┘
```
The SwiftUI app is only the interface. The engine runs as a LaunchAgent, so scanning, calendar sync and digests keep running whether the app is open or not.

## Features
- **Multiple Gmail accounts**, each with its own Gmail search filter and lookback. Accounts are added and removed in the UI through OAuth, and tokens are kept in the Keychain.
- **Local extraction** with Qwen4. The model receives your family context (kids, schools, teams), today's date and timezone, and the list of already-known obligations. This lets it **update or cancel** an existing item instead of creating a duplicate. Calendar invites (`.ics`) and PDF attachments are read too.
- **Google Calendar sync**. You pick the account and calendar. Choose **automatic** (posts when the model's confidence is at or above a threshold, otherwise asks you) or **review everything**. Each event is tagged privately, so later emails move or cancel the same event. Deleting an event in Google Calendar is treated as a dismissal.
- **WhatsApp digests** at any cadence (presets or cron), sent to a group through a linked-device bridge or through the official Cloud API.
- **Native macOS app** (SwiftUI, macOS 14+):
  - The menu-bar extra shows the review count, what's coming up, and buttons to scan now or send the digest now.
  - The main window has an approve/dismiss review queue, a sortable obligations table with an editor, OAuth account management, a calendar picker, WhatsApp QR linking with a chat picker and cadence editor, model settings with a connection test, and an activity log.
  - Notifications fire when new items need review, and the app can open at login.
- **Always-on engine**. LaunchAgents keep the engine, the WhatsApp bridge and the model server running and restart them if they crash. The engine's API binds to `127.0.0.1` and requires a bearer token stored in a 0600 file. It also rejects browser-originated requests.

## Install (Mac Studio, Apple Silicon)
```bash
git clone <this repo> ~/family-agent && cd ~/family-agent
./macos/install.sh                 # engine + native app + WhatsApp bridge + oMLX serving Qwen4 (downloads ~20 GB)
```
You need Homebrew and Xcode (or at least the Command Line Tools; full Xcode also enables oMLX's fast kernels). The installer builds `Family Agent.app` from `macos/FamilyAgent` and puts it in `/Applications`. Click the family icon in the menu bar, choose **Open Family Agent…**, and work through the **Finish setup** checklist on the dashboard:
1. **Gmail accounts**: upload your OAuth client and connect the accounts ([docs/GOOGLE_SETUP.md](docs/GOOGLE_SETUP.md)).
2. **Calendar**: choose the target calendar and posting mode.
3. **WhatsApp**: scan the QR code, pick the chat and set the cadence ([docs/WHATSAPP.md](docs/WHATSAPP.md)).
4. **Settings**: describe your family, click *Test Connection* for the model, and turn on *Open Family Agent at login*.

Model hosting details and the reasoning behind the choices are in **[docs/LLM_HOSTING.md](docs/LLM_HOSTING.md)**.

The installer creates its virtualenv in `~/Library/Application Support/FamilyAgent/venv` and installs this checkout in editable mode, so keep the folder where it is. To update, run `git pull`, then `launchctl kickstart -k gui/$(id -u)/com.familyagent.engine`, then `macos/FamilyAgent/build-app.sh --install`. `./macos/uninstall.sh` removes the services and the app and keeps your data.

## CLI
```bash
familyagent serve [--port 8765]            # the engine: scheduler + local API (what the LaunchAgent runs)
familyagent token                          # print the local API token
familyagent scan                           # one scan now, prints a summary
familyagent digest --preview               # print the WhatsApp digest without sending
familyagent doctor                         # check Google, model server and WhatsApp connections
```

## Development
Engine (Python 3.11+, runs on macOS or Linux):
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest
FAMILYAGENT_HOME=/tmp/fa FAMILYAGENT_SECRET_BACKEND=file familyagent serve
```
App (macOS 14+, Xcode 15+): open `macos/FamilyAgent/Package.swift` in Xcode and run the `FamilyAgent` scheme, or use `swift run` / `swift test` in that folder. Running it this way skips notifications, which need the bundled app from `build-app.sh`. Set `FAMILYAGENT_HOME` in the scheme to point the app at a development engine.

The Swift `FamilyAgentKit` tests decode JSON fixtures captured from the real engine API. After changing an API response, regenerate them with `python scripts/dump_api_fixtures.py`.

| Path | Purpose |
|---|---|
| `familyagent/engine.py` | scan → extract → dedupe/update/cancel → calendar sync → digest |
| `familyagent/extractor.py` | prompt, JSON schema and date normalization for Qwen4 |
| `familyagent/emailparse.py` | Gmail payload → text, `.ics` events, PDF text |
| `familyagent/calendar_sync.py` | Google Calendar create/patch/delete |
| `familyagent/digest.py` | WhatsApp digest formatting |
| `familyagent/whatsapp/` | bridge and Cloud API senders |
| `familyagent/scheduler.py` | scan interval and digest cron |
| `familyagent/web/api.py` | local JSON API used by the app |
| `macos/FamilyAgent/Sources/FamilyAgentKit/` | Swift models, API client, cadence logic (Foundation-only) |
| `macos/FamilyAgent/Sources/FamilyAgent/` | SwiftUI app: menu bar, main window, views |
| `macos/FamilyAgent/build-app.sh` | builds and signs (ad hoc) `Family Agent.app` |
| `bridge/whatsapp-bridge/` | Node linked-device WhatsApp bridge |
| `macos/install.sh` | installer and LaunchAgents |

## Data & privacy
- Data dir: `~/Library/Application Support/FamilyAgent` (SQLite database, OAuth client, API token, logs).
- Secrets (Google tokens, bridge token, Cloud API token, optional model API key) are in the macOS Keychain.
- Gmail access is read-only. The app only edits calendar events it created.
- The model runs locally. Email content is sent only to `127.0.0.1`.
