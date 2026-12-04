import { useEffect } from 'react';
import { Programme } from '../types';
import { scheduleNextPlayback } from '../services/schedulerService';
import { playProgramme } from '../services/audioService';

/**
 * Schedules automatic programme playback at the programme's scheduled time.
 *
 * Accepts a Programme (or null when none is loaded yet). When a programme is
 * present, it registers a scheduled playback via schedulerService and plays the
 * programme audio through audioService when the time arrives. The scheduled
 * timer is cancelled on unmount or whenever the programme changes.
 */
function useScheduler(programme: Programme | null): void {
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
  }, [programme]);
}

export { useScheduler };
