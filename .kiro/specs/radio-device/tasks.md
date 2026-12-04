# Implementation Plan: Radio Device PWA

## Overview

This plan builds the radio device as a TypeScript + React Progressive Web Application with offline-first architecture, automatic programme scheduling, voice recording, and a full-screen tap/hold interface. The implementation follows component-based architecture with dedicated services for audio, backend communication, caching, scheduling, and time zone handling.

## Tasks

- [x] 1. Set up project structure and development environment
  - Create `radio/` directory with Vite + React + TypeScript template
  - Configure TypeScript with strict mode and React JSX
  - Set up Vitest for unit testing and fast-check for property testing
  - Create directory structure: `src/components/`, `src/services/`, `src/hooks/`, `src/types/`
  - Install dependencies: React, Vite, TypeScript, Vitest, fast-check
  - Create `.env.example` with placeholder environment variables
  - Add `public/config.json.example` with example runtime configuration
  - Configure .gitignore to exclude `.env` and `public/config.json`
  - _Requirements: 1.1, 7.5, 7.6, 12.1, 12.2, 12.3, 12.4, 12.5, 13.1, 13.2_

- [x] 2. Implement core type definitions
  - Create `src/types/index.ts` with all TypeScript interfaces
  - Define `Programme`, `CheckIn`, `Heartbeat`, `TalkBack`, `ConsentState`, `QueueItem`, `AppConfig` interfaces
  - Export all types for use across the application
  - _Requirements: 2.2, 3.3, 5.4, 7.1, 7.2, 7.3, 7.4, 11.1, 11.4_

- [x] 3. Implement time zone service
  - [x] 3.1 Create `src/services/timeService.ts` with UTC/SGT conversion functions
    - Implement `utcToSgt(utcDate: Date): Date`
    - Implement `sgtToUtc(sgtDate: Date): Date`
    - Implement `parseScheduledTime(timeStr: string): Date` for parsing SGT schedule strings
    - Implement `formatTimestampForDisplay(utcTimestamp: string): string` for displaying times in SGT
    - Implement `getCurrentUtcTimestamp(): string` for generating UTC timestamps
    - _Requirements: 2.3, 2.4, 11.1, 11.2, 11.3, 11.4_
  
  - [ ]* 3.2 Write property tests for time zone service
    - **Property 6: Time Zone Consistency**
    - **Validates: Requirements 2.3, 2.4, 11.1, 11.2, 11.3, 11.4**
    - Test that UTC timestamps convert to SGT with +8 hour offset
    - Test that SGT timestamps convert back to UTC correctly (round-trip)
    - Test that scheduled time parsing handles SGT format correctly
    - Test that all stored timestamps are in UTC format

- [x] 4. Implement configuration service
  - [x] 4.1 Create `src/services/configService.ts` for loading runtime configuration
    - Implement `loadConfig(): Promise<AppConfig>` with three-tier fallback
    - Try environment variables first (VITE_BACKEND_URL, VITE_AUTH_TOKEN, VITE_DEVICE_ID, VITE_LANGUAGE)
    - Fall back to `public/config.json` if environment variables not available
    - Use development defaults as final fallback
    - Implement `generateDeviceId(): string` with localStorage persistence
    - _Requirements: 7.5, 7.6, 12.1, 12.2_
  
  - [ ]* 4.2 Write property tests for configuration service
    - **Property 15: Configuration Source Fallback**
    - **Validates: Requirements 7.5, 7.6, 12.2**
    - Test that environment variables take precedence over config.json
    - Test that config.json is used when environment variables are unavailable
    - Test that development defaults are used when both sources fail
    - Test that device ID is generated and persisted in localStorage

- [x] 5. Implement audio service
  - [x] 5.1 Create `src/services/audioService.ts` with playback and recording functions
    - Implement `playProgramme(url: string): Promise<void>` using Audio API
    - Implement `playBeep(type: 'start' | 'end'): Promise<void>` using Web Audio API
    - Implement `startRecording(): Promise<MediaRecorder>` with M4A/AAC format
    - Implement `stopRecording(recorder: MediaRecorder): Promise<Blob>` with cleanup
    - Implement `estimateDuration(blob: Blob): number` for duration calculation
    - _Requirements: 1.5, 1.7, 5.1, 5.3, 5.4, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 13.4_
  
  - [ ]* 5.2 Write property tests for audio service
    - **Property 3: Recording Mode Audio Boundaries**
    - **Validates: Requirements 1.5, 1.7, 5.2**
    - Test that recording mode always starts with a beep
    - Test that recording mode always ends with a beep
    - **Property 4: Recording Minimum Duration Filter**
    - **Validates: Requirements 5.8**
    - Test that recordings <200ms are discarded
    - Test that recordings ≥200ms are processed and sent
    - **Property 13: Audio Format Consistency**
    - **Validates: Requirements 5.4, 10.2**
    - Test that all recorded audio is in M4A/AAC format

