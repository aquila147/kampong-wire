---
inclusion: always
---

# Structure

```
kampong-wire/
  .kiro/              steering, specs and hooks (always committed, never gitignored)
  radio/              the kiosk web app on Ah Ma's old phone
  dashboard/          the family web dashboard
  bot/                the Telegram bot
  core/               shared safety logic: routine window, missed vs offline, the ladder
  mcp/
    sg-weather/
    scam-alerts/
    trusted-news/
  tests/              property-based and integration tests
  KIRO_USAGE.md       counts of specs, hooks, tests and MCP tools, for the write-up
```

The Crew App ("Kampong Wire Station") lives in its own public repository, `kampong-wire-station`, so it can be entered for the Best Kiro Crew App prize. It calls into `core/` for the safety logic.

Keep each folder independent: one folder per spec where possible.
