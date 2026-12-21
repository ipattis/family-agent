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

## Phone alerts

When the bridge posts as you, WhatsApp treats the digest as an outgoing message. For a separate notification, open **WhatsApp → Phone alerts** and turn on **Notify me after each digest**. Alerts start off disabled. New setups use **ntfy** by default. Existing Pushover users keep their selection.

The phone alert says “Your family digest is ready in WhatsApp.” The service receives the title “Family Agent” and that fixed message. Your chat, participants and agenda stay out of the request.

### ntfy (default)

1. Install [ntfy for iPhone or Android](https://docs.ntfy.sh/subscribe/phone/) and allow notifications and sounds. You can use the [free hosted service](https://ntfy.sh/) without an account.
2. On your Mac, select **ntfy (free)**. Choose **Show Topic** to see the name and a QR code. Scan the code as text with your phone, or choose **Copy Topic** if you share a clipboard between devices.
3. On your phone, open ntfy, add a subscription on **ntfy.sh** and paste the topic name. You can subscribe on another phone using the same name.
4. On your Mac, choose **Test Push** and check your phone. Choose **Save** to use ntfy for future digests.

Family Agent generates the topic automatically the first time you show it, copy it or save enabled ntfy alerts. It saves the name in macOS Keychain immediately so that the test and later alerts use the same topic. **Keep the name and QR code private.** Anyone who knows this [unreserved topic](https://docs.ntfy.sh/terms/#topic-names) can read and send alerts.

If the topic is exposed, turn off alerts and save. In Keychain Access, remove only the item with service `com.familyagent` and account `ntfy_topic`. Unsubscribe from the old topic on each phone, then set up ntfy again. Background delivery never silently replaces a missing topic.

### Pushover

1. Install [Pushover on your phone](https://pushover.net/clients), sign in and allow notifications and sounds. Pushover offers a [free trial followed by a one-time purchase](https://pushover.net/pricing).
2. On your Mac, sign in to the same [Pushover account](https://pushover.net/) and copy **Your User Key**. [Register an application](https://pushover.net/apps/build) named **Family Agent** to get its **API Token/Key**.
3. In **Phone alerts**, select **Pushover**. Paste the application token into **App token** and your personal key into **User key**. Each has 30 characters.
4. Choose **Test Push** and check your phone. This tests the entered keys without saving them or sending anything to WhatsApp. Blank fields reuse saved keys.
5. Choose **Save** to use Pushover for future digests.

### Delivery and troubleshooting

**Test Push** uses the selected service without changing your saved delivery settings or posting to WhatsApp. Switching services or turning off phone alerts takes effect when you choose **Save**. The topic and any saved keys stay in Keychain for reuse.

Scheduled sends, **Send Now** and the CLI use the same setting with either WhatsApp provider. A digest split across several messages triggers one alert after the final part succeeds. Previews, skipped digests and failed sends trigger none.

**If the alert is silent**, check the app’s notification permissions, sound and mute settings, plus Focus or Do Not Disturb at your digest time. For Pushover, also check quiet hours.

**If the alert is missing**, check **Activity → Runs** for the `push` result alongside the `digest` result. Success means the service accepted the request. The phone may still be offline or unsubscribed. For ntfy, verify the server and topic using **Show Topic**. A failed alert leaves the WhatsApp send intact. Use **Test Push** to troubleshoot without sending another digest.
