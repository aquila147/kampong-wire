# Requirements Document

## Introduction

The Hub is a single small Python service that ties together Ah Ma's radio, her family on Telegram, and the pure safety logic in `core/watcher_escalation.py`. It runs as one process (FastAPI + SQLite + python-telegram-bot), started with `uvicorn hub.app:app` from the repository root, and serves one senior per instance (single-senior scope).

The Hub exposes the HTTP API the radio already expects, runs the Telegram bot that family, neighbour and care contact use, builds the daily audio programme with Amazon Polly and Amazon Translate, and drives the watcher/escalation ladder on a schedule. All safety and privacy behaviour is governed by the workspace steering rules (`safety.md`, `privacy.md`, `elder-ux.md`, `product.md`). The Hub never modifies `core/watcher_escalation.py`; it builds a `SystemState`, calls `evaluate(state, now)` and carries out the returned `Action`.

The Producer's own daily Programme includes a scam-alert-of-the-week segment, read directly from the local file `mcp/scam-alerts/alerts.json` on disk (a plain local JSON file, not an MCP server call). The Hub selects one alert per ISO week deterministically and skips the scam segment if the file is missing, unreadable, empty, or malformed. When the separate Crew Station posts its own segments, the Hub builds the Programme from the Station-supplied segments instead of its own weather, scam, and news sources. The Hub does not call MCP servers and reads no MCP data file other than the local `mcp/scam-alerts/alerts.json`.

## Glossary

- **Hub**: The single Python service defined by this document (FastAPI application, SQLite database, Telegram bot, schedulers), run via `uvicorn hub.app:app`.
- **Radio**: The kiosk web app on Ah Ma's phone that calls the Hub's `/api/*` endpoints via `radio/src/services/backendService.ts`.
- **Ah Ma**: The single senior served by one Hub instance.
- **Family_Member**: A person on Ah Ma's family list, joined via a family invite code through the Telegram bot.
- **Neighbour**: Level-2 ladder contact, joined via the neighbour invite code.
- **Care_Contact**: Level-3 ladder contact, joined via the care-contact invite code.
- **Contact**: Any Family_Member, Neighbour or Care_Contact.
- **Watcher**: The pure module `core/watcher_escalation.py`, used unmodified.
- **Action**: A value returned by `evaluate`: `NOTHING`, `RADIO_OFFLINE`, `START_LADDER`, `ESCALATE`, or `RESOLVE`.
- **SystemState**: The snapshot dataclass the Hub builds and passes to `evaluate`, containing `checkins`, `ladder`, `last_heartbeat`, `paused`, `family_default_time`, `today_checked_in`, `ladder_done_today`, `offline_notified`.
- **Check_In**: A confirmed signal that Ah Ma turned on or tapped the radio, recorded via `POST /api/checkin` or derived from `POST /api/talkback`.
- **Heartbeat**: A liveness signal from the radio via `POST /api/heartbeat`, expected every 5 minutes.
- **Talk_Back**: An M4A audio reply Ah Ma recorded on the radio, uploaded via `POST /api/talkback`; it also counts as a Check_In.
- **Her_Window**: The learned check-in window (clamped 05:00–12:00 SGT) computed by the Watcher's `learn_window`.
- **Ladder**: The escalation sequence family (level 1) then Neighbour (level 2) then Care_Contact (level 3).
- **Alert_Log**: The Hub's per-episode record of which Contacts were alerted and which one acknowledged.
- **Programme**: The daily audio segment sequence built by the Producer and served at `/api/programme`.
- **Producer**: The Hub component that assembles the daily Programme audio file.
- **Station**: The separate Crew Station service that can post complete programme segments to the Hub via `POST /api/station/programme`; when it does, the Station-supplied segments replace the Hub's own weather, scam, and news sources for that Programme build.
- **Scam_Alerts_File**: The local JSON file at the fixed repository-relative path `mcp/scam-alerts/alerts.json`, read directly from disk by the Producer. Its content is either a JSON array of alert objects, or a JSON object with an `alerts` array; each alert object carries its scam-alert text in a `text` field (with `message` accepted as an alternative).
- **SGT**: Singapore Time, UTC+08:00.
- **UTC**: Coordinated Universal Time, used for all stored timestamps.
- **MEDIA_DIR**: The local directory holding generated programme audio and uploaded talk-back audio.

## Requirements

### Requirement 1: Radio programme endpoint

