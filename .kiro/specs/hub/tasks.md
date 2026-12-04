# Implementation Plan: Hub

## Overview

This plan builds the Hub as a single small FastAPI process (Python) that serves one senior: it runs the radio HTTP API, the Telegram bot, the daily programme Producer, and the APScheduler jobs inside one asyncio event loop, with durable state in local SQLite and audio on disk served at `/media`. The reviewed safety logic in `core/watcher_escalation.py` is imported and used unmodified; `hub/watcher.py` is the only writer of ladder/alert state. All code lives under `hub/`. Per `tech.md` and `safety.md`, every property that guards a safety rule has a REQUIRED property-based test (no `*`), and the one-end-to-end-test-per-Action set is also required; other property tests are marked optional with `*`.

The build order is: scaffold → config/logging/time → db/models → core-mapping watcher + required safety tests → radio API → Telegram → producer/media/polly/weather/news → station API → scheduler + app lifespan wiring → privacy/retention → final checkpoint and docs.

## Tasks

- [x] 1. Scaffold the hub package and dependencies
  - Create the `hub/` package with `hub/__init__.py` and a `hub/tests/__init__.py` test package
  - Create `hub/requirements.txt` listing fastapi, uvicorn, python-telegram-bot, APScheduler, boto3, imageio-ffmpeg, httpx, feedparser, pydantic, pytest, hypothesis
  - Create a placeholder `hub/app.py` exposing a `FastAPI()` instance named `app` so `uvicorn hub.app:app` imports (routers and lifespan wired in later tasks)
  - Add a `hub/tests/conftest.py` with shared fixtures stubs (temp SQLite path, fake UTC clock, fake-AWS/ffmpeg/HTTP/Telegram spy placeholders)
  - _Requirements: 28.1, 28.2, 28.3_

- [x] 2. Implement configuration, time utilities, and logging
  - [x] 2.1 Implement typed settings loader
    - Create `hub/config.py` with a frozen `Settings` dataclass and `load()` that reads `os.environ` (with optional `.env` support), validates required values (TELEGRAM_BOT_TOKEN, PUBLIC_BASE_URL with no trailing slash), parses `PROGRAMME_TIME`/`family_default_time` as SGT wall times, and defaults `MEDIA_DIR` to `hub/media` and `HUB_DB` to `hub/hub.db`
    - Create `MEDIA_DIR/programmes/` and `MEDIA_DIR/talkback/` if missing; never embed any secret value in source; expose `scam_alerts_path` defaulting to the repo-relative `mcp/scam-alerts/alerts.json` (not a secret, no env var)
    - _Requirements: 25.1, 25.2, 25.4_

  - [x] 2.2 Implement SGT/UTC time helpers
    - Create `hub/timeutil.py` with `parse_iso_to_utc` (parse any-offset radio ISO string to a UTC-aware datetime, raising on bad input), `utc_to_sgt`, `format_sgt_clock` ("8:12am" style), `format_sgt_offset` ("HH:MM:SS+08:00"), and an SGT calendar-day helper
    - Ensure every returned datetime is timezone-aware so `evaluate` never receives a naive datetime
    - _Requirements: 1.2, 2.1, 3.1, 8.2, 9.2, 16.3, 26.5_

  - [ ]* 2.3 Write property tests for time helpers
    - **Property 21: Timestamps are stored UTC-aware, so evaluate never sees a naive datetime** — _Validates: Requirements 2.1, 3.1, 9.2_
    - **Property 22: UTC stored, SGT shown (round-trip)** — _Validates: Requirements 1.2, 8.2, 16.3, 26.5_
    - Place in `hub/tests/test_timeutil.py`
    - _Requirements: 1.2, 2.1, 3.1, 8.2, 9.2, 16.3, 26.5_

  - [x] 2.4 Implement privacy-safe logging setup
    - Create `hub/logging_setup.py` installing a formatter/filter that emits only internal IDs and whitelisted non-personal fields, stripping names, phone numbers, Telegram chat IDs, and audio content
    - Expose a `send_failed contact=<internal_id> channel=telegram` style helper used by send paths
    - _Requirements: 24.4_

  - [x] 2.5 Write test for the logging filter
    - **Property 30: No personal data in logs** — _Validates: Requirements 24.4_
    - In `hub/tests/test_logging_setup.py`, feed records carrying fabricated names/phones/chat-ids/audio and assert the emitted output contains none of them, only internal IDs (REQUIRED: guards privacy rule 2)
    - _Requirements: 24.4_

