import './VisualFeedback.css';

/**
 * The visual states the radio can display. Feedback is purely visual
 * (no text), high contrast, and large, per the elder-UX rules.
 */
export type VisualFeedbackState = 'idle' | 'playing' | 'recording' | 'complete';

export interface VisualFeedbackProps {
  /** The current application state driving which indicator is shown. */
  state: VisualFeedbackState;
}

/**
 * VisualFeedback renders a single, non-textual indicator for the current
 * radio state:
 *
 * - idle: a soft glowing pulse
 * - playing: animated equalizer bars
 * - recording: a red pulsing circle
 * - complete: a brief checkmark that fades out (~1 second)
 *
 * The component is purely presentational: it reads `state` and renders the
 * matching element. Animations are defined in VisualFeedback.css. A
 * `data-state` attribute mirrors the current state so tests can assert the
 * correct indicator is rendered.
 */
export function VisualFeedback({ state }: VisualFeedbackProps) {
  return (
    <div className="visual-feedback" data-state={state} aria-hidden="true">
      {renderIndicator(state)}
    </div>
  );
}

function renderIndicator(state: VisualFeedbackState) {
  switch (state) {
    case 'playing':
      return (
        <div className="visual-feedback__indicator visual-feedback__playing">
          <span className="visual-feedback__bar" />
          <span className="visual-feedback__bar" />
          <span className="visual-feedback__bar" />
          <span className="visual-feedback__bar" />
          <span className="visual-feedback__bar" />
        </div>
      );

    case 'recording':
      return (
        <div className="visual-feedback__indicator visual-feedback__recording" />
      );

    case 'complete':
      return (
        <div className="visual-feedback__indicator visual-feedback__complete">
          <svg
            className="visual-feedback__check"
            viewBox="0 0 100 100"
            role="presentation"
          >
            <path d="M25 52 L43 70 L75 32" />
          </svg>
        </div>
      );

    case 'idle':
    default:
      return (
        <div className="visual-feedback__indicator visual-feedback__idle" />
      );
  }
}

export default VisualFeedback;