**User Story:** As the Radio, I want to fetch the current programme in the exact shape I expect, so that I can play today's audio to Ah Ma.

#### Acceptance Criteria

1. WHEN the Radio sends `GET /api/programme`, THE Hub SHALL respond with a JSON object containing fields `id`, `scheduledTime`, `audioUrl`, and `metadata`.
2. THE Hub SHALL format the `scheduledTime` field as an SGT time string of the form `HH:MM:SS+08:00`.
3. THE Hub SHALL set the `audioUrl` field to an absolute URL formed by prefixing the programme media path with the `PUBLIC_BASE_URL` environment value.
4. THE Hub SHALL include in `metadata` the fields `duration` and `language`.
5. IF no Programme has been produced yet, THEN THE Hub SHALL respond with HTTP status 404.

### Requirement 2: Radio check-in endpoint

**User Story:** As the Radio, I want to report that Ah Ma tapped the radio, so that family sees she checked in and the Watcher stops worrying.

#### Acceptance Criteria

1. WHEN the Radio sends `POST /api/checkin` with JSON fields `timestamp` and `deviceId`, THE Hub SHALL record one Check_In stored as a UTC-aware datetime.
2. WHEN a Check_In is recorded, THE Hub SHALL set `today_checked_in` to true for the current SGT day.
3. WHEN a Check_In is recorded, THE Hub SHALL run one Watcher evaluation immediately after recording.
4. WHEN the first Check_In of the current SGT day is recorded, THE Hub SHALL send family a message stating the check-in time in SGT.
5. WHEN a Check_In is recorded on the current SGT day after the first Check_In of that day, THE Hub SHALL NOT send an additional check-in message.

### Requirement 3: Radio heartbeat endpoint

**User Story:** As the Radio, I want to report that I am online every few minutes, so that family can tell a missed check-in apart from an offline radio.

#### Acceptance Criteria

1. WHEN the Radio sends `POST /api/heartbeat` with JSON fields `timestamp` and `deviceId`, THE Hub SHALL record the heartbeat time as `last_heartbeat` in UTC.
2. WHEN a Heartbeat is recorded, THE Hub SHALL reset `offline_notified` to false.
3. WHILE the most recent Heartbeat is 30 minutes old or less, THE Hub SHALL treat the Radio as online.

### Requirement 4: Radio talk-back endpoint

**User Story:** As the Radio, I want to upload Ah Ma's recorded reply, so that family hears her voice and the reply counts as a check-in.

#### Acceptance Criteria

1. WHEN the Radio sends `POST /api/talkback` as multipart with an `audio` field named `talkback.m4a`, and form fields `timestamp`, `deviceId`, and `duration`, THE Hub SHALL accept the upload.
2. THE Hub SHALL interpret the `duration` form field as a value in milliseconds.
3. WHEN a Talk_Back is accepted, THE Hub SHALL record one Check_In at the upload timestamp.
4. WHEN a Talk_Back is accepted, THE Hub SHALL convert the M4A audio to OGG/Opus using the ffmpeg binary provided by `imageio-ffmpeg`.
5. WHEN the converted audio is ready, THE Hub SHALL send it to the family Telegram chat as a voice message.
6. THE Hub SHALL store the uploaded talk-back audio under `MEDIA_DIR/talkback/` and store only the file path in SQLite.

### Requirement 5: Radio endpoint authentication and CORS

**User Story:** As the operator, I want optional token protection and browser access for the radio endpoints, so that the kiosk can call the Hub securely when a token is configured.

#### Acceptance Criteria

1. WHERE the `RADIO_TOKEN` environment value is set, THE Hub SHALL require a matching `Authorization: Bearer` header on every `/api/programme`, `/api/checkin`, `/api/heartbeat`, and `/api/talkback` request.
2. IF `RADIO_TOKEN` is set and a radio request has a missing or non-matching Bearer token, THEN THE Hub SHALL respond with HTTP status 401.
3. WHERE the `RADIO_TOKEN` environment value is unset, THE Hub SHALL accept radio requests without an `Authorization` header.
4. THE Hub SHALL enable CORS for the radio endpoints so the Radio web app can call them from a browser.

### Requirement 6: Telegram onboarding and consent

**User Story:** As a family member, neighbour or care contact, I want to understand what joining means and agree before I am added, so that I consent to my role on Ah Ma's ladder.

#### Acceptance Criteria