- [x] 3. Implement the database layer and models
  - [x] 3.1 Create the SQLite schema and data-access functions
    - Create `hub/db.py` with schema creation for `contacts`, `checkins`, `heartbeats`, `ladder`, `alert_log`, `family_messages` (with `played_at`), `talkbacks` (with `delivered_at`), `programmes`, and a single-row `flags` table
    - Add thin helpers: connect/init, insert/read check-ins and heartbeats, roster CRUD by `internal_id`, active-episode read/write, alert-log append/read, family-message store/read/mark-played, talkback store/mark-delivered, programme insert/newest, flag get/set
    - Store timestamps as UTC ISO-8601 strings and only file paths + internal IDs (never audio bytes)
    - _Requirements: 4.6, 24.5_

  - [x] 3.2 Define API and internal models
    - Create `hub/models.py` with pydantic models (`ProgrammeResponse`, `CheckInRequest`, `HeartbeatRequest`, `StationProgrammeRequest`, `StationStateResponse`) and dataclasses (`Contact`, `FamilyMessage`, `Segment` with `kind` including `scam`/`text`/`audio_path`)
    - _Requirements: 1.1, 1.4, 2.1, 3.1, 23.5_

  - [ ]* 3.3 Write test that storage holds paths only
    - **Property 29: Audio stored as paths only** — _Validates: Requirements 4.6, 24.5_
    - In `hub/tests/test_db_paths.py`, store programme/talkback/family-voice rows and assert the DB holds file paths and internal IDs only, no audio bytes
    - _Requirements: 4.6, 24.5_

