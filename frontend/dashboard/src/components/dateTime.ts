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
