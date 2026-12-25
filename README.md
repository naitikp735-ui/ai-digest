# AI Digest

Daily 5-minute AI industry digest for an AIML student — delivered as a GitHub Issue at 20:00 IST.

## What it does
- Pulls recent items from arXiv (cs.AI/LG/CL), OpenAI, Google DeepMind, Hugging Face, TechCrunch AI, The Verge AI, Hacker News (high-point stories + monthly "Who is hiring?" thread), and Reddit (r/MachineLearning, r/LocalLLaMA, r/cscareerquestions — best effort).
- Dedupes, ranks by recency + engagement + keywords, caps 3 items per source.
- Gemini writes: **What happened** (5 bullets), **Why it matters for you** (5 bullets), a one-line pulse per section, and a **hiring signal**.
- Opens a GitHub Issue titled `AI Digest — YYYY-MM-DD` and skips if today's already exists.

## Setup (5 min)
1. Push this folder to a new GitHub repo.
2. Repo → Settings → Secrets and variables → Actions → New repository secret: `GEMINI_API_KEY` (free key at https://aistudio.google.com/apikey).
3. Actions tab → enable workflows. Test run: Actions → Daily AI digest → Run workflow.

## Local
```
python3 digest.py --dry-run   # prints markdown, no issue created; works without a key (headline fallback)
python3 -m unittest -q        # tests
```

If local run hits `CERTIFICATE_VERIFY_FAILED` (python.org builds on macOS): prefix `SSL_CERT_FILE=/etc/ssl/cert.pem`. GitHub Actions doesn't need it.

Env: `GEMINI_API_KEY` (optional), `GEMINI_MODEL` (default `gemini-3.5-flash-lite`; falls back to `gemini-3.8-flash`, `gemini-flash-latest` on error), `GH_TOKEN` (Actions provides it).

## Notes
- Cron `30 14 * * *` UTC = 20:00 IST. GitHub may start scheduled runs 5–20 min late.
- If Gemini fails or the key is missing, the issue still posts with ranked headlines.
- Reddit rate-limits cloud IPs; blocked feeds are skipped silently. Anthropic has no RSS feed, so its news arrives via TechCrunch/Verge/HN.
- Stdlib only — no requirements.txt.
