/**
 * Audio service for Kampong Wire Radio.
 *
 * Handles programme playback, beep tones, and talk-back recording.
 * Volume is set loud enough to hear across a room (0.9).
 */

/**
 * Plays a programme audio file.
 * Volume 0.9 — loud enough to hear across a room.
 */
export async function playProgramme(url: string): Promise<void> {
  const audio = new Audio(url);
  audio.volume = 0.9;
  return new Promise((resolve, reject) => {
    audio.onended = () => resolve();
    audio.onerror = (err) => {
      console.error('Audio playback failed:', err);
      reject(err);
    };
    audio.play().catch(reject);
  });
}

/**
 * Plays a soft beep using the Web Audio API.
 * start = 800 Hz, end = 600 Hz, 150 ms duration.
 */
export async function playBeep(type: 'start' | 'end'): Promise<void> {
  const frequency = type === 'start' ? 800 : 600;
  const duration = 150;
  const audioContext = new AudioContext();
  const oscillator = audioContext.createOscillator();
  const gainNode = audioContext.createGain();
  oscillator.connect(gainNode);
  gainNode.connect(audioContext.destination);
  oscillator.frequency.value = frequency;
  oscillator.type = 'sine';
  gainNode.gain.setValueAtTime(0.3, audioContext.currentTime);
  gainNode.gain.exponentialRampToValueAtTime(0.01, audioContext.currentTime + duration / 1000);
  oscillator.start();
  oscillator.stop(audioContext.currentTime + duration / 1000);
  return new Promise(resolve => {
    setTimeout(() => { audioContext.close(); resolve(); }, duration);
  });
}

/**
 * Requests microphone access, starts recording, and returns the MediaRecorder.
 */
export async function startRecording(): Promise<MediaRecorder> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const options = { mimeType: 'audio/mp4' };
  const recorder = new MediaRecorder(stream, options);
  recorder.start();
  return recorder;
}

/**
 * Stops recording and resolves with the complete audio blob (audio/mp4).
 */
export function stopRecording(recorder: MediaRecorder): Promise<Blob> {
  return new Promise((resolve) => {
    const chunks: Blob[] = [];
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) chunks.push(event.data);
    };
    recorder.onstop = () => {
      const blob = new Blob(chunks, { type: 'audio/mp4' });
      recorder.stream.getTracks().forEach(track => track.stop());
      resolve(blob);
    };
    recorder.stop();
  });
}

/**
 * Rough duration estimate based on AAC bitrate (~128 kbps = 16 KB/s).
 * Returns milliseconds.
 */
export function estimateDuration(blob: Blob): number {
  const bytesPerSecond = 16000;
  return Math.round((blob.size / bytesPerSecond) * 1000);
}
