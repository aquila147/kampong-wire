# Design Document

## Overview

The Radio Device is a Progressive Web Application built with TypeScript and React that transforms an old phone or tablet into a single-purpose radio for seniors. The application provides a full-screen tap/hold interface, automatic programme playback, offline resilience through service workers, and voice messaging capabilities. The entire application is designed to work without reading, menus, or complex navigation.

The app lives in `radio/` and consists of a React PWA with a service worker for offline caching, a main button state machine, an audio pipeline for playback and recording, and a scheduling system for automatic programme playback.

## Architecture

```
radio/
  public/
    manifest.json              ← PWA manifest for home screen installation
    mock-programme.json        ← Development mock data
    mock-audio.m4a             ← Development mock audio file
    config.json.example        ← Example runtime configuration (not committed)
  src/
    main.tsx                   ← React entry point
    App.tsx                    ← Root component, routing between consent and radio
    components/
      ConsentScreen.tsx        ← First-run consent UI
      RadioButton.tsx          ← Full-screen tap/hold button with state machine
      VisualFeedback.tsx       ← Idle/Playing/Recording/Complete indicators
    services/
      audioService.ts          ← Audio playback and recording logic
      backendService.ts        ← HTTP client for programme, check-ins, heartbeats, talk-back
      cacheService.ts          ← Service worker cache management and offline queue
      schedulerService.ts      ← Programme scheduling and automatic playback
      configService.ts         ← Load config from env vars or public/config.json
      timeService.ts           ← UTC/SGT conversion utilities
    types/
      index.ts                 ← TypeScript types: Programme, CheckIn, Heartbeat, TalkBack
    hooks/
      useButtonState.ts        ← State machine hook for RadioButton
      useScheduler.ts          ← Hook for scheduled programme playback
      useHeartbeat.ts          ← Hook for 5-minute heartbeat interval
      useOfflineQueue.ts       ← Hook for queuing and flushing offline events
    serviceWorker.ts           ← Service worker for offline cache and PWA
  vite.config.ts               ← Vite config with dev server proxy
  tsconfig.json
  package.json
  .env.example                 ← Example environment variables (not committed)
```

## Data Models

```typescript
// Programme metadata and content
interface Programme {
  id: string;
  scheduledTime: string;      // ISO 8601 string in SGT (e.g., "08:00:00+08:00")
  audioUrl: string;            // URL to M4A/AAC audio file
  metadata: {
    duration: number;          // seconds
    language: string;          // "cantonese" | "mandarin" | "hokkien" | "teochew"
  };
}

// Check-in event
interface CheckIn {
  timestamp: string;           // ISO 8601 UTC timestamp
  deviceId: string;
}

// Heartbeat signal
interface Heartbeat {
  timestamp: string;           // ISO 8601 UTC timestamp
  deviceId: string;
}

// Talk-back voice message
interface TalkBack {
  audioBlob: Blob;             // M4A/AAC audio
  timestamp: string;           // ISO 8601 UTC timestamp
  deviceId: string;
  duration: number;            // milliseconds
}

// Consent state
interface ConsentState {
  granted: boolean;
  timestamp: string;           // ISO 8601 UTC timestamp
}

// Offline queue item
type QueueItem = 
  | { type: 'checkin'; data: CheckIn }
  | { type: 'heartbeat'; data: Heartbeat }
  | { type: 'talkback'; data: TalkBack };

// Application configuration
interface AppConfig {
  backendUrl: string;
  authToken?: string;
  deviceId: string;
  language: 'cantonese' | 'mandarin' | 'hokkien' | 'teochew';
}
```

## Components and Interfaces

The radio device exposes a minimal set of React components and TypeScript service interfaces. All services are pure functions or classes with explicit dependencies injected via constructor parameters.

### React Components

- **App.tsx** — Root component; handles routing between consent and main interface
- **ConsentScreen.tsx** — First-run consent UI with audio explanation and single button
- **RadioButton.tsx** — Full-screen tap/hold button with state machine
- **VisualFeedback.tsx** — Non-textual visual indicators (idle, playing, recording, complete)

### Service Interfaces

