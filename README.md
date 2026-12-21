# Family Agent

[![CI](https://github.com/ipattis/family-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/ipattis/family-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![macOS 14+ on Apple Silicon](https://img.shields.io/badge/macOS-14%2B%20%C2%B7%20Apple%20Silicon-lightgrey)

<img src="macos/FamilyAgent/Support/AppIcon-1024.png" alt="Family Agent icon" width="112" align="right">

**School and club emails in, family calendar and WhatsApp digest out, with the AI running on your own Mac.**

Family Agent is a native, always-on Mac app. It reads your family's Gmail inboxes and picks out the things you need to act on: events, early dismissals, practices, forms and payments due, things to bring. It puts them on a shared Google Calendar and sends a digest to a WhatsApp chat on your schedule. A local Qwen4 model on your Mac's GPU reads the messages. Optional Composio connections route Google API traffic through Composio.

![Family Agent dashboard during a scan: the Engine activity card shows step 2 of 3, 14 of 38 emails read, and two items waiting for review](docs/images/dashboard.jpg)

<sub>Screenshot with made-up demo data.</sub>

## How it works
```
 ┌──────────────── Family Agent.app (SwiftUI) ────────────────┐
 │ menu bar: review count, scan progress, upcoming, actions   │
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
The app is only the interface. The engine runs as a LaunchAgent, so scanning, calendar sync and digests keep going whether the window is open or not.

## Features
- **Multiple Gmail accounts**, each with its own Gmail search filter and lookback. Connect with your own Google client or use Composio with a custom read-only Gmail client and managed Calendar access.
- **Local extraction** with Qwen4. The model gets your family context (kids, schools, teams), today's date and time zone, and the obligations it already knows about. That lets it **update or cancel** an existing item instead of creating a duplicate. Calendar invites (`.ics`) and PDF attachments are read too.
- **Google Calendar sync.** Choose **automatic** (posts when the model's confidence is at or above a threshold, otherwise asks you) or **review everything**. Each event is tagged privately, so later emails move or cancel the same event. Deleting an event in Google Calendar counts as dismissing it.
- **WhatsApp digests** at any cadence (presets or cron), sent to a group through a linked-device bridge or to one number through the official Cloud API.
- **Optional phone alerts** through [ntfy or Pushover](docs/WHATSAPP.md#phone-alerts) when a digest is ready, even if WhatsApp treats it as your own outgoing message.
- **Live scan progress.** A step-by-step view of each scan: emails found, which one the model is reading, time left, running counts and what each email produced. A short version shows in the sidebar and the menu bar.
- **Native macOS app** (SwiftUI, macOS 14+):
  - The menu-bar extra shows the review count, scan progress, what's coming up, and buttons to scan or send the digest now.
  - The main window has an approve/dismiss review queue, an obligations table with an editor, account management, a calendar picker, WhatsApp QR linking with a chat picker and cadence editor, model settings with a connection test, and an activity log.
  - Notifications fire when new items need review, and the app can open at login.
- **Always on.** LaunchAgents keep the engine, the WhatsApp bridge and the model server running and restart them if they crash.

## Requirements
- An **Apple Silicon Mac with at least 48 GB of memory**. The 4-bit model alone takes 20–24 GB. A Mac that stays on (a Mac mini or Mac Studio) works best.
- **macOS 14 or later** and **full Xcode** (not just the Command Line Tools). Developed and tested on macOS 27 with Xcode 27.
- [**Homebrew**](https://brew.sh), and about 25 GB of free disk space for the model and tools.
- A **Google account** and a Google Cloud Desktop client for direct access or a web client for read-only Gmail through a dedicated Composio project ([Google setup](docs/GOOGLE_SETUP.md)).
- Optional: **WhatsApp** on your phone for digests ([docs/WHATSAPP.md](docs/WHATSAPP.md)).

## Install
Set up Xcode first. The app needs Xcode's SwiftUI macro plugins, and the model server's Metal kernels need its Metal toolchain.
1. Install Xcode from the App Store.
2. Run `sudo xcode-select -s /Applications/Xcode.app/Contents/Developer`.
3. Run `sudo xcodebuild -license`, read the license and type `agree`.

Then:
```bash
git clone https://github.com/ipattis/family-agent.git ~/family-agent
cd ~/family-agent
./macos/install.sh       # engine, app, WhatsApp bridge, and oMLX serving Qwen4 (downloads about 20 GB)
```
The installer:
- creates the engine's virtualenv in `~/Library/Application Support/FamilyAgent/venv` and installs this checkout in editable mode, so keep the folder where it is;
- installs oMLX with its custom kernels and grammar support, downloads the model, and lets oMLX run the model's tokenizer code (see [docs/LLM_HOSTING.md](docs/LLM_HOSTING.md#tokenizer-code));
- sets up LaunchAgents for the engine, the WhatsApp bridge and the model server;
- builds `Family Agent.app` and puts it in `/Applications`.

Prefer llama.cpp, or already run your own OpenAI-compatible server? Use `./macos/install.sh --llm llamacpp` or `--llm none`. [docs/LLM_HOSTING.md](docs/LLM_HOSTING.md) explains the model and server choices.

Then follow **[First-run setup](#first-run-setup)**.

**Updating:** run `git pull`, then `./macos/install.sh` again. It skips the model download and oMLX when they're already in place, restarts the services and rebuilds the app. It also resets the model server URL and name in Settings to the installed ones.

**Uninstalling:** `./macos/uninstall.sh` removes the services and the app and keeps your data folder.

## First-run setup
Allow about 30 minutes, most of it waiting for the model download. Tell the engine about your family and set review mode before connecting an account. The next scheduled scan will include that account. Choose **Scan Mail** to start sooner.

### 0. Before you start
- **Keep the Mac awake.** Run `sudo pmset -a sleep 0 disksleep 0 autorestart 1`, and turn on automatic login (System Settings → Users & Groups). The background services start with your user session, so they won't run after a power cut until someone logs in.
- **Choose how to connect Google** using the [setup guide](docs/GOOGLE_SETUP.md). Use a Google web client and Composio project key for read-only Gmail through Composio, or a Google Desktop client for direct access. If your external Google app is in *Testing*, add each Gmail address as a test user. Google [expires these refresh tokens after seven days](https://developers.google.com/identity/protocols/oauth2#expiration) even for listed test users.
- **Check the install.** `./macos/install.sh` should finish with "Done". You should see the family icon in the menu bar and `Family Agent` in `/Applications`.

### 1. Open the app
Open **Family Agent** in Applications or Spotlight. After closing its window, you can also click the family icon in the menu bar and select **Open Family Agent…**.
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
1. For [Composio](docs/GOOGLE_SETUP.md#composio-sign-in), verify your project key, configure a custom read-only Gmail web client, enter an address and choose **Connect Gmail…**. Existing accounts have a **Use Composio for Gmail…** button. For direct Google access, click **Choose JSON…**, select your Desktop client file and choose **Connect Google Account Directly…**.
2. Sign in to the intended account in your browser. Check the requested permissions. For Composio, separately choose **Connect Calendar…** on the account that owns the calendar.
3. Repeat for each inbox, such as both parents' Gmail accounts.
4. For each account, set a **Gmail search filter** if you can. A filter keeps out unrelated mail and makes scans faster. For example:
   `from:(lincoln.k12.us OR westsidefc.org OR teamsnap.com OR northsideaquatics.org) OR label:kids`
   Click **Save** on the account. **Initial lookback** (14 days by default) controls how far back the first scan reads.
5. Go back to **Calendar**. Pick the **Google account** that owns the calendar, click **Save**, then pick the **Calendar** (a shared "Family" calendar works well) and click **Save** again.

### 5. First scan and review
1. Click **Scan Mail** in the toolbar, or choose **Scan Now** in the menu-bar menu.
   - The first scan takes the newest matching messages within the lookback window, up to the per-scan limit. It reads that batch oldest first, so the newest mail appears near the end.
   - The Dashboard's **Engine activity** card shows the scan step by step: how many new emails were found, which one the model is reading, how long is left, and what each email produced.
   - **Activity → Emails** shows each processed email and a short summary. Shared bookings list the registered children together, with start and end times when supplied. Each session gets one calendar entry. Use **Edit → Children → Pick** to adjust who is attending.
   - After a rescan, **Already tracked** means Family Agent matched the email to existing dates. It still counts as relevant even when there are no new calendar changes.
2. Go through **Dashboard → Needs your review**:
   - **Approve** adds an item to Google Calendar.
   - **Dismiss** drops it.
   - The pencil button opens an item to fix its title, time or child.
3. If anything important is missing:
   - Check **Activity** to see whether the email was read and what the model concluded.
   - Then improve the family context, or widen the account's search filter.
   - Then click **Re-scan Lookback Window** on that account and scan again.
4. When the results look right (usually after a few days), switch **Calendar → Mode** to **Automatic at or above confidence threshold**. The default threshold is 75%. Anything below it still waits for your review, and you get a notification when new items need review.

### 6. WhatsApp: link your phone and set the cadence
1. Open **WhatsApp**. *Delivery* should be **Linked device**. The installer already saved the bridge token, so leave *Bridge token* blank.
2. On your phone, open WhatsApp → **Settings → Linked devices → Link a device**, and scan the QR code on the right of the app's WhatsApp section.
   - The code refreshes about every 20 seconds.
   - If no code appears, check `com.familyagent.whatsapp-bridge.log`.
3. When the status says **Linked**, pick the **Chat**. For a first test, use **Message yourself**; switch to the family group later.
4. Set the **Cadence**: for example *Every day* at 6:30 AM, or *Once a week* on Sunday evening, or a custom cron. The next three send times appear underneath. Then set **Look ahead** (how many days each digest covers).
5. Check the **Preview**, turn on **Send scheduled digests**, click **Save**, then **Send Now** to send a test.
6. For a separate notification, turn on **WhatsApp → Phone alerts → Notify me after each digest**. The default service is [ntfy](docs/WHATSAPP.md#ntfy-default). Choose **Show Topic** to pair your phone or select [Pushover](docs/WHATSAPP.md#pushover). **Test Push** leaves your WhatsApp group untouched. Choose **Save** to enable alerts.

Read the note in [docs/WHATSAPP.md](docs/WHATSAPP.md) about unofficial linked-device clients before pointing this at your main number.

### 7. Check everything
Run the health check, which tests every connection:
```bash
"$HOME/Library/Application Support/FamilyAgent/venv/bin/familyagent" doctor
```
It should print a ✅ for each Gmail account, the calendar, the model server and WhatsApp.

You're done. The engine scans every 15 minutes (change this in **Settings**), keeps the calendar in sync and sends digests on your schedule, whether or not the app window is open.

### Troubleshooting
| Symptom | Fix |
|---|---|
| "Engine not running" | **Start Engine**. If it keeps stopping, see `com.familyagent.engine.log` and `familyagent.log` under `~/Library/Application Support/FamilyAgent/logs`. |
| The dashboard asks you to reconnect, or a scan reports `invalid_grant` | Open **Gmail Accounts → Reconnect**, finish signing in, then choose **Scan Mail**. Reconnecting keeps your filter and scan history. Disconnecting removes both. |
| Google says “Connected” but Activity still shows a failed scan | Check **Gmail Accounts** for the last successful scan. Choose **Scan Mail** to run now, then check **Activity → Runs** and **Activity → Emails**. **Re-scan Lookback Window** clears the account’s email history for the next scan. |
| Scans run but nothing is found | Look at **Activity → Emails**. If the emails aren't listed, widen the search filter. If they're listed as not relevant, make the family context more specific. |
| Times are off by hours | **Settings → Time zone** doesn't match where you are. |
| Items are approved but not on the calendar | Check **Calendar** for a chosen calendar. The item's row shows the sync error; then click **Sync Calendar** in the toolbar. |
| Digest not sent | **WhatsApp → History** shows the error. Usually the bridge has been unlinked: scan the QR code again. |
| Digest arrived silently | The linked account sees its own outgoing messages. Enable [Phone alerts](docs/WHATSAPP.md#phone-alerts). Check **Activity → Runs** for the push result and check quiet hours on your phone. |

## CLI
```bash
familyagent serve [--port 8765]            # the engine: scheduler + local API (what the LaunchAgent runs)
familyagent token                          # print the local API token
familyagent scan                           # one scan now, prints a summary
familyagent digest --preview               # print the WhatsApp digest without sending
familyagent doctor                         # check Google, model server and WhatsApp connections
```
The installed command is at `~/Library/Application Support/FamilyAgent/venv/bin/familyagent`.

## Development
Engine (Python 3.11+, runs on macOS or Linux):
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest
FAMILYAGENT_HOME=/tmp/fa FAMILYAGENT_SECRET_BACKEND=file familyagent serve --port 8766
```
App (macOS 14+, full Xcode): open `macos/FamilyAgent/Package.swift` in Xcode and run the `FamilyAgent` scheme, or use `swift run` / `swift test` in that folder. Running it this way skips notifications, which need the bundled app from `build-app.sh`. Set `FAMILYAGENT_HOME=/tmp/fa` and `FAMILYAGENT_PORT=8766` in the scheme to point the app at that development engine while the installed one keeps port 8765.

The Swift `FamilyAgentKit` tests decode JSON fixtures captured from the real engine API. After changing an API response, regenerate them with `python scripts/dump_api_fixtures.py`. See [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

| Path | Purpose |
|---|---|
| `familyagent/engine.py` | scan → extract → dedupe/update/cancel → calendar sync → digest |
| `familyagent/progress.py` | live scan progress served at `/api/progress` |
| `familyagent/extractor.py` | prompt, JSON schema and date normalization for Qwen4 |
| `familyagent/composio.py` | Managed Google sign-in and requests for verified accounts |
| `familyagent/emailparse.py` | Gmail payload → text, `.ics` events, PDF text |
| `familyagent/calendar_sync.py` | Google Calendar create/patch/delete |
| `familyagent/digest.py` | WhatsApp digest formatting |
| `familyagent/push.py`, `ntfy.py`, `pushover.py` | optional phone alerts after successful WhatsApp sends |
| `familyagent/whatsapp/` | bridge and Cloud API senders |
| `familyagent/scheduler.py` | scan interval and digest cron |
| `familyagent/web/api.py` | local JSON API used by the app |
| `macos/FamilyAgent/Sources/FamilyAgentKit/` | Swift models, API client, cadence logic (Foundation only) |
| `macos/FamilyAgent/Sources/FamilyAgent/` | SwiftUI app: menu bar, main window, views |
| `macos/FamilyAgent/build-app.sh` | builds and signs (ad hoc) `Family Agent.app` |
| `macos/FamilyAgent/Support/AppIcon.svg` | app icon source; `python scripts/make_app_icon.py` regenerates `AppIcon.icns` (needs Pillow and Playwright) |
| `bridge/whatsapp-bridge/` | Node linked-device WhatsApp bridge |
| `macos/install.sh` | installer and LaunchAgents |

## Data, privacy and security
- **Where data lives:** `~/Library/Application Support/FamilyAgent` holds the SQLite database, your OAuth client file, the local API token, the WhatsApp linked-device login (`whatsapp-auth/`) and logs. The folder is readable only by your macOS user. The app doesn't encrypt these files, so turn on FileVault.
- **What is kept from email:** the subject and a one-line summary of every scanned email, plus the details of each obligation found. Full message text and attachments are not saved to the database.
- **The macOS Keychain** stores direct Google sign-in tokens, the Composio project key, the WhatsApp bridge and Cloud API tokens, the generated ntfy topic, Pushover keys and an optional model API key. The installer also writes the bridge token to the bridge's LaunchAgent file, which only your user can read.
- **Google access:** Gmail is read-only, and the app only edits calendar events it created. Direct connections use your own Google client. For managed connections, Composio stores Google tokens and handles requests, including scanned mail and attachments or calendar details. [Review log retention](https://docs.composio.dev/docs/security/zero-data-retention) before connecting accounts.
- **The model runs locally.** The model runs at `127.0.0.1` unless you select another server in Settings.
- **The engine's API** listens on `127.0.0.1` only, needs a bearer token from a file only your user can read, and refuses requests from web pages.

To report a security problem, see [SECURITY.md](SECURITY.md).

## Disclaimer
Family Agent is an independent personal project, not affiliated with or endorsed by Google, Meta/WhatsApp or the Qwen team. The default WhatsApp delivery uses [Baileys](https://github.com/WhiskeySockets/Baileys), an unofficial client that WhatsApp's terms don't allow; read [docs/WHATSAPP.md](docs/WHATSAPP.md) before linking your main number. AI extraction can miss or misread things, so keep review mode on until you trust the results, and check anything important against the original email.

## License
[MIT](LICENSE). The Qwen4 model weights are downloaded separately and are licensed by their authors under Apache-2.0.