1. WHEN a person sends `/start` with a valid invite code matching the family, neighbour, or care-contact invite code environment value, THE Hub SHALL reply with a plain-language description of what joining in that role means and inline buttons labelled "I agree" and "No thanks".
2. WHEN a person presses "I agree", THE Hub SHALL add that person as the corresponding Contact role.
3. WHEN a person presses "No thanks", THE Hub SHALL NOT add that person and SHALL confirm that nothing was stored.
4. IF a person sends `/start` with an invite code that does not match any configured code, THEN THE Hub SHALL decline to add the person.
5. THE Hub SHALL add a Contact only after that person has pressed "I agree".

### Requirement 7: Family messaging and family-only enforcement

**User Story:** As a family member, I want to send a text or voice message that the radio plays, while strangers are blocked, so that only trusted people reach Ah Ma (safety rule 8).

#### Acceptance Criteria

1. WHEN a Family_Member sends a text or voice message to the bot, THE Hub SHALL store the message for inclusion in the next Programme.
2. IF a message is received from a sender who is not a Family_Member, THEN THE Hub SHALL ignore the message and SHALL NOT include it in any Programme.
3. THE Hub SHALL store a family voice message as audio so it can be played in the Family_Member's own recorded voice.
4. THE Hub SHALL retain a stored family message until it has been played in a Programme and then for 7 days after playback.

### Requirement 8: Check-in notification and SGT time display

**User Story:** As a family member, I want a clear single-line notice when Ah Ma checks in, so that I know she is up and well.

#### Acceptance Criteria

1. WHEN the first Check_In of the current SGT day is recorded, THE Hub SHALL send family one short line stating the check-in time converted to SGT.
2. THE Hub SHALL store every Check_In timestamp in UTC and SHALL convert it to SGT only for display.
3. THE Hub SHALL phrase every family-facing message in warm, non-alarming language and SHALL NOT use the words "emergency" or "she is in danger".

### Requirement 9: Watcher loop and NOTHING action

**User Story:** As the operator, I want the Hub to evaluate the safety state on a schedule using the unmodified Watcher, so that escalation decisions stay in the reviewed core logic.

#### Acceptance Criteria

1. THE Hub SHALL run a Watcher evaluation every 5 minutes.
2. WHEN the Hub runs a Watcher evaluation, THE Hub SHALL build a `SystemState` with UTC-aware datetimes for `checkins` and `last_heartbeat` and pass it with a UTC-aware `now` to `evaluate`.
3. WHEN `evaluate` returns `NOTHING`, THE Hub SHALL take no notification action.
4. THE Hub SHALL use `core/watcher_escalation.py` without modifying it.
5. WHEN a Check_In or a ladder acknowledgement is recorded, THE Hub SHALL run one Watcher evaluation immediately in addition to the scheduled evaluations.

### Requirement 10: Radio-offline notification (missed is not offline)

**User Story:** As a family member, I want to be told the radio is offline rather than alarmed about a missed check-in, so that a connectivity problem is not mistaken for Ah Ma being in trouble (safety rule 1).

#### Acceptance Criteria

1. WHEN `evaluate` returns `RADIO_OFFLINE`, THE Hub SHALL send an offline notice to family only.
2. THE Hub SHALL send the offline notice at most once per offline episode.
3. WHEN the Radio sends a Heartbeat after an offline episode for which an offline notice was sent, THE Hub SHALL send family a "back online" notice.
4. THE Hub SHALL NOT start the Ladder solely because a Heartbeat is missing before the end of Her_Window.

### Requirement 11: Start the ladder on a missed check-in

**User Story:** As Ah Ma's family, I want the ladder to begin when she has not checked in by the end of her window, whether the radio is online or offline, so that she is never forgotten (safety rules 2 and 3).

#### Acceptance Criteria

1. WHEN `evaluate` returns `START_LADDER`, THE Hub SHALL alert every Family_Member as ladder level 1.
2. WHEN the Ladder starts, THE Hub SHALL record the alerted Family_Members in the Alert_Log for the current episode.
3. WHEN the Ladder starts, THE Hub SHALL set the ladder level to 1 and record the level entry time in UTC.

### Requirement 12: Escalate one level at a time

**User Story:** As Ah Ma's family, I want escalation to move to the neighbour and then the care contact only when no one has acknowledged, without skipping anyone, so that the right people are reached in order (safety rule 4).

#### Acceptance Criteria

