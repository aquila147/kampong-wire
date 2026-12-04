# scam-alerts

A tiny MCP server that shares this week's scam warning plus an official source.

## Tool

`get_weekly_scam_alert() -> str`

Returns one short, plain-English warning ready for the Producer to translate.
When this week's alert has a source, a separate line follows:

```
Source: <url>
```

The `Source:` line is for the Station to show, not to speak. It is omitted when
there is no source URL.

## Run it

From the repo root:

```
python mcp/scam-alerts/server.py
```

It runs on stdio using the official Python MCP SDK (FastMCP).

## Fallback

When there is no warning to share, the tool returns this calm line (no `Source:`):

```
There is no scam warning to share today.
```

## Notes

It reuses `hub/scam.py` (the authoritative Hub line from `scam.fetch_line`), and
re-selects the same ISO-week alert from the same `alerts.json`, so the Hub and
this server always agree on which alert is this week's.