```typescript
// Audio service for playback and recording
interface IAudioService {
  playProgramme(url: string): Promise<void>;
  playBeep(type: 'start' | 'end'): Promise<void>;
  startRecording(): Promise<MediaRecorder>;
  stopRecording(recorder: MediaRecorder): Promise<Blob>;
}

// Backend HTTP client
interface IBackendService {
  getProgramme(): Promise<Programme>;
  sendCheckIn(checkIn: CheckIn): Promise<void>;
  sendHeartbeat(heartbeat: Heartbeat): Promise<void>;
  sendTalkBack(talkBack: TalkBack): Promise<void>;
}

// Cache and offline queue management
interface ICacheService {
  cacheProgramme(programme: Programme): Promise<void>;
  getCachedProgramme(): Promise<Programme | null>;
  enqueueEvent(item: QueueItem): void;
  flushQueue(): Promise<void>;
}

// Scheduler for automatic playback
interface ISchedulerService {
  scheduleNextPlayback(programme: Programme, onPlay: () => void): () => void;
}

// Configuration loading
interface IConfigService {
  loadConfig(): Promise<AppConfig>;
}

// Time zone utilities
interface ITimeService {
  utcToSgt(utcDate: Date): Date;
  sgtToUtc(sgtDate: Date): Date;
  parseScheduledTime(timeStr: string): Date;
  formatTimestampForDisplay(utcTimestamp: string): string;
  getCurrentUtcTimestamp(): string;
}
```

All services are implemented as plain TypeScript modules or classes. No dependency injection framework is used; services are instantiated directly in components via hooks or imported functions.

## Component Design

### App.tsx

Root component that handles routing between consent screen and main radio interface.

**Responsibilities:**
- Read consent state from localStorage on mount
- Display `ConsentScreen` if consent not granted
- Display `RadioButton` and `VisualFeedback` after consent
- Initialize backend service, scheduler, heartbeat
- Handle configuration loading via `configService`

**State:**
- `consentGranted: boolean` — derived from localStorage
- `config: AppConfig | null` — loaded from env or config.json
- `loading: boolean` — true while loading config

**Lifecycle:**
- On mount: load config, check consent, start services

### ConsentScreen.tsx

First-run screen that explains the radio's behavior in the user's language and collects consent.

**Props:**
- `language: string` — Cantonese, Mandarin, Hokkien, or Teochew
- `onConsent: () => void` — Callback when user grants consent

**Responsibilities:**
- Display full-screen button with no required text
- Play audio explanation when mounted (using `audioService`)
- Record consent timestamp and store in localStorage when button tapped
- Call `onConsent` callback to transition to main interface

**Audio files:**
- `consent-cantonese.m4a`
- `consent-mandarin.m4a`
- `consent-hokkien.m4a`
- `consent-teochew.m4a`

### RadioButton.tsx

The main full-screen button with tap/hold state machine.

**Props:**
- `onTap: () => void` — Called when user taps (check-in + replay)
- `onHoldStart: () => void` — Called when hold exceeds 500ms
- `onHoldEnd: (duration: number) => void` — Called when user releases after hold

**State Machine:**
```
IDLE
  ├─ tap → CHECK_IN → IDLE
  ├─ hold >500ms → RECORDING
  
RECORDING
  ├─ release → IDLE (send talk-back if duration ≥200ms)

PLAYING (programme audio is playing)
  ├─ audio ends → IDLE
```

**Implementation:**
- Uses `useButtonState` hook for state machine logic
- Renders full-screen button with `touchstart`, `touchend`, `touchcancel` handlers
- No mouse events (touch-only for mobile)
- CSS: `width: 100vw; height: 100vh; touch-action: none;`

### VisualFeedback.tsx

Non-textual visual indicators for current state.

**Props:**
- `state: 'idle' | 'playing' | 'recording' | 'complete'`

**Display:**
- Idle: Subtle pulse animation (soft glow)
- Playing: Animated waveform or equalizer bars
- Recording: Red pulsing circle
- Complete: Brief checkmark animation (1 second, then fade to idle)

**Accessibility:**
- All feedback is visual only
- High contrast colors
- Large indicators (minimum 100px)

## Audio Pipeline

### Audio Playback (audioService.ts)

**Function: `playProgramme(url: string): Promise<void>`**

```typescript
async function playProgramme(url: string): Promise<void> {
  const audio = new Audio(url);
  audio.volume = 0.9; // Loud enough to hear across a room
  
  return new Promise((resolve, reject) => {
    audio.onended = () => resolve();
    audio.onerror = (err) => {
      console.error('Audio playback failed:', err);
      reject(err);
    };
    audio.play().catch(reject);
  });
}
```

