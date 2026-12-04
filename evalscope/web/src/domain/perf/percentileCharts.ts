/**
 * The charts over the percentile table of one run, as chart descriptions.
 *
 * The table comes as rows keyed by column name; its "Percentiles" column names the
 * levels (min, 1%, 5%, ...) and every other column holds a measured value per level.
 */
import type { ChartDef, ChartSpec, Series } from '../../charts/spec'
import { CHART_COLORS } from '../../charts/spec'
import { LARGE_MILLISECONDS, SECONDS, SMALL_MILLISECONDS, TOKEN_TIME_AXIS, TTFT_AXIS } from './requestCharts'

type Row = Record<string, unknown>

const LEVELS = 'Percentiles'

function series(
  rows: Row[],
  column: string,
  name: string,
  color: string,
  format: Partial<Series> = {},
): Series | undefined {
  if (!rows.length || !(column in rows[0])) return undefined
  const points = rows.map((row): [string, number | null] => [
    String(row[LEVELS] ?? ''),
    typeof row[column] === 'number' ? row[column] : null,
  ])
  return { name, kind: 'line', color, ...format, points }
}

/** The chart cards of the Percentiles section, in the order they are shown. */
export function percentileCharts(rows: Row[], inputOnly: boolean): ChartDef[] {
  const x: ChartSpec['x'] = { label: 'Percentile', ticks: rows.map((row) => String(row[LEVELS] ?? '')) }
  const charts: ChartDef[] = []

  const latency = series(rows, 'Latency (s)', 'Latency', CHART_COLORS.latency, SECONDS)
  if (latency)
    charts.push({
      id: 'percentile_latency',
      title: 'Latency percentiles',
      spec: { x, panels: [{ left: 'Latency (s)', series: [latency] }] },
    })

  if (!inputOnly) {
    // The same arrangement as the time charts over requests: TTFT is far larger than the
    // per-token timings, so it has the left axis and they share the right one.
    const right: Partial<Series> = { side: 'right', ...SMALL_MILLISECONDS }
    const onRight = (item: Series | undefined): Series | undefined => (item ? { ...item, ...right } : item)
    const timing = [
      series(rows, 'TTFT (ms)', 'TTFT', CHART_COLORS.green, LARGE_MILLISECONDS),
      onRight(series(rows, 'TPOT (ms)', 'TPOT', CHART_COLORS.yellow)),
      onRight(series(rows, 'ITL (ms)', 'ITL', CHART_COLORS.purple)),
    ].filter((item): item is Series => item !== undefined)
    if (timing.length)
      charts.push({
        id: 'percentile_token',
        title: 'TTFT / TPOT / ITL percentiles',
        spec: { x, panels: [{ left: TTFT_AXIS, right: TOKEN_TIME_AXIS, series: timing }] },
      })
  }
  return charts
}
