import { AppConfig } from '../types';

/**
 * Generates a device ID and persists it in localStorage so the same device
 * keeps the same ID across page loads and app restarts.
 */
export function generateDeviceId(): string {
  const stored = localStorage.getItem('deviceId');
  if (stored) return stored;

  const id = `device-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;
  localStorage.setItem('deviceId', id);
  return id;
}

/**
 * Loads application configuration with a three-tier fallback:
 *
 * 1. Vite environment variables (injected at build time).
 * 2. Runtime `public/config.json` (supports kiosk-deployment without rebuilding).
 * 3. Development defaults (localhost).
 */
export async function loadConfig(): Promise<AppConfig> {
  // 1. Try environment variables (injected at build time)
  if (import.meta.env.VITE_BACKEND_URL) {
    return {
      backendUrl: import.meta.env.VITE_BACKEND_URL as string,
      authToken: import.meta.env.VITE_AUTH_TOKEN as string | undefined,
      deviceId:
        (import.meta.env.VITE_DEVICE_ID as string | undefined) ||
        generateDeviceId(),
      language:
        ((import.meta.env.VITE_LANGUAGE as string | undefined) ||
          'cantonese') as AppConfig['language'],
    };
  }

  // 2. Try runtime config file
  try {
    const response = await fetch('/config.json');
    if (response.ok) {
      const config = (await response.json()) as Partial<AppConfig>;
      return {
        backendUrl: config.backendUrl ?? 'http://localhost:5173',
        authToken: config.authToken,
        deviceId: config.deviceId || generateDeviceId(),
        language: config.language ?? 'cantonese',
      };
    }
  } catch (err) {
    console.warn('Failed to load config.json:', err);
  }

  // 3. Fall back to development defaults
  return {
    backendUrl: 'http://localhost:5173',
    deviceId: generateDeviceId(),
    language: 'cantonese',
  };
}