1. WHEN `evaluate` returns `ESCALATE` from ladder level 1, THE Hub SHALL alert the Neighbour as level 2.
2. WHEN `evaluate` returns `ESCALATE` from ladder level 2, THE Hub SHALL alert the Care_Contact as level 3.
3. WHEN the Hub carries out an `ESCALATE` action, THE Hub SHALL advance the ladder by exactly one level.
4. WHEN a Contact is alerted at any ladder level, THE Hub SHALL add that Contact to the Alert_Log for the current episode.
5. THE Hub SHALL change the ladder level only in response to the Action returned by `evaluate`.

### Requirement 13: Ladder acknowledgement and stop/resolve

**User Story:** As a ladder contact, I want to acknowledge that I am checking on Ah Ma, so that no one else is alerted and everyone learns the matter is handled (safety rule 5).

#### Acceptance Criteria

1. THE Hub SHALL include an "I'm checking on her" acknowledgement button on every ladder alert.
2. WHEN a Contact presses the acknowledgement button, THE Hub SHALL record that Contact as the acknowledging contact in the Alert_Log and SHALL set `ladder.acknowledged` to true for the next evaluation.
3. WHEN a Contact presses the acknowledgement button, THE Hub SHALL run one Watcher evaluation immediately.
4. WHEN `evaluate` returns `RESOLVE`, THE Hub SHALL stop all active alerts and SHALL send an all-clear message to every Contact recorded in the Alert_Log for the episode.
5. WHEN `evaluate` returns `RESOLVE`, THE Hub SHALL set `ladder_done_today` to true for the current SGT day so the Ladder does not restart on the same day.
6. WHEN Ah Ma checks in while the Ladder is active, THE Hub SHALL treat the resulting `RESOLVE` action as the stop trigger and send the all-clear.

### Requirement 14: Never forgotten guarantee

**User Story:** As Ah Ma, I want someone to always be reachable through the ladder within a bounded time, so that I am never left unnoticed (safety rule 6).

#### Acceptance Criteria

1. THE Hub SHALL carry out each Action returned by `evaluate` without suppressing or delaying `START_LADDER` and `ESCALATE` actions, so that an alert reaches the Care_Contact no later than the end of Her_Window plus 70 minutes when no Check_In and no acknowledgement occur.
2. THE Hub SHALL apply the same escalation handling whether the Radio is online or offline.

### Requirement 15: Paused means paused

**User Story:** As a family member, I want to pause check-ins during a holiday or hospital stay, so that no alerts are sent while Ah Ma is away (safety rule 7).

#### Acceptance Criteria

1. WHEN a Family_Member sends `/pause`, THE Hub SHALL set `paused` to true and confirm that alerts are suspended.
2. WHEN a Family_Member sends `/resume`, THE Hub SHALL set `paused` to false and confirm that monitoring has resumed.
3. WHILE `paused` is true, THE Hub SHALL build `SystemState` with `paused` set to true so that `evaluate` returns `NOTHING` and no alert is sent.

### Requirement 16: Status and rebuild commands

**User Story:** As a family member, I want to check Ah Ma's status and rebuild today's programme on demand, so that I can confirm things are working and refresh the audio.

#### Acceptance Criteria

1. WHEN a Family_Member sends `/status`, THE Hub SHALL reply with the current pause state, today's check-in state, and the last heartbeat time shown in SGT.
2. WHEN a Family_Member sends `/rebuild`, THE Hub SHALL run the Producer to build a new Programme for the current SGT day.
3. THE Hub SHALL present `/status` times in SGT.

### Requirement 17: Producer scheduling and programme ordering

**User Story:** As Ah Ma, I want a short morning programme in my language that starts with my family's message, so that I hear from them first every day (safety rule 9, elder UX).

#### Acceptance Criteria

1. THE Hub SHALL run the Producer 20 minutes before the time named by the `PROGRAMME_TIME` environment value each day, and also when `/rebuild` or the Station programme endpoint is called.
2. THE Hub SHALL assemble the Programme segments in the order hello, family messages, weather, scam alert, news, goodbye.
3. WHEN at least one family message exists for the Programme, THE Hub SHALL place the family messages before every other spoken segment except the hello.
4. THE Hub SHALL place the scam-alert segment between the weather segment and the news segment.
5. THE Hub SHALL end the Programme with a goodbye segment that reminds Ah Ma to tap the radio.
6. THE Hub SHALL play each family voice message in the Family_Member's own recorded voice rather than a synthesised voice.

