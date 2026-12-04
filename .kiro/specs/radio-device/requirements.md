# Requirements Document

## Introduction

The Radio Device is a kiosk-style Progressive Web Application (PWA) that transforms an old phone or tablet into a single-purpose radio for seniors. It provides a one-action interface for daily check-ins, automatic programme playback, voice messaging, and offline operation. The device must be accessible to users who cannot or will not read, have poor eyesight, or have never used a smartphone. All interaction is through audio and simple touch gestures.

## Glossary

- **Radio_Device**: The PWA application running in kiosk mode on a phone or tablet
- **Programme**: A pre-recorded audio file containing family messages, weather, scam alerts, and news
- **Check-in**: A tap event that signals the user is present and triggers programme replay
- **Talk-back**: A voice message recorded by the user and sent to family
- **Heartbeat**: A periodic signal sent to the backend indicating the device is online
- **Backend_Service**: The HTTP API that provides programme content and receives check-ins, heartbeats, and talk-back audio
- **Scheduled_Time**: The time-of-day at which the programme should automatically play, expressed in SGT (UTC+8)
- **Consent_Screen**: The initial setup screen that explains the device's behaviour in the user's language
- **Offline_Cache**: Local storage containing the most recent programme for playback when network is unavailable
- **Mock_Server**: The development-time HTTP endpoint provided by Vite dev proxy and static JSON files
- **Config_Endpoint**: The source of runtime configuration, either environment variable or public/config.json

## Requirements

### Requirement 1: One-Action Interface

**User Story:** As Ah Ma, I want to interact with the radio using only simple touch gestures, so that I can use it without reading, navigating menus, or understanding apps.

#### Acceptance Criteria

1. THE Radio_Device SHALL present a full-screen button that occupies the entire viewport
2. WHEN the user taps the full-screen button, THE Radio_Device SHALL record a check-in event
3. WHEN the user taps the full-screen button, THE Radio_Device SHALL replay the latest programme audio
4. WHEN the user holds the full-screen button for more than 500 milliseconds, THE Radio_Device SHALL enter recording mode
5. WHEN recording mode begins, THE Radio_Device SHALL play a short beep sound
6. WHILE in recording mode, THE Radio_Device SHALL capture audio from the device microphone
7. WHEN the user releases the full-screen button after holding, THE Radio_Device SHALL play a short beep sound
8. WHEN the user releases the full-screen button after holding, THE Radio_Device SHALL send the recorded audio as a talk-back message
9. THE Radio_Device SHALL display no menus, navigation controls, or interactive elements other than the full-screen button

### Requirement 2: Automatic Programme Playback

**User Story:** As Ah Ma, I want the radio to play the morning programme automatically at my usual time, so that I hear it without needing to remember to turn it on.

#### Acceptance Criteria

1. WHEN the Scheduled_Time arrives, THE Radio_Device SHALL automatically play the latest programme audio
2. THE Radio_Device SHALL read the Scheduled_Time from the programme metadata provided by the Backend_Service
3. THE Radio_Device SHALL interpret all Scheduled_Time values as SGT (UTC+8) for display and scheduling
4. THE Radio_Device SHALL store all timestamps internally in UTC
5. WHEN the programme playback completes, THE Radio_Device SHALL return to the idle state
6. WHEN the device is offline at Scheduled_Time, THE Radio_Device SHALL play the cached programme audio

### Requirement 3: Heartbeat Transmission

**User Story:** As the monitoring system, I want to receive regular heartbeat signals from the radio, so that I can distinguish between "device offline" and "user has not checked in."

#### Acceptance Criteria

1. THE Radio_Device SHALL send a heartbeat signal to the Backend_Service every 5 minutes
2. WHEN a heartbeat transmission fails, THE Radio_Device SHALL retry the transmission at the next 5-minute interval
3. THE Radio_Device SHALL include the device timestamp in each heartbeat payload
4. WHEN the device is offline, THE Radio_Device SHALL queue heartbeat attempts until connectivity is restored

