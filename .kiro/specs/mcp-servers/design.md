# Design Document

## Overview

Three stand-alone FastMCP servers, one per source. Each is a thin adapter: it calls the matching Hub content source for the spoken line, applies a small amount of tool-specific shaping, and guarantees a calm, non-empty string. No server re-implements a fetch, so the Hub and the servers always agree.

```
MCP client (Kiro / Station)
  |  stdio
  v
mcp/<source>/server.py  ---imports--->  hub/<source>.py fetch_line
```

## Architecture

All three servers share the same shape:

1. **Path bootstrap.** Prepend the repo root to `sys.path` so `import hub...` works when launched from any cwd. (The example config sets `cwd` to the repo root too.)
2. **Build a minimal settings shim.** A tiny object exposing only the attribute the source reads (e.g. `news_rss_url`). We do **not** call `hub.config.load()`, which would demand unrelated secrets (Telegram token, invite codes).
3. **Call the Hub source.** Get the line (or `None`).
4. **Shape and guard.** Apply tool-specific rules, then fall back to a calm line on `None` or any exception.
5. **Register one FastMCP tool** and run `mcp.run() ` on stdio.

Each tool body is wrapped so *any* exception becomes the fallback line (Requirement 4.1).

## Components and Interfaces

### shared bootstrap (per server, not a shared module)

Each `server.py` starts with the same ~4 lines:

```python
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))  # repo root
```

We keep this inline rather than a shared helper so each folder stays self-contained (per `structure.md`: one folder per concern).

### sg-weather/server.py

- Tool `get_today_weather() -> str`.
- Line: `line = weather.fetch_line()` (the authoritative Hub line).
- Stay-cool rule: the Hub line does not expose the numeric high, so the server makes **one** additional guarded read of the high from the same `weather.FORECAST_URL` endpoint constant and reuses `weather._temperature_clause`-style parsing via a tiny local helper that reads `items[0].general.temperature.high`. If that read fails or the high is not numeric, the high is treated as unknown and no sentence is added. The spoken line always comes from `fetch_line`, so it never diverges from the Hub.
- When `high >= 33`: append `" Please stay cool and drink plenty of water."`.
- When `line is None` or any error: return `WEATHER_FALLBACK = "The weather report is not ready today."`.

### scam-alerts/server.py

- Tool `get_weekly_scam_alert() -> str`.
- Settings shim: `SimpleNamespace(scam_alerts_path=<repo>/mcp/scam-alerts/alerts.json)` (the same default `hub/config.py` uses).
- Spoken line: `warning = scam.fetch_line(settings)`.
- Source line: the server re-selects the **same** alert for this ISO week to read its `source_url`. To stay in lockstep with `fetch_line`, the server uses the same selection math (`index = ISO-week mod alert-count`, SGT today) read from the same file via `scam._alerts_from` (existing helper), so the source and the warning are always the same alert.
- Result shape: when both exist, return two newline-joined lines - the spoken `warning` first, then a `Source: {url}` line. When there is no `source_url`: return just `warning`.
- Fallback (`warning is None` or any error): `SCAM_FALLBACK = "There is no scam warning to share today."` and no `Source:` line.

The source is a separate, newline-joined line, so the Station can split on the `Source: ` prefix and show it without speaking it.

### trusted-news/server.py

- Tool `get_headline() -> str`.
- Settings shim: `SimpleNamespace(news_rss_url=os.environ.get("NEWS_RSS_URL"))`.
- Line: `raw = news.fetch_line(settings)`. `fetch_line` returns `Here's today's headline: <title>.`.
- Shorten (plain rules, no AI): strip HTML tags with a small regex (`<[^>]*>` + unescape entities), take the first sentence (split on the first `. / ? / !` followed by space or end), then cap at 25 words (join the first 25 tokens, append `...` if truncated). Apply the rules to the headline text (after the `Here's today's headline: ` prefix is preserved or rebuilt - see note).
- Fallback (`raw is None` or any error): `NEWS_FALLBACK = "There is no news to share today."`.

Note on prefix: the shortening rules (first sentence, 25 words) apply to the headline title itself. The server strips the known `Here's today's headline: ` prefix from `fetch_line`, shortens the title, and returns the shortened title as the spoken line.

## Data models

No new persisted data. The scam server reads the existing `mcp/scam-alerts/alerts.json` (fields `text_en`, `source_url` per alert). Tools return plain `str`.

## Example config: .kiro/settings/mcp.json

```json
{
  "mcpServers": {
    "sg-weather": {
      "command": "python",
      "args": ["mcp/sg-weather/server.py"],
      "cwd": ".",
      "disabled": false
    },
    "scam-alerts": {
      "command": "python",
      "args": ["mcp/scam-alerts/server.py"],
      "cwd": ".",
      "disabled": false
    },
    "trusted-news": {
      "command": "python",
      "args": ["mcp/trusted-news/server.py"],
      "cwd": ".",
      "disabled": false
    }
  }
}
```

The trusted-news entry sets no `env` key, so `NEWS_RSS_URL` is inherited from the environment (no secrets in the file). Leaving it out - rather than setting it to `\"\"` - matters: an empty string would override the real value and force the news fallback every time. Server paths are repo-relative and `cwd` is the repo root.

## Error handling

Every tool follows the same guard:

```python
try:
    ... build line from hub source ...
    return line if line and line.strip() else FALLBACK
except Exception:
    return FALLBACK
```

This satisfies Requirement 4: never raise, never empty, always calm. Logging, if any, uses short non-personal reason strings only (no URLs with query secrets, no personal data).

## Correctness Properties

Property 1: Never raise, never empty. Every tool returns a non-empty, non-whitespace string on every path, including any exception (Requirement 4.1, 4.2).

**Validates: Requirements 4.1, 4.2**

Property 2: Same line as the Hub. The spoken line comes from the Hub source's `fetch_line`, not a re-implementation, so a given input produces the same spoken line in both places.

**Validates: Requirements 1.2, 2.2, 3.2**

Property 3: Same alert for warning and source. The scam tool's `Source:` line always belongs to the same ISO-week alert as the spoken warning.

**Validates: Requirements 2.3**

Property 4: Calm wording. Tool and fallback lines contain no alarming words (never "emergency", never "danger"), per `safety.md`.

**Validates: Requirements 4.3**

## Testing strategy

One unit test file per server under `tests/`, network faked (monkeypatch the Hub source's `fetch_line` and, for weather, the high-temperature read). Each file has two tests: the normal line and the fallback line. The tool functions are imported and called directly (no live stdio session needed).

- **weather**: normal with high >= 33 includes the stay-cool sentence; `fetch_line -> None` gives the fallback.
- **scam**: normal returns warning + `Source: ` line from the same alert; missing/unavailable file gives the fallback with no `Source:` line.
- **news**: normal shortens a long HTML title to first sentence, <= 25 words; no URL / `fetch_line -> None` gives the fallback.

The full suite (`pytest` at the repo root, plus the existing `hub/tests` and `tests`) must still pass.