- [x] 4. Implement the watcher/core mapping and Action handlers
  - [x] 4.1 Build SystemState from the database and dispatch Actions
    - Create `hub/watcher.py` importing `Action`, `SystemState`, `LadderState`, `CheckInWindow`, `learn_window`, `evaluate` from `core.watcher_escalation` (never modify `core/`)
    - Implement `build_state(now)` mapping DB rows to a `SystemState` with UTC-aware datetimes per the design table, and `run(now)` that calls `evaluate(state, now)` and dispatches to handlers
    - Implement handlers `_do_radio_offline`, `_do_start_ladder`, `_do_escalate`, `_do_resolve`, and NOTHING no-op as the only writer of ladder level, `entered_at`, alert log, and the `offline_notified`/`ladder_done_today` flags; wrap handlers so a side-effect failure is logged and never crashes the tick
    - Return the carried-out `Action`
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 10.1, 11.1, 11.2, 11.3, 12.1, 12.2, 12.3, 12.4, 12.5, 13.4, 13.5, 14.1, 14.2_

  - [x] 4.2 Wire outbound alert routing to contacts
    - Create `hub/contacts.py` resolving a roster of family/neighbour/care by internal ID and consent, and resolving the chat IDs to alert for a given ladder level
    - Use it from `hub/watcher.py` handlers to pick exactly the right recipients per level
    - _Requirements: 11.1, 12.1, 12.2_

  - [x] 4.3 Write REQUIRED safety property tests for the watcher (missed vs offline, start ladder)
    - **Property 1: Missed is not offline** — _Validates: Requirements 10.4_
    - **Property 2: Missed check-in starts the ladder at window end, online or offline** — _Validates: Requirements 11.1, 14.2_
    - **Property 4: START_LADDER alerts exactly family and records them** — _Validates: Requirements 11.1, 11.2, 11.3_
    - **Property 6: RADIO_OFFLINE notifies family only, at most once per episode** — _Validates: Requirements 10.1, 10.2_
    - Place in `hub/tests/test_watcher_safety.py` with fake clock + temp DB + Telegram spy (REQUIRED: guards safety rules 1, 2, 3)
    - _Requirements: 10.1, 10.2, 10.4, 11.1, 11.2, 11.3, 14.2_

  - [x] 4.4 Write REQUIRED safety property tests for the ladder (escalate, resolve, never-forgotten, paused, nothing)
    - **Property 3: Ladder advances by exactly one level and never skips** — _Validates: Requirements 12.1, 12.2, 12.3_
    - **Property 5: Alert log accumulates every alerted contact** — _Validates: Requirements 12.4_
    - **Property 8: Resolve stops and sends the all-clear to everyone alerted** — _Validates: Requirements 13.4_
    - **Property 9: Resolve prevents same-day restart** — _Validates: Requirements 13.5, 13.6_
    - **Property 10: NOTHING changes nothing** — _Validates: Requirements 9.3_
    - **Property 11: Never forgotten within the bounded time (window + 70 min)** — _Validates: Requirements 14.1, 14.2_
    - **Property 12: Paused suppresses every alert** — _Validates: Requirements 15.3_
    - Place in `hub/tests/test_watcher_ladder.py` (REQUIRED: guards safety rules 4, 5, 6, 7)
    - _Requirements: 9.3, 12.1, 12.2, 12.3, 12.4, 13.4, 13.5, 13.6, 14.1, 14.2, 15.3_

  - [x] 4.5 Write REQUIRED end-to-end tests, one per Action
    - In `hub/tests/test_watcher_e2e.py`, drive `watcher.run` with fakes: **RADIO_OFFLINE** (single family-only notice, `offline_notified` set, second tick silent, heartbeat then one back-online notice), **START_LADDER** (all family alerted, level 1, `entered_at == now`, alert log equals family set), **ESCALATE** (neighbour at level 2 after +30 min, care contact at level 3 after another +30 min, one level per tick, care alert by window end + 70 min), **RESOLVE** (all-clear to exactly the alert-log set, episode resolved, `ladder_done_today` set, later same-day tick starts no new ladder)
    - _Requirements: 10.1, 10.3, 11.1, 12.1, 12.2, 12.3, 13.4, 13.5, 14.1_

  - [ ]* 4.6 Write test for heartbeat/offline coupling helper
    - **Property 7: Heartbeat clears offline and sends one back-online notice** — _Validates: Requirements 10.3, 3.2_
    - In `hub/tests/test_offline_coupling.py`
    - _Requirements: 3.2, 10.3_

- [x] 5. Checkpoint - core safety logic
  - Ensure all tests pass with `pytest`, ask the user if questions arise.

- [x] 6. Implement the radio API
  - [x] 6.1 Implement the auth guard and programme endpoint
    - Create `hub/radio_api.py` with an APIRouter, an optional Bearer guard (require `Authorization: Bearer <RADIO_TOKEN>` when set, 401 on missing/mismatch, accept when unset), and CORS enabled for the radio PWA
    - Implement `GET /api/programme` returning the newest programme as `{id, scheduledTime (HH:MM:SS+08:00), audioUrl (PUBLIC_BASE_URL + /media/programmes/<id>.m4a), metadata{duration, language}}`, or 404 when none exists
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 5.1, 5.2, 5.3, 5.4_

  - [x] 6.2 Implement check-in and heartbeat endpoints
    - Add `POST /api/checkin` ({timestamp, deviceId}): parse timestamp to UTC-aware, insert `source='radio'` check-in, set `today_checked_in`, run one immediate `watcher.run`, and send family one SGT-time line only on the first check-in of the SGT day
    - Add `POST /api/heartbeat` ({timestamp, deviceId}): insert heartbeat, reset `offline_notified`, and send a one-time "back online" notice to family when an offline notice was outstanding
    - Reject unparseable timestamps with 400 before reaching core
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 3.1, 3.2, 3.3, 8.1_

  - [x] 6.3 Implement the talk-back endpoint
    - Add `POST /api/talkback` (multipart `audio`=talkback.m4a + form `timestamp`, `deviceId`, `duration` ms): save M4A under `MEDIA_DIR/talkback/`, store path + `duration_ms`, record a `source='talkback'` check-in at the upload timestamp with the same first-of-day notification and immediate evaluation, convert M4A→OGG/Opus via `hub/media.py`, send as a Telegram voice message to family, and set `delivered_at`
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6_

  - [x] 6.4 Write REQUIRED test: talk-back counts as a check-in
    - **Property 19: Talk-back counts as a check-in** — _Validates: Requirements 4.3, 2.4_
    - In `hub/tests/test_talkback.py`, assert exactly one check-in exists at the upload instant and the first talk-back of the day triggers the same single notification (REQUIRED: guards the check-in meaning of safety rules)
    - _Requirements: 2.4, 4.3_

  - [ ]* 6.5 Write tests for programme shape, 404, one-notice-per-day, and the Bearer guard
    - **Property 20: Exactly one check-in notification per SGT day** — _Validates: Requirements 2.4, 2.5, 8.1_
    - **Property 24: Bearer guard** — _Validates: Requirements 5.1, 5.2, 5.3, 23.1, 23.2_
    - **Property 34: audioUrl is the absolute composed media URL** — _Validates: Requirements 1.3, 18.5_
    - Add example tests for the programme JSON shape and 404 in `hub/tests/test_radio_api.py`
    - _Requirements: 1.1, 1.3, 1.5, 2.4, 2.5, 5.1, 5.2, 5.3, 8.1, 18.5_

