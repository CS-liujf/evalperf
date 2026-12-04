import type { MetricIdentity, MetricSemantics } from '../../api/generated/contracts'

export const MISSING = '—'

export function metricKey(identity: MetricIdentity): string {
  const dims = Object.entries(identity.dimensions)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([k, v]) => `${k}=${JSON.stringify(v)}`)
    .join(',')
  return `${identity.name}:${identity.aggregation}${dims ? `[${dims}]` : ''}`
}

/** Round half up (not banker's rounding) so displayed scores match the backend's. */
export function roundHalfUp(value: number, precision: number): number {
  if (!Number.isFinite(value)) return value
  const p = Math.max(precision, 0)
  const shifted = Number(`${value}e${p}`)
  if (Number.isFinite(shifted)) {
    const rounded = Number(`${Math.round(shifted)}e${-p}`)
    if (Number.isFinite(rounded)) return rounded
  }
  const factor = 10 ** p
  return Math.round(value * factor) / factor
}

function joinUnit(text: string, unit: string | null | undefined, kind: string): string {
  const u = unit ?? ''
  if (!u) return text
  return kind === 'percent' ? `${text}${u}` : `${text} ${u}`
}

/**
 * Format a raw score for display using its semantics (display multiplier,
 * precision and unit). Percent-kind metrics may carry a multiplier such as
 * 100, so never assume the raw value is already on the display scale.
 */
export function formatScore(value: number | null | undefined, semantics?: MetricSemantics | null): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return MISSING
  if (!semantics) return String(roundHalfUp(value, 4))
  const scaled = value * (semantics.display_multiplier ?? 1)
  return joinUnit(
    String(roundHalfUp(scaled, semantics.display_precision) || 0),
    semantics.display_unit,
    semantics.display_kind,
  )
}

export function directionArrow(semantics?: MetricSemantics | null): string {
  if (semantics?.direction === 'higher_is_better') return '↑'
  if (semantics?.direction === 'lower_is_better') return '↓'
  return ''
}

export function metricLabel(name: string, semantics?: MetricSemantics | null): string {
  if (!semantics) return name
  if (semantics.kind === 'diagnostic') return semantics.display_name ?? name
  return `${semantics.metric_name} ${directionArrow(semantics)}`.trim()
}
