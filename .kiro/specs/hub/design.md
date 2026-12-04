# Design Document

## Overview

The Hub is a single small FastAPI process that serves one senior. It runs the Telegram bot (python-telegram-bot) and the schedulers (APScheduler) inside the same asyncio event loop that FastAPI uses, so there is one process, one loop, and one place to reason about. Durable state lives in a local SQLite database; generated and uploaded audio lives in a local `MEDIA_DIR` served through a FastAPI static mount at `/media`. The reviewed safety logic in `core/watcher_escalation.py` is imported and used as a pure library: the Hub reads the database, builds a `SystemState`, calls `evaluate(state, now)`, and carries out the single returned `Action`. It never modifies `core/`.

Everything that is sensitive or deployment-specific comes from environment variables. The service is started from the repository root with `uvicorn hub.app:app`. The design favours readable, obvious code over cleverness because judges will read it: one concern per file, thin data access, and all escalation decisions delegated to the pure core.

## Architecture

```
hub/
  app.py            FastAPI app; lifespan starts/stops bot + scheduler; static mount of MEDIA_DIR at /media; mounts radio + station routers
  config.py         load + validate env into a typed Settings dataclass; .env support; MEDIA_DIR + HUB_DB defaults
  db.py             SQLite schema + thin data-access functions; stores internal IDs and file paths only
  models.py         pydantic request/response models for the API + plain dataclasses for internal records
  radio_api.py      GET /api/programme; POST /api/checkin, /api/heartbeat, /api/talkback; optional Bearer RADIO_TOKEN + CORS
  station_api.py    GET /api/station/state; POST /api/station/evaluate; POST /api/station/programme; optional Bearer STATION_TOKEN
  watcher.py        build SystemState from db -> evaluate() -> carry out Action; one run() entry called by tick, checkin, and ack
  contacts.py       roster (family/neighbour/care by internal ID) + consent records; resolve chat IDs for an alert level
  telegram_bot.py   onboarding/consent state machine, family-only guard, command handlers, acknowledgement callbacks, outbound sends
  producer.py       assemble programme segments in order (family-first) and publish the produced programme row
  media.py          ffmpeg via imageio-ffmpeg: M4A<->OGG/Opus, concat segment audio to one AAC M4A, estimate durations
  polly.py          Amazon Polly neural TTS (Hiujin / Zhiyu) + Amazon Translate EN->target language
  weather.py        data.gov.sg 24-hour forecast fetch + spoken line; returns None on failure
  scam.py           read mcp/scam-alerts/alerts.json from disk; pick one alert by ISO week; spoken English line; returns None on failure
  news.py           one RSS headline from NEWS_RSS_URL + spoken line; returns None on failure
  scheduler.py      APScheduler jobs: 5-min watcher tick, daily producer (20 min before PROGRAMME_TIME), SGT-midnight flag reset, daily retention cleanup
  timeutil.py       UTC<->SGT helpers; SGT "8:12am" + "HH:MM:SS+08:00" formatting; parse radio ISO timestamps to UTC-aware datetimes
  logging_setup.py  structured logging with a filter/formatter that forbids personal data (internal IDs only)
  .env.example      every environment variable name, no real values
  requirements.txt  fastapi, uvicorn, python-telegram-bot, apscheduler, boto3, imageio-ffmpeg, httpx, feedparser, pytest, hypothesis
  tests/            pytest + Hypothesis tests (hermetic: fake clock, temp SQLite, fake AWS/ffmpeg/HTTP/Telegram)
```

Why this shape:

- **One concern per file** keeps each unit small and reviewable, matching `structure.md` ("one folder per spec where possible") and the dependability goal in `tech.md`.
- **`watcher.py` is the only place that carries out an `Action`.** The ladder level and alert log are mutated nowhere else, so the escalation path is easy to audit (Requirement 12.5).
- **External integrations are isolated** (`polly.py`, `weather.py`, `scam.py`, `news.py`, `media.py`, `telegram_bot.py`). The producer and watcher depend on small internal interfaces, so failures degrade gracefully and tests can fake each boundary.
- **The scam source is a plain local file read, not an MCP call.** `scam.py` reads `mcp/scam-alerts/alerts.json` directly from disk, selects one alert deterministically by ISO week, and returns an English source line (or `None` on any failure), mirroring the skip-on-fail pattern of `weather.py` and `news.py`. The Hub reads no other MCP data file and calls no MCP server (Requirements 20.4, 22.3).
- **`core/` is a library, not a copy.** `watcher.py` imports `Action`, `SystemState`, `LadderState`, `CheckInWindow`, `learn_window`, and `evaluate` directly from `core.watcher_escalation`.

