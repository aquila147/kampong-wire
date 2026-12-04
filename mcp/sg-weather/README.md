# sg-weather

A tiny MCP server that reports today's Singapore weather as one warm spoken line.

## Tool

`get_today_weather() -> str`

Returns one short, plain-English line ready for the Producer to translate. When
today's forecast high is `>= 33C`, it appends a stay-cool reminder:
`Please stay cool and drink plenty of water.`

## Run it

From the repo root:

```
python mcp/sg-weather/server.py
```

It runs on stdio using the official Python MCP SDK (FastMCP).

## Fallback

When the weather source is unavailable, the tool returns this calm line:

```
The weather report is not ready today.
```

## Notes

It reuses `hub/weather.py` (the authoritative Hub line from `weather.fetch_line`),
so the Hub and this server always produce the same weather line. The only extra
read is one guarded lookup of the forecast high for the stay-cool reminder.
