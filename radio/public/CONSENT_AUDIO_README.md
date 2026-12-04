# Consent audio (placeholders)

`consent-cantonese.m4a`, `consent-mandarin.m4a`, `consent-hokkien.m4a` and
`consent-teochew.m4a` are **silent placeholders**. They exist only so the
`ConsentScreen` component (which loads `/consent-${language}.m4a` on mount) has
a file to reference during development.

They are not real audio: they carry a minimal MP4/M4A container header but no
audio stream, so most players treat them as empty. `ConsentScreen` already
tolerates playback failure, so a missing or non-playable file never blocks the
screen.

**To do:** replace each file with real consent narration in the corresponding
language (Cantonese, Mandarin, Hokkien, Teochew), spoken slowly and warmly per
the elder-UX rules, explaining what the radio does and asking Ah Ma to tap to
agree. Encode as M4A/AAC, e.g.:

```
ffmpeg -i narration.wav -c:a aac consent-cantonese.m4a
```
