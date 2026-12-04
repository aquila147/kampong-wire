/**
 * Property and unit tests for the scheduler service.
 *
 * Property 5: Scheduled Playback Triggers Automatically
 * Validates: Requirements 2.1, 2.2
 *   - Playback (onPlay) fires at the scheduled time.
 *   - The scheduled time is interpreted as SGT (UTC+8).
 *
 * Determinism note: these tests pin the process timezone to UTC (see
 * `env.TZ` in vite.config.ts). timeService.parseScheduledTime relies on
 * Date#setHours, which operates in the local timezone; fixing TZ=UTC makes
 * the SGT -> UTC conversion exact and reproducible on every machine.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import * as fc from 'fast-check';
import { scheduleNextPlayback } from './schedulerService';
import { parseScheduledTime } from './timeService';
import { Programme } from '../types';

const SGT_OFFSET_MS = 8 * 60 * 60 * 1000;

/** Format a scheduled SGT time string as the service expects it. */
function sgtTimeStr(h: number, m: number, s: number): string {
  const pad = (n: number) => n.toString().padStart(2, '0');
  return `${pad(h)}:${pad(m)}:${pad(s)}+08:00`;
}

/** Build a minimal Programme for a given scheduled SGT time. */
function makeProgramme(scheduledTime: string): Programme {
  return {
    id: 'test-programme',
    scheduledTime,
    audioUrl: 'https://example.test/audio.m4a',
    metadata: { duration: 60, language: 'cantonese' },
  };
}

// fast-check generators for valid time-of-day components.
const hourArb = fc.integer({ min: 0, max: 23 });
const minuteArb = fc.integer({ min: 0, max: 59 });
const secondArb = fc.integer({ min: 0, max: 59 });

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('scheduleNextPlayback - Property 5: scheduled playback triggers automatically', () => {
  // Property: for any valid SGT time, when the scheduled moment is in the
  // future (positive delay) onPlay fires exactly once at exactly that delay
  // and never a moment before; when it is not in the future the service is a
  // no-op. We anchor `now` to a fixed UTC instant and derive the expected
  // delay from the implementation's own conversion so the test is exact.
  it('fires onPlay exactly at the scheduled delay for any valid SGT time', () => {
    fc.assert(
      fc.property(hourArb, minuteArb, secondArb, (h, m, s) => {
        // Reset the clock inside each run so runs stay independent.
        vi.useRealTimers();
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-06-01T03:30:15.000Z'));

        const scheduledTime = sgtTimeStr(h, m, s);
        const programme = makeProgramme(scheduledTime);

        // Reference: the implementation's own SGT -> UTC conversion.
        const scheduledUtc = parseScheduledTime(scheduledTime);
        const delay = scheduledUtc.getTime() - Date.now();

        const onPlay = vi.fn();
        const cancel = scheduleNextPlayback(programme, onPlay);

        // Nothing should have fired yet, regardless of the delay sign.
        expect(onPlay).not.toHaveBeenCalled();

        if (delay > 0) {
          // One millisecond before the deadline: still nothing.
          vi.advanceTimersByTime(delay - 1);
          expect(onPlay).not.toHaveBeenCalled();

          // Crossing the deadline fires exactly once.
          vi.advanceTimersByTime(1);
          expect(onPlay).toHaveBeenCalledTimes(1);

          // No further firings after the deadline passes.
          vi.advanceTimersByTime(60 * 60 * 1000);
          expect(onPlay).toHaveBeenCalledTimes(1);
        } else {
          // Scheduled time already passed -> no playback is ever triggered.
          vi.advanceTimersByTime(24 * 60 * 60 * 1000);
          expect(onPlay).not.toHaveBeenCalled();
        }

        cancel();
        return true;
      }),
      { numRuns: 100 },
    );
  });

  // Property: the trigger moment equals the scheduled SGT time minus 8 hours,
  // i.e. the schedule is read as SGT (UTC+8). We verify this independently of
  // parseScheduledTime by reconstructing the expected UTC epoch from the
  // generated SGT components under the pinned UTC timezone.
  it('interprets the scheduled time as SGT (UTC+8)', () => {
    fc.assert(
      fc.property(hourArb, minuteArb, secondArb, (h, m, s) => {
        vi.useRealTimers();
        vi.useFakeTimers();

        // Anchor precisely at a UTC midnight so date arithmetic is exact.
        const anchorUtcMs = Date.UTC(2026, 5, 1, 0, 0, 0, 0);
        vi.setSystemTime(new Date(anchorUtcMs));

        const scheduledTime = sgtTimeStr(h, m, s);
        const programme = makeProgramme(scheduledTime);

        // Expected SGT moment: the generated time-of-day on the SGT "today".
        // SGT today = UTC now + 8h = 2026-06-01T08:00:00Z, so the SGT date is
        // 2026-06-01. The scheduled SGT epoch is that date at h:m:s SGT, which
        // in UTC is (that wall time) - 8h.
        const sgtWallMs = Date.UTC(2026, 5, 1, h, m, s, 0);
        const expectedUtcMs = sgtWallMs - SGT_OFFSET_MS;
        const expectedDelay = expectedUtcMs - anchorUtcMs;

        const onPlay = vi.fn();
        const cancel = scheduleNextPlayback(programme, onPlay);

        if (expectedDelay > 0) {
          // Just before the SGT-derived moment: no playback.
          vi.advanceTimersByTime(expectedDelay - 1);
          expect(onPlay).not.toHaveBeenCalled();
          // Exactly at the SGT-derived moment: playback fires.
          vi.advanceTimersByTime(1);
          expect(onPlay).toHaveBeenCalledTimes(1);
        } else {
          // Scheduled SGT time already passed today -> service is a no-op.
          vi.advanceTimersByTime(24 * 60 * 60 * 1000);
          expect(onPlay).not.toHaveBeenCalled();
        }

        cancel();
        return true;
      }),
      { numRuns: 100 },
    );
  });
});

