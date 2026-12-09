// Calendar days as plain yyyy-mm-dd strings. "Today" follows the browser's time zone
// unless the build sets FINTRACK_TIMEZONE (an IANA name such as "UTC" or "Europe/Berlin").
const CONFIGURED_ZONE = (import.meta.env.VITE_TIMEZONE as string | undefined) || undefined;

/** yyyy-mm-dd of the calendar day containing `at` (default: now). */
export function today(at: Date = new Date()): string {
  try {
    return at.toLocaleDateString("en-CA", { timeZone: CONFIGURED_ZONE });
  } catch {
    return at.toLocaleDateString("en-CA"); // unknown zone name: fall back to the browser's
  }
}

/** "Thu, Oct 23" for a yyyy-mm-dd. */
export function dayLabel(day: string, opts: Intl.DateTimeFormatOptions = { weekday: "short", month: "short", day: "numeric" }): string {
  return new Date(`${day}T12:00:00Z`).toLocaleDateString("en-US", { ...opts, timeZone: "UTC" });
}

/** "21:30" (24-hour, for <input type="time">) of an instant, in the configured zone. */
export function clockHHMM(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString("en-GB", { timeZone: CONFIGURED_ZONE, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  } catch {
    return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  }
}
