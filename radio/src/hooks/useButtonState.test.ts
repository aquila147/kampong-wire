/**
 * Property and unit tests for the button state machine (useButtonState).
 *
 * Property 1: Tap Triggers Check-In
 * Validates: Requirements 1.2, 1.3
 *   - A tap (hold duration < 500ms) calls BOTH onCheckIn and onReplay,
 *     each exactly once, and the state returns to 'idle' after replay.
 *
 * Property 2: Hold Duration Determines Recording Mode
 * Validates: Requirements 1.4, 5.1
 *   - A hold >= 500ms activates recording mode: the 500ms timer fires,
 *     startRecording is called, and the state becomes 'recording'.
 *   - A hold < 500ms is treated as a tap: onCheckIn is called and
 *     startRecording is NOT called.
 *
 * Timing/determinism notes:
 *   - vi.useFakeTimers() controls BOTH the hook's internal 500ms setTimeout
 *     and Date.now() (used to measure hold duration). Advancing fake timers
 *     advances the mocked clock, so hold duration and the timer stay in sync.
 *   - The audioService module is mocked so playBeep/startRecording/
 *     stopRecording/estimateDuration resolve synchronously and are
 *     controllable. estimateDuration drives the >=200ms vs <200ms branch.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import * as fc from 'fast-check';
import { act, renderHook } from '@testing-library/react';
import { useButtonState } from './useButtonState';

// --- Mock the audio service ------------------------------------------------
// A controllable duration the stopRecording/estimateDuration branch reads.
let mockDuration = 1000;

vi.mock('../services/audioService', () => ({
  playBeep: vi.fn().mockResolvedValue(undefined),
  // Fake MediaRecorder-like object; stopRecording is mocked so only the
  // shape matters here.
  startRecording: vi
    .fn()
    .mockResolvedValue({ stream: { getTracks: () => [] } }),
  // Resolve with a non-empty Blob so the hook's `size > 0` guard passes and
  // estimateDuration is consulted.
  stopRecording: vi
    .fn()
    .mockResolvedValue(new Blob(['x'], { type: 'audio/mp4' })),
  estimateDuration: vi.fn(() => mockDuration),
}));

import {
  playBeep,
  startRecording,
  stopRecording,
  estimateDuration,
} from '../services/audioService';

const playBeepMock = vi.mocked(playBeep);
const startRecordingMock = vi.mocked(startRecording);
const stopRecordingMock = vi.mocked(stopRecording);
const estimateDurationMock = vi.mocked(estimateDuration);

// --- Test harness ----------------------------------------------------------
function makeCallbacks() {
  const onCheckIn = vi.fn();
  const onReplay = vi.fn().mockResolvedValue(undefined);
  const onTalkBack = vi.fn().mockResolvedValue(undefined);
  return { onCheckIn, onReplay, onTalkBack };
}

function render(cbs: ReturnType<typeof makeCallbacks>) {
  return renderHook(() =>
    useButtonState(cbs.onCheckIn, cbs.onReplay, cbs.onTalkBack),
  );
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-06-01T00:00:00.000Z'));
  mockDuration = 1000;
});

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

// ---------------------------------------------------------------------------
// Property 1: Tap Triggers Check-In
// Validates: Requirements 1.2, 1.3
// ---------------------------------------------------------------------------
describe('useButtonState - Property 1: tap triggers check-in and replay', () => {
  it('calls onCheckIn and onReplay exactly once for any tap (<500ms)', async () => {
    await fc.assert(
      fc.asyncProperty(
        // Any hold strictly below the 500ms threshold is a tap. 0..499ms.
        fc.integer({ min: 0, max: 499 }),
        async (holdMs) => {
          // Reset clock + mocks for an independent run.
          vi.setSystemTime(new Date('2026-06-01T00:00:00.000Z'));
          vi.clearAllMocks();

          const cbs = makeCallbacks();
          const { result } = render(cbs);

          act(() => {
            result.current.handleTouchStart();
          });

          // Advance the clock (and any timers) by the hold duration. Because
          // holdMs < 500 the internal 500ms timer never fires.
          act(() => {
            vi.advanceTimersByTime(holdMs);
          });

          await act(async () => {
            await result.current.handleTouchEnd();
          });

          // Core of the property: both check-in and replay fire exactly once.
          expect(cbs.onCheckIn).toHaveBeenCalledTimes(1);
          expect(cbs.onReplay).toHaveBeenCalledTimes(1);
          // A tap must never enter recording mode.
          expect(startRecordingMock).not.toHaveBeenCalled();
          // State settles back to idle after replay resolves.
          expect(result.current.state).toBe('idle');
          return true;
        },
      ),
      { numRuns: 60 },
    );
  });

  it('example: a 100ms tap triggers check-in then replay', async () => {
    const cbs = makeCallbacks();
    const { result } = render(cbs);

    act(() => {
      result.current.handleTouchStart();
    });
    act(() => {
      vi.advanceTimersByTime(100);
    });
    await act(async () => {
      await result.current.handleTouchEnd();
    });

    expect(cbs.onCheckIn).toHaveBeenCalledTimes(1);
    expect(cbs.onReplay).toHaveBeenCalledTimes(1);
    expect(cbs.onTalkBack).not.toHaveBeenCalled();
    expect(result.current.state).toBe('idle');
  });
});

// ---------------------------------------------------------------------------
// Property 2: Hold Duration Determines Recording Mode
// Validates: Requirements 1.4, 5.1
// ---------------------------------------------------------------------------
describe('useButtonState - Property 2: hold duration determines recording mode', () => {
  it('activates recording mode for any hold >= 500ms', async () => {
    await fc.assert(
      fc.asyncProperty(
        // Any hold at or beyond the 500ms threshold enters recording.
        fc.integer({ min: 500, max: 10_000 }),
        async (holdMs) => {
          vi.setSystemTime(new Date('2026-06-01T00:00:00.000Z'));
          vi.clearAllMocks();

          const cbs = makeCallbacks();
          const { result } = render(cbs);

          act(() => {
            result.current.handleTouchStart();
          });

          // Advance by the generated hold duration (>= 500ms). The internal
          // timer fires, which runs an async callback (playBeep ->
          // startRecording). Flush those microtasks so the state has settled
          // to 'recording'.
          await act(async () => {
            vi.advanceTimersByTime(holdMs);
            await vi.runOnlyPendingTimersAsync();
          });

          // The core of the property: recording mode is active.
          expect(result.current.state).toBe('recording');
          expect(startRecordingMock).toHaveBeenCalledTimes(1);
          expect(playBeepMock).toHaveBeenCalledWith('start');
          // A hold must not be mistaken for a check-in.
          expect(cbs.onCheckIn).not.toHaveBeenCalled();
          return true;
        },
      ),
      { numRuns: 60 },
    );
  });

  it('treats any hold < 500ms as a tap (onCheckIn, no startRecording)', async () => {
    await fc.assert(
      fc.asyncProperty(fc.integer({ min: 0, max: 499 }), async (holdMs) => {
        vi.setSystemTime(new Date('2026-06-01T00:00:00.000Z'));
        vi.clearAllMocks();

        const cbs = makeCallbacks();
        const { result } = render(cbs);

        act(() => {
          result.current.handleTouchStart();
        });
        act(() => {
          vi.advanceTimersByTime(holdMs);
        });
        await act(async () => {
          await result.current.handleTouchEnd();
        });

        expect(cbs.onCheckIn).toHaveBeenCalledTimes(1);
        expect(startRecordingMock).not.toHaveBeenCalled();
        expect(result.current.state).toBe('idle');
        return true;
      }),
      { numRuns: 60 },
    );
  });

  it('example: a 500ms hold enters recording mode with a start beep', async () => {
    const cbs = makeCallbacks();
    const { result } = render(cbs);

    act(() => {
      result.current.handleTouchStart();
    });
    await act(async () => {
      vi.advanceTimersByTime(500);
      await vi.runOnlyPendingTimersAsync();
    });

    expect(result.current.state).toBe('recording');
    expect(playBeepMock).toHaveBeenCalledWith('start');
    expect(startRecordingMock).toHaveBeenCalledTimes(1);
    expect(cbs.onCheckIn).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// Supporting unit tests: release from recording mode (talk-back branch).
// These exercise the >=200ms vs <200ms duration filter driven by
// estimateDuration, and confirm the end beep fires on release.
// ---------------------------------------------------------------------------
describe('useButtonState - release from recording mode', () => {
  async function holdThenRelease(cbs: ReturnType<typeof makeCallbacks>) {
    const { result } = render(cbs);
    act(() => {
      result.current.handleTouchStart();
    });
    await act(async () => {
      vi.advanceTimersByTime(500);
      await vi.runOnlyPendingTimersAsync();
    });
    expect(result.current.state).toBe('recording');
    await act(async () => {
      await result.current.handleTouchEnd();
    });
    return result;
  }

  it('sends talk-back when recorded duration >= 200ms', async () => {
    mockDuration = 200;
    const cbs = makeCallbacks();
    const result = await holdThenRelease(cbs);

    expect(playBeepMock).toHaveBeenCalledWith('end');
    expect(stopRecordingMock).toHaveBeenCalledTimes(1);
    expect(estimateDurationMock).toHaveBeenCalledTimes(1);
    expect(cbs.onTalkBack).toHaveBeenCalledTimes(1);
    expect(cbs.onTalkBack).toHaveBeenCalledWith(expect.any(Blob), 200);
    expect(result.current.state).toBe('idle');
  });

  it('discards the recording when duration < 200ms', async () => {
    mockDuration = 199;
    const cbs = makeCallbacks();
    const result = await holdThenRelease(cbs);

    expect(playBeepMock).toHaveBeenCalledWith('end');
    expect(stopRecordingMock).toHaveBeenCalledTimes(1);
    expect(cbs.onTalkBack).not.toHaveBeenCalled();
    expect(result.current.state).toBe('idle');
  });

  it('handleTouchCancel while recording stops and returns to idle', async () => {
    mockDuration = 500;
    const cbs = makeCallbacks();
    const { result } = render(cbs);

    act(() => {
      result.current.handleTouchStart();
    });
    await act(async () => {
      vi.advanceTimersByTime(500);
      await vi.runOnlyPendingTimersAsync();
    });
    expect(result.current.state).toBe('recording');

    await act(async () => {
      result.current.handleTouchCancel();
    });

    expect(stopRecordingMock).toHaveBeenCalledTimes(1);
    expect(result.current.state).toBe('idle');
  });
});
