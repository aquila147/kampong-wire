/**
 * Core TypeScript type definitions for Kampong Wire Radio.
 *
 * All timestamps are stored in UTC (ISO 8601). Scheduled times use SGT
 * (UTC+8) with an explicit offset suffix, e.g. "08:00:00+08:00".
 */

// Programme metadata and content
export interface Programme {
  id: string;
  scheduledTime: string; // ISO 8601 string in SGT (e.g., "08:00:00+08:00")
  audioUrl: string; // URL to M4A/AAC audio file
  metadata: {
    duration: number; // seconds
    language: string; // "cantonese" | "mandarin" | "hokkien" | "teochew"
  };
}

// Check-in event
export interface CheckIn {
  timestamp: string; // ISO 8601 UTC timestamp
  deviceId: string;
}

// Heartbeat signal
export interface Heartbeat {
  timestamp: string; // ISO 8601 UTC timestamp
  deviceId: string;
}

// Talk-back voice message
export interface TalkBack {
  audioBlob: Blob; // M4A/AAC audio
  timestamp: string; // ISO 8601 UTC timestamp
  deviceId: string;
  duration: number; // milliseconds
}

// Consent state
export interface ConsentState {
  granted: boolean;
  timestamp: string; // ISO 8601 UTC timestamp
}

// Offline queue item — discriminated union keeps type-checks tight at flush time
export type QueueItem =
  | { type: 'checkin'; data: CheckIn }
  | { type: 'heartbeat'; data: Heartbeat }
  | { type: 'talkback'; data: TalkBack };

// Application configuration
export interface AppConfig {
  backendUrl: string;
  authToken?: string;
  deviceId: string;
  language: 'cantonese' | 'mandarin' | 'hokkien' | 'teochew';
}