**Function: `playBeep(type: 'start' | 'end'): Promise<void>`**

```typescript
async function playBeep(type: 'start' | 'end'): Promise<void> {
  const frequency = type === 'start' ? 800 : 600;
  const duration = 150; // milliseconds
  
  const audioContext = new AudioContext();
  const oscillator = audioContext.createOscillator();
  const gainNode = audioContext.createGain();
  
  oscillator.connect(gainNode);
  gainNode.connect(audioContext.destination);
  
  oscillator.frequency.value = frequency;
  oscillator.type = 'sine';
  
  gainNode.gain.setValueAtTime(0.3, audioContext.currentTime);
  gainNode.gain.exponentialRampToValueAtTime(0.01, audioContext.currentTime + duration / 1000);
  
  oscillator.start();
  oscillator.stop(audioContext.currentTime + duration / 1000);
  
  return new Promise(resolve => {
    setTimeout(() => {
      audioContext.close();
      resolve();
    }, duration);
  });
}
```

### Audio Recording (audioService.ts)

**Function: `startRecording(): Promise<MediaRecorder>`**

```typescript
async function startRecording(): Promise<MediaRecorder> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  
  const options = {
    mimeType: 'audio/mp4', // M4A/AAC container
  };
  
  const recorder = new MediaRecorder(stream, options);
  recorder.start();
  
  return recorder;
}
```

**Function: `stopRecording(recorder: MediaRecorder): Promise<Blob>`**

```typescript
function stopRecording(recorder: MediaRecorder): Promise<Blob> {
  return new Promise((resolve) => {
    const chunks: Blob[] = [];
    
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) {
        chunks.push(event.data);
      }
    };
    
    recorder.onstop = () => {
      const blob = new Blob(chunks, { type: 'audio/mp4' });
      
      // Stop all tracks
      recorder.stream.getTracks().forEach(track => track.stop());
      
      resolve(blob);
    };
    
    recorder.stop();
  });
}
```

## State Machine Implementation

### useButtonState Hook

```typescript
type ButtonState = 'idle' | 'playing' | 'recording';

interface ButtonStateMachine {
  state: ButtonState;
  handleTouchStart: () => void;
  handleTouchEnd: () => void;
  handleTouchCancel: () => void;
}

function useButtonState(
  onCheckIn: () => void,
  onReplay: () => Promise<void>,
  onTalkBack: (audio: Blob, duration: number) => Promise<void>
): ButtonStateMachine {
  const [state, setState] = useState<ButtonState>('idle');
  const holdTimerRef = useRef<number | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const holdStartTimeRef = useRef<number | null>(null);

  const handleTouchStart = useCallback(() => {
    if (state !== 'idle') return;

    holdStartTimeRef.current = Date.now();

    // Start hold timer
    holdTimerRef.current = window.setTimeout(async () => {
      // Hold exceeded 500ms → enter recording mode
      setState('recording');
      await playBeep('start');
      
      const recorder = await startRecording();
      recorderRef.current = recorder;
    }, 500);
  }, [state]);

  const handleTouchEnd = useCallback(async () => {
    // Clear hold timer
    if (holdTimerRef.current) {
      clearTimeout(holdTimerRef.current);
      holdTimerRef.current = null;
    }

    if (state === 'idle' && holdStartTimeRef.current) {
      const holdDuration = Date.now() - holdStartTimeRef.current;
      
      if (holdDuration < 500) {
        // Tap detected → check-in + replay
        onCheckIn();
        setState('playing');
        
        try {
          await onReplay();
          setState('idle');
        } catch (err) {
          console.error('Replay failed:', err);
          setState('idle');
        }
      }
      
      holdStartTimeRef.current = null;
    } else if (state === 'recording' && recorderRef.current) {
      // Stop recording
      const recorder = recorderRef.current;
      recorderRef.current = null;
      
      await playBeep('end');
      
      const audioBlob = await stopRecording(recorder);
      const duration = audioBlob.size > 0 ? estimateDuration(audioBlob) : 0;
      
      // Only send if ≥200ms
      if (duration >= 200) {
        await onTalkBack(audioBlob, duration);
      }
      
      setState('idle');
    }
  }, [state, onCheckIn, onReplay, onTalkBack]);

  const handleTouchCancel = useCallback(() => {
    // Treat cancel as touch end
    handleTouchEnd();
  }, [handleTouchEnd]);

  return {
    state,
    handleTouchStart,
    handleTouchEnd,
    handleTouchCancel,
  };
}

function estimateDuration(blob: Blob): number {
  // Rough estimate: AAC bitrate ~128kbps = 16KB/s
  const bytes = blob.size;
  const bytesPerSecond = 16000;
  return Math.round((bytes / bytesPerSecond) * 1000); // milliseconds
}
```

