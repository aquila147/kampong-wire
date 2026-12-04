# Implementation Plan

## Overview

Seven small tasks: scaffold the three server folders, implement one thin FastMCP server per source (weather, scam, news), write the required unit tests with the network faked, add READMEs and the example MCP config, then run the full suite. Each server reuses the matching Hub source unchanged.

## Tasks


- [x] 1. Scaffold the three server folders and dependency
  - Add `mcp` (the official Python MCP SDK, FastMCP) to `hub/requirements.txt` so the servers and tests share one environment
  - Create `mcp/sg-weather/`, `mcp/scam-alerts/` (already holds `alerts.json`), and `mcp/trusted-news/`, each with an empty `server.py` placeholder that prepends the repo root to `sys.path`
  - _Requirements: 5.1, 5.2, 5.4_

- [x] 2. Implement the sg-weather server
  - In `mcp/sg-weather/server.py`, register a FastMCP tool `get_today_weather() -> str` that gets the spoken line from `hub.weather.fetch_line()`
  - Append the stay-cool sentence when the forecast high is >= 33C: read the high once from `weather.FORECAST_URL` via a tiny guarded local helper (`items[0].general.temperature.high`); treat a missing/non-numeric high as unknown
  - Return `"The weather report is not ready today."` when `fetch_line` is `None` or anything raises; run on stdio under a `__main__` guard
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 4.1, 4.2, 4.3, 5.2_

- [x] 3. Implement the scam-alerts server
  - In `mcp/scam-alerts/server.py`, register `get_weekly_scam_alert() -> str` that builds a minimal settings shim (`scam_alerts_path` = `mcp/scam-alerts/alerts.json`) and gets the warning from `hub.scam.fetch_line(settings)`
  - Re-select the same ISO-week alert from the same file (via `scam._alerts_from` + the same `index = ISO-week mod alert-count` math) and append `"Source: <url>"` as a separate newline-joined line; omit the `Source:` line when there is no `source_url`
  - Return `"There is no scam warning to share today."` (no `Source:` line) when `fetch_line` is `None` or anything raises; run on stdio
  - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 4.1, 4.2, 4.3, 5.2_

- [x] 4. Implement the trusted-news server
  - In `mcp/trusted-news/server.py`, register `get_headline() -> str` that builds a settings shim (`news_rss_url` from `NEWS_RSS_URL`) and gets the line from `hub.news.fetch_line(settings)`
  - Shorten with plain rules only: strip the `Here's today's headline: ` prefix, strip HTML tags and unescape entities, take the first sentence, cap at 25 words
  - Return `"There is no news to share today."` when there is no URL, `fetch_line` is `None`, or anything raises; run on stdio
  - _Requirements: 3.1, 3.2, 3.3, 3.4, 4.1, 4.2, 4.3, 4.4, 5.2_

- [x] 5. Write the required unit tests (network faked)
  - `tests/test_mcp_sg_weather.py`: normal line with high >= 33 includes the stay-cool sentence; `fetch_line -> None` returns the weather fallback
  - `tests/test_mcp_scam_alerts.py`: normal returns the warning plus a `Source: ` line from the same alert; missing/malformed file returns the scam fallback with no `Source:` line
  - `tests/test_mcp_trusted_news.py`: normal shortens a long HTML title to the first sentence and <= 25 words; no URL / `fetch_line -> None` returns the news fallback
  - Fake the network by monkeypatching each Hub source's `fetch_line` (and the weather high read); call the tool functions directly
  - _Requirements: 1.3, 1.5, 2.3, 2.5, 3.3, 3.4, 4.1, 4.2_

- [x] 6. Add READMEs and the example MCP config
  - A short `README.md` in each server folder: tool name, what it returns, how to run it, and the fallback behaviour
  - Create `.kiro/settings/mcp.json` registering all three servers (`command` `python`, `args` the server path, `cwd` the repo root, no secrets); the trusted-news entry sets no `env` key so `NEWS_RSS_URL` is inherited from the environment (never set to an empty string)
  - _Requirements: 4.4, 5.1, 5.3_

- [x] 7. Checkpoint - run the full suite
  - Run `pytest` at the repo root; the three new test files pass and the existing `hub/tests` and `tests` suites still pass
  - _Requirements: 4.1, 4.2, 4.3_

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2", "3", "4"] },
    { "id": 2, "tasks": ["5", "6"] },
    { "id": 3, "tasks": ["7"] }
  ]
}
```

Tasks 2, 3 and 4 are independent of each other and can run in parallel once task 1 is done.

## Notes

- Each server reuses the Hub source unchanged; do not edit `hub/weather.py`, `hub/scam.py`, or `hub/news.py`.
- Do not call `hub.config.load()`; build only the minimal settings shim each source reads.
- No secrets in source or in `mcp.json`; `NEWS_RSS_URL` comes from the environment.
- Only the tests in task 5 are required; keep the suite small (two tests per server).
