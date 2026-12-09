# WhatsApp delivery

There are two providers, chosen in the app's **WhatsApp** section.

## 1. Linked-device bridge (default; posts into your family group)
`bridge/whatsapp-bridge` is a small Node service built on [Baileys](https://github.com/WhiskeySockets/Baileys). It links to **your own** WhatsApp account the same way WhatsApp Web or Desktop does, so it can post to any existing chat, including a group with your partner.

- The installer runs it as a LaunchAgent on `127.0.0.1:3077`. It requires a random bearer token, which the installer creates and saves in the Keychain for the app.
- Link it in **WhatsApp → Bridge status**: on your phone, go to *Settings → Linked devices → Link a device* and scan the QR code.
- Pick the chat from the dropdown. Groups are listed, along with "Message yourself", which is handy for testing.
- Session keys live in `~/Library/Application Support/FamilyAgent/whatsapp-auth` (mode 700).

⚠️ Baileys is an unofficial client. WhatsApp's terms don't allow unofficial clients, and accounts that send bulk or automated messages can be restricted. A few digest messages a day to your own family group is very low volume, but the risk is not zero. If that matters to you, use option 2. You can also link a secondary number (for example, a cheap eSIM running WhatsApp) and add it to the family group.

## 2. WhatsApp Business Cloud API (official)
This uses Meta's hosted API with a business phone number. You need a Meta developer app, a WhatsApp Business account, a **phone number ID** and a **permanent access token** (from a System User).

Limitations, set by Meta: it can't post into groups, only to one phone number per digest. Free-form messages are only delivered within 24 hours of that person last messaging your business number. Outside that window Meta requires a pre-approved *template*. A workaround is to reply to the business number once a day, or to create a utility template.

## Cadence
Choose daily, weekdays, weekly, twice a day, or any 5-field cron expression in your timezone (for example, `30 6 * * mon-fri` or `0 18 * * sun`). The app shows the next three send times. Each digest covers the next *N* days (the look-ahead), action items, recent cancellations and the number of items waiting for your review. It can optionally open with a two-sentence heads-up written by the local model.