- [x] 7. Implement the Telegram bot and roster
  - [x] 7.1 Implement onboarding, consent, and the family-only guard
    - In `hub/telegram_bot.py`, build the python-telegram-bot `Application`, handle `/start <code>` against INVITE_FAMILY/INVITE_NEIGHBOUR/INVITE_CARE with an in-language description plus inline "I agree"/"No thanks"; persist a `contacts` row only on "I agree" (with consent + timestamp), store nothing on "No thanks" or invalid codes
    - Add the family-only message guard: ignore and never store/play any message whose sender is not a `role='family'` contact; store family text and download family voice notes as audio for playback in their own voice (via `hub/contacts.py`)
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 7.1, 7.2, 7.3_

  - [x] 7.2 Implement notifications, ladder alerts, acknowledgement, and commands
    - Implement outbound helpers `notify_family`, `alert_contact`, `send_voice_to_family` that catch send failures and log by internal ID without raising
    - Implement the check-in notification (first-of-day, SGT), radio offline/back-online notices, ladder alerts carrying an "I'm checking on her" button whose callback sets `acknowledged`/`acknowledged_by` and runs one immediate `watcher.run`, and the all-clear to everyone alerted
    - Implement `/pause`, `/resume`, `/status` (SGT times), and `/rebuild` (calls `producer.build`); route all outbound text through template builders using safety wording ("please check on her", never "emergency"/"she is in danger")
    - _Requirements: 8.1, 8.3, 10.1, 10.3, 13.1, 13.2, 13.3, 13.4, 15.1, 15.2, 16.1, 16.2, 16.3_

  - [x] 7.3 Write REQUIRED tests: family-only enforcement, consent gate, non-alarming wording
    - **Property 13: Family-only enforcement** — _Validates: Requirements 7.1, 7.2_ (REQUIRED: guards safety rule 8)
    - **Property 23: Non-alarming wording** — _Validates: Requirements 8.3_
    - **Property 25: Consent gate** — _Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5_
    - Place in `hub/tests/test_telegram.py` with a fake Telegram spy
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 7.1, 7.2, 8.3_

  - [ ]* 7.4 Write example tests for commands and acknowledgement
    - Assert `/pause`-`/resume` confirmations, `/status` SGT rendering, and that an acknowledgement callback triggers an immediate evaluation
    - _Requirements: 13.2, 13.3, 15.1, 15.2, 16.1, 16.3_

- [x] 8. Checkpoint - radio API and Telegram
  - Ensure all tests pass with `pytest`, ask the user if questions arise.

