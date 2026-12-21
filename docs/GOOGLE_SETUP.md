# Connecting Gmail and Google Calendar

In **Gmail Accounts**, choose the connection for each inbox. Existing accounts continue using direct Google sign-in until a new connection is verified. Mail scanning and calendar access can use different providers.

## Composio sign-in

Calendar uses [Composio's managed Google sign-in](https://docs.composio.dev/toolkits/managed-auth). For read-only Gmail through Composio, set up a custom Google web client once for the family. Each person authorizes their own inbox. Only the calendar owner needs to connect Calendar. You can also use direct Gmail alongside Composio Calendar.

**Privacy**

Composio stores the Google tokens and processes API requests and responses. Its [standard logging](https://docs.composio.dev/docs/security/zero-data-retention) can retain email bodies, downloaded attachments, event details and other request data for up to a year. Review the project's log settings and discuss them with each family member before connecting. The model still runs locally by default.

1. Create a dedicated project in [Composio Platform](https://dashboard.composio.dev/). Under **API Keys**, create a [scoped project key](https://docs.composio.dev/reference/authenticating-to-composio/project-api-key-permissions). Give **Auth configs** and **Connected accounts** read and write access, and **Proxy execute (Legacy)** write access. Leave other permissions off.
2. In **Family Agent → Gmail Accounts**, paste the key into **Project API key** and choose **Verify and Save**. The Mac stores the project key in Keychain.
3. For Gmail through Composio, complete [read-only Gmail setup](#read-only-gmail-setup). For an existing inbox, click **Use Composio for Gmail…** on the address you want. For a new inbox, enter the email address and choose **Connect Gmail…**. Sign in to that exact address in the browser. Check for read-only Gmail access. Stop if Google asks to modify or send mail. If keeping direct Gmail, skip to step 4.
4. Wait for **Gmail via Composio** in the account row. Click **Connect Calendar…** only beside the account that will manage calendar events. Sign in to the same address and check that the grant covers events and reading the calendar list. Wait for **Calendar via Composio**. Pick the destination in **Calendar** if you have not already chosen it.
5. Choose **Scan Mail**. Review **Activity → Runs** and **Activity → Emails**. Changing providers keeps your existing message history, filters and calendar links. Each additional inbox has its own filter and lookback.
6. Use **Reconnect** for an expired Gmail sign-in or **Reconnect Calendar…** for Calendar. To switch back, use **Use Direct Google** after signing in with your Desktop client. Switching back or disconnecting locally leaves the remote authorization in Composio. Remove unused connections in the Composio dashboard and review [Google account permissions](https://myaccount.google.com/permissions).

If the address is wrong, the check fails and the previous route stays in place. Start a new sign-in from Family Agent.

### Read-only Gmail setup

[Composio's default Gmail permissions](https://docs.composio.dev/toolkits/gmail) include contacts and [full mailbox access](https://developers.google.com/workspace/gmail/api/auth/scopes), including sending and permanently deleting mail. [Tool filters](https://docs.composio.dev/docs/authentication/controlling-scopes) limit tools in a session. They leave Google's grant unchanged. Family Agent uses a fixed set of read requests through the authenticated proxy for the Gmail profile, message lists, messages and attachments. The managed Gmail app cannot request the separate read-only permission used here.

1. Select the family project in [Google Cloud](https://console.cloud.google.com/auth/overview). Enable the Gmail API. Configure Google Auth Platform with an **External** audience for multiple family accounts. Under **Data Access** include `https://www.googleapis.com/auth/gmail.readonly`.
2. Under [Clients](https://console.cloud.google.com/auth/clients), create a **Web application** client for Gmail. Keep any Desktop client used for direct access. Register the exact [Composio Gmail redirect URI](https://docs.composio.dev/toolkits/gmail) `https://backend.composio.dev/api/v1/auth-apps/add`.
3. Download the web client JSON. In **Family Agent → Gmail Accounts → Composio sign-in → Set Up Gmail…**, choose **Choose Web JSON and Set Up…**. Family Agent checks the file locally and sends the web client ID and secret to Composio with the redirect URI and the single `https://www.googleapis.com/auth/gmail.readonly` permission. It leaves the Desktop client in place. If you already have one enabled custom read-only Gmail configuration in the project, go straight to connecting the inbox. Keep the downloaded file secure and out of chat, email, logs and source control.
4. While the Google project is in **Testing**, add each test user. [Google's seven-day limit](https://support.google.com/cloud/answer/15549945) still applies through Composio. For ongoing use, review your audience before choosing **In production**, then reconnect accounts. Publishing makes the consent screen available beyond the test list. [Google's limited audience guidance](https://support.google.com/cloud/answer/13464323) describes when a small private app can remain unverified and still display a warning.

### If Google says “This app is blocked”

Choose **Stop waiting** in Family Agent. Google may leave the sign-in pending in Composio even after displaying a block. The labels next to each address show which service the app is using. **Gmail via Google** and **Calendar via Composio** can work together.

For Gmail, check that the read-only configuration uses your custom web client. Retrying a managed Gmail sign-in with just `gmail.readonly` can lead to the same Google block. Check the Google project audience and test user list. For a managed school or work address, the administrator may also limit app access. Your Calendar can remain connected. Family Agent verifies the address and lists up to one message ID before switching the inbox. A failed check keeps the previous connection.

## Direct Google sign-in

Direct connections use your Google Cloud Desktop client and store Google tokens in the macOS Keychain.

### If only your Google Account signs in

Use [Google's Personal mode setup](https://console.cloud.google.com/auth/overview/personal) while signed in to the account you will connect. Forwarded messages from other people need no additional sign-in.

1. Create a Personal mode project or select an existing Personal one. Choose **Desktop app**, then download the JSON when Google creates the client.
2. Under **APIs & Services → Library**, check that the **Gmail API** and **Google Calendar API** are enabled in that project.
3. In **Gmail Accounts**, choose **Choose JSON…** or **Replace…** and select the file. Click **Connect Google Account Directly…** for a new account or **Reconnect** for an existing one. Sign in with the project creator's account, then choose **Scan Mail**. Reconnecting keeps the scan history and filters.

[Personal mode](https://support.google.com/cloud/answer/15549945) avoids the seven-day sign-in limit and only allows the creator's account. Google does not allow switching an existing External project to Personal or converting a Personal project to multi-user later.

### If more than one Google Account signs in

1. Go to <https://console.cloud.google.com/> and create a project, e.g. "Family Agent".
2. **APIs & Services → Library**: enable the **Gmail API** and the **Google Calendar API**.
3. **APIs & Services → OAuth consent screen** (Google Auth Platform):
   - User type **External** (or Internal if you use Workspace). App name: "Family Agent".
   - Scopes: you can leave these empty, because the app requests them at sign-in.
   - **Audience → Test users**: add every Gmail address you will connect.
   - While an External app is in **Testing**, [Google expires access after seven days](https://support.google.com/cloud/answer/15549945), including for listed test users. For ongoing use, review Google's verification requirements for **In production** before choosing **Publish app**. Once the status changes, reconnect each account in Family Agent to grant fresh access.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID → Desktop app**. Download the JSON.
5. In the Family Agent app, open **Gmail Accounts**, click **Choose JSON…** and pick that file. Then click **Connect Google Account Directly…** once per account: consent happens in your browser, and the app picks the account up automatically when you finish.

## Access and troubleshooting

For a failed sign-in, choose **Gmail Accounts → Reconnect** and complete sign-in in your browser. Choose **Scan Mail** and check **Activity → Runs** for errors and **Activity → Emails** for individual messages. Disconnecting removes the account's history and filters.

Family Agent requests three permissions.
- `gmail.readonly`: read mail. The app never sends, deletes or labels.
- `calendar.events`: create, update and delete events (only the ones it made).
- `calendar.calendarlist.readonly`: show your calendars in the picker.

Direct Google tokens are stored in the macOS Keychain (service `com.familyagent`). Disconnecting an account removes its local token. You can also revoke access at <https://myaccount.google.com/permissions>.

The calendar account can be different from the scanned inboxes. For example, you can scan both parents' Gmail accounts but post to a shared "Family" calendar owned by one of them.
