# Spec prompts for Kiro

Paste each prompt into Kiro chat in **Spec** mode (not Vibe), one spec at a time, in this order. The steering docs in `.kiro/steering/` give Kiro the background, so the prompts stay short.

**To save credits:** read each document Kiro writes (requirements, then design, then tasks) and approve it in one go if it's mostly right. Fix small things by hand in the file instead of asking Kiro to regenerate.

---

## 1. watcher-escalation (do this first: pure logic, cheap, and it's the safety promise)

```
Create a spec called "watcher-escalation" for the core/ folder.

It is the safety logic from safety.md, as pure functions with no I/O, so it can be tested in isolation:
- learn_window(checkins, family_default_time) -> her check-in window, following the rules in safety.md
- evaluate(state, now) -> what should happen now: nothing, "radio offline" to family, start the ladder, escalate to the next level, or resolve
- The ladder: family, then neighbour after 30 minutes, then care contact after another 30 minutes; stops on acknowledgement or check-in
- Pausing: no alerts while paused

Requirements must be in EARS format. The design must list each rule in safety.md as a correctness property, and the tasks must include a property-based test (Hypothesis) for every one of these properties:
1. Never forgotten: no senior goes longer than the end of her window plus 60 minutes without a check-in or an alert reaching the care contact
2. Offline is not missing: a missing heartbeat alone never starts the ladder
3. The ladder never skips a level and stops as soon as anyone acknowledges or she checks in
4. The learned window always stays between 05:00 and 12:00 SGT
5. Paused means no alerts
```

## 2. radio-device

```
Create a spec called "radio-device" for the radio/ folder: the kiosk web app on Ah Ma's old phone, following elder-ux.md.

- One full-screen button. Tap = check-in and replay the latest programme. Hold = record a voice reply (beep before and after), release to send
- Plays the morning programme automatically at the scheduled time
- Sends a heartbeat every 5 minutes
- Caches the latest programme so it plays offline
- Installable to the home screen; works in Android App pinning and iPhone Guided Access
- First run: a spoken consent step in her language, one tap to agree
- No login, no menus, no reading required
```

## 3. family-channel

```
Create a spec called "family-channel" for the bot/ and dashboard/ folders.

- Telegram bot: family members send text or voice messages for Ah Ma; only people on her family list are accepted
- The bot delivers her talk-back voice messages, the daily "checked in at" status, "radio offline" notices and ladder alerts, each with an "I'm checking on her" acknowledge button
- Family can pause and resume check-ins with one command
- Dashboard: check-in history, her learned window, talk-back messages, the family list and the ladder
- Follow privacy.md: consent before anyone is added, no personal data in logs
```

## 4. station-programme (in the separate kampong-wire-station repo)

```
Create a spec called "station-programme" for a Kiro Crew App called "Kampong Wire Station".

Four agents:
- Producer: each morning before her window, builds the programme: family message first (always, if there is one), then weather, the scam alert of the week, one trusted headline
- Translator: turns text into her language and voices it with Amazon Polly (Cantonese or Mandarin); uses family voice clips for other dialects
- Safety Reviewer: approves every translation and headline before it is voiced; drops anything not from the family list
- Watcher: every 5 minutes, calls the watcher-escalation logic in core/ and sends what it decides

Use Crew memory to remember her preferences (which grandchild goes first, which segments she replays). Include a property-based test that the programme always starts with the family message when one exists.
```

## 5. mcp-servers

```
Create a spec called "mcp-servers" for three small MCP servers in mcp/:
- sg-weather: today's forecast and heat warnings from Singapore's official open data
- scam-alerts: this week's scam warning, from an official source if one exists, otherwise a curated JSON list
- trusted-news: one headline from a single trusted source
Each returns short plain text ready for the Producer to translate.
```

## 6. consent-privacy

```
Create a spec called "consent-privacy" covering privacy.md: the consent flow for Ah Ma and for each family member, neighbour and care contact; access checks on every API; and a daily job that deletes data past its retention period.
```

---

**With only free credits,** get spec 1 fully done (requirements, design, tasks and the property tests). That's the heart of the product and strong evidence for the Kiro score. Build specs 2 to 6 once you have more credits.