### Assumptions (stated explicitly)

1. **MEDIA_DIR static hosting.** Generated programmes and uploaded talk-back audio are written under `MEDIA_DIR` and served by a FastAPI `StaticFiles` mount at `/media`. A programme at `MEDIA_DIR/programmes/<id>.m4a` is reachable at `PUBLIC_BASE_URL + /media/programmes/<id>.m4a`. This is the single mechanism for the radio to fetch audio; there is no CDN.
2. **Voice-note retention is 7 days from playback/delivery.** A family voice note's retention clock starts at `played_at` (when it first appears in a produced programme). A talk-back note's clock starts at `delivered_at` (when it was sent to the family chat). An unplayed family voice note is never deleted by age. The daily cleanup deletes the file and clears the stored path only once the relevant clock has started and exceeded 7 days.
3. **The scam alert is read from a local file, not an MCP server.** The scam-alert-of-the-week is read directly from the fixed repository-relative file `mcp/scam-alerts/alerts.json` on disk. The path is a constant with a sensible default (`config.py` may expose it as a setting with that default, for testability); it is not a secret and needs no environment variable. The file is optional: if it is missing, unreadable, empty, or malformed, the scam segment is skipped and the rest of the programme still builds (Requirements 20.3, 20.4, 27.3).

## Components and Interfaces

### `config.Settings`

```python
@dataclass(frozen=True)
class Settings:
    radio_token: str | None            # RADIO_TOKEN (optional)
    station_token: str | None          # STATION_TOKEN (optional)
    telegram_bot_token: str            # TELEGRAM_BOT_TOKEN (required)
    public_base_url: str               # PUBLIC_BASE_URL (required, no trailing slash)
    language: str                      # LANGUAGE: "cantonese" | "mandarin"
    programme_time: time               # PROGRAMME_TIME, parsed "HH:MM" SGT wall time
    news_rss_url: str | None           # NEWS_RSS_URL
    invite_family: str                 # INVITE_FAMILY
    invite_neighbour: str              # INVITE_NEIGHBOUR
    invite_care: str                   # INVITE_CARE
    aws_region: str                    # AWS_REGION (+ AWS creds read by boto3 from env)
    media_dir: Path                    # MEDIA_DIR, default hub/media
    db_path: Path                      # HUB_DB, default hub/hub.db
    scam_alerts_path: Path             # default mcp/scam-alerts/alerts.json (repo-relative); not a secret
    family_default_time: time          # family-set default check-in time, SGT
```

`config.load()` reads `os.environ` (with optional `.env` support), validates required values, creates `MEDIA_DIR/programmes/` and `MEDIA_DIR/talkback/` if missing, and returns a frozen `Settings`. No secret value appears in source (Requirement 25).

### `watcher.run(now: datetime) -> Action`

The single evaluation entry point, called by the 5-minute tick, after a check-in, and after an acknowledgement. It:

1. Reads DB state and builds a `SystemState` with UTC-aware datetimes (see mapping below).
2. Calls `evaluate(state, now)` with a UTC-aware `now`.
3. Dispatches the returned `Action` to the matching handler (`_do_radio_offline`, `_do_start_ladder`, `_do_escalate`, `_do_resolve`, or no-op for `NOTHING`).
4. Returns the `Action` (useful for the station evaluate endpoint and tests).

The handler is the only writer of ladder level, `entered_at`, the alert log, and `offline_notified`/`ladder_done_today` flags that result from an action.

### Telegram interface

`telegram_bot.py` exposes async handlers registered on the python-telegram-bot `Application` that runs inside the FastAPI lifespan: command handlers (`/start`, `/pause`, `/resume`, `/status`, `/rebuild`), a message handler (family messaging with a family-only guard), and callback-query handlers for consent ("I agree"/"No thanks") and ladder acknowledgement ("I'm checking on her"). Outbound sends go through small helpers (`notify_family`, `alert_contact`, `send_voice_to_family`) that catch send failures, log them by internal ID, and never raise into the scheduler.

## Data Models

All timestamps are stored as UTC ISO-8601 strings (SQLite has no native datetime) and parsed back to UTC-aware `datetime` on read. The database stores only internal IDs and file paths, never audio bytes and never names/phone numbers in logs.

### SQLite schema