- [x] 6. Implement backend service
  - [x] 6.1 Create `src/services/backendService.ts` as HTTP client
    - Implement BackendService class with constructor accepting AppConfig
    - Implement `getProgramme(): Promise<Programme>` for GET /api/programme
    - Implement `sendCheckIn(checkIn: CheckIn): Promise<void>` for POST /api/checkin
    - Implement `sendHeartbeat(heartbeat: Heartbeat): Promise<void>` for POST /api/heartbeat
    - Implement `sendTalkBack(talkBack: TalkBack): Promise<void>` for POST /api/talkback with multipart/form-data
    - Add authentication header support via `getHeaders()` private method
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.7, 12.1, 12.3_
  
  - [ ]* 6.2 Write property tests for backend service
    - **Property 14: Backend Request Authentication**
    - **Validates: Requirements 7.7**
    - Test that all requests include authentication headers when credentials are configured
    - Test that requests work without authentication when credentials are not configured

- [x] 7. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 8. Implement cache service and offline queue
  - [x] 8.1 Create `src/services/cacheService.ts` for programme caching
    - Implement `cacheProgramme(programme: Programme): Promise<void>` using localStorage
    - Implement `getCachedProgramme(): Promise<Programme | null>` for cache retrieval
    - Implement `enqueueEvent(item: QueueItem): void` for adding to offline queue
    - Implement `flushQueue(): Promise<void>` for transmitting queued events
    - Store offline queue in localStorage with key `offline-queue`
    - _Requirements: 3.4, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 5.6, 5.7, 13.5_
  
  - [ ]* 8.2 Write property tests for cache service
    - **Property 10: Programme Cache Persistence**
    - **Validates: Requirements 4.1, 4.2**
    - Test that programmes are stored with both audio metadata and URL
    - Test that cached programmes can be retrieved after storage
    - **Property 11: Offline Queue Preservation**
    - **Validates: Requirements 3.4, 4.4, 5.6**
    - Test that check-ins are queued when offline
    - Test that heartbeats are queued when offline
    - Test that talk-back recordings are queued when offline
    - Test that queue persists across app restarts
    - **Property 12: Queue Flush on Reconnection**
    - **Validates: Requirements 4.5, 4.6, 5.7**
    - Test that queued events are transmitted when connectivity is restored
    - Test that successfully transmitted events are removed from the queue

- [x] 9. Implement scheduler service
  - [x] 9.1 Create `src/services/schedulerService.ts` for automatic programme playback
    - Implement `scheduleNextPlayback(programme: Programme, onPlay: () => void): () => void`
    - Parse scheduled time from programme metadata (SGT format)
    - Convert scheduled time to UTC for setTimeout
    - Return cleanup function to cancel scheduled playback
    - _Requirements: 2.1, 2.2, 2.3, 2.5_
  
  - [x] 9.2 Write property tests for scheduler service
    - **Property 5: Scheduled Playback Triggers Automatically**
    - **Validates: Requirements 2.1, 2.2**
    - Test that playback is triggered at the scheduled time
    - Test that scheduled time is interpreted as SGT (UTC+8)

- [x] 10. Implement custom hooks
  - [x] 10.1 Create `src/hooks/useButtonState.ts` for button state machine
    - Implement state machine with states: 'idle', 'playing', 'recording'
    - Implement `handleTouchStart()` to start hold timer
    - Implement `handleTouchEnd()` to distinguish tap vs hold
    - Implement `handleTouchCancel()` to handle interrupted gestures
    - Tap (<500ms hold) triggers check-in and replay
    - Hold (≥500ms) triggers recording mode with beeps
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 5.1, 5.2, 5.3_
  
  - [x] 10.2 Write property tests for button state machine
    - **Property 1: Tap Triggers Check-In**
    - **Validates: Requirements 1.2, 1.3**
    - Test that tap (<500ms) triggers both check-in and replay
    - **Property 2: Hold Duration Determines Recording Mode**
    - **Validates: Requirements 1.4, 5.1**
    - Test that hold ≥500ms activates recording mode
    - Test that hold <500ms is treated as a tap
  
  - [x] 10.3 Create `src/hooks/useScheduler.ts` for scheduled programme playback
    - Implement useScheduler hook that accepts Programme and plays automatically
    - Use schedulerService for scheduling logic
    - Use audioService for playback
    - Return cleanup function
    - _Requirements: 2.1, 2.2, 2.5_
  
  - [x] 10.4 Create `src/hooks/useHeartbeat.ts` for periodic heartbeat transmission
    - Implement 5-minute interval timer using setInterval
    - Call backendService.sendHeartbeat() on each interval
    - Queue heartbeat if offline (using cacheService)
    - Return cleanup function to clear interval
    - _Requirements: 3.1, 3.2, 3.3, 3.4_
  
  - [ ]* 10.5 Write property tests for heartbeat hook
    - **Property 8: Heartbeat Periodicity**
    - **Validates: Requirements 3.1, 3.2**
    - Test that heartbeats are sent every 5 minutes
    - Test that failed heartbeats are retried at the next interval
    - **Property 9: Heartbeat Payload Completeness**
    - **Validates: Requirements 3.3**
    - Test that heartbeat payloads include UTC timestamp and device ID
  
  - [x] 10.6 Create `src/hooks/useOfflineQueue.ts` for offline queue management
    - Implement useOfflineQueue hook that manages localStorage queue
    - Listen for online/offline events via window.addEventListener
    - Load queue from localStorage on mount
    - Save queue to localStorage when it changes
    - Flush queue automatically when connectivity is restored
    - Return `enqueue()` function, `isOnline` boolean, and `queueSize` number
    - _Requirements: 3.4, 4.4, 4.5, 4.6, 5.6, 5.7_

