# Kampong Wire

Kampong Wire is "the radio that keeps watch": a re-imagining of Singapore's old cable radio for a senior who lives alone, speaks mainly Cantonese or Mandarin, and does not use a smartphone. Each morning an old phone in kiosk mode plays her a short programme in her own dialect - a family message first, then weather, the scam warning of the week, and one trusted headline. When she taps the radio to listen, that tap is her check-in, and her family sees "Ah Ma checked in at 8:12am." If she never checks in, a property-tested safety watcher quietly escalates: family first, then a neighbour, then a care contact - always "please check on her", never an alarm.

## How it works

- **Radio PWA** (`radio/`) - an installable, offline-capable web app locked to one button. Tap = check-in + replay today's programme; hold = record a voice reply back to the family. No menus, no reading, nothing to unlock.
- **Hub** (`hub/`) - a FastAPI process with SQLite storage, a Telegram bot for the family, a scheduled Producer that builds the daily programme, and the safety watcher. The watcher's rules (missed vs offline, the escalation ladder, "never forgotten") live as pure, property-tested functions in `core/`.
- **Three MCP servers** (`mcp/`) - small Python FastMCP servers over stdio, one per source: `sg-weather`, `scam-alerts`, and `trusted-news`. Each returns one short English line and reuses the same Hub source code, so the Hub and the servers always agree.
- **Crew station app** - the "Kampong Wire Station" Kiro Crew App lives in its own repo: https://github.com/aquila147/kampong-wire-station

## Built with Kiro

- **Specs** in `.kiro/specs`: `radio-device`, `watcher-escalation`, `hub`, and `mcp-servers` - each with requirements, design, and tasks.
- **Steering docs** in `.kiro/steering`: product, tech, structure, and the safety, privacy, and elder-UX rules the whole build follows.
- **Property-based tests** (Vitest + fast-check, pytest + Hypothesis): every safety rule has a property test. **219 passing.**
- **MCP config** at `.kiro/settings/mcp.json` registering all three servers.

## Run locally

**Hub**

```
pip install -r hub/requirements.txt
cp hub/.env.example hub/.env    # then fill in the values
uvicorn hub.app:app --port 8000 --env-file hub/.env --ws none
```

**Radio**

```
cd radio
npm install
# copy public/config.json.example to public/config.json
npm run dev -- --host
```

## Known limitation

The Cantonese and Mandarin voice uses Amazon Polly + Amazon Translate (built and unit-tested). The demo video uses the family voice-note path instead, because the AWS account was still activating at submission time.

## Sources

- **News headline**: CNA (Channel NewsAsia) RSS, credited and linked back to the original article.
- **Scam alerts**: each weekly warning links to its official Singapore Police Force (SPF) or Ministry of Home Affairs (MHA) source.

## About

Built for **Kiroween 2026**, Resurrection category. Licensed under the **MIT License** (see `LICENSE`).