### Requirement 18: Programme audio synthesis and assembly

**User Story:** As Ah Ma, I want the programme spoken clearly in Cantonese or Mandarin and playable on the radio, so that I can understand and hear it.

#### Acceptance Criteria

1. WHERE the `LANGUAGE` environment value selects Cantonese, THE Hub SHALL synthesise spoken segments with the Amazon Polly neural voice "Hiujin".
2. WHERE the `LANGUAGE` environment value selects Mandarin, THE Hub SHALL synthesise spoken segments with the Amazon Polly neural voice "Zhiyu".
3. THE Hub SHALL translate English source text with Amazon Translate before synthesis.
4. THE Hub SHALL join the programme segments into a single AAC M4A file using ffmpeg.
5. THE Hub SHALL write the produced M4A under `MEDIA_DIR/programmes/` and SHALL set the programme `audioUrl` to `PUBLIC_BASE_URL` followed by `/media/programmes/<id>.m4a`.
6. THE Hub SHALL serve `MEDIA_DIR` through a FastAPI static mount at `/media`.

### Requirement 19: Weather segment from data.gov.sg

**User Story:** As Ah Ma, I want today's weather in the programme, so that I know what to expect outside.

#### Acceptance Criteria

1. WHEN the Producer builds a Programme, THE Hub SHALL fetch the forecast directly from the official data.gov.sg 24-hour weather forecast API.
2. IF the data.gov.sg forecast is unavailable, THEN THE Hub SHALL omit the weather segment and SHALL continue building the rest of the Programme.

### Requirement 20: Scam alert of the week from local file

**User Story:** As Ah Ma, I want one scam alert of the week in the programme, so that I am warned about the scams that target seniors.

#### Acceptance Criteria

1. WHEN the Producer builds its own Programme without Station-supplied segments, THE Hub SHALL read the Scam_Alerts_File at `mcp/scam-alerts/alerts.json` from disk and SHALL select one alert deterministically by ISO week number, using the index formed by the current ISO week number modulo the number of alerts in the Scam_Alerts_File.
2. THE Hub SHALL place the scam-alert segment between the weather segment and the news segment.
3. IF the Scam_Alerts_File is missing, unreadable, empty, or malformed, THEN THE Hub SHALL omit the scam-alert segment and SHALL continue building the rest of the Programme.
4. THE Hub SHALL read the Scam_Alerts_File from disk only and SHALL NOT call any MCP server.
5. THE Hub SHALL accept the Scam_Alerts_File as either a JSON array of alert objects or a JSON object with an `alerts` array, and SHALL read each selected alert's text from its `text` field or, when absent, its `message` field.

### Requirement 21: News segment from RSS

**User Story:** As Ah Ma, I want one trusted headline in the programme, so that I hear a little news each day.

#### Acceptance Criteria

1. WHEN the Producer builds a Programme, THE Hub SHALL fetch one headline from the single RSS feed named by the `NEWS_RSS_URL` environment value.
2. IF the RSS feed is unavailable, THEN THE Hub SHALL omit the news segment and SHALL continue building the rest of the Programme.

### Requirement 22: Station-supplied segments override the Hub's own sources

**User Story:** As the Crew Station, I want the segments I post to replace the Hub's own content sources, so that the Crew dashboard can drive and enrich the programme while the Hub stays small.

#### Acceptance Criteria

1. WHEN the Station posts segments via `POST /api/station/programme`, THE Hub SHALL build the Programme from the Station-supplied segments instead of the Hub's own weather, scam-alert, and news sources.
2. WHEN the Station posts segments and at least one family message exists for the Programme, THE Hub SHALL preserve family-first ordering by placing the family messages before every other spoken segment except the hello.
3. THE Hub SHALL NOT call any MCP server when building a Programme from Station-supplied segments.

### Requirement 23: Station endpoints and authentication

**User Story:** As the Crew Station, I want to read Hub state, trigger an evaluation, and publish a programme, so that I can drive and enrich the Hub from the Crew dashboard.

#### Acceptance Criteria

