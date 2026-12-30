# Fact-check

Two tools in separate folders:

- `explainer/`: turns a short script into a captioned 9:16 explainer video (Python, ffmpeg). See its README.
- `factcheck-bot/`: Cloudflare Worker that searches for viral health claims, drafts a verdict for you to approve in Telegram, and publishes approved reports to this repo under `reports/`.

The bot needs its own secrets and KV namespaces; see the setup steps in `factcheck-bot/`.