## Scheduling System

### schedulerService.ts

**Function: `scheduleNextPlayback(programme: Programme, onPlay: () => void): () => void`**

```typescript
function scheduleNextPlayback(
  programme: Programme,
  onPlay: () => void
): () => void {
  // Parse scheduled time (SGT) and convert to UTC
  const scheduledSGT = parseTime(programme.scheduledTime); // e.g., "08:00:00+08:00"
  const scheduledUTC = sgtToUtc(scheduledSGT);
  
  const now = new Date();
  const delay = scheduledUTC.getTime() - now.getTime();
  
  if (delay > 0) {
    const timerId = window.setTimeout(() => {
      onPlay();
    }, delay);
    
    return () => clearTimeout(timerId);
  }
  
  // Scheduled time already passed today
  return () => {};
}
```

**Function: `useScheduler(programme: Programme | null)`**

```typescript
function useScheduler(programme: Programme | null) {
  const { playProgramme } = useAudioService();
  
  useEffect(() => {
    if (!programme) return;
    
    const handleScheduledPlay = async () => {
      try {
        await playProgramme(programme.audioUrl);
      } catch (err) {
        console.error('Scheduled playback failed:', err);
      }
    };
    
    const cleanup = scheduleNextPlayback(programme, handleScheduledPlay);
    
    return cleanup;
  }, [programme, playProgramme]);
}
```

## Offline System

### Service Worker (serviceWorker.ts)

**Cache Strategy:**

```typescript
const CACHE_NAME = 'kampong-wire-v1';
const PROGRAMME_CACHE = 'programme-cache-v1';

// Install: cache static assets
self.addEventListener('install', (event: ExtendableEvent) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll([
        '/',
        '/index.html',
        '/manifest.json',
        // JS/CSS bundles added automatically by Vite
      ]);
    })
  );
});

// Fetch: cache-first for audio, network-first for API
self.addEventListener('fetch', (event: FetchEvent) => {
  const url = new URL(event.request.url);
  
  // Audio files: cache-first
  if (url.pathname.endsWith('.m4a') || url.pathname.endsWith('.aac')) {
    event.respondWith(
      caches.match(event.request).then((cached) => {
        return cached || fetch(event.request).then((response) => {
          return caches.open(PROGRAMME_CACHE).then((cache) => {
            cache.put(event.request, response.clone());
            return response;
          });
        });
      })
    );
    return;
  }
  
  // API calls: network-first (fall back to cache for GET only)
  if (url.pathname.startsWith('/api/')) {
    if (event.request.method === 'GET') {
      event.respondWith(
        fetch(event.request).catch(() => {
          return caches.match(event.request);
        })
      );
    }
    // POST requests are not cached, will fail if offline (queued by app)
    return;
  }
  
  // Everything else: network-first
  event.respondWith(
    fetch(event.request).catch(() => {
      return caches.match(event.request);
    })
  );
});
```

### Offline Queue (useOfflineQueue Hook)

