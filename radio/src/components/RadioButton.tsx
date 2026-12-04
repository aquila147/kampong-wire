import { useEffect, useRef } from 'react';
import { useButtonState } from '../hooks/useButtonState';

interface RadioButtonProps {
  /** Called when the user taps (a check-in plus programme replay). */
  onTap: () => void;
  /** Called once when a hold crosses into recording mode. */
  onHoldStart: () => void;
  /** Called when the user releases after a hold, with the recorded audio and duration in ms. */
  onHoldEnd: (audio: Blob, duration: number) => void;
}

/**
 * The whole screen is one button, as elder-UX requires: tap to check in and
 * replay, hold to record a reply. No text, no menus, touch only.
 *
 * The underlying state machine lives in `useButtonState`, whose contract is
 * `(onCheckIn, onReplay, onTalkBack)`. We bridge this component's simpler
 * `onTap`/`onHoldStart`/`onHoldEnd` props onto that contract:
 *  - `onTap` maps directly to `onCheckIn` (check-in + replay at the App level).
 *  - `onReplay` is a no-op here; replay is handled by whatever `onTap` wires up.
 *  - `onTalkBack` forwards the recorded audio and duration to `onHoldEnd`.
 *  - `onHoldStart` fires via an effect when the machine enters `recording`,
 *    since the hook owns the hold timer and recording start internally.
 */
function RadioButton({ onTap, onHoldStart, onHoldEnd }: RadioButtonProps) {
  const { state, handleTouchStart, handleTouchEnd, handleTouchCancel } =
    useButtonState(
      onTap,
      async () => {},
      async (audio: Blob, duration: number) => {
        onHoldEnd(audio, duration);
      },
    );

  // Fire onHoldStart exactly once per entry into recording mode.
  const wasRecordingRef = useRef(false);
  useEffect(() => {
    if (state === 'recording' && !wasRecordingRef.current) {
      wasRecordingRef.current = true;
      onHoldStart();
    } else if (state !== 'recording' && wasRecordingRef.current) {
      wasRecordingRef.current = false;
    }
  }, [state, onHoldStart]);

  return (
    <button
      type="button"
      aria-label="radio"
      data-state={state}
      onTouchStart={handleTouchStart}
      onTouchEnd={handleTouchEnd}
      onTouchCancel={handleTouchCancel}
      style={{
        width: '100vw',
        height: '100vh',
        touchAction: 'none',
        border: 'none',
        padding: 0,
        margin: 0,
        display: 'block',
        background: '#000000',
        color: '#ffffff',
        cursor: 'pointer',
      }}
    />
  );
}

export { RadioButton };
export default RadioButton;