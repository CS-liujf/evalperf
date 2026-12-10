/**
 * Overview sweep charts across the runs of one performance report, as library-agnostic
 * chart descriptions rendered via ECharts (`ChartCard.vue`).
 *
 * Uses a discrete category x-axis built strictly from the measured run points so
 * only actual tested Parallel / Req. rate values appear as ticks (no interpolated ticks).
 */
import type { PerfSummaryRow } from '../../api/generated/contracts'
import type { ChartDef, ChartSpec, Series } from '../../charts/spec'
import { CHART_COLORS } from '../../charts/spec'
import { LARGE_MILLISECONDS, SECONDS, SMALL_MILLISECONDS } from './requestCharts'

const RPS: Partial<Series> = { unit: 'req/s', decimals: 3 }
const TOK_S: Partial<Series> = { unit: 'tok/s', decimals: 2 }
const PCT: Partial<Series> = { unit: '%', decimals: 1 }

function numericValue(raw: unknown): number | null {
  if (typeof raw === 'number' && Number.isFinite(raw)) return raw
  if (typeof raw === 'string' && raw.trim() !== '') {
    const parsed = Number(raw)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

function resolveSweepAxis(rows: PerfSummaryRow[]): { label: string; ticks: string[] } {
  const isOpenLoop = rows.some((row) => {
    const conc = numericValue(row.values.concurrency)
    const rate = numericValue(row.values.request_rate)
    return rate != null && rate > 0 && (conc == null || conc <= 0)
  })
  const key = isOpenLoop ? 'request_rate' : 'concurrency'
  const label = isOpenLoop ? 'Req. rate (req/s)' : 'Parallel'
  const rawTicks = rows.map((row, idx) => {
    const num = numericValue(row.values[key])
    if (num != null) return String(num)
    const raw = row.values[key]
    return raw != null && String(raw).trim() !== '' ? String(raw) : `Run ${idx + 1}`
  })
  // Disambiguate duplicate x labels (e.g. multiple runs with the same Parallel) so ECharts plots each distinctly.
  const counts = new Map<string, number>()
  for (const t of rawTicks) counts.set(t, (counts.get(t) ?? 0) + 1)
  const seen = new Map<string, number>()
  const ticks = rawTicks.map((t) => {
    if ((counts.get(t) ?? 0) <= 1) return t
    const n = (seen.get(t) ?? 0) + 1
    seen.set(t, n)
    return `${t} (#${n})`
  })
  return { label, ticks }
}

function lineSeries(
  rows: PerfSummaryRow[],
  ticks: string[],
  key: string,
  name: string,
  color: string,
  format: Partial<Series> = {},
): Series | undefined {
  const points = rows.map((row, i): [string, number | null] => [ticks[i], numericValue(row.values[key])])
  if (points.every(([, value]) => value === null)) return undefined
  return { name, kind: 'line', color, ...format, points }
}

/** Sweep chart cards shown inside Overview › Summary › Charts. */
export function sweepCharts(rows: PerfSummaryRow[], inputOnly: boolean): ChartDef[] {
  if (rows.length < 2) return []

  const { label, ticks } = resolveSweepAxis(rows)
  const x: ChartSpec['x'] = { label, ticks }
  const charts: ChartDef[] = []

  const latencySeries = [
    lineSeries(rows, ticks, 'avg_latency', 'Avg Latency', CHART_COLORS.latency, SECONDS),
    lineSeries(rows, ticks, 'p99_latency', 'P99 Latency', CHART_COLORS.red, SECONDS),
  ].filter((s): s is Series => s !== undefined)
  if (latencySeries.length) {
    charts.push({
      id: 'sweep_latency',
      title: 'Latency',
      spec: { x, panels: [{ left: 'Latency (s)', fromZero: true, series: latencySeries }] },
    })
  }

  const rps = lineSeries(rows, ticks, 'request_throughput', 'Request throughput', CHART_COLORS.green, RPS)
  if (rps) {
    charts.push({
      id: 'sweep_rps',
      title: 'Request throughput',
      spec: { x, panels: [{ left: 'Throughput (req/s)', fromZero: true, series: [rps] }] },
    })
  }

  const throughput = inputOnly
    ? lineSeries(rows, ticks, 'input_token_throughput', 'Input throughput', CHART_COLORS.purple, TOK_S)
    : lineSeries(rows, ticks, 'output_token_throughput', 'Gen. tok/s', CHART_COLORS.purple, TOK_S)
  if (throughput) {
    charts.push({
      id: 'sweep_throughput',
      title: 'Token throughput',
      spec: { x, panels: [{ left: 'Throughput (tok/s)', fromZero: true, series: [throughput] }] },
    })
  }

  const success = lineSeries(rows, ticks, 'success_rate', 'Success rate', CHART_COLORS.green, PCT)
  if (success) {
    charts.push({
      id: 'sweep_success',
      title: 'Success rate',
      spec: { x, panels: [{ left: 'Success rate (%)', range: [0, 100], series: [success] }] },
    })
  }

  if (!inputOnly) {
    const ttftSeries = [
      lineSeries(rows, ticks, 'avg_ttft', 'Avg TTFT', CHART_COLORS.green, LARGE_MILLISECONDS),
      lineSeries(rows, ticks, 'p99_ttft', 'P99 TTFT', CHART_COLORS.red, LARGE_MILLISECONDS),
    ].filter((s): s is Series => s !== undefined)
    if (ttftSeries.length) {
      charts.push({
        id: 'sweep_ttft',
        title: 'TTFT',
        spec: { x, panels: [{ left: 'TTFT (ms)', fromZero: true, series: ttftSeries }] },
      })
    }

    const tpotSeries = [
      lineSeries(rows, ticks, 'avg_tpot', 'Avg TPOT', CHART_COLORS.yellow, SMALL_MILLISECONDS),
      lineSeries(rows, ticks, 'p99_tpot', 'P99 TPOT', CHART_COLORS.red, SMALL_MILLISECONDS),
    ].filter((s): s is Series => s !== undefined)
    if (tpotSeries.length) {
      charts.push({
        id: 'sweep_tpot',
        title: 'TPOT',
        spec: { x, panels: [{ left: 'TPOT (ms)', fromZero: true, series: tpotSeries }] },
      })
    }

    const inlineAcc = lineSeries(rows, ticks, 'inline_accuracy', 'Inline accuracy', CHART_COLORS.latency, PCT)
    if (inlineAcc) {
      charts.push({
        id: 'sweep_inline_accuracy',
        title: 'Inline accuracy',
        spec: { x, panels: [{ left: 'Accuracy (%)', range: [0, 100], series: [inlineAcc] }] },
      })
    }
  }

  return charts
}
