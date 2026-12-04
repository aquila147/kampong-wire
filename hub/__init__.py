"""Kampong Wire Hub.

A single small FastAPI process that serves one senior: the radio HTTP API,
the Telegram bot, the daily programme Producer, and the scheduled watcher jobs,
all inside one asyncio event loop. Durable state lives in local SQLite; audio
lives on disk and is served at /media.

Run from the repository root with:

    uvicorn hub.app:app
"""
