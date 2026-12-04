import { Programme, QueueItem } from '../types';
import { BackendService } from './backendService';

const PROGRAMME_CACHE_KEY = 'cached-programme';
const QUEUE_KEY = 'offline-queue';

let _backend: BackendService | null = null;

function initCacheService(backend: BackendService): void {
  _backend = backend;
}

async function cacheProgramme(programme: Programme): Promise<void> {
  // Store only serializable metadata (not the audio blob)
  localStorage.setItem(PROGRAMME_CACHE_KEY, JSON.stringify(programme));
}

async function getCachedProgramme(): Promise<Programme | null> {
  const stored = localStorage.getItem(PROGRAMME_CACHE_KEY);
  if (!stored) return null;
  try {
    return JSON.parse(stored) as Programme;
  } catch {
    return null;
  }
}

function enqueueEvent(item: QueueItem): void {
  const stored = localStorage.getItem(QUEUE_KEY);
  const queue: QueueItem[] = stored ? JSON.parse(stored) : [];
  queue.push(item);
  localStorage.setItem(QUEUE_KEY, JSON.stringify(queue));
}

async function flushQueue(): Promise<void> {
  if (!_backend) return;
  const stored = localStorage.getItem(QUEUE_KEY);
  if (!stored) return;
  const queue: QueueItem[] = JSON.parse(stored);
  const remaining: QueueItem[] = [];
  for (const item of queue) {
    try {
      if (item.type === 'checkin') {
        await _backend.sendCheckIn(item.data);
      } else if (item.type === 'heartbeat') {
        await _backend.sendHeartbeat(item.data);
      } else if (item.type === 'talkback') {
        await _backend.sendTalkBack(item.data);
      }
    } catch {
      // Keep failed items for the next attempt
      remaining.push(item);
    }
  }
  localStorage.setItem(QUEUE_KEY, JSON.stringify(remaining));
}

export { initCacheService, cacheProgramme, getCachedProgramme, enqueueEvent, flushQueue };