- [x] 9. Implement media, synthesis, and content sources
  - [x] 9.1 Implement the ffmpeg media helper
    - Create `hub/media.py` using the `imageio-ffmpeg` binary: convert M4A↔OGG/Opus, concatenate segment audio into a single AAC M4A, and estimate total duration
    - _Requirements: 4.4, 18.4_

  - [x] 9.2 Implement Polly synthesis and Translate
    - Create `hub/polly.py` using boto3: select the neural voice Hiujin for Cantonese and Zhiyu for Mandarin by `LANGUAGE`, translate English source text with Amazon Translate before synthesis, and return audio bytes; raise on failure so callers can skip a segment
    - _Requirements: 18.1, 18.2, 18.3_

  - [x] 9.3 Implement the weather source
    - Create `hub/weather.py` fetching the data.gov.sg 24-hour forecast via httpx and returning a spoken line, or `None` on any failure
    - _Requirements: 19.1, 19.2_

  - [x] 9.4 Implement the news source
    - Create `hub/news.py` fetching one headline from `NEWS_RSS_URL` (feedparser) and returning a spoken line, or `None` on any failure
    - _Requirements: 21.1, 21.2_

  - [x] 9.5 Implement the scam-alert source
    - Create `hub/scam.py` that reads the local `mcp/scam-alerts/alerts.json` file from disk (the `scam_alerts_path` setting), NOT via any MCP server, and selects one alert deterministically by ISO week using the index `(ISO-week-number mod alert-count)`
    - Accept a tolerant JSON shape: either a JSON array of alert objects or a JSON object with an `alerts` array; read the selected alert's spoken text from its `text` field, falling back to `message` when `text` is absent; return an English source line
    - Return `None` when the file is missing, unreadable, empty, or malformed so the producer skips only the scam segment
    - _Requirements: 20.1, 20.3, 20.4, 20.5_

  - [ ]* 9.6 Write test for Polly voice selection
    - **Property 26: Polly voice selection by language** — _Validates: Requirements 18.1, 18.2_
    - In `hub/tests/test_polly.py`
    - _Requirements: 18.1, 18.2_

- [x] 10. Implement the Producer
  - [x] 10.1 Assemble, synthesise, and publish the programme
    - Create `hub/producer.py` with `build(segments=None)` assembling `[hello, family, weather, scam, news, goodbye]` as a subsequence ending in goodbye (the scam segment sits between weather and news), placing family messages immediately after hello and before every other spoken segment when present
    - Build the scam segment from `hub/scam.py` and omit it when that source returns `None`; the scam line is English source text synthesised via Amazon Translate + Polly exactly like weather and news
    - Synthesise spoken segments via `hub/polly.py`, insert family voice notes as their own audio (no TTS), skip a spoken segment whose synthesis fails, concat to AAC M4A via `hub/media.py`, write to `MEDIA_DIR/programmes/<id>.m4a`, insert a `programmes` row, and mark included family messages `played_at`
    - Accept Station-supplied segments in place of the Hub's own weather/scam/news and keep family-first on the combined result
    - _Requirements: 17.2, 17.3, 17.4, 17.6, 18.3, 18.4, 18.5, 20.2, 22.2, 23.6, 26.1, 26.3_

  - [x] 10.2 Write REQUIRED tests: family-first and family-voice playback
    - **Property 14: Family-first in the programme** — _Validates: Requirements 17.3, 22.2, 23.6_ (REQUIRED: guards safety rule 9); assert the canonical order hello, family, weather, scam, news, goodbye whether built from the Hub's own sources or Station-supplied segments
    - **Property 18: Family voice notes play in the sender's own voice** — _Validates: Requirements 7.3, 17.6_
    - Place in `hub/tests/test_producer_order.py`
    - _Requirements: 7.3, 17.3, 17.6, 22.2, 23.6_

  - [ ]* 10.3 Write tests for segment order, goodbye-last, and graceful degradation
    - **Property 15: Programme segment order and goodbye-last** — _Validates: Requirements 17.2, 17.4, 20.2_
    - **Property 31: Graceful degradation of optional content sources** — _Validates: Requirements 19.2, 20.3, 21.2, 27.1, 27.3, 27.4_; exercise a missing/malformed scam file alongside weather, news, and Polly failures
    - In `hub/tests/test_producer_degradation.py` with fake weather/news/scam/polly failures
    - _Requirements: 17.2, 17.4, 19.2, 20.2, 20.3, 21.2, 27.1, 27.3, 27.4_

  - [ ]* 10.4 Write test for deterministic scam selection and skip-when-absent
    - **Property 16: Scam alert chosen deterministically per ISO week and skipped when the file is absent** — _Validates: Requirements 20.1, 20.3, 20.5_
    - In `hub/tests/test_scam.py`, assert two dates in the same ISO week select the same alert at index `(ISO-week mod alert-count)`, the tolerant array/`alerts`-object shapes both parse, `text` is preferred over `message`, and a missing/unreadable/empty/malformed file yields `None` so the rest of the programme still builds
    - _Requirements: 20.1, 20.3, 20.4, 20.5_

  - [ ]* 10.5 Write test for Station-supplied segments overriding the Hub's own sources
    - **Property 17: Station-supplied segments override the Hub's own sources** — _Validates: Requirements 22.1, 22.3_
    - In `hub/tests/test_station_override.py`, assert that when the Station supplies segments the producer's non-family spoken segments derive only from the supplied segments, the Hub fetches no weather/scam/news source and calls no MCP server, and family-first ordering is preserved
    - _Requirements: 22.1, 22.3_

