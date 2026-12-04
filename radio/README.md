# Kampong Wire Radio

The radio that keeps watch.

## Overview

The radio is a tiny, offline-first web app (PWA) that turns an old phone or
tablet into a one-button "radio" for a senior (Ah Ma). Each morning it plays a
short programme in her language; a single tap is her daily check-in. It runs
locked to one screen, works without a network connection, and needs no reading.
It is not a medical device and makes no claims about detecting falls, illness or
emergencies.

## Setup / commands

```sh
npm install     # install dependencies
npm run dev     # dev server on http://localhost:5173, with a built-in mock API
npm test        # run the test suite (Vitest + fast-check)
npm run build   # type-check and produce a production build in dist/
```

`npm run build` also bundles the service worker to `dist/serviceWorker.js` so
the installed app can cache its shell and audio for offline use. Use
`npm run preview` to serve the production build locally.

## Configuration

Config is resolved by `src/services/configService.ts` with a three-tier
fallback, in order:

1. **Environment variables** (Vite `VITE_*`), baked in at build time.
2. **Runtime `public/config.json`**, read at startup when no env var is set.
3. **Development defaults** (`http://localhost:5173`, Cantonese).

A device ID is generated and persisted in `localStorage` when none is provided,
so the same device keeps a stable ID across restarts.

### Environment variables (`.env.example`)

| Variable            | Purpose                                               |
| ------------------- | ----------------------------------------------------- |
| `VITE_BACKEND_URL`  | Base URL of the backend API. Its presence selects tier 1. |
| `VITE_AUTH_TOKEN`   | Bearer token sent with API calls. Optional.           |
| `VITE_DEVICE_ID`    | Fixed device ID. Optional; auto-generated if omitted. |
| `VITE_LANGUAGE`     | Programme language (`cantonese`, `mandarin`, ...). Defaults to `cantonese`. |

### Runtime config file (`public/config.json.example`)

```json
{
  "backendUrl": "https://your-backend.example.com",
  "authToken": "your-auth-token",
  "deviceId": "device-001",
  "language": "cantonese"
}
```

Copy it to `public/config.json` on the device to configure a deployed kiosk.
Missing keys fall back to the dev defaults (`deviceId` is auto-generated).

Secrets come from environment variables only and are never committed (see the
project's privacy and tech rules). Both `.env` and `public/config.json` are
gitignored.

## Runtime config vs build-time

Environment variables are baked into the bundle **at build time**, so changing
them requires a rebuild. `public/config.json` is read **at runtime**, which lets
a deployed kiosk be pointed at a different backend, token, device ID or language
by editing one file, with no rebuild.

## Kiosk mode setup

Keep the device plugged in and locked to the single app screen.

- **Android:** open the app in Chrome, install it to the home screen ("Add to
  Home screen" / "Install app"), launch it, then turn on App Pinning (Screen
  Pinning) in Settings and pin the app.
- **iOS:** open the app in Safari, Share → "Add to Home Screen", launch it, then
  enable Guided Access (Settings → Accessibility) and start it with a triple
  click to lock the device to the app.

## Mock server for local development

The Vite dev server includes a mock API so the app runs without a real backend
(see the `mockApiPlugin` in `vite.config.ts`):

- `GET /api/programme` → serves `public/mock-programme.json` (falls back to an
  inline programme if the file is missing).
- `POST /api/checkin`, `POST /api/heartbeat`, `POST /api/talkback` → return
  `{ "success": true }`.
- Any other `/api/*` request → `404` JSON.

`public/mock-audio.m4a` is the sample programme audio the mock programme points
to.

## Placeholder assets

`public/mock-audio.m4a` and the `public/consent-*.m4a` files are **silent
placeholders** with no real audio stream. Replace them with real narration
before use. See `public/CONSENT_AUDIO_README.md` for details and encoding
instructions.

## PWA / offline

The app is installable via `public/manifest.json`. The service worker
(`src/serviceWorker.ts`, registered by `src/main.tsx`) caches the app shell on
install and serves audio **cache-first** and API calls **network-first**, so a
previously played programme keeps working offline. Check-ins and heartbeats made
while offline are queued in `localStorage` and flushed to the backend when
connectivity returns.
