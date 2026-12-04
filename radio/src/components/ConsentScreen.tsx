/**
 * First-run consent screen for Kampong Wire Radio.
 *
 * Follows the elder-UX rules: the whole screen is one button, nothing must be
 * read to use it, and an audio explanation (in Ah Ma's language) plays on mount.
 * Any visible text is large, high-contrast decoration only.
 */

import { useEffect } from 'react';
import { playProgramme } from '../services/audioService';
import { getCurrentUtcTimestamp } from '../services/timeService';
import type { ConsentState } from '../types';

const CONSENT_STORAGE_KEY = 'consent';

type Language = 'cantonese' | 'mandarin' | 'hokkien' | 'teochew';

interface ConsentScreenProps {
  language: Language;
  onConsent: () => void;
}

/**
 * Builds the path to the consent audio for a given language.
 * The file may not exist yet during development.
 */
function consentAudioUrl(language: Language): string {
  return `/consent-${language}.m4a`;
}

export function ConsentScreen({ language, onConsent }: ConsentScreenProps) {
  useEffect(() => {
    // Play the audio explanation on mount. The file may be missing in dev, so
    // never let a playback failure block the screen — just log it (no personal
    // data) and let Ah Ma tap to agree.
    let cancelled = false;
    (async () => {
      try {
        await playProgramme(consentAudioUrl(language));
      } catch (err) {
        if (!cancelled) {
          console.error('Consent audio playback failed:', err);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [language]);

  const handleConsent = () => {
    const state: ConsentState = {
      granted: true,
      timestamp: getCurrentUtcTimestamp(),
    };
    try {
      localStorage.setItem(CONSENT_STORAGE_KEY, JSON.stringify(state));
    } catch (err) {
      // Storage may be unavailable (private mode, quota). Still proceed so the
      // radio is usable; the app can re-ask next launch if nothing persisted.
      console.error('Failed to persist consent state:', err);
    }
    onConsent();
  };

  return (
    <button
      type="button"
      onClick={handleConsent}
      aria-label="Tap to agree and start"
      style={{
        width: '100vw',
        height: '100vh',
        touchAction: 'none',
        border: 'none',
        margin: 0,
        padding: 0,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: '#000000',
        color: '#ffffff',
        fontSize: '64px',
        fontWeight: 700,
        lineHeight: 1.3,
        textAlign: 'center',
        cursor: 'pointer',
        WebkitTapHighlightColor: 'transparent',
        userSelect: 'none',
      }}
    >
      {/* Decorative only — the audio explains everything; reading is never required. */}
      <span aria-hidden="true">✓</span>
    </button>
  );
}

export default ConsentScreen;