```sql
CREATE TABLE contacts (
  internal_id   TEXT PRIMARY KEY,         -- opaque id, used in logs
  role          TEXT NOT NULL,            -- 'family' | 'neighbour' | 'care'
  telegram_chat_id TEXT NOT NULL,         -- stored for sending; NEVER logged
  consent       INTEGER NOT NULL,         -- 1 after "I agree"
  consent_at    TEXT NOT NULL             -- UTC ISO-8601
);

CREATE TABLE checkins (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts_utc    TEXT NOT NULL,                -- UTC ISO-8601
  source    TEXT NOT NULL                 -- 'radio' | 'talkback'
);

CREATE TABLE heartbeats (
  ts_utc    TEXT NOT NULL                 -- UTC ISO-8601; last row = last_heartbeat
);

CREATE TABLE ladder (                     -- single active-episode row (plus history)
  episode_id    TEXT PRIMARY KEY,
  level         INTEGER NOT NULL,         -- 0..3
  entered_at    TEXT,                     -- UTC ISO-8601, NULL when level 0
  acknowledged  INTEGER NOT NULL,         -- 0/1
  resolved      INTEGER NOT NULL,         -- 0/1
  acknowledged_by TEXT,                   -- internal_id or NULL
  sgt_day       TEXT NOT NULL             -- SGT calendar day this episode belongs to
);

CREATE TABLE alert_log (                  -- who was alerted this episode
  episode_id  TEXT NOT NULL,
  internal_id TEXT NOT NULL,
  level       INTEGER NOT NULL,
  alerted_at  TEXT NOT NULL,              -- UTC ISO-8601
  PRIMARY KEY (episode_id, internal_id)
);

CREATE TABLE family_messages (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  sender_id   TEXT NOT NULL,              -- contacts.internal_id (family only)
  kind        TEXT NOT NULL,              -- 'text' | 'voice'
  text        TEXT,                       -- for kind='text'
  media_path  TEXT,                       -- for kind='voice' (path only)
  created_at  TEXT NOT NULL,              -- UTC ISO-8601
  played_at   TEXT                        -- UTC ISO-8601, NULL until played -> drives 7-day clock
);

CREATE TABLE talkbacks (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  media_path  TEXT NOT NULL,              -- MEDIA_DIR/talkback/... (path only)
  duration_ms INTEGER NOT NULL,
  created_at  TEXT NOT NULL,              -- UTC ISO-8601
  delivered_at TEXT                       -- UTC ISO-8601 -> drives 7-day clock
);

CREATE TABLE programmes (
  id            TEXT PRIMARY KEY,
  path          TEXT NOT NULL,            -- MEDIA_DIR/programmes/<id>.m4a
  scheduled_time TEXT NOT NULL,           -- UTC ISO-8601 of the SGT programme time
  duration      INTEGER NOT NULL,         -- seconds
  language      TEXT NOT NULL,
  created_at    TEXT NOT NULL
);

CREATE TABLE flags (
  id               INTEGER PRIMARY KEY CHECK (id = 1),  -- single row
  paused           INTEGER NOT NULL,
  today_checked_in INTEGER NOT NULL,
  ladder_done_today INTEGER NOT NULL,
  offline_notified INTEGER NOT NULL
);
```

### Internal Python records

`models.py` holds pydantic models for the API (`ProgrammeResponse`, `CheckInRequest`, `HeartbeatRequest`, `StationProgrammeRequest`, `StationStateResponse`) and dataclasses for internal use (`Contact`, `FamilyMessage`, `Segment`). `Segment` has `kind` ("hello" | "family_text" | "family_voice" | "weather" | "news" | "scam" | "goodbye"), optional `text`, and optional `audio_path`.

## Mapping to `core/`

Each tick reconstructs the `SystemState` dataclass from the database. Every datetime is UTC-aware so `evaluate` never receives a naive datetime.

| `SystemState` field | Sourced from the DB each tick |
| --- | --- |
| `checkins` | `SELECT ts_utc FROM checkins`, each parsed to a UTC-aware `datetime` |
| `ladder` | the active `ladder` row -> `LadderState(level, entered_at, acknowledged, resolved)`; when no episode, `LadderState(0, None, False, False)` |
| `last_heartbeat` | newest `heartbeats.ts_utc` parsed to UTC-aware, or `None` |
| `paused` | `flags.paused` |
| `family_default_time` | `Settings.family_default_time` |
| `today_checked_in` | `flags.today_checked_in` |
| `ladder_done_today` | `flags.ladder_done_today` |
| `offline_notified` | `flags.offline_notified` |
| `now` argument | `datetime.now(timezone.utc)` (or the fake clock in tests) |

How each returned `Action` is carried out by `watcher.py`:

