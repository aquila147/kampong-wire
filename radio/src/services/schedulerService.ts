import { Programme } from '../types';
import { parseScheduledTime } from './timeService';

/**
 * Schedules the next playback for a programme.
 * Parses the scheduledTime (SGT format "HH:MM:SS+08:00"), converts to UTC,
 * then uses setTimeout to call onPlay at the right moment.
 * Returns a cleanup function that cancels the scheduled playback.
 */
export function scheduleNextPlayback(
  programme: Programme,
  onPlay: () => void
): () => void {
  const scheduledUtc = parseScheduledTime(programme.scheduledTime);
  const now = new Date();
  const delay = scheduledUtc.getTime() - now.getTime();

  if (delay > 0) {
    const timerId = window.setTimeout(() => {
      onPlay();
    }, delay);
    return () => clearTimeout(timerId);
  }

  // Scheduled time already passed for today — no-op cleanup
  return () => {};
}
