import { useEffect } from 'react';
import { BackendService } from '../services/backendService';
import { enqueueEvent } from '../services/cacheService';
import { getCurrentUtcTimestamp } from '../services/timeService';
import { Heartbeat } from '../types';

const HEARTBEAT_INTERVAL_MS = 5 * 60 * 1000; // 5 minutes

/**
 * Sends a heartbeat every 5 minutes so family can see the radio is online
 * (safety rule 1: a heartbeat gap is "offline", not a missed check-in).
 *
 * Each payload carries a UTC timestamp and the device ID (requirement 3.3).
 * If a send fails (offline), the heartbeat is queued via the offline queue
 * so it can be flushed when connectivity returns. The next interval also
 * attempts a fresh send, so transient failures self-heal (requirement 3.4).
 */
function useHeartbeat(backend: BackendService | null, deviceId: string): void {
  useEffect(() => {
    if (!backend) return;

    const sendOne = async (): Promise<void> => {
      const heartbeat: Heartbeat = {
        timestamp: getCurrentUtcTimestamp(),
        deviceId,
      };
      try {
        await backend.sendHeartbeat(heartbeat);
      } catch {
        // Offline or failed: queue for later flush. Retried on next interval too.
        enqueueEvent({ type: 'heartbeat', data: heartbeat });
      }
    };

    const intervalId = window.setInterval(sendOne, HEARTBEAT_INTERVAL_MS);
    return () => clearInterval(intervalId);
  }, [backend, deviceId]);
}

export { useHeartbeat, HEARTBEAT_INTERVAL_MS };
