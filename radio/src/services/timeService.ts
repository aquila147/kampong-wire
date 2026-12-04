const SGT_OFFSET_MS = 8 * 60 * 60 * 1000; // UTC+8

export function utcToSgt(utcDate: Date): Date {
  return new Date(utcDate.getTime() + SGT_OFFSET_MS);
}

export function sgtToUtc(sgtDate: Date): Date {
  return new Date(sgtDate.getTime() - SGT_OFFSET_MS);
}

export function parseScheduledTime(timeStr: string): Date {
  // Expected format: "08:00:00+08:00" (SGT)
  // Returns Date in UTC

  const match = timeStr.match(/^(\d{2}):(\d{2}):(\d{2})\+08:00$/);
  if (!match) {
    throw new Error(`Invalid scheduled time format: ${timeStr}`);
  }

  const [, hours, minutes, seconds] = match;

  const now = new Date();
  const sgtNow = utcToSgt(now);

  // Build scheduled time for today in SGT
  const sgtScheduled = new Date(sgtNow);
  sgtScheduled.setHours(parseInt(hours), parseInt(minutes), parseInt(seconds), 0);

  // Convert to UTC
  return sgtToUtc(sgtScheduled);
}

export function formatTimestampForDisplay(utcTimestamp: string): string {
  const utc = new Date(utcTimestamp);
  const sgt = utcToSgt(utc);

  const hours = sgt.getHours().toString().padStart(2, '0');
  const minutes = sgt.getMinutes().toString().padStart(2, '0');

  return `${hours}:${minutes}`;
}

export function getCurrentUtcTimestamp(): string {
  return new Date().toISOString();
}