### Requirement 4: Offline Cache and Resilience

**User Story:** As Ah Ma, I want the radio to work even when my internet connection is unreliable, so that I can still hear the programme and check in.

#### Acceptance Criteria

1. WHEN a new programme is retrieved from the Backend_Service, THE Radio_Device SHALL store the audio file in the Offline_Cache
2. WHEN a new programme is retrieved from the Backend_Service, THE Radio_Device SHALL store the programme metadata in the Offline_Cache
3. WHEN the Backend_Service is unreachable, THE Radio_Device SHALL play the most recent programme from the Offline_Cache
4. WHEN the user taps for check-in while offline, THE Radio_Device SHALL queue the check-in event
5. WHEN connectivity is restored after offline operation, THE Radio_Device SHALL transmit all queued check-ins
6. WHEN connectivity is restored after offline operation, THE Radio_Device SHALL transmit all queued talk-back recordings
7. THE Radio_Device SHALL function as a Progressive Web App installable to the device home screen
8. WHEN installed to the home screen, THE Radio_Device SHALL operate without an address bar or browser chrome

### Requirement 5: Voice Recording and Transmission

**User Story:** As Ah Ma, I want to send a voice message back to my family by holding the button, so that I can communicate without typing or reading.

#### Acceptance Criteria

1. WHEN the user holds the button for more than 500 milliseconds, THE Radio_Device SHALL activate the microphone
2. WHILE recording, THE Radio_Device SHALL provide continuous visual feedback indicating active recording
3. WHEN the user releases the button, THE Radio_Device SHALL stop recording
4. WHEN recording stops, THE Radio_Device SHALL encode the audio in M4A/AAC format
5. WHEN recording stops, THE Radio_Device SHALL send the encoded audio to the Backend_Service talk-back endpoint
6. IF the device is offline when recording stops, THEN THE Radio_Device SHALL queue the talk-back audio for later transmission
7. WHEN a queued talk-back transmission succeeds, THE Radio_Device SHALL remove the audio from the queue
8. IF a talk-back recording is shorter than 200 milliseconds, THEN THE Radio_Device SHALL discard the recording without sending

### Requirement 6: First-Run Consent

**User Story:** As Ah Ma, I want to hear what the radio does in my language and agree before it starts, so that I understand what I am consenting to.

#### Acceptance Criteria

1. WHEN the Radio_Device is opened for the first time, THE Radio_Device SHALL display the Consent_Screen
2. WHEN the Consent_Screen is displayed, THE Radio_Device SHALL play an audio explanation in the user's configured language
3. THE Consent_Screen SHALL present a single full-screen button to indicate agreement
4. WHEN the user taps the consent button, THE Radio_Device SHALL record the consent timestamp
5. WHEN consent is granted, THE Radio_Device SHALL proceed to the main radio interface
6. WHEN consent is granted, THE Radio_Device SHALL never display the Consent_Screen again on that device
7. THE Radio_Device SHALL store the consent state in local storage
8. THE Consent_Screen SHALL display no text that requires reading for successful operation

### Requirement 7: Backend Integration

**User Story:** As a developer, I want the radio to communicate with simple HTTP endpoints for programme retrieval, check-ins, heartbeats, and talk-back, so that the backend can track activity and serve content.

#### Acceptance Criteria

1. THE Radio_Device SHALL retrieve programme content from a JSON endpoint via HTTP GET
2. THE Radio_Device SHALL send check-in events to a check-in endpoint via HTTP POST
3. THE Radio_Device SHALL send heartbeat signals to a heartbeat endpoint via HTTP POST
4. THE Radio_Device SHALL send talk-back audio to a talk-back endpoint via HTTP POST with multipart/form-data encoding
5. THE Radio_Device SHALL read the Backend_Service base URL from the Config_Endpoint
6. WHERE the Config_Endpoint is not configured, THE Radio_Device SHALL use a hardcoded default URL for development
7. THE Radio_Device SHALL include authentication credentials from environment variables in all Backend_Service requests
8. THE Radio_Device SHALL never store authentication credentials in source code or committed configuration files

