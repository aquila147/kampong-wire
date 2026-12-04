# Requirements Document

## Introduction

Three small Python MCP servers under `mcp/`, one per data source. Each exposes a single tool that returns short, plain English text the Producer can translate and speak. The servers reuse the existing Hub content sources (`hub/weather.py`, `hub/scam.py`, `hub/news.py`) so the Hub and the MCP servers always produce the same line.

Steering that applies: `safety.md` (non-alarming wording), `privacy.md` (no secrets in source or config, no personal data in logs), `elder-ux.md` (calm, warm, safe to read aloud to an elderly listener).

## Glossary

- **Tool line**: the spoken English text a tool returns, ready for the Producer to translate.
- **Fallback line**: a calm, non-alarming sentence returned when the underlying source is unavailable.

## Requirements

### Requirement 1: sg-weather server

**User Story:** As the Producer (or the Station), I want a weather tool so the programme can tell Ah Ma today's Singapore weather in one warm line.

#### Acceptance Criteria

1. THE sg-weather server SHALL expose one MCP tool named `get_today_weather` over stdio.
2. WHEN `get_today_weather` is called THE server SHALL obtain the weather line by calling `hub/weather.py` `fetch_line` (the data.gov.sg 24-hour forecast), not by re-implementing the fetch.
3. WHEN the forecast high temperature is 33 degrees Celsius or above THE server SHALL append one extra sentence reminding her to stay cool and drink water.
4. WHEN the forecast high is below 33 degrees, or the high is unknown, THE server SHALL NOT append the stay-cool sentence.
5. IF the weather source is unavailable (`fetch_line` returns `None` or raises) THEN THE server SHALL return the calm fallback line "The weather report is not ready today."

### Requirement 2: scam-alerts server

**User Story:** As the Producer (or the Station), I want a scam-alert tool so the programme can read Ah Ma this week's scam warning, with an official source the Station can show.

#### Acceptance Criteria

1. THE scam-alerts server SHALL expose one MCP tool named `get_weekly_scam_alert` over stdio.
2. WHEN `get_weekly_scam_alert` is called THE server SHALL obtain the spoken warning by calling `hub/scam.py` `fetch_line` against `mcp/scam-alerts/alerts.json` (field `text_en`, one alert per ISO week), not by re-implementing the selection.
3. THE server SHALL return the selected alert's official `source_url` as a separate line prefixed `Source: `, so the Station can show it but not speak it. The source line and the spoken warning SHALL come from the same alert (same ISO week).
4. WHEN the selected alert has no `source_url` THE server SHALL return only the spoken warning line (no empty `Source:` line).
5. IF the scam source is unavailable (`fetch_line` returns `None` or raises, or the file is missing/malformed) THEN THE server SHALL return the calm fallback line "There is no scam warning to share today." and NO `Source:` line.

### Requirement 3: trusted-news server

**User Story:** As the Producer (or the Station), I want a news tool so the programme can read Ah Ma one short trusted headline.

#### Acceptance Criteria

1. THE trusted-news server SHALL expose one MCP tool named `get_headline` over stdio.
2. WHEN `get_headline` is called THE server SHALL obtain the headline by calling `hub/news.py` `fetch_line` using `NEWS_RSS_URL` from the environment, not by re-implementing the fetch.
3. THE server SHALL shorten the headline with plain rules only (no AI call): strip HTML tags, take the first sentence of the title, and cap it at 25 words.
4. IF the news source is unavailable (no `NEWS_RSS_URL`, `fetch_line` returns `None` or raises) THEN THE server SHALL return the calm fallback line "There is no news to share today."

### Requirement 4: Safe, calm output (all three tools)

**User Story:** As the family, I want every tool to return something safe to read aloud, so a failed source never alarms Ah Ma or breaks the programme.

#### Acceptance Criteria

1. THE tools SHALL NEVER raise an exception to the caller; every failure path returns a string.
2. THE tools SHALL NEVER return an empty or whitespace-only string; a fallback line is always non-empty.
3. THE tool and fallback lines SHALL use calm, non-alarming wording per `safety.md` and `elder-ux.md` (never "emergency", never "danger").
4. THE servers SHALL NOT log personal data and SHALL NOT contain any secret value in source; `NEWS_RSS_URL` comes from the environment.

### Requirement 5: Packaging and registration

**User Story:** As a developer, I want each server self-contained and registered so I can run and inspect them.

#### Acceptance Criteria

1. EACH server SHALL live in its own folder (`mcp/sg-weather/`, `mcp/scam-alerts/`, `mcp/trusted-news/`) with a `server.py` and a short `README.md`.
2. THE servers SHALL use the official Python MCP SDK (FastMCP) with stdio transport.
3. THE spec SHALL provide example configuration at `.kiro/settings/mcp.json` registering all three servers (`command` `python`, `args` the server path, `cwd` the repo root), with no secrets.
4. THE servers SHALL import the Hub sources from the repo root and SHALL NOT call `hub/config.py` `load()` (which requires unrelated secrets); each server builds only the minimal settings its source reads.

## Out of scope

- Translation and speech synthesis (done by the Producer's Polly/Translate path).
- Changing the Hub sources themselves; the servers reuse them unchanged.
- Any network transport other than stdio.
