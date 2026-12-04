"""Tests for the Kampong Wire Hub (pytest + Hypothesis).

Tests are hermetic: a fake UTC clock, a temporary SQLite database, and fake
AWS / ffmpeg / HTTP / Telegram boundaries. No network access, no real secrets.
"""