| `Action` | Handler behaviour |
| --- | --- |
| `NOTHING` | No-op. No message is sent and no ladder/flag state is changed. |
| `RADIO_OFFLINE` | Send the "radio offline" notice to **family only**; set `flags.offline_notified = 1`. Sent at most once per offline episode because the flag suppresses repeats until a heartbeat resets it. |
| `START_LADDER` | Create an episode for today's SGT day; set `ladder.level = 1`, `entered_at = now` (UTC); alert every family member; append each alerted family `internal_id` to `alert_log`. |
| `ESCALATE` | Advance exactly one level: level 1 -> 2 alerts the neighbour, level 2 -> 3 alerts the care contact; set `entered_at = now`; append the newly alerted `internal_id` to `alert_log`. Never skips a level because the handler only ever increments by one and the core returns at most one `ESCALATE` per call. |
| `RESOLVE` | Send the all-clear to **everyone in the episode `alert_log`**; set `ladder.resolved = 1` and `flags.ladder_done_today = 1` so the ladder does not restart on the same SGT day. |

Heartbeat and offline coupling: `POST /api/heartbeat` sets `flags.offline_notified = 0`. If the previous state had `offline_notified = 1` (an offline notice was sent), the heartbeat handler also sends a one-time "back online" notice to family before clearing the flag.

## Radio API Design

All four radio endpoints share an optional Bearer guard and CORS. When `RADIO_TOKEN` is set, every request must carry `Authorization: Bearer <RADIO_TOKEN>`; a missing or non-matching token returns `401`. When `RADIO_TOKEN` is unset, requests are accepted without an `Authorization` header. CORS is enabled via `CORSMiddleware` so the radio PWA can call the Hub from a browser.

### `GET /api/programme`

Returns the newest produced programme, or `404` if none exists.

```json
{
  "id": "2026-01-18",
  "scheduledTime": "08:00:00+08:00",
  "audioUrl": "https://hub.example/media/programmes/2026-01-18.m4a",
  "metadata": { "duration": 95, "language": "cantonese" }
}
```

- `scheduledTime` is formatted from the stored UTC time to `HH:MM:SS+08:00` SGT.
- `audioUrl` is `PUBLIC_BASE_URL + /media/programmes/<id>.m4a`.
- `metadata.duration` is in seconds; `metadata.language` is the configured language.

### `POST /api/checkin`

Body `{ "timestamp": "<ISO>", "deviceId": "<id>" }`. The Hub parses `timestamp` to a UTC-aware datetime, inserts a `checkins` row with `source='radio'`, sets `flags.today_checked_in = 1` for the current SGT day, runs one watcher evaluation immediately, and — only on the first check-in of the SGT day — sends family one line stating the time in SGT (for example "Ah Ma checked in at 8:12am."). Later check-ins the same day send no extra message.

### `POST /api/heartbeat`

Body `{ "timestamp": "<ISO>", "deviceId": "<id>" }`. Inserts a `heartbeats` row, resets `flags.offline_notified = 0`, and sends the "back online" notice if an offline notice was outstanding.

### `POST /api/talkback`

Multipart with file field `audio` (filename `talkback.m4a`) plus form fields `timestamp`, `deviceId`, and `duration` (milliseconds). Pipeline:

1. Save the M4A under `MEDIA_DIR/talkback/<id>.m4a`; store only the path in `talkbacks` with `duration_ms`.
2. Record a `checkins` row at the upload timestamp with `source='talkback'` (talk-back counts as a check-in), run the same first-check-in notification and immediate evaluation as `/api/checkin`.
3. Convert the M4A to OGG/Opus with the `imageio-ffmpeg` binary.
4. Send the converted audio to the family Telegram chat as a voice message; set `talkbacks.delivered_at`.

Talk-back is **Ah Ma speaking to her family**, not a programme segment. It is delivered to the family chat and also counts as a check-in; it is never inserted into the daily programme.

## Telegram Design

### Onboarding and consent

`/start <code>` is matched against `INVITE_FAMILY`, `INVITE_NEIGHBOUR`, and `INVITE_CARE`. A matching code triggers a plain-language, in-language description of what that role means plus an inline keyboard with "I agree" and "No thanks". A non-matching code declines without storing anything. The person becomes a `Contact` only after pressing "I agree", at which point a `contacts` row is written with `consent = 1` and `consent_at = now`. "No thanks" stores nothing and confirms that nothing was kept. Pending consent (code -> role, chat id) is held transiently keyed by chat id until the button press resolves it.

### Family-only guard

Every inbound message is checked against the roster: if the sender's chat id does not map to a `contacts` row with `role='family'`, the message is ignored and never stored or played (safety rule 8, Requirement 7.2). Family text is stored as `family_messages(kind='text')`; a family voice note is downloaded and stored as `family_messages(kind='voice', media_path=...)` so it plays in the sender's own voice.

