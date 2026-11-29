// Backend datetimes are UTC. When serialized without an explicit offset they
// arrive as bare ISO strings; a bare `new Date(iso)` would parse them as local
// time, so we append `Z` when no zone is present (mirrors Queue/JobResultViewer).
export function parseServerDate(iso: string | null): number | null {
  if (!iso) return null
  const withZone = /([+\-]\d{2}:?\d{2}|Z)$/.test(iso) ? iso : `${iso}Z`
  const t = new Date(withZone).getTime()
  return Number.isFinite(t) ? t : null
}

export function formatDateTime(iso: string | null): string {
  const t = parseServerDate(iso)
  if (t == null) return ''
  return new Date(t).toLocaleString([], {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatDate(iso: string | null): string {
  const t = parseServerDate(iso)
  if (t == null) return ''
  return new Date(t).toLocaleDateString([], {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })
}
