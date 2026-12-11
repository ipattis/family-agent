# Contributing

Thanks for your interest. Family Agent is a small personal project, so issues and focused pull requests are the best way to help.

## Before you start
- **Bugs:** open an issue with what you expected, what happened, and the relevant lines from `~/Library/Application Support/FamilyAgent/logs`. Remove names, email addresses and message text first.
- **Features:** open an issue to discuss the idea before writing a large change.
- **Security problems:** don't open an issue; follow [SECURITY.md](SECURITY.md).

## Development setup
See [Development](README.md#development) in the README. In short:
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest                                   # engine tests
cd macos/FamilyAgent && swift test       # app model and API client tests (needs full Xcode)
```
Run a development engine with its own data folder and port, so your real install keeps working:
```bash
FAMILYAGENT_HOME=/tmp/fa FAMILYAGENT_SECRET_BACKEND=file familyagent serve --port 8766
```

## Pull requests
- Keep each pull request to one change, and add or update tests for it.
- If you change an API response, regenerate the fixtures the Swift tests decode: `python scripts/dump_api_fixtures.py`.
- Never commit real email content, addresses, OAuth client files or tokens. Test data uses made-up families (Ava and Leo) and `example.com` addresses.
- CI runs the engine tests, the Swift build and tests, and a syntax check of the WhatsApp bridge. It should pass before review.

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
