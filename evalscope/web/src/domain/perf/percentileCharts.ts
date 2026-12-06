/**
 * The charts over the percentile table of one run, as chart descriptions.
 *
 * The table comes as rows keyed by column name; its "Percentiles" column names the
 * levels (min, 1%, 5%, ...) and every other column holds a measured value per level.
 */
import type { ChartDef, ChartSpec, Series } from '../../charts/spec'
import { CHART_COLORS } from '../../charts/spec'
import { LARGE_MILLISECONDS, SECONDS, SMALL_MILLISECONDS, TOKEN_TIME_AXIS, TOKENS, TTFT_AXIS } from './requestCharts'

type Row = Record<string, unknown>

const LEVELS = 'Percentiles'
const THROUGHPUT_PRECISE: Partial<Series> = { unit: 'tok/s', decimals: 2 }
const THROUGHPUT_TOTAL: Partial<Series> = { unit: 'tok/s', decimals: 1 }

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
    typeof row[column] === 'number' && Number.isFinite(row[column]) ? row[column] : null,
  ])
  if (points.every(([, value]) => value === null)) return undefined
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

  // Throughput percentiles: output/decode speeds share the left axis; total throughput
  // (which includes long prompts) can be orders of magnitude larger and gets the right axis.
  if (inputOnly) {
    const inputThroughput =
      series(rows, 'Input (tok/s)', 'Input', CHART_COLORS.green, THROUGHPUT_TOTAL) ??
      series(rows, 'Total (tok/s)', 'Total', CHART_COLORS.latency, THROUGHPUT_TOTAL)
    if (inputThroughput)
      charts.push({
        id: 'percentile_throughput',
        title: 'Throughput percentiles',
        spec: { x, panels: [{ left: 'Throughput (tok/s)', series: [inputThroughput] }] },
      })
  } else {
    const leftThroughput = [
      series(rows, 'Output (tok/s)', 'Output', CHART_COLORS.green, THROUGHPUT_PRECISE),
      series(rows, 'Decode (tok/s)', 'Decode', CHART_COLORS.yellow, THROUGHPUT_PRECISE),
    ].filter((item): item is Series => item !== undefined)
    const totalThroughput = series(rows, 'Total (tok/s)', 'Total', CHART_COLORS.latency, THROUGHPUT_TOTAL)
    if (leftThroughput.length && totalThroughput) {
      charts.push({
        id: 'percentile_throughput',
        title: 'Throughput percentiles',
        spec: {
          x,
          panels: [
            {
              left: 'Output / Decode (tok/s)',
              right: 'Total (tok/s)',
              series: [...leftThroughput, { ...totalThroughput, side: 'right' }],
            },
          ],
        },
      })
    } else if (leftThroughput.length || totalThroughput) {
      const fallback = leftThroughput.length ? leftThroughput : totalThroughput ? [totalThroughput] : []
      charts.push({
        id: 'percentile_throughput',
        title: 'Throughput percentiles',
        spec: { x, panels: [{ left: 'Throughput (tok/s)', series: fallback }] },
      })
    }
  }

  // Token length percentiles: input and output tokens typically differ by orders of magnitude,
  // so each gets its own axis when both are present.
  const inputTokens = series(rows, 'Input tokens', 'Input tokens', CHART_COLORS.purple, TOKENS)
  const outputTokens = inputOnly
    ? undefined
    : series(rows, 'Output tokens', 'Output tokens', CHART_COLORS.green, TOKENS)
  if (inputTokens && outputTokens) {
    charts.push({
      id: 'percentile_tokens',
      title: 'Token length percentiles',
      spec: {
        x,
        panels: [
          {
            left: 'Input tokens',
            right: 'Output tokens',
            series: [inputTokens, { ...outputTokens, side: 'right' }],
          },
        ],
      },
    })
  } else if (inputTokens || outputTokens) {
    const single = (inputTokens ?? outputTokens)!
    charts.push({
      id: 'percentile_tokens',
      title: 'Token length percentiles',
      spec: { x, panels: [{ left: single.name, series: [single] }] },
    })
  }

  return charts
}