```typescript
interface QueueItem {
  type: 'checkin' | 'heartbeat' | 'talkback';
  data: any;
  timestamp: string;
}

function useOfflineQueue() {
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [isOnline, setIsOnline] = useState(navigator.onLine);
  
  // Listen for online/offline events
  useEffect(() => {
    const handleOnline = () => setIsOnline(true);
    const handleOffline = () => setIsOnline(false);
    
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);
  
  // Load queue from localStorage on mount
  useEffect(() => {
    const stored = localStorage.getItem('offline-queue');
    if (stored) {
      setQueue(JSON.parse(stored));
    }
  }, []);
  
  // Save queue to localStorage when it changes
  useEffect(() => {
    localStorage.setItem('offline-queue', JSON.stringify(queue));
  }, [queue]);
  
  // Flush queue when coming back online
  useEffect(() => {
    if (!isOnline || queue.length === 0) return;
    
    (async () => {
      for (const item of queue) {
        try {
          if (item.type === 'checkin') {
            await backendService.sendCheckIn(item.data);
          } else if (item.type === 'heartbeat') {
            await backendService.sendHeartbeat(item.data);
          } else if (item.type === 'talkback') {
            await backendService.sendTalkBack(item.data);
          }
          
          // Remove from queue on success
          setQueue(prev => prev.filter(i => i !== item));
        } catch (err) {
          console.error('Failed to flush queue item:', err);
          // Keep in queue for next attempt
          break;
        }
      }
    })();
  }, [isOnline, queue]);
  
  const enqueue = useCallback((item: QueueItem) => {
    setQueue(prev => [...prev, item]);
  }, []);
  
  return { enqueue, isOnline, queueSize: queue.length };
}
```

## Backend Integration

### backendService.ts

```typescript
class BackendService {
  private baseUrl: string;
  private authToken: string | null;
  
  constructor(config: AppConfig) {
    this.baseUrl = config.backendUrl;
    this.authToken = config.authToken || null;
  }
  
  private getHeaders(): HeadersInit {
    const headers: HeadersInit = {
      'Content-Type': 'application/json',
    };
    
    if (this.authToken) {
      headers['Authorization'] = `Bearer ${this.authToken}`;
    }
    
    return headers;
  }
  
  async getProgramme(): Promise<Programme> {
    const response = await fetch(`${this.baseUrl}/api/programme`, {
      headers: this.getHeaders(),
    });
    
    if (!response.ok) {
      throw new Error(`Failed to fetch programme: ${response.statusText}`);
    }
    
    return response.json();
  }
  
  async sendCheckIn(checkIn: CheckIn): Promise<void> {
    const response = await fetch(`${this.baseUrl}/api/checkin`, {
      method: 'POST',
      headers: this.getHeaders(),
      body: JSON.stringify(checkIn),
    });
    
    if (!response.ok) {
      throw new Error(`Failed to send check-in: ${response.statusText}`);
    }
  }
  
  async sendHeartbeat(heartbeat: Heartbeat): Promise<void> {
    const response = await fetch(`${this.baseUrl}/api/heartbeat`, {
      method: 'POST',
      headers: this.getHeaders(),
      body: JSON.stringify(heartbeat),
    });
    
    if (!response.ok) {
      throw new Error(`Failed to send heartbeat: ${response.statusText}`);
    }
  }
  
  async sendTalkBack(talkBack: TalkBack): Promise<void> {
    const formData = new FormData();
    formData.append('audio', talkBack.audioBlob, 'talkback.m4a');
    formData.append('timestamp', talkBack.timestamp);
    formData.append('deviceId', talkBack.deviceId);
    formData.append('duration', talkBack.duration.toString());
    
    const headers: HeadersInit = {};
    if (this.authToken) {
      headers['Authorization'] = `Bearer ${this.authToken}`;
    }
    
    const response = await fetch(`${this.baseUrl}/api/talkback`, {
      method: 'POST',
      headers,
      body: formData,
    });
    
    if (!response.ok) {
      throw new Error(`Failed to send talk-back: ${response.statusText}`);
    }
  }
}
```

## Time Zone Handling

### timeService.ts

```typescript
const SGT_OFFSET_MS = 8 * 60 * 60 * 1000; // UTC+8

function utcToSgt(utcDate: Date): Date {
  return new Date(utcDate.getTime() + SGT_OFFSET_MS);
}

function sgtToUtc(sgtDate: Date): Date {
  return new Date(sgtDate.getTime() - SGT_OFFSET_MS);
}

function parseScheduledTime(timeStr: string): Date {
  // Expected format: "08:00:00+08:00" (SGT)
  // Returns Date in UTC
  
  const match = timeStr.match(/^(\d{2}):(\d{2}):(\d{2})\+08:00$/);
  if (!match) {
    throw new Error(`Invalid scheduled time format: ${timeStr}`);
  }
  
  const [, hours, minutes, seconds] = match;
  
  const now = new Date();
  const sgtNow = utcToSgt(now);
  
  // Build scheduled time for today in SGT
  const sgtScheduled = new Date(sgtNow);
  sgtScheduled.setHours(parseInt(hours), parseInt(minutes), parseInt(seconds), 0);
  
  // Convert to UTC
  return sgtToUtc(sgtScheduled);
}

function formatTimestampForDisplay(utcTimestamp: string): string {
  const utc = new Date(utcTimestamp);
  const sgt = utcToSgt(utc);
  
  const hours = sgt.getHours().toString().padStart(2, '0');
  const minutes = sgt.getMinutes().toString().padStart(2, '0');
  
  return `${hours}:${minutes}`;
}

function getCurrentUtcTimestamp(): string {
  return new Date().toISOString();
}
```