- [x] 11. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 12. Implement React components
  - [x] 12.1 Create `src/components/ConsentScreen.tsx` for first-run consent
    - Accept props: `language`, `onConsent: () => void`
    - Display full-screen button with no required text
    - Play audio explanation on mount using audioService
    - On button tap, record consent timestamp to localStorage
    - Call onConsent callback to transition to main interface
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.8_
  
  - [ ]* 12.2 Write property tests for consent screen
    - **Property 16: Consent Persistence**
    - **Validates: Requirements 6.6, 6.7**
    - Test that consent flag is stored in localStorage
    - Test that consent screen is not displayed again after consent is granted
    - **Property 17: Consent Triggers Transition**
    - **Validates: Requirements 6.4, 6.5**
    - Test that consent records timestamp
    - Test that consent triggers transition to main radio interface
  
  - [x] 12.3 Create `src/components/VisualFeedback.tsx` for state indicators
    - Accept props: `state: 'idle' | 'playing' | 'recording' | 'complete'`
    - Display appropriate visual feedback for each state
    - Idle: subtle pulse animation
    - Playing: animated waveform or equalizer bars
    - Recording: red pulsing circle
    - Complete: brief checkmark animation (1 second, then fade)
    - Use high contrast colors and large indicators (minimum 100px)
    - _Requirements: 5.2, 10.5, 10.6_
  
  - [ ]* 12.4 Write property tests for visual feedback
    - **Property 20: Visual Feedback Reflects State**
    - **Validates: Requirements 5.2, 10.5, 10.6**
    - Test that each application state displays the correct visual indicator
    - Test that state transitions update the visual feedback
  
  - [x] 12.5 Create `src/components/RadioButton.tsx` for main tap/hold button
    - Accept props: `onTap`, `onHoldStart`, `onHoldEnd`
    - Use useButtonState hook for state machine logic
    - Render full-screen button with touch handlers
    - Apply CSS: `width: 100vw; height: 100vh; touch-action: none;`
    - Use touchstart, touchend, touchcancel events (no mouse events)
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9_
  
  - [ ]* 12.6 Write integration tests for RadioButton
    - Test that tap triggers check-in and replay
    - Test that hold activates recording mode
    - Test that touch cancel is handled gracefully
  
  - [x] 12.7 Create `src/App.tsx` as root component
    - Load configuration via configService on mount
    - Check consent state from localStorage
    - Display ConsentScreen if consent not granted
    - Display RadioButton and VisualFeedback after consent
    - Initialize backend service, scheduler, heartbeat hooks
    - Manage programme state and automatic playback
    - _Requirements: 6.1, 6.6, 6.7, 7.5, 7.6_
  
  - [ ]* 12.8 Write property tests for App component
    - **Property 18: Playback State Transition**
    - **Validates: Requirements 2.5**
    - Test that application returns to idle after playback completes
    - **Property 19: Playback Error Handling**
    - **Validates: Requirements 10.4**
    - Test that playback errors are logged and displayed visually
  
  - [x] 12.9 Create `src/main.tsx` as React entry point
    - Import and render App component
    - Register service worker
    - _Requirements: 4.7, 9.2_

