# Google setup (one time, ~10 minutes)

Family Agent talks to Gmail and Calendar with your own Google Cloud OAuth client, so no third party ever sees your mail.

1. Go to <https://console.cloud.google.com/> and create a project, e.g. "Family Agent".
2. **APIs & Services → Library**: enable the **Gmail API** and the **Google Calendar API**.
3. **APIs & Services → OAuth consent screen** (Google Auth Platform):
   - User type **External** (or Internal if you use Workspace). App name: "Family Agent".
   - Scopes: you can leave these empty, because the app requests them at sign-in.
   - **Audience → Test users**: add every Gmail address you will connect.
   - Optional: click **Publish app**. While an External app is in *Testing*, Google expires refresh tokens after 7 days. Publishing it (unverified, for your own use) avoids weekly re-consent. You will see an "unverified app" warning once per account; choose *Advanced → Go to Family Agent*.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID → Desktop app**. Download the JSON.
5. In the Family Agent app, open **Gmail Accounts**, click **Choose JSON…** and pick that file. Then click **Connect Google Account…** once per account: consent happens in your browser, and the app picks the account up automatically when you finish.

Scopes requested:
- `gmail.readonly`: read mail. The app never sends, deletes or labels.
- `calendar.events`: create, update and delete events (only the ones it made).
- `calendar.calendarlist.readonly`: show your calendars in the picker.

Tokens are stored in the macOS Keychain (service `com.familyagent`). Disconnecting an account removes its token. You can also revoke access at <https://myaccount.google.com/permissions>.

The calendar account can be different from the scanned inboxes. For example, you can scan both parents' Gmail accounts but post to a shared "Family" calendar owned by one of them.
