import { useState, useEffect, useCallback } from 'react';
import { BackendService } from '../services/backendService';
import { QueueItem } from '../types';

const QUEUE_KEY = 'offline-queue';

/**
 * Manages the offline event queue.
 *
 * Only checkin and heartbeat items are persisted to localStorage, because a
 * talkback item carries a Blob that does not survive JSON serialization.
 * Talkback flushing is handled in-session by the caller.
 */
function useOfflineQueue(backend: BackendService | null) {
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [isOnline, setIsOnline] = useState<boolean>(navigator.onLine);

  // Track connectivity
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

  // Load queue on mount
  useEffect(() => {
    const stored = localStorage.getItem(QUEUE_KEY);
    if (!stored) return;
    try {
      const parsed = JSON.parse(stored) as QueueItem[];
      if (Array.isArray(parsed)) {
        setQueue(parsed);
      }
    } catch {
      setQueue([]);
    }
  }, []);

  // Persist queue when it changes. Talkback items hold a Blob that cannot be
  // serialized, so only checkin/heartbeat items are written to localStorage.
  useEffect(() => {
    const persistable = queue.filter(
      (item) => item.type === 'checkin' || item.type === 'heartbeat',
    );
    localStorage.setItem(QUEUE_KEY, JSON.stringify(persistable));
  }, [queue]);

  // Flush the queue when connectivity is restored. Each item is dispatched to
  // the backend method matching its discriminant; successful items are removed
  // and failed items are kept for the next attempt.
  useEffect(() => {
    if (!isOnline || queue.length === 0 || !backend) return;
    let cancelled = false;

    (async () => {
      for (const item of queue) {
        try {
          switch (item.type) {
            case 'checkin':
              await backend.sendCheckIn(item.data);
              break;
            case 'heartbeat':
              await backend.sendHeartbeat(item.data);
              break;
            case 'talkback':
              await backend.sendTalkBack(item.data);
              break;
          }
          if (cancelled) return;
          setQueue((prev) => prev.filter((i) => i !== item));
        } catch (err) {
          // Keep this item (and the rest) for the next flush attempt.
          console.error('Failed to flush offline queue item:', err);
          break;
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [isOnline, queue, backend]);

  const enqueue = useCallback((item: QueueItem) => {
    setQueue((prev) => [...prev, item]);
  }, []);

  return { enqueue, isOnline, queueSize: queue.length };
}

export { useOfflineQueue };
export default useOfflineQueue;