1. WHERE the `STATION_TOKEN` environment value is set, THE Hub SHALL require a matching `Authorization: Bearer` header on every `/api/station/*` request.
2. IF a `/api/station/*` request has a missing or non-matching Bearer token while `STATION_TOKEN` is set, THEN THE Hub SHALL respond with HTTP status 401.
3. WHEN the Station sends `GET /api/station/state`, THE Hub SHALL respond with the current safety state.
4. WHEN the Station sends `POST /api/station/evaluate`, THE Hub SHALL run one Watcher evaluation and carry out the returned Action.
5. WHEN the Station sends `POST /api/station/programme` with a body `{"segments":[{"kind","text"}]}`, THE Hub SHALL synthesise and publish a Programme from the supplied segments.
6. WHEN the Station publishes a Programme and family messages exist, THE Hub SHALL place the family messages first among the spoken content.

### Requirement 24: Privacy, retention and logging

**User Story:** As Ah Ma and her family, I want the Hub to keep only what is needed, delete it on schedule, and never log personal data, so that my privacy is protected (privacy rules).

#### Acceptance Criteria

1. THE Hub SHALL run a daily job that deletes Check_In records older than 30 days.
2. THE Hub SHALL run a daily job that deletes talk-back and family voice audio files 7 days after the audio was delivered or played.
3. THE Hub SHALL retain an unplayed family voice message until it has been played in a Programme.
4. THE Hub SHALL write log entries using internal identifiers only and SHALL NOT log names, phone numbers, Telegram identifiers, or audio content.
5. THE Hub SHALL store only file paths and internal identifiers in SQLite and SHALL NOT store audio bytes in the database.

### Requirement 25: Secrets and configuration

**User Story:** As the operator, I want all secrets and settings to come from environment variables with an example file, so that nothing sensitive is committed to the repository.

#### Acceptance Criteria

1. THE Hub SHALL read all secrets and configuration from environment variables, including `RADIO_TOKEN`, `STATION_TOKEN`, `TELEGRAM_BOT_TOKEN`, `PUBLIC_BASE_URL`, `LANGUAGE`, `PROGRAMME_TIME`, `NEWS_RSS_URL`, the family, neighbour and care-contact invite codes, the AWS credentials and region, `MEDIA_DIR`, and the database path.
2. THE Hub SHALL NOT contain any secret value in source code.
3. THE Hub SHALL provide a `hub/.env.example` file listing every environment variable name without real secret values.
4. WHERE `MEDIA_DIR` is unset, THE Hub SHALL default the media directory to `hub/media/` with `programmes/` and `talkback/` subdirectories.

### Requirement 26: Scheduling and SGT resets

**User Story:** As the operator, I want the Hub's scheduled jobs to run reliably and reset daily counters at Singapore midnight, so that the daily loop behaves correctly across days.

#### Acceptance Criteria

1. THE Hub SHALL run its schedulers with APScheduler started in the FastAPI lifespan and stopped on shutdown.
2. THE Hub SHALL schedule the Watcher evaluation at a 5-minute interval.
3. THE Hub SHALL schedule the daily Producer job, the SGT-midnight reset job, and the daily retention cleanup job as cron jobs.
4. WHEN SGT midnight is reached, THE Hub SHALL reset `today_checked_in` and `ladder_done_today` to false.
5. THE Hub SHALL store all scheduled-job timestamps in UTC and SHALL interpret SGT cron times as UTC+08:00.

### Requirement 27: Graceful degradation of external services

**User Story:** As the operator, I want the Hub to keep running when an external service is down, so that a single outage never stops the daily loop or the safety ladder.

#### Acceptance Criteria

1. IF Amazon Polly or Amazon Translate is unavailable while the Producer runs, THEN THE Hub SHALL skip the affected spoken segment and SHALL continue assembling the remaining Programme segments.
2. IF the Telegram service is unavailable while sending a message, THEN THE Hub SHALL record the failure using internal identifiers and SHALL continue running scheduled evaluations.
3. IF a content source for a single segment is unavailable, including the weather forecast, the local Scam_Alerts_File, and the news RSS feed, THEN THE Hub SHALL omit only that segment and SHALL still produce a Programme.
4. THE Hub SHALL continue running Watcher evaluations when any external content service is unavailable.

### Requirement 28: Service size and dependability

**User Story:** As a judge and operator, I want the Hub to stay a single small, readable service, so that it is easy to review and dependable to run.

#### Acceptance Criteria

1. THE Hub SHALL run as a single process started by `uvicorn hub.app:app` from the repository root.
2. THE Hub SHALL serve exactly one senior per instance.
3. THE Hub SHALL store its data in SQLite for local operation.
