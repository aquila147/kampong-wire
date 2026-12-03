---
inclusion: always
---

# Tech

## Stack

| Part | Technology |
| --- | --- |
| Radio | TypeScript + React, built as an installable web app (PWA) with an offline cache |
| Family dashboard | TypeScript + React |
| Station | Kiro Crew App (Python backend, scheduled jobs, React page in the Crew dashboard) |
| Family channel | Telegram bot (Python) |
| Voices | Amazon Polly: Cantonese and Mandarin neural voices. Family voice clips for other dialects |
| Storage | One small database (SQLite locally, Postgres when deployed) |
| MCP servers | Python, one per data source: `sg-weather`, `scam-alerts`, `trusted-news` |
| Tests | Vitest + fast-check (TypeScript), pytest + Hypothesis (Python) |

## Rules for all code

- Every safety rule in `safety.md` has a property-based test. Never merge safety code without one.
- Keep the radio app tiny and dependable: no heavy frameworks, no login, works offline with the last programme.
- Times are stored in UTC and shown in Singapore time (SGT, UTC+8).
- Secrets (Telegram token, AWS keys) come from environment variables only. Never commit them.
- Prefer simple, readable code over clever code. Judges will read it.

## Commands

- Radio and dashboard: `npm install`, `npm run dev`, `npm test`
- Python parts: `pip install -r requirements.txt`, `pytest`