## Configuration Management

### configService.ts

```typescript
interface AppConfig {
  backendUrl: string;
  authToken?: string;
  deviceId: string;
  language: 'cantonese' | 'mandarin' | 'hokkien' | 'teochew';
}

async function loadConfig(): Promise<AppConfig> {
  // 1. Try environment variables (injected at build time)
  if (import.meta.env.VITE_BACKEND_URL) {
    return {
      backendUrl: import.meta.env.VITE_BACKEND_URL,
      authToken: import.meta.env.VITE_AUTH_TOKEN,
      deviceId: import.meta.env.VITE_DEVICE_ID || generateDeviceId(),
      language: import.meta.env.VITE_LANGUAGE || 'cantonese',
    };
  }
  
  // 2. Try runtime config file
  try {
    const response = await fetch('/config.json');
    if (response.ok) {
      const config = await response.json();
      return {
        ...config,
        deviceId: config.deviceId || generateDeviceId(),
      };
    }
  } catch (err) {
    console.warn('Failed to load config.json:', err);
  }
  
  // 3. Fall back to development defaults
  return {
    backendUrl: 'http://localhost:5173',
    deviceId: generateDeviceId(),
    language: 'cantonese',
  };
}

function generateDeviceId(): string {
  // Generate or retrieve from localStorage
  const stored = localStorage.getItem('deviceId');
  if (stored) return stored;
  
  const id = `device-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;
  localStorage.setItem('deviceId', id);
  return id;
}
```

## Development Mock Server

### vite.config.ts

```typescript
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:5173',
        changeOrigin: true,
        configure: (proxy, options) => {
          proxy.on('proxyReq', (proxyReq, req, res) => {
            // Mock API responses
            if (req.method === 'POST') {
              // Accept all POST requests and return 200
              res.writeHead(200, { 'Content-Type': 'application/json' });
              res.end(JSON.stringify({ success: true }));
            }
          });
        },
      },
    },
  },
});
```

### public/mock-programme.json

```json
{
  "id": "prog-20260101-0800",
  "scheduledTime": "08:00:00+08:00",
  "audioUrl": "/mock-audio.m4a",
  "metadata": {
    "duration": 180,
    "language": "cantonese"
  }
}
```

## PWA Configuration

### public/manifest.json

```json
{
  "name": "Kampong Wire Radio",
  "short_name": "Radio",
  "description": "The radio that keeps watch",
  "start_url": "/",
  "display": "standalone",
  "orientation": "portrait",
  "background_color": "#ffffff",
  "theme_color": "#1a73e8",
  "icons": [
    {
      "src": "/icon-192.png",
      "sizes": "192x192",
      "type": "image/png"
    },
    {
      "src": "/icon-512.png",
      "sizes": "512x512",
      "type": "image/png"
    }
  ]
}
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Tap Triggers Check-In

*For any* button state where the application is idle, a tap gesture (touch duration <500ms) SHALL trigger both a check-in event and programme replay.

**Validates: Requirements 1.2, 1.3**

### Property 2: Hold Duration Determines Recording Mode

*For any* touch gesture, holding for ≥500ms SHALL activate recording mode, while holding for <500ms SHALL be treated as a tap.

**Validates: Requirements 1.4, 5.1**

### Property 3: Recording Mode Audio Boundaries

*For any* transition into recording mode, a beep SHALL play before recording starts, and *for any* transition out of recording mode, a beep SHALL play after recording stops.

**Validates: Requirements 1.5, 1.7, 5.2**

### Property 4: Recording Minimum Duration Filter