### Commands

- `/pause` — set `flags.paused = 1`, confirm alerts are suspended.
- `/resume` — set `flags.paused = 0`, confirm monitoring resumed.
- `/status` — reply with pause state, today's check-in state, and the last heartbeat time shown in SGT.
- `/rebuild` — run the producer for the current SGT day and confirm.

### Ladder alerts and acknowledgement

Every ladder alert carries an inline "I'm checking on her" button. Its callback records the pressing contact as `acknowledged_by` in the episode and sets `ladder.acknowledged = 1`, then runs one watcher evaluation immediately — which returns `RESOLVE`, stopping the ladder and sending the all-clear to everyone in the alert log.

### Wording

Outbound message builders use `safety.md` wording. Ladder alerts say "please check on her"; no message contains "emergency" or "she is in danger". Check-in and status messages are warm, single-line, and never blame her. A central `messages.py`-style set of template builders (living in `telegram_bot.py`) is the only source of outbound text, which makes the forbidden-wording property testable.

## Producer and Media

### Segment assembly

`producer.build(segments=None)` assembles the ordered segment list. With `segments=None` (the daily job and `/rebuild`), the Hub builds from its own sources:

1. **hello** — a short greeting (synthesised).
2. **family messages** — every pending `family_messages` row, in order received. Text is translated (if English) and synthesised; **voice notes are inserted as their own audio** (converted to AAC), never re-synthesised.
3. **weather** — from `weather.py`, omitted if unavailable.
4. **scam** — one scam-alert-of-the-week from `scam.py` (local `mcp/scam-alerts/alerts.json`, chosen by ISO week), omitted if unavailable. It is English source text, so it is translated then synthesised with Polly exactly like weather and news.
5. **news** — one headline from `news.py`, omitted if unavailable.
6. **goodbye** — a closing line reminding Ah Ma to tap the radio.

When at least one family message exists, the family segments are placed immediately after the hello and before every other spoken segment (safety rule 9, family-first). The final ordering is always a subsequence of `[hello, family, weather, scam, news, goodbye]`, the scam segment sits between weather and news, and the last segment is always the goodbye.

### Synthesis and assembly

- Spoken segments are synthesised with Amazon Polly neural voices: **Hiujin** for Cantonese, **Zhiyu** for Mandarin (`LANGUAGE`).
- English source text is translated with Amazon Translate before synthesis.
- `media.py` concatenates all segment audio into a single AAC M4A with ffmpeg and estimates the total duration.
- The result is written to `MEDIA_DIR/programmes/<id>.m4a` and a `programmes` row is inserted so `GET /api/programme` serves it. `audioUrl` is `PUBLIC_BASE_URL + /media/programmes/<id>.m4a`.
- When a Polly/Translate call fails for one segment, that spoken segment is skipped and the rest of the programme still builds.

### Station programme path

`POST /api/station/programme` with `{"segments":[{"kind","text"}]}` calls `producer.build(segments=...)`, which uses the Station-supplied segments in place of the Hub's own weather, scam, and news sources for that build — the Hub does not fetch weather, read the local scam file, or fetch news when the Station supplies segments (Requirement 22.1), and it calls no MCP server (Requirement 22.3). Family-first ordering still applies: if family messages exist, they are placed after the hello and before every supplied spoken segment (Requirements 22.2, 23.6). Family voice notes remain inserted as their own audio rather than synthesised.

## Scheduling

APScheduler is started in the FastAPI lifespan and stopped on shutdown. Jobs:

| Job | Trigger | Action |
| --- | --- | --- |
| Watcher tick | interval, every 5 minutes | `watcher.run(now_utc)` |
| Producer | cron, 20 minutes before `PROGRAMME_TIME` (SGT, interpreted as UTC+08:00) | `producer.build()` |
| SGT-midnight reset | cron, 00:00 SGT | set `flags.today_checked_in = 0` and `flags.ladder_done_today = 0` |
| Retention cleanup | cron, daily | delete expired check-ins and audio (see below) |

All job schedule times are stored and reasoned about in UTC; SGT cron times are the SGT wall time minus 8 hours. Watcher evaluations also run immediately after a check-in (Requirement 2.3) and after an acknowledgement (Requirement 13.3), in addition to the 5-minute tick. `/rebuild` and the Station programme endpoint reuse `producer.build()`.

## Privacy and Logging