- [x] 13. Implement service worker for offline caching
  - [x] 13.1 Create `src/serviceWorker.ts` with cache-first and network-first strategies
    - Implement install event to cache static assets
    - Implement fetch event with cache-first strategy for audio files (.m4a, .aac)
    - Implement fetch event with network-first strategy for API calls (/api/*)
    - Implement fetch event with network-first strategy for all other resources
    - Cache programme audio files when retrieved
    - _Requirements: 2.6, 4.1, 4.2, 4.3, 4.7, 9.2_
  
  - [ ]* 13.2 Write property tests for service worker
    - **Property 7: Offline Programme Fallback**
    - **Validates: Requirements 2.6, 4.3**
    - Test that cached programme plays when backend is unreachable
    - Test that most recent programme is always cached

- [x] 14. Configure PWA manifest and assets
  - [x] 14.1 Create `public/manifest.json` for PWA installation
    - Set name: "Kampong Wire Radio"
    - Set short_name: "Radio"
    - Set display: "standalone"
    - Set orientation: "portrait"
    - Configure icons for home screen (192x192, 512x512)
    - _Requirements: 4.7, 4.8, 9.1, 9.3_
  
  - [x] 14.2 Add PWA icons to `public/` directory
    - Create icon-192.png and icon-512.png
    - Use simple radio wave or speaker icon design
    - _Requirements: 9.1_

- [x] 15. Set up development mock server
  - [x] 15.1 Configure `vite.config.ts` with dev server proxy
    - Configure proxy for /api/* requests
    - Accept POST requests and return success responses
    - Mock GET /api/programme to return static JSON
    - _Requirements: 8.1, 8.2, 8.3, 8.4_
  
  - [x] 15.2 Create mock data files in `public/` directory
    - Create `public/mock-programme.json` with sample programme metadata
    - Create `public/mock-audio.m4a` as sample audio file (can be silent or simple tone)
    - _Requirements: 8.3, 8.5_

- [x] 16. Create consent audio files
  - Create placeholder audio files in `public/` directory
  - Create `consent-cantonese.m4a`
  - Create `consent-mandarin.m4a`
  - Create `consent-hokkien.m4a`
  - Create `consent-teochew.m4a`
  - For now, use silent audio or simple tone; real consent audio will be recorded separately
  - _Requirements: 6.2_

- [x] 17. Final checkpoint - Ensure all tests pass and app runs
  - Run all unit tests with Vitest
  - Run all property tests with fast-check
  - Start development server and verify PWA installs correctly
  - Test offline functionality by disconnecting network
  - Test scheduled playback by setting near-future time in mock data
  - Test tap and hold gestures on touch device or touch emulation
  - Ensure all tests pass, ask the user if questions arise.

- [x] 18. Create documentation
  - Create `radio/README.md` with setup instructions
  - Document environment variables in `.env.example`
  - Document runtime configuration format in `public/config.json.example`
  - Document kiosk mode setup for Android and iOS
  - Document mock server usage for local development
  - _Requirements: 7.6, 8.1, 9.4, 9.5_

## Notes

- Tasks marked with `*` are optional property-based tests. Tasks 9.2 and 10.2 are required because they guard safety rules.
- The implementation follows offline-first architecture with automatic queue management
- All timestamps are stored in UTC and converted to SGT (UTC+8) for display and scheduling
- The service worker provides cache-first strategy for audio and network-first for API calls
- Mock server is configured via Vite proxy for seamless local development
- PWA installation enables kiosk mode on both Android (App Pinning) and iOS (Guided Access)
- Component architecture keeps UI concerns separate from service logic
- Property-based tests validate universal correctness properties across all executions
- The button state machine ensures consistent tap vs hold behavior
- Offline queue automatically flushes when connectivity is restored

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2"] },
    { "id": 2, "tasks": ["3.1", "4.1"] },
    { "id": 3, "tasks": ["3.2", "4.2"] },
    { "id": 4, "tasks": ["5.1", "6.1"] },
    { "id": 5, "tasks": ["5.2", "6.2"] },
    { "id": 6, "tasks": ["7"] },
    { "id": 7, "tasks": ["8.1", "9.1"] },
    { "id": 8, "tasks": ["8.2", "9.2"] },
    { "id": 9, "tasks": ["10.1", "10.3", "10.4", "10.6"] },
    { "id": 10, "tasks": ["10.2", "10.5"] },
    { "id": 11, "tasks": ["11"] },
    { "id": 12, "tasks": ["12.1", "12.3", "12.5"] },
    { "id": 13, "tasks": ["12.2", "12.4", "12.6"] },
    { "id": 14, "tasks": ["12.7"] },
    { "id": 15, "tasks": ["12.8"] },
    { "id": 16, "tasks": ["12.9", "13.1"] },
    { "id": 17, "tasks": ["13.2"] },
    { "id": 18, "tasks": ["14.1", "15.1"] },
    { "id": 19, "tasks": ["14.2", "15.2", "16"] },
    { "id": 20, "tasks": ["17"] },
    { "id": 21, "tasks": ["18"] }
  ]
}
```