*For any* recorded audio with duration <200ms, the recording SHALL be discarded without transmission, and *for any* recorded audio with duration ≥200ms, the recording SHALL be encoded and sent.

**Validates: Requirements 5.8**

### Property 5: Scheduled Playback Triggers Automatically

*For any* programme with a scheduled time, when the system clock reaches that time (interpreted as SGT), automatic playback SHALL be triggered.

**Validates: Requirements 2.1, 2.2**

### Property 6: Time Zone Consistency

*For any* timestamp stored internally, it SHALL be in UTC format, and *for any* timestamp displayed to the user or used for scheduling, it SHALL be converted to SGT (UTC+8).

**Validates: Requirements 2.3, 2.4, 11.1, 11.2, 11.3, 11.4**

### Property 7: Offline Programme Fallback

*For any* scheduled playback time when the backend is unreachable, the most recently cached programme SHALL play instead of failing silently.

**Validates: Requirements 2.6, 4.3**

### Property 8: Heartbeat Periodicity

*For any* 5-minute interval while the application is running, a heartbeat signal SHALL be sent to the backend, and if transmission fails, it SHALL be retried at the next interval.

**Validates: Requirements 3.1, 3.2**

### Property 9: Heartbeat Payload Completeness

*For any* heartbeat sent, the payload SHALL include a UTC timestamp and device ID.

**Validates: Requirements 3.3**

### Property 10: Programme Cache Persistence

*For any* programme successfully retrieved from the backend, both the audio file and metadata SHALL be stored in the offline cache.

**Validates: Requirements 4.1, 4.2**

### Property 11: Offline Queue Preservation

*For any* check-in, heartbeat, or talk-back event that occurs while offline, the event SHALL be added to the offline queue in localStorage.

**Validates: Requirements 3.4, 4.4, 5.6**

### Property 12: Queue Flush on Reconnection

*For any* queued event in localStorage, when connectivity is restored, the event SHALL be transmitted to the backend and removed from the queue upon successful transmission.

**Validates: Requirements 4.5, 4.6, 5.7**

### Property 13: Audio Format Consistency

*For any* recorded audio, the output format SHALL be M4A/AAC.

**Validates: Requirements 5.4, 10.2**

### Property 14: Backend Request Authentication

*For any* HTTP request to the backend, if authentication credentials are configured, they SHALL be included in the request headers.

**Validates: Requirements 7.7**

### Property 15: Configuration Source Fallback

*For any* configuration parameter, if environment variables are not available at build time, the system SHALL attempt to load from public/config.json at runtime, and if both fail, SHALL use development defaults.

**Validates: Requirements 7.5, 7.6, 12.2**

### Property 16: Consent Persistence

*For any* device where consent has been granted, the consent flag SHALL be stored in localStorage, and the consent screen SHALL not be displayed again.

**Validates: Requirements 6.6, 6.7**

### Property 17: Consent Triggers Transition

*For any* consent grant action, the application SHALL record the timestamp and transition to the main radio interface.

**Validates: Requirements 6.4, 6.5**

### Property 18: Playback State Transition

*For any* programme playback that completes successfully, the application SHALL return to idle state.

**Validates: Requirements 2.5**

### Property 19: Playback Error Handling

*For any* audio playback failure, the system SHALL log the error and display visual feedback to the user.

**Validates: Requirements 10.4**

### Property 20: Visual Feedback Reflects State

*For any* application state (idle, playing, recording, complete), corresponding visual feedback SHALL be displayed.

**Validates: Requirements 5.2, 10.5, 10.6**

## Edge Cases

| Case | Handling |
|------|----------|
| User taps while programme is playing | Tap is ignored; button only responds in idle state |
| User starts recording then app loses focus | Recording continues; iOS/Android should not interrupt microphone access |
| Scheduled time is in the past when programme loaded | Programme is not auto-played; waits for next scheduled time |
| Multiple queued items fail to transmit | Items remain in queue; retry on next online event |
| Talk-back recording exactly 200ms | Included (threshold is <200ms) |
| Browser denies microphone permission | Recording fails gracefully; display error feedback |
| Service worker fails to install | App still works online; offline features unavailable |
| Config.json missing and no env vars | Use hardcoded development defaults (`http://localhost:5173`) |
| Audio playback interrupted by phone call | Audio pauses; resumes when call ends (browser behavior) |
| User holds button, then drags finger off button area | Treat as `touchcancel`; stop recording without sending |
| localStorage quota exceeded for offline queue | Oldest queued items are removed (FIFO) |
| Programme audio URL returns 404 | Display error feedback; do not cache failed response |

