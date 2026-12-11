# Security

Family Agent reads your family's email, so security reports are very welcome.

## Reporting a vulnerability
Please report privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Don't open a public issue for anything that could expose someone's mail, tokens or calendar.

Include what you found, how to reproduce it, and what an attacker could do with it. You should hear back within a week. Fixes go to `main`; there are no separate release branches.

## How the app protects your data
- **Everything runs on your Mac.** Email is sent only to the local model server on `127.0.0.1`, unless you point the model setting at another server yourself.
- **Local API.** The engine listens on `127.0.0.1:8765` only. Every `/api` request needs a bearer token kept in a file only your user can read (`~/Library/Application Support/FamilyAgent/api_token`, mode 0600). Requests with a non-local `Host` header (DNS rebinding) or any `Origin` header (a web page) are refused.
- **Secrets in the Keychain.** Google refresh tokens, the WhatsApp bridge token, the Cloud API token and any model API key are stored in the macOS Keychain under the service `com.familyagent`.
- **Least-privilege Google scopes.** Gmail is read-only (`gmail.readonly`). Calendar access is `calendar.events` plus read-only access to your calendar list, and the app only edits events it created. You use your own OAuth client, so no third party sees your mail.
- **WhatsApp bridge.** The linked-device bridge listens on `127.0.0.1:3077`, requires its own random bearer token, and keeps its session keys in a folder with mode 700.

## Things to be aware of
- **Model code.** The recommended Qwen4 weights ship Python tokenizer code, so the installer turns on oMLX's `trust_remote_code` for that one model. [docs/LLM_HOSTING.md](docs/LLM_HOSTING.md#tokenizer-code) explains how to check those files against Qwen's official repository before you run them.
- **Unofficial WhatsApp client.** The default WhatsApp delivery uses Baileys, an unofficial client; see [docs/WHATSAPP.md](docs/WHATSAPP.md). The official Cloud API is the alternative.
- **Physical access.** Anyone who can log in as your macOS user can read the database and use the API token. Use FileVault and a login password.
