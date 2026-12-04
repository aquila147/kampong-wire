import { useState, useRef, useCallback } from 'react';
import { playBeep, startRecording, stopRecording, estimateDuration } from '../services/audioService';

type ButtonState = 'idle' | 'playing' | 'recording';

interface ButtonStateMachine {
  state: ButtonState;
  handleTouchStart: () => void;
  handleTouchEnd: () => void;
  handleTouchCancel: () => void;
}

/**
 * Button state machine for the radio's single full-screen button.
 *
 * - Tap (held <500ms) is a check-in: it records the check-in and replays
 *   the programme.
 * - Hold (>=500ms) enters recording mode, bracketed by start/end beeps.
 * - Recordings shorter than 200ms are discarded (accidental taps).
 */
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
    holdTimerRef.current = window.setTimeout(async () => {
      setState('recording');
      await playBeep('start');
      const recorder = await startRecording();
      recorderRef.current = recorder;
    }, 500);
  }, [state]);

  const handleTouchEnd = useCallback(async () => {
    if (holdTimerRef.current) {
      clearTimeout(holdTimerRef.current);
      holdTimerRef.current = null;
    }
    if (state === 'idle' && holdStartTimeRef.current) {
      const holdDuration = Date.now() - holdStartTimeRef.current;
      if (holdDuration < 500) {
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
      const recorder = recorderRef.current;
      recorderRef.current = null;
      await playBeep('end');
      const audioBlob = await stopRecording(recorder);
      const duration = audioBlob.size > 0 ? estimateDuration(audioBlob) : 0;
      if (duration >= 200) {
        await onTalkBack(audioBlob, duration);
      }
      setState('idle');
    }
  }, [state, onCheckIn, onReplay, onTalkBack]);

  const handleTouchCancel = useCallback(() => {
    handleTouchEnd();
  }, [handleTouchEnd]);

  return { state, handleTouchStart, handleTouchEnd, handleTouchCancel };
}

export { useButtonState };
export type { ButtonState, ButtonStateMachine };
