/** The API sends UTC times, mostly without saying so ("2026-12-16T09:02:25"). */
function parseApiDate(iso: string): Date {
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(iso);
  return new Date(hasZone ? iso : `${iso}Z`);
}

/** Date and time on this computer's clock. */
export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = parseApiDate(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

export function formatDate(iso: string): string {
  return parseApiDate(iso).toLocaleDateString();
}

/** A local day and time ("2026-12-16", "00:00:00") as the UTC time the API filters by. */
export function localToApiDate(day: string, time: string): string {
  return new Date(`${day}T${time}`).toISOString().slice(0, 19);
}

export function secondsSince(iso: string): number {
  return (Date.now() - parseApiDate(iso).getTime()) / 1000;
}

const ago = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'} ago`;

/** "now", "5m ago", "3h ago", "2d ago"; older than a week as a date. For narrow columns. */
export function shortAgo(iso: string): string {
  const minutes = Math.floor((Date.now() - parseApiDate(iso).getTime()) / 60_000);
  if (Number.isNaN(minutes)) return iso;
  if (minutes < 1) return 'now';
  if (minutes < 60) return `${minutes}m ago`;
  if (minutes < 24 * 60) return `${Math.floor(minutes / 60)}h ago`;
  return minutes < 7 * 24 * 60 ? `${Math.floor(minutes / (24 * 60))}d ago` : shortDate(iso);
}

/** "Dec 31" in the language of the browser. */
export function shortDate(iso: string): string {
  return parseApiDate(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

/** "Dec 31, 2:42 PM" in the language of the browser. */
export function shortDateTime(iso: string): string {
  return parseApiDate(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

/** "Dec 31, 2026, 2:42 PM" in the language of the browser. */
export function longDateTime(iso: string): string {
  return parseApiDate(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' });
}

/** "just now", "5 minutes ago", "3 hours ago", "2 days ago"; older than a week as a date. */
export function timeAgo(iso: string): string {
  const minutes = Math.floor((Date.now() - parseApiDate(iso).getTime()) / 60_000);
  if (Number.isNaN(minutes)) return iso;
  if (minutes < 1) return 'just now';
  if (minutes < 60) return ago(minutes, 'minute');
  if (minutes < 24 * 60) return ago(Math.floor(minutes / 60), 'hour');
  const days = Math.floor(minutes / (24 * 60));
  return days === 1 ? 'yesterday' : days < 7 ? `${days} days ago` : formatDate(iso);
}
