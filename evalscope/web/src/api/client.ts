export async function api<T>(
  path: string,
  params: Record<string, unknown> = {},
  signal?: AbortSignal,
  method = 'GET',
): Promise<T> {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params))
    if (value !== undefined && value !== null && value !== '') query.set(key, String(value))
  const response = await fetch(`${path}?${query}`, { signal, method })
  const body = await response.json().catch(() => ({ error: `HTTP ${response.status}` }))
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`)
  return body as T
}
export function format(value: unknown, digits = 2): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number')
    return Number.isFinite(value) ? value.toLocaleString(undefined, { maximumFractionDigits: digits }) : '—'
  return String(value)
}
