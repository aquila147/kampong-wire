---
inclusion: always
---

# Privacy rules

**The radio knows only when she turned it on, and only her family can see that.**

## What we keep

| Data | Kept for | Who can see it |
| --- | --- | --- |
| Check-in times | 30 days | Family and people on her ladder |
| Talk-back voice messages | Delivered, then deleted from our server after 7 days | Family chat only |
| Family messages | Until played, then 7 days | Family |
| Heartbeats | 7 days | Family |

## What we never collect

- Location
- Camera
- Microphone audio outside talk-back (the microphone is only on while she holds the button)
- Anything about her health

## Rules for all code

1. **Consent first.** Ah Ma hears what the radio does in her language and agrees at setup. Every family member, neighbour and care contact agrees before being added.
2. **Never log personal data.** No names, phone numbers, Telegram IDs or audio in logs. Use internal IDs.
3. **Delete on schedule.** A daily job deletes data past its retention period.
4. **Family-only access.** Every API checks that the caller is on her family list or ladder.
5. **No secrets in code.** Tokens and keys come from environment variables.

## How we describe it

The design follows the main ideas of Singapore's data protection law (PDPA): consent, collecting only what is needed, and keeping it only as long as needed. Never claim formal PDPA compliance or certification.