- **Logging filter.** `logging_setup.py` installs a formatter/filter that emits only internal IDs and whitelisted non-personal fields. Names, phone numbers, Telegram chat IDs, and audio content are never written to logs (Requirement 24.4). Send helpers log failures as `send_failed contact=<internal_id> channel=telegram` with no personal data.
- **Path-only storage.** Audio is stored on disk; the database holds only file paths and internal IDs — no audio bytes (Requirements 4.6, 24.5).
- **Retention cleanup queries (daily):**
  - Delete `checkins` where `ts_utc` is older than 30 days.
  - For `family_messages` where `played_at IS NOT NULL AND now - played_at > 7 days`: delete the audio file (if `media_path`) and the row.
  - For `talkbacks` where `delivered_at IS NOT NULL AND now - delivered_at > 7 days`: delete the file and the row.
  - Unplayed family voice notes (`played_at IS NULL`) are never deleted by age.
- **Secrets.** Tokens, the Telegram token, and AWS credentials come only from environment variables; none appear in source, and `hub/.env.example` lists every name without values.

## Error Handling

- **Content sources are optional.** `weather.py`, `scam.py`, and `news.py` return `None` on any failure; the producer omits only that segment and still produces a programme. For the scam source, a missing, unreadable, empty, or malformed `mcp/scam-alerts/alerts.json` yields `None` and the scam segment is skipped (Requirement 27.3). A Polly/Translate failure skips the affected spoken segment.
- **Telegram failures are contained.** Send helpers catch exceptions, log by internal ID, and return normally, so a Telegram outage never stops the 5-minute watcher tick or any evaluation.
- **The tick never raises.** `watcher.run` wraps action handlers so a side-effect failure is logged and does not crash the scheduler; the next tick still runs.
- **`evaluate` never sees naive datetimes.** `timeutil.parse_iso_to_utc` always returns a UTC-aware datetime, and `build_state` uses `datetime.now(timezone.utc)`; a parse failure is rejected at the API boundary with `400` rather than passed into core.
- **Missing programme** returns `404` rather than a partial object.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Missed is not offline

*For any* system state where `now` is at or before the end of Her_Window, there is no check-in today, and the radio heartbeat is stale or absent, the action carried out by the Hub is never `START_LADDER` (it is `RADIO_OFFLINE` or `NOTHING`).

**Validates: Requirements 10.4**

### Property 2: Missed check-in starts the ladder at window end, online or offline

*For any* system state where `now` is past the end of Her_Window, there is no check-in today, the ladder has not started, and `ladder_done_today` is false, the Hub starts the ladder regardless of whether the radio is online or offline.

**Validates: Requirements 11.1, 14.2**

### Property 3: Ladder advances by exactly one level and never skips

*For any* active ladder at level 1 or 2, carrying out an `ESCALATE` sets the new level to exactly the old level plus one, and the alerted contact is exactly the contact for that next level (level 2 = neighbour, level 3 = care contact).

**Validates: Requirements 12.1, 12.2, 12.3**

### Property 4: START_LADDER alerts exactly family and records them

*For any* roster, carrying out `START_LADDER` sends an alert to exactly the set of family members, sets the ladder to level 1 with a UTC-aware `entered_at` equal to `now`, and the episode alert log equals that set of family internal IDs.

**Validates: Requirements 11.1, 11.2, 11.3**

### Property 5: Alert log accumulates every alerted contact

*For any* sequence of `START_LADDER` and `ESCALATE` actions in one episode, the alert log contains exactly the internal IDs of every contact alerted so far and never loses an earlier entry.

**Validates: Requirements 12.4**

### Property 6: RADIO_OFFLINE notifies family only, at most once per episode

*For any* roster and any run of consecutive offline evaluations without an intervening heartbeat, the Hub sends the offline notice only to family members and sends it at most once, and sets `offline_notified`.

**Validates: Requirements 10.1, 10.2**

### Property 7: Heartbeat clears offline and sends one back-online notice

*For any* state in which an offline notice was sent, recording a heartbeat sets `offline_notified` to false and sends exactly one "back online" notice to family.

**Validates: Requirements 10.3, 3.2**

### Property 8: Resolve stops and sends the all-clear to everyone alerted

*For any* active ladder with a non-empty alert log, carrying out `RESOLVE` sends an all-clear to exactly the set of contacts in the alert log and marks the episode resolved.

**Validates: Requirements 13.4**

### Property 9: Resolve prevents same-day restart

*For any* episode that resolves on an SGT day, every later evaluation on that same SGT day carries out no new `START_LADDER`.

**Validates: Requirements 13.5, 13.6**

### Property 10: NOTHING changes nothing

*For any* state where `evaluate` returns `NOTHING`, the Hub sends no message and makes no change to ladder level, `entered_at`, or the alert log.

**Validates: Requirements 9.3**