describe('scheduleNextPlayback - cleanup cancels pending playback', () => {
  it('does not fire onPlay after the cleanup function is called', () => {
    fc.assert(
      fc.property(hourArb, minuteArb, secondArb, (h, m, s) => {
        vi.useRealTimers();
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-06-01T00:00:00.000Z'));

        const scheduledTime = sgtTimeStr(h, m, s);
        const programme = makeProgramme(scheduledTime);
        const scheduledUtc = parseScheduledTime(scheduledTime);
        const delay = scheduledUtc.getTime() - Date.now();

        const onPlay = vi.fn();
        const cancel = scheduleNextPlayback(programme, onPlay);

        // Cancel immediately, then run the clock well past the deadline.
        cancel();
        vi.advanceTimersByTime(Math.max(delay, 0) + 60 * 60 * 1000);

        expect(onPlay).not.toHaveBeenCalled();
        return true;
      }),
      { numRuns: 100 },
    );
  });
});

describe('scheduleNextPlayback - example-based cases', () => {
  it('fires at 08:00 SGT when the clock starts at 00:00 SGT', () => {
    // 00:00:00 SGT == 2026-05-31T16:00:00Z. 08:00 SGT == 2026-06-01T00:00:00Z.
    vi.setSystemTime(new Date('2026-05-31T16:00:00.000Z'));

    const programme = makeProgramme('08:00:00+08:00');
    const onPlay = vi.fn();
    const cancel = scheduleNextPlayback(programme, onPlay);

    const eightHours = 8 * 60 * 60 * 1000;
    vi.advanceTimersByTime(eightHours - 1);
    expect(onPlay).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(onPlay).toHaveBeenCalledTimes(1);

    cancel();
  });

  it('is a no-op when the scheduled SGT time has already passed today', () => {
    // now = 10:00 SGT; scheduled 08:00 SGT is in the past -> no playback.
    vi.setSystemTime(new Date('2026-06-01T02:00:00.000Z')); // 10:00 SGT
    const programme = makeProgramme('08:00:00+08:00');
    const onPlay = vi.fn();
    const cancel = scheduleNextPlayback(programme, onPlay);

    vi.advanceTimersByTime(24 * 60 * 60 * 1000);
    expect(onPlay).not.toHaveBeenCalled();
    cancel();
  });

  it('throws on a malformed scheduled time string', () => {
    const programme = makeProgramme('8am');
    expect(() => scheduleNextPlayback(programme, vi.fn())).toThrow();
  });
});
