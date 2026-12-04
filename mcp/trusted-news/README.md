# trusted-news

A tiny MCP server that shares one short trusted headline as a spoken line.

## Tool

`get_headline() -> str`

Returns one short, plain-English headline ready for the Producer to translate.
It shortens the title with plain rules only (no AI call): strips HTML, keeps the
first sentence, and caps the result at 25 words.

## Run it

From the repo root:

```
python mcp/trusted-news/server.py
```

It runs on stdio using the official Python MCP SDK (FastMCP). The feed URL comes
from the `NEWS_RSS_URL` environment variable.

## Fallback

When there is no feed URL, no headline, or anything goes wrong, the tool returns
this calm line:

```
There is no news to share today.
```

## Notes

It reuses `hub/news.py` (the authoritative Hub line from `news.fetch_line`), so
the Hub and this server always produce the same headline.