### Property 11: Never forgotten within the bounded time

*For any* day with no check-in and no acknowledgement, stepping the clock forward in 5-minute ticks causes an alert to reach the care contact no later than the end of Her_Window plus 70 minutes, whether the radio is online or offline.

**Validates: Requirements 14.1, 14.2**

### Property 12: Paused suppresses every alert

*For any* system state that would otherwise alert, setting `paused` true causes `evaluate` to return `NOTHING` and the Hub sends no message.

**Validates: Requirements 15.3**

### Property 13: Family-only enforcement

*For any* roster and any inbound message sender, a message that is stored for a programme or ever played implies the sender is a family member; messages from non-family senders are dropped.

**Validates: Requirements 7.1, 7.2**

### Property 14: Family-first in the programme

*For any* assembled programme that contains at least one family message, whether built from the Hub's own sources or from Station-supplied segments, every family segment appears after the hello and before every other spoken segment (weather, scam, news, and any Station-supplied spoken segment), and before the goodbye.

**Validates: Requirements 17.3, 22.2, 23.6**

### Property 15: Programme segment order and goodbye-last

*For any* subset of available segments, the assembled order is a subsequence of `[hello, family, weather, scam, news, goodbye]`, so the scam-alert segment always falls between the weather segment and the news segment, and the final segment is always the goodbye.

**Validates: Requirements 17.2, 17.4, 20.2**

### Property 16: Scam alert chosen deterministically per ISO week and skipped when the file is absent

*For any* non-empty `mcp/scam-alerts/alerts.json` (given either as a JSON array of alert objects or as an object with an `alerts` array) and any date, `scam.py` selects the alert at index `(ISO-week-number mod alert-count)`, so any two dates in the same ISO week select the same alert and the selected spoken text is read from the alert's `text` field, falling back to `message` only when `text` is absent; and *for any* file that is missing, unreadable, empty, or malformed, `scam.py` returns no segment and the producer still builds the rest of the programme.

**Validates: Requirements 20.1, 20.3, 20.5**

### Property 17: Station-supplied segments override the Hub's own sources

*For any* set of segments supplied via `POST /api/station/programme`, the produced programme's non-family spoken segments derive only from the supplied segments and the Hub fetches none of its own weather, scam-alert, or news sources and calls no MCP server for that build.

**Validates: Requirements 22.1, 22.3**

### Property 18: Family voice notes play in the sender's own voice

*For any* family voice message, the producer inserts the stored audio file for that message and makes no text-to-speech call to synthesise it.

**Validates: Requirements 7.3, 17.6**

### Property 19: Talk-back counts as a check-in

*For any* accepted talk-back upload timestamp, exactly one check-in exists at that UTC instant afterwards, and the first talk-back of the SGT day triggers the same single check-in notification as a radio check-in.

**Validates: Requirements 4.3, 2.4**

### Property 20: Exactly one check-in notification per SGT day

*For any* sequence of check-ins within one SGT day, the Hub sends exactly one check-in notification to family, and it is sent on the first check-in of that day.

**Validates: Requirements 2.4, 2.5, 8.1**

### Property 21: Timestamps are stored UTC-aware, so evaluate never sees a naive datetime

*For any* radio ISO timestamp (check-in or heartbeat, any offset), the stored value is a UTC-aware datetime equal to the same instant, and the `SystemState` built from the database contains only UTC-aware datetimes.

**Validates: Requirements 2.1, 3.1, 9.2**

### Property 22: UTC stored, SGT shown (round-trip)

*For any* stored UTC timestamp, the SGT display string renders the same instant at offset `+08:00`, and parsing it back yields the original instant.

**Validates: Requirements 1.2, 8.2, 16.3, 26.5**

### Property 23: Non-alarming wording

*For any* input to an outbound family or ladder message builder, the produced text never contains "emergency" or "she is in danger", and ladder alerts contain "please check on her".

**Validates: Requirements 8.3**

### Property 24: Bearer guard

*For any* configured token value, a request to the guarded endpoints with a missing or non-matching Bearer token is rejected with `401`, and a request with the matching token is not rejected on authentication grounds; when the token is unset, requests without a header are accepted.

**Validates: Requirements 5.1, 5.2, 5.3, 23.1, 23.2**

### Property 25: Consent gate

*For any* `/start` invite code, a consent prompt with "I agree"/"No thanks" buttons is shown if and only if the code matches a configured invite, the resulting role matches the matched code, and a contact is persisted only after "I agree" (always with `consent` true and a timestamp); "No thanks" and invalid codes persist nothing.

**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5**

### Property 26: Polly voice selection by language