### Requirement 8: Development Mock Server

**User Story:** As a developer, I want a mock server for local development, so that I can build and test the radio without deploying a real backend.

#### Acceptance Criteria

1. WHERE in development mode, THE Radio_Device SHALL retrieve programme JSON from static files served by Vite
2. WHERE in development mode, THE Radio_Device SHALL proxy POST requests (check-in, heartbeat, talk-back) through Vite dev server
3. THE Mock_Server SHALL respond to GET requests with static JSON files from the public directory
4. THE Mock_Server SHALL accept POST requests and return success responses without side effects
5. THE Mock_Server SHALL serve audio files referenced in programme JSON as static assets

### Requirement 9: Progressive Web App Installation

**User Story:** As a family member, I want to install the radio to Ah Ma's home screen and lock it in kiosk mode, so that she cannot accidentally leave the app or access other phone features.

#### Acceptance Criteria

1. THE Radio_Device SHALL include a valid web app manifest for home screen installation
2. THE Radio_Device SHALL register a service worker for offline operation
3. WHEN installed to the home screen, THE Radio_Device SHALL open in standalone display mode
4. THE Radio_Device SHALL be compatible with Android App Pinning for single-app kiosk mode
5. THE Radio_Device SHALL be compatible with iPhone Guided Access for single-app kiosk mode
6. THE Radio_Device SHALL prevent accidental navigation gestures from exiting the app

### Requirement 10: Audio Format and Playback

**User Story:** As Ah Ma using an old iPhone or Android phone, I want the programme to play reliably, so that I can hear my family message and the daily content.

#### Acceptance Criteria

1. THE Radio_Device SHALL play programme audio in M4A/AAC format
2. THE Radio_Device SHALL record talk-back audio in M4A/AAC format
3. WHEN programme playback begins, THE Radio_Device SHALL play audio at a volume level suitable for hearing across a room
4. IF audio playback fails, THEN THE Radio_Device SHALL log the error and display visual feedback
5. WHEN programme audio is playing, THE Radio_Device SHALL provide visual feedback indicating active playback
6. WHEN programme audio completes, THE Radio_Device SHALL provide visual feedback indicating completion

### Requirement 11: Time Zone and Storage

**User Story:** As a developer, I want the radio to store times in UTC and display times in SGT, so that the application handles time zones correctly.

#### Acceptance Criteria

1. THE Radio_Device SHALL store all timestamps in UTC format
2. WHEN displaying a timestamp to the user, THE Radio_Device SHALL convert UTC to SGT (UTC+8)
3. WHEN receiving a Scheduled_Time from Backend_Service, THE Radio_Device SHALL interpret it as SGT (UTC+8)
4. WHEN sending a timestamp to Backend_Service, THE Radio_Device SHALL send it in UTC format

### Requirement 12: Security and Secrets Management

**User Story:** As a developer, I want authentication credentials to come from environment variables or runtime configuration, so that secrets are never committed to the repository.

#### Acceptance Criteria

1. THE Radio_Device SHALL read all authentication credentials from environment variables at build time
2. WHERE environment variables are not available, THE Radio_Device SHALL read credentials from public/config.json at runtime
3. THE Radio_Device SHALL never include authentication credentials in source code
4. THE Radio_Device SHALL never commit authentication credentials to version control
5. THE Radio_Device SHALL include public/config.json in .gitignore

### Requirement 13: Minimal Dependencies and Size

**User Story:** As Ah Ma using an old device with limited storage, I want the radio app to be small and fast, so that it installs and runs on my device.

#### Acceptance Criteria

1. THE Radio_Device SHALL use TypeScript and React as the primary framework
2. THE Radio_Device SHALL avoid heavy UI frameworks or component libraries
3. THE Radio_Device SHALL minimize the total bundle size for fast installation
4. THE Radio_Device SHALL use browser-native APIs for audio recording and playback
5. THE Radio_Device SHALL use browser-native APIs for offline storage
