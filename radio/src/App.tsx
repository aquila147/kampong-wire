import { useCallback, useEffect, useState } from 'react';

import { loadConfig } from './services/configService';
import { BackendService } from './services/backendService';
import { initCacheService, cacheProgramme, getCachedProgramme } from './services/cacheService';
import { getCurrentUtcTimestamp } from './services/timeService';
import { playProgramme } from './services/audioService';

import { useScheduler } from './hooks/useScheduler';
import { useHeartbeat } from './hooks/useHeartbeat';
import { useOfflineQueue } from './hooks/useOfflineQueue';

import { ConsentScreen } from './components/ConsentScreen';
import { RadioButton } from './components/RadioButton';
import { VisualFeedback } from './components/VisualFeedback';

import type { AppConfig, Programme, ConsentState, CheckIn, TalkBack } from './types';

type FeedbackState = 'idle' | 'playing' | 'recording' | 'complete';

const CONSENT_STORAGE_KEY = 'consent';

/**
 * Reads the stored consent state from localStorage. Returns true only when a
 * valid ConsentState with `granted === true` is present. Any parse error or
 * missing value is treated as "not granted" so the consent screen is shown.
 */
function readConsentGranted(): boolean {
  try {
    const stored = localStorage.getItem(CONSENT_STORAGE_KEY);
    if (!stored) return false;
    const parsed = JSON.parse(stored) as ConsentState;
    return parsed.granted === true;
  } catch {
    return false;
  }
}

/**
 * Root component for the radio device.
 *
 * On mount it loads configuration, wires up the backend and cache services,
 * reads prior consent, and fetches the programme (falling back to the cached
 * copy when the backend is unreachable). Before consent it shows the consent
 * screen; after consent it shows the full-screen radio button and a visual
 * feedback indicator. Scheduling, heartbeats, and the offline queue run via
 * hooks, which no-op while the backend is still null.
 */
function App() {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [backend, setBackend] = useState<BackendService | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [consentGranted, setConsentGranted] = useState<boolean>(false);
  const [programme, setProgramme] = useState<Programme | null>(null);
  const [feedbackState, setFeedbackState] = useState<FeedbackState>('idle');

  // Hooks run every render but no-op while backend/programme are null.
  useScheduler(programme);
  useHeartbeat(backend, config?.deviceId ?? '');
  const { enqueue } = useOfflineQueue(backend);

  // Startup: load config, init services, read consent, fetch programme.
  useEffect(() => {
    let cancelled = false;

    (async () => {
      const loaded = await loadConfig();
      if (cancelled) return;

      const backendService = new BackendService(loaded);
      initCacheService(backendService);

      setConfig(loaded);
      setBackend(backendService);
      setConsentGranted(readConsentGranted());

      // Fetch the programme; fall back to the cached copy when offline.
      try {
        const fresh = await backendService.getProgramme();
        if (cancelled) return;
        await cacheProgramme(fresh);
        setProgramme(fresh);
      } catch (err) {
        console.error('Failed to fetch programme; using cached copy:', err);
        const cached = await getCachedProgramme();
        if (cancelled) return;
        setProgramme(cached);
      }

      if (!cancelled) setLoading(false);
    })();

    return () => {
      cancelled = true;
    };
  }, []);

  const handleConsent = useCallback(() => {
    // ConsentScreen already persists to localStorage; just reflect it here.
    setConsentGranted(true);
  }, []);

  // Tap: start the replay first, then record the check-in (queued if offline).
  // iPhone Safari blocks audio that starts after waiting on the network, so the
  // replay must begin inside the tap itself (requirement 2.5).
  const handleTap = useCallback(async () => {
    if (!config) return;

    let replay: Promise<void> | null = null;
    if (programme) {
      setFeedbackState('playing');
      replay = playProgramme(programme.audioUrl)
        .catch((err) => {
          console.error('Replay failed:', err);
        })
        .finally(() => {
          setFeedbackState('idle');
        });
    }

    const checkIn: CheckIn = {
      timestamp: getCurrentUtcTimestamp(),
      deviceId: config.deviceId,
    };

    if (backend) {
      try {
        await backend.sendCheckIn(checkIn);
      } catch (err) {
        console.error('Check-in failed; queued for later:', err);
        enqueue({ type: 'checkin', data: checkIn });
      }
    } else {
      enqueue({ type: 'checkin', data: checkIn });
    }

    if (replay) await replay;
  }, [backend, config, enqueue, programme]);

  const handleHoldStart = useCallback(() => {
    setFeedbackState('recording');
  }, []);

  // Hold release: send the recorded talk-back (queue it if offline), then idle.
  const handleHoldEnd = useCallback(
    async (audio: Blob, duration: number) => {
      if (!config) {
        setFeedbackState('idle');
        return;
      }

      const talkBack: TalkBack = {
        audioBlob: audio,
        timestamp: getCurrentUtcTimestamp(),
        deviceId: config.deviceId,
        duration,
      };

      if (backend) {
        try {
          await backend.sendTalkBack(talkBack);
        } catch (err) {
          console.error('Talk-back failed; queued for later:', err);
          enqueue({ type: 'talkback', data: talkBack });
        }
      } else {
        enqueue({ type: 'talkback', data: talkBack });
      }

      setFeedbackState('idle');
    },
    [backend, config, enqueue],
  );

  if (loading || !config) {
    // Blank full-screen placeholder — nothing to read while starting up.
    return <div style={{ width: '100vw', height: '100vh', background: '#000000' }} />;
  }

  if (!consentGranted) {
    return <ConsentScreen language={config.language} onConsent={handleConsent} />;
  }

  return (
    <>
      <RadioButton
        onTap={handleTap}
        onHoldStart={handleHoldStart}
        onHoldEnd={handleHoldEnd}
      />
      <VisualFeedback state={feedbackState} />
    </>
  );
}

export default App;