*For any* configured `LANGUAGE`, the selected Polly voice is Hiujin for Cantonese and Zhiyu for Mandarin.

**Validates: Requirements 18.1, 18.2**

### Property 27: Check-in 30-day retention

*For any* set of check-ins and any `now`, the daily cleanup leaves exactly the check-ins within the last 30 days and deletes the rest.

**Validates: Requirements 24.1**

### Property 28: Voice-note retention from playback or delivery

*For any* family voice message or talk-back and any `now`, the cleanup deletes the audio file and row if and only if its retention clock has started (`played_at`/`delivered_at` set) and exceeds 7 days; unplayed family voice notes are never deleted by age.

**Validates: Requirements 7.4, 24.2, 24.3**

### Property 29: Audio stored as paths only

*For any* stored programme, talk-back, or family voice audio, the database holds a file path and internal IDs only, and no audio bytes.

**Validates: Requirements 4.6, 24.5**

### Property 30: No personal data in logs

*For any* log record the Hub emits with arbitrary contact fields available, the emitted output contains no names, phone numbers, Telegram identifiers, or audio content — only internal IDs.

**Validates: Requirements 24.4**

### Property 31: Graceful degradation of optional content sources

*For any* subset of optional content sources (weather, the local scam-alert file, news, or a single spoken segment) that fail, the producer still produces a programme containing the surviving segments, and scheduled watcher evaluations continue to run.

**Validates: Requirements 19.2, 20.3, 21.2, 27.1, 27.3, 27.4**

### Property 32: Telegram send failure does not stop evaluation

*For any* outbound send that raises, the watcher evaluation still completes and the failure is logged using an internal ID only.

**Validates: Requirements 27.2**

### Property 33: SGT-midnight reset clears both daily flags

*For any* prior values of `today_checked_in` and `ladder_done_today`, the SGT-midnight reset sets both to false.

**Validates: Requirements 26.4**

### Property 34: audioUrl is the absolute composed media URL

*For any* `PUBLIC_BASE_URL` and programme id, the programme `audioUrl` equals `PUBLIC_BASE_URL + /media/programmes/<id>.m4a` and the file is written under `MEDIA_DIR/programmes/`.

**Validates: Requirements 1.3, 18.5**

## Testing Strategy

The suite is `pytest` for examples/integration and `Hypothesis` for the properties above, all hermetic so it runs offline.

**Fakes and fixtures:**

- **Fake clock.** Tests pass an explicit UTC-aware `now` into `watcher.run` and `producer.build`, and step it in 5-minute increments to drive timing properties. No wall-clock dependence.
- **Temp SQLite.** Each test uses a fresh temp-file (or `:memory:`) database seeded through `db.py` helpers.
- **Fake AWS.** `polly.py` and `polly`-backed translate are injected or monkeypatched to return deterministic audio bytes/translations; a failure mode is simulated by raising.
- **Fake ffmpeg.** `media.py` is faked to write a placeholder file and return a known duration, so conversion/concat is exercised without the binary.
- **Fake HTTP.** `weather.py` and `news.py` HTTP clients are patched to return canned payloads or raise, covering the degradation property.
- **Fake Telegram.** The bot's send helpers are replaced with spies that record `(internal_id, kind, text)` tuples, so alert routing and wording are asserted without network access.

**Dual approach.** Property tests (minimum 100 iterations each) cover the universal properties; example tests cover routes and wiring (programme shape and `404`, `/status` rendering, immediate-evaluation calls, `/pause`-`/resume` confirmations). Smoke tests cover configuration and scheduler registration (five-minute interval job, three cron jobs, static mount, `.env.example` presence).

**One end-to-end test per Action** through `watcher.run`, using the fakes above:

- **RADIO_OFFLINE** — stale heartbeat before an episode: assert a single offline notice to family only and `offline_notified` set; a second tick sends nothing; a heartbeat then sends one back-online notice.
- **START_LADDER** — past window end, no check-in: assert every family member alerted, level 1, `entered_at == now`, alert log equals the family set.
- **ESCALATE (neighbour then care contact)** — from level 1, advance the clock 30 minutes and tick: assert the neighbour is alerted at level 2; advance another 30 minutes and tick: assert the care contact is alerted at level 3; assert exactly one level advance per tick and the care alert lands by window end + 70 minutes.
- **RESOLVE** — with an active ladder and a recorded alert log, record a check-in (or acknowledgement) and tick: assert the all-clear reaches exactly the alert-log set, the episode is resolved, `ladder_done_today` is set, and a later same-day tick starts no new ladder.

Each property test is tagged **Feature: hub, Property {number}: {property_text}** and references its design property.