- [x] 11. Implement the Station API
  - [x] 11.1 Implement station state, evaluate, and programme endpoints
    - Create `hub/station_api.py` with an APIRouter and an optional Bearer `STATION_TOKEN` guard (401 on missing/mismatch when set)
    - Implement `GET /api/station/state` (current safety state), `POST /api/station/evaluate` (one `watcher.run` tick, carry out the Action), and `POST /api/station/programme` (`{"segments":[{kind,text}]}` voiced via `producer.build`, where the Station-supplied segments replace the Hub's own weather/scam/news for that build and family-first is enforced)
    - Ensure the Hub never calls an MCP server (reading the local `mcp/scam-alerts/alerts.json` from disk is the Producer's job and is allowed)
    - _Requirements: 22.1, 22.2, 22.3, 23.1, 23.2, 23.3, 23.4, 23.5, 23.6_

  - [ ]* 11.2 Write tests for the station Bearer guard and family-first publishing
    - Assert 401 on missing/mismatched token when set, acceptance with the matching token, and that family messages precede supplied spoken segments (reuses Property 24 and Property 14 shapes)
    - _Requirements: 23.1, 23.2, 23.6_

- [x] 12. Implement scheduling, retention, and app wiring
  - [x] 12.1 Implement the scheduler jobs
    - Create `hub/scheduler.py` registering APScheduler jobs: a 5-minute watcher tick (`watcher.run(now_utc)`), a daily Producer cron 20 minutes before `PROGRAMME_TIME` (SGT as UTC+08:00), an SGT-midnight (00:00 SGT) reset of `today_checked_in` and `ladder_done_today`, and a daily retention cleanup; store/reason all schedule times in UTC
    - _Requirements: 17.1, 26.1, 26.2, 26.3, 26.4, 26.5_

  - [x] 12.2 Implement the retention cleanup job
    - In `hub/scheduler.py` (or a `cleanup` function it calls), delete check-ins older than 30 days; delete family-voice and talk-back files + rows only once their clock (`played_at`/`delivered_at`) is set and exceeds 7 days; never delete unplayed family voice notes by age
    - _Requirements: 24.1, 24.2, 24.3_

  - [x] 12.3 Wire the FastAPI app lifespan
    - Update `hub/app.py` to load `Settings`, install logging, init the DB, mount the radio and station routers, mount `MEDIA_DIR` as `StaticFiles` at `/media`, and start/stop the Telegram `Application` and APScheduler in the FastAPI lifespan
    - _Requirements: 18.6, 26.1, 28.1_

  - [x] 12.4 Write REQUIRED tests: SGT-midnight reset and retention correctness
    - **Property 33: SGT-midnight reset clears both daily flags** — _Validates: Requirements 26.4_
    - **Property 27: Check-in 30-day retention** — _Validates: Requirements 24.1_
    - **Property 28: Voice-note retention from playback or delivery** — _Validates: Requirements 7.4, 24.2, 24.3_ (REQUIRED: guards privacy retention rules)
    - Place in `hub/tests/test_retention.py`
    - _Requirements: 7.4, 24.1, 24.2, 24.3, 26.4_

  - [ ]* 12.5 Write tests for scheduler registration and Telegram-failure containment
    - **Property 32: Telegram send failure does not stop evaluation** — _Validates: Requirements 27.2_
    - Assert the 5-minute interval job + three cron jobs register, the `/media` static mount exists, and a raising send still lets `watcher.run` complete with an internal-ID-only log line
    - In `hub/tests/test_scheduler.py`
    - _Requirements: 26.2, 26.3, 27.2, 27.4_

- [x] 13. Finalize configuration docs and example env
  - Write `hub/.env.example` documenting every variable name with no real values: RADIO_TOKEN, STATION_TOKEN, TELEGRAM_BOT_TOKEN, PUBLIC_BASE_URL, LANGUAGE, PROGRAMME_TIME, NEWS_RSS_URL, INVITE_FAMILY, INVITE_NEIGHBOUR, INVITE_CARE, AWS_REGION, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, MEDIA_DIR, HUB_DB
  - The scam-alert file path is a fixed repo-relative constant (optional `scam_alerts_path` config default), not a secret, so add no new secret or env var for it
  - Confirm `hub/requirements.txt` contains every runtime and test dependency used above
  - _Requirements: 25.1, 25.2, 25.3_

- [x] 14. Final checkpoint - full suite
  - Ensure all tests pass with `pytest`, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for a faster MVP.
- Property tests that guard a `safety.md` rule or a privacy retention rule are REQUIRED (no `*`) per `tech.md` ("Never merge safety code without one"): Properties 1, 2, 4, 6 (task 4.3); 3, 5, 8, 9, 10, 11, 12 (task 4.4); the four end-to-end Action tests (task 4.5); 19 (task 6.4); 13, 23, 25 (task 7.3); 14, 18 (task 10.2); 27, 28, 33 (task 12.4); and the logging-filter test for Property 30 (task 2.5).
- The scam-alert-of-the-week is a plain local-file read of `mcp/scam-alerts/alerts.json` (never an MCP call); Property 16 (scam ISO-week selection) and Property 17 (Station override) are not safety rules, so their tests are optional (tasks 10.4, 10.5).
- `core/watcher_escalation.py` is imported and used unmodified; `hub/watcher.py` is the only writer of ladder and alert state.
- All timestamps are stored in UTC and shown in SGT; secrets come only from environment variables and never appear in source.
- Each property test is tagged **Feature: hub, Property {number}** and references its design property; tests are hermetic (fake clock, temp SQLite, fake AWS/ffmpeg/HTTP/Telegram).
- Checkpoints validate incrementally; the final checkpoint runs the full `pytest` suite.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2.1", "2.2", "2.4"] },
    { "id": 2, "tasks": ["2.3", "2.5", "3.1"] },
    { "id": 3, "tasks": ["3.2", "3.3"] },
    { "id": 4, "tasks": ["4.1", "4.2"] },
    { "id": 5, "tasks": ["4.3", "4.4", "4.5", "4.6"] },
    { "id": 6, "tasks": ["5"] },
    { "id": 7, "tasks": ["6.1", "6.2", "6.3"] },
    { "id": 8, "tasks": ["6.4", "6.5", "7.1"] },
    { "id": 9, "tasks": ["7.2"] },
    { "id": 10, "tasks": ["7.3", "7.4"] },
    { "id": 11, "tasks": ["8"] },
    { "id": 12, "tasks": ["9.1", "9.2", "9.3", "9.4", "9.5"] },
    { "id": 13, "tasks": ["9.6", "10.1"] },
    { "id": 14, "tasks": ["10.2", "10.3", "10.4", "10.5", "11.1"] },
    { "id": 15, "tasks": ["11.2", "12.1", "12.2"] },
    { "id": 16, "tasks": ["12.3"] },
    { "id": 17, "tasks": ["12.4", "12.5"] },
    { "id": 18, "tasks": ["13"] },
    { "id": 19, "tasks": ["14"] }
  ]
}
```
