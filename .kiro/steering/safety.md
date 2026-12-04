---
inclusion: always
---

# Safety rules

These rules are the product's promise. Each one has a property-based test in `tests/`.

## Definitions

- **Check-in:** Ah Ma taps the radio or sends a talk-back message.
- **Heartbeat:** the radio reports it is online every 5 minutes.
- **Her window:** the time range in which she usually checks in. Learned from the median time-of-day of the first check-in of each of the most recent days, up to 7 days. Until there are 3 days of check-ins, use the time family set. The window always stays between 05:00 and 12:00 SGT, with a half-width of 90 minutes around the centre.

## Rules

1. **Missed is not offline.** If there is no heartbeat for 30 minutes, send "radio offline" to family only — once per offline episode. Never send a missed check-in alert because of a missing heartbeat alone, before the end of her window.
2. **Missed check-in (radio online).** If the radio is online and there is no check-in by the end of her window, start the ladder.
3. **Missed check-in (radio offline).** If the radio is offline and there is no check-in by the end of her window, start the ladder. This applies at the same threshold as the online path, ensuring she is never forgotten even when the radio loses its connection.
4. **The ladder.** Family first. If no family member acknowledges within 30 minutes, the neighbour. If no one acknowledges within another 30 minutes, the care contact. Never skip a level. Never advance more than one level per evaluation.
5. **Stop immediately** when anyone acknowledges or Ah Ma checks in. Tell everyone who was alerted that it is resolved. The ladder does not restart on the same day after it has been resolved.
6. **Never forgotten.** No senior goes longer than the end of her window plus 70 minutes without either a check-in or an alert reaching the care contact. This applies whether the radio is online or offline.
7. **Paused means paused.** When family pauses check-ins (holiday, hospital), no alerts are sent until they resume.
8. **Family-only.** The radio plays only messages from people on her family list. Anything else is dropped and never played.
9. **Family first in the programme.** If there is a family message, the programme always starts with it.
10. **Check before speaking.** The Safety Reviewer approves every translation and every news headline before it is voiced.

## Wording

Alerts say "please check on her", never "emergency" or "she is in danger". The product does not diagnose anything.