## Error Handling

| Error Type | Handling Strategy |
|------------|-------------------|
| Network request timeout | Retry once after 5 seconds; if fails, queue if offline |
| Microphone permission denied | Display visual feedback; log error; do not block UI |
| Audio playback failure | Log error; display feedback; do not crash |
| Service worker registration failure | Log warning; app continues without offline features |
| localStorage quota exceeded | Remove oldest queue items; log warning |
| Invalid programme JSON | Log error; fall back to cached programme |
| Auth token missing/invalid | Log warning; continue without auth (dev mode) |
| Config file parse error | Log error; fall back to defaults |

All errors are logged to console for debugging. No errors are displayed as text (Ah Ma cannot read). Visual feedback only.

## Testing Strategy

Property-based tests use Vitest + fast-check with a minimum of 100 iterations per property. Each property test is tagged with:

```typescript
// Feature: radio-device, Property 1: Tap Triggers Check-In
```

**Unit tests** cover:
- Button state machine transitions (tap, hold, cancel)
- Time zone conversion functions (UTC ↔ SGT)
- Audio duration estimation
- Configuration loading fallback chain
- Queue operations (enqueue, dequeue, flush)

**Property-based tests** cover:
- For any tap duration <500ms, check-in is triggered
- For any hold duration ≥500ms, recording mode is entered
- For any recorded audio <200ms, it is discarded
- For any recorded audio ≥200ms, it is sent
- For any offline event, it is queued
- For any queued event when online, it is flushed
- For any timestamp operation, UTC storage is maintained
- For any scheduled time, SGT interpretation is applied
- For any programme retrieval, cache is updated
- For any heartbeat interval, signal is sent

**Integration tests** (manual or Cypress) cover:
- PWA installation
- Service worker caching
- Offline → online queue flush
- Full button interaction flow (tap, hold, release)
- Scheduled playback at specific time
- Backend API integration

**Manual testing** (required for Kiroween demo):
- Android App Pinning works in kiosk mode
- iPhone Guided Access works in kiosk mode
- Audio plays across a room
- Touch gestures feel responsive
- Visual feedback is clear without reading

## File Structure Summary

```
radio/
  public/
    manifest.json              ← PWA manifest
    mock-programme.json        ← Dev mock data
    mock-audio.m4a             ← Dev mock audio
    config.json.example        ← Example config
    icon-192.png               ← PWA icon
    icon-512.png               ← PWA icon
  src/
    main.tsx                   ← Entry point
    App.tsx                    ← Root component
    components/
      ConsentScreen.tsx
      RadioButton.tsx
      VisualFeedback.tsx
    services/
      audioService.ts          ← Playback + recording
      backendService.ts        ← HTTP client
      cacheService.ts          ← Cache + queue
      schedulerService.ts      ← Scheduling
      configService.ts         ← Config loading
      timeService.ts           ← UTC/SGT utils
    types/
      index.ts                 ← TypeScript types
    hooks/
      useButtonState.ts        ← State machine
      useScheduler.ts          ← Scheduled playback
      useHeartbeat.ts          ← 5-min heartbeat
      useOfflineQueue.ts       ← Queue management
    serviceWorker.ts           ← PWA service worker
  tests/
    button.test.ts             ← State machine tests
    time.test.ts               ← Time zone tests
    queue.test.ts              ← Offline queue tests
    properties.test.ts         ← Property-based tests
  vite.config.ts               ← Vite + dev proxy
  tsconfig.json
  package.json
  .env.example
  .gitignore
```

Dependencies (package.json):
```json
{
  "dependencies": {
    "react": "^18.2.0",
    "react-dom": "^18.2.0"
  },
  "devDependencies": {
    "@types/react": "^18.2.0",
    "@types/react-dom": "^18.2.0",
    "@vitejs/plugin-react": "^4.0.0",
    "typescript": "^5.0.0",
    "vite": "^4.3.0",
    "vitest": "^0.34.0",
    "fast-check": "^3.13.0"
  }
}
```

No heavy frameworks. No authentication libraries. No state management libraries. Browser-native APIs only.
