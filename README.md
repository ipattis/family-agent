# Family Agent

<img src="macos/FamilyAgent/Support/AppIcon-1024.png" alt="Family Agent icon" width="128" align="right">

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
You need Homebrew and Xcode (or at least the Command Line Tools; full Xcode also enables oMLX's fast kernels). The installer builds `Family Agent.app` from `macos/FamilyAgent` and puts it in `/Applications`. Then follow **[First-run setup](#first-run-setup)** below.

Model hosting details and the reasoning behind the choices are in **[docs/LLM_HOSTING.md](docs/LLM_HOSTING.md)**.

The installer creates its virtualenv in `~/Library/Application Support/FamilyAgent/venv` and installs this checkout in editable mode, so keep the folder where it is. To update, run `git pull`, then `launchctl kickstart -k gui/$(id -u)/com.familyagent.engine`, then `macos/FamilyAgent/build-app.sh --install`. `./macos/uninstall.sh` removes the services and the app and keeps your data.

## First-run setup
Allow about 30 minutes, most of it waiting for the model download. Do the steps in this order: the engine starts scanning as soon as an account is connected, so tell it about your family and set review mode first.

### 0. Before you start
- **Keep the Mac awake.** Run `sudo pmset -a sleep 0 disksleep 0 autorestart 1`, and turn on automatic login (System Settings → Users & Groups). The background services start with your user session, so they won't run after a power cut until someone logs in.
- **Create your Google OAuth client** by following [docs/GOOGLE_SETUP.md](docs/GOOGLE_SETUP.md). You'll end up with a `client_secret_….json` file. Add every Gmail address you plan to connect as a *test user*, or publish the app. Otherwise Google signs you out every 7 days.
- **Check the install.** `./macos/install.sh` should finish with "Done". You should see the family icon in the menu bar and `Family Agent` in /Applications.

### 1. Open the app
Click the family icon in the menu bar, then **Open Family Agent…**.
- If the window says **Engine not running**, click **Start Engine**. If it still doesn't start, click **Open Logs** and look at `com.familyagent.engine.log`.
- The **Finish setup** checklist on the Dashboard shows which of the steps below are still missing. Click any item to jump to it.

### 2. Settings: describe your family and check the model
1. **Time zone**: your local zone. Every date and time the model extracts is interpreted in it.
2. **Children**: their first names, comma separated (`Ava, Leo`). The model uses exactly these names, and calendar titles get them as a prefix.
3. **Family context**: the most important field. Name each child's school and grade, their teams and clubs, their teachers and coaches, and which days have lessons. Also say what to ignore. For example:
   > Ava (8, 3rd grade, Lincoln Elementary, teacher Ms. Ortiz; soccer with Westside FC U9; piano Tuesdays with Mrs. Lee). Leo (12, 7th grade, Roosevelt Middle; swim team at Northside Aquatics). Ignore PTA fundraising asks, sports-photo upsells and newsletters without dated items.
4. **Local model**: the installer already filled in the server URL and model. Click **Test Connection**.
   - The first answer can take a minute while Qwen4 loads into memory; after that it should take a few seconds.
   - If the test fails, check `com.familyagent.llm.log` (**Open Logs**). The model may still be downloading, or the server may not have started.
5. Turn on **Open Family Agent at login**, then click **Save**.

### 3. Calendar: start in review mode
Open **Calendar** and select **Always ask me first** under *Mode*, then **Save**. For the first week this lets you see what the model picks up before anything is added to your calendar. Choose the calendar itself after step 4, once an account is connected.

### 4. Gmail Accounts: connect your inboxes
1. Click **Choose JSON…** and select the OAuth client file from step 0.
2. Click **Connect Google Account…**.
   - Your browser opens Google's consent screen. Sign in and allow access.
   - If Google warns the app is unverified, choose *Advanced → Go to Family Agent*. The app is your own OAuth client, so this is expected.
   - When the browser says "Connected", go back to the app; the account appears there by itself.
3. Repeat for each inbox, such as both parents' Gmail accounts.
4. For each account, set a **Gmail search filter** if you can. A filter keeps out unrelated mail and makes scans faster. For example:
   `from:(lincoln.k12.us OR westsidefc.org OR teamsnap.com OR northsideaquatics.org) OR label:kids`
   Click **Save** on the account. **Initial lookback** (14 days by default) controls how far back the first scan reads.
5. Go back to **Calendar**. Pick the **Google account** that owns the calendar, click **Save**, then pick the **Calendar** (a shared "Family" calendar works well) and click **Save** again.

### 5. First scan and review
1. Click **Scan Mail** in the toolbar, or choose **Scan Now** in the menu-bar menu.
   - The first scan reads the whole lookback window, so it can take a few minutes.
   - **Activity → Emails** shows each email as it's processed, with the model's one-line summary.
2. Go through **Dashboard → Needs your review**:
   - **Approve** adds an item to Google Calendar.
   - **Dismiss** drops it.
   - The pencil button opens an item to fix its title, time or child.
3. If anything important is missing:
   - Check **Activity** to see whether the email was read and what the model concluded.
   - Then improve the family context, or widen the account's search filter.
   - Then click **Re-scan Lookback Window** on that account and scan again.
4. When the results look right (usually after a few days), switch **Calendar → Mode** to **Automatic above confidence threshold**. The default threshold is 75%. Anything below it still waits for your review, and you get a notification when new items need review.

### 6. WhatsApp: link your phone and set the cadence
1. Open **WhatsApp**. *Delivery* should be **Linked device**. The installer already saved the bridge token, so leave *Bridge token* blank.
2. On your phone, open WhatsApp → **Settings → Linked devices → Link a device**, and scan the QR code on the right of the app's WhatsApp section.
   - The code refreshes about every 20 seconds.
   - If no code appears, check `com.familyagent.whatsapp-bridge.log`.
3. When the status says **Linked**, pick the **Chat**. For a first test, use **Message yourself**; switch to the family group later.
4. Set the **Cadence**: for example *Every day* at 6:30 AM, or *Once a week* on Sunday evening, or a custom cron. The next three send times appear underneath. Then set **Look ahead** (how many days each digest covers).
5. Check the **Preview**, turn on **Send scheduled digests**, click **Save**, then **Send Now** to send a test.

Read the note in [docs/WHATSAPP.md](docs/WHATSAPP.md) about unofficial linked-device clients before pointing this at your main number.

### 7. Check everything
Run the health check, which tests every connection:
```bash
"$HOME/Library/Application Support/FamilyAgent/venv/bin/familyagent" doctor
```
It should print a ✅ for the OAuth client, each Gmail account, the calendar, the model server and WhatsApp.

You're done. The engine scans every 15 minutes (change this in **Settings**), keeps the calendar in sync and sends digests on your schedule, whether or not the app window is open.

### Troubleshooting
| Symptom | Fix |
|---|---|
| Menu-bar icon is greyed out / "Engine not running" | **Start Engine**. If it keeps stopping, see `com.familyagent.engine.log` and `familyagent.log` under `~/Library/Application Support/FamilyAgent/logs`. |
| An account shows a red error such as `invalid_grant` | The Google token expired (common while the OAuth app is in *Testing*). Click **Reconnect**, and consider publishing the app (see step 0). |
| Scans run but nothing is found | Look at **Activity → Emails**. If the emails aren't listed, widen the search filter. If they're listed as not relevant, make the family context more specific. |
| Times are off by hours | **Settings → Time zone** doesn't match where you are. |
| Items are approved but not on the calendar | Check **Calendar** for a chosen calendar. The item's row shows the sync error; then click **Sync Calendar** in the toolbar. |
| Digest not sent | **WhatsApp → History** shows the error. Usually the bridge has been unlinked: scan the QR code again. |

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
| `macos/FamilyAgent/Support/AppIcon.svg` | app icon source; `python scripts/make_app_icon.py` regenerates `AppIcon.icns` (needs Pillow and Playwright) |
| `bridge/whatsapp-bridge/` | Node linked-device WhatsApp bridge |
| `macos/install.sh` | installer and LaunchAgents |

## Data & privacy
- Data dir: `~/Library/Application Support/FamilyAgent` (SQLite database, OAuth client, API token, logs).
- Secrets (Google tokens, bridge token, Cloud API token, optional model API key) are in the macOS Keychain.
- Gmail access is read-only. The app only edits calendar events it created.
- The model runs locally. Email content is sent only to `127.0.0.1`.
