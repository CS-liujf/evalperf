/**
 * Client-side ECharts chart specifications for 2-report performance comparison
 * (Baseline vs Candidate).
 *
 * - Multi-run sweep reports produce overlaid Latency and Throughput line charts across
 *   the union of tested Parallel / Req. rate points.
 * - Selected runs produce overlaid Percentile distribution curves (Latency, TTFT, TPOT,
 *   ITL, Throughput, Token Lengths).
 * - Single-run pairs additionally produce grouped bar summary comparisons.
 */
import type { PerfDetailResponse, PerfRunItem, PerfSummaryRow } from '../../api/generated/contracts'
import type { ChartDef, ChartSpec, Series } from '../../charts/spec'
import { isInputOnlyDetail } from './compareModel'
import { LARGE_MILLISECONDS, SECONDS, SMALL_MILLISECONDS, TOKENS } from './requestCharts'

const BASELINE_COLORS = { light: '#0284c7', dark: '#38bdf8' }
const CANDIDATE_COLORS = { light: '#ea580c', dark: '#fb923c' }

const RPS_FMT: Partial<Series> = { unit: 'req/s', decimals: 3 }
const TOK_S_FMT: Partial<Series> = { unit: 'tok/s', decimals: 2 }
const PCT_FMT: Partial<Series> = { unit: '%', decimals: 1 }

function num(raw: unknown): number | null {
  if (typeof raw === 'number' && Number.isFinite(raw)) return raw
  if (typeof raw === 'string' && raw.trim() !== '') {
    const parsed = Number(raw)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

function axisKeyOf(rows: PerfSummaryRow[]): 'request_rate' | 'concurrency' {
  const openLoop = rows.some((row) => {
    const conc = num(row.values.concurrency)
    const rate = num(row.values.request_rate)
    return rate != null && rate > 0 && (conc == null || conc <= 0)
  })
  return openLoop ? 'request_rate' : 'concurrency'
}

function tickLabel(raw: unknown, idx: number): string {
  const n = num(raw)
  if (n != null) return n === -1 ? 'INF' : String(n)
  return raw != null && String(raw).trim() !== '' ? String(raw) : `Run ${idx + 1}`
}

function sortSweepTicks(ticks: string[]): string[] {
  return [...ticks].sort((a, b) => {
    const na = a === 'INF' ? Infinity : Number(a)
    const nb = b === 'INF' ? Infinity : Number(b)
    if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb
    if (na === Infinity && nb !== Infinity) return 1
    if (nb === Infinity && na !== Infinity) return -1
    return a.localeCompare(b)
  })
}

function mapRowsByTick(rows: PerfSummaryRow[], key: 'request_rate' | 'concurrency'): Map<string, PerfSummaryRow> {
  const map = new Map<string, PerfSummaryRow>()
  rows.forEach((row, idx) => {
    const label = tickLabel(row.values[key], idx)
    if (!map.has(label)) map.set(label, row)
  })
  return map
}

function buildSweepPairChart(
  id: string,
  title: string,
  yLabel: string,
  metricKey: string,
  ticks: string[],
  xLabel: string,
  bMap: Map<string, PerfSummaryRow>,
  cMap: Map<string, PerfSummaryRow>,
  baselineName: string,
  candidateName: string,
  format: Partial<Series>,
  range?: [number, number],
): ChartDef | undefined {
  const bPoints = ticks.map((t): [string, number | null] => [t, num(bMap.get(t)?.values[metricKey])])
  const cPoints = ticks.map((t): [string, number | null] => [t, num(cMap.get(t)?.values[metricKey])])
  const hasB = bPoints.some(([, v]) => v !== null)
  const hasC = cPoints.some(([, v]) => v !== null)
  if (!hasB && !hasC) return undefined

  const series: Series[] = []
  if (hasB) {
    series.push({
      name: baselineName,
      kind: 'line',
      color: BASELINE_COLORS.light,
      themeColors: BASELINE_COLORS,
      ...format,
      points: bPoints,
    })
  }
  if (hasC) {
    series.push({
      name: candidateName,
      kind: 'line',
      color: CANDIDATE_COLORS.light,
      themeColors: CANDIDATE_COLORS,
      ...format,
      points: cPoints,
    })
  }

  return {
    id,
    title,
    spec: {
      x: { label: xLabel, ticks },
      panels: [
        {
          left: yLabel,
          ...(range ? { range } : { fromZero: true }),
          series,
        },
      ],
    },
  }
}

export interface SweepCompareGroups {
  latency: ChartDef[]
  throughput: ChartDef[]
}

/**
 * Overlaid sweep curves when at least one compared report has >= 2 runs.
 * Returns empty groups if both reports are single-run or have incompatible modes.
 */
export function buildSweepCompareCharts(
  baseline: PerfDetailResponse,
  candidate: PerfDetailResponse,
  baselineName: string,
  candidateName: string,
): SweepCompareGroups {
  if (baseline.summary_rows.length < 2 && candidate.summary_rows.length < 2) {
    return { latency: [], throughput: [] }
  }
  const bInputOnly = isInputOnlyDetail(baseline)
  const cInputOnly = isInputOnlyDetail(candidate)
  if (bInputOnly !== cInputOnly) {
    return { latency: [], throughput: [] }
  }
  const inputOnly = bInputOnly

  const axisKey = axisKeyOf([...baseline.summary_rows, ...candidate.summary_rows])
  const xLabel = axisKey === 'request_rate' ? 'Req. rate (req/s)' : 'Parallel'
  const bMap = mapRowsByTick(baseline.summary_rows, axisKey)
  const cMap = mapRowsByTick(candidate.summary_rows, axisKey)
  const ticks = sortSweepTicks([...new Set([...bMap.keys(), ...cMap.keys()])])

  const make = (
    id: string,
    title: string,
    yLabel: string,
    key: string,
    fmt: Partial<Series>,
    range?: [number, number],
  ) => buildSweepPairChart(id, title, yLabel, key, ticks, xLabel, bMap, cMap, baselineName, candidateName, fmt, range)

  const latency = [
    make('cmp_sweep_avg_lat', 'Avg Latency', 'Latency (s)', 'avg_latency', SECONDS),
    make('cmp_sweep_p99_lat', 'P99 Latency', 'Latency (s)', 'p99_latency', SECONDS),
    ...(inputOnly
      ? []
      : [
          make('cmp_sweep_avg_ttft', 'Avg TTFT', 'TTFT (ms)', 'avg_ttft', LARGE_MILLISECONDS),
          make('cmp_sweep_p99_ttft', 'P99 TTFT', 'TTFT (ms)', 'p99_ttft', LARGE_MILLISECONDS),
          make('cmp_sweep_avg_tpot', 'Avg TPOT', 'TPOT (ms)', 'avg_tpot', SMALL_MILLISECONDS),
          make('cmp_sweep_p99_tpot', 'P99 TPOT', 'TPOT (ms)', 'p99_tpot', SMALL_MILLISECONDS),
        ]),
  ].filter((c): c is ChartDef => c !== undefined)

  const throughput = [
    make('cmp_sweep_rps', 'Request Throughput (RPS)', 'Throughput (req/s)', 'request_throughput', RPS_FMT),
    inputOnly
      ? make('cmp_sweep_inp_tps', 'Input Token Throughput', 'Throughput (tok/s)', 'input_token_throughput', TOK_S_FMT)
      : make(
          'cmp_sweep_out_tps',
          'Output Token Throughput',
          'Throughput (tok/s)',
          'output_token_throughput',
          TOK_S_FMT,
        ),
    make('cmp_sweep_success', 'Success Rate', 'Success Rate (%)', 'success_rate', PCT_FMT, [0, 100]),
  ].filter((c): c is ChartDef => c !== undefined)

  return { latency, throughput }
}

// ---------------------------------------------------------------------------
// Selected-run Percentile distribution overlay (Baseline vs Candidate)
// ---------------------------------------------------------------------------

function percentileMapOf(run?: PerfRunItem): Map<string, Record<string, number | null>> {
  const map = new Map<string, Record<string, number | null>>()
  if (!run?.percentile_columns?.length || !run.percentile_rows?.length) return map
  const cols = run.percentile_columns
  const levelIdx = cols.indexOf('Percentiles')
  const keyIdx = Math.max(levelIdx, 0)
  for (const row of run.percentile_rows) {
    const level = String(row[keyIdx] ?? '').trim()
    if (!level) continue
    const record: Record<string, number | null> = {}
    cols.forEach((col, i) => {
      if (i !== keyIdx) record[col] = num(row[i])
    })
    map.set(level, record)
  }
  return map
}

function buildPercentileOverlay(
  id: string,
  title: string,
  yLabel: string,
  column: string,
  levels: string[],
  bMap: Map<string, Record<string, number | null>>,
  cMap: Map<string, Record<string, number | null>>,
  baselineName: string,
  candidateName: string,
  format: Partial<Series>,
): ChartDef | undefined {
  const bPoints = levels.map((lvl): [string, number | null] => [lvl, bMap.get(lvl)?.[column] ?? null])
  const cPoints = levels.map((lvl): [string, number | null] => [lvl, cMap.get(lvl)?.[column] ?? null])
  const hasB = bPoints.some(([, v]) => v !== null)
  const hasC = cPoints.some(([, v]) => v !== null)
  if (!hasB && !hasC) return undefined

  const series: Series[] = []
  if (hasB) {
    series.push({
      name: baselineName,
      kind: 'line',
      color: BASELINE_COLORS.light,
      themeColors: BASELINE_COLORS,
      ...format,
      points: bPoints,
    })
  }
  if (hasC) {
    series.push({
      name: candidateName,
      kind: 'line',
      color: CANDIDATE_COLORS.light,
      themeColors: CANDIDATE_COLORS,
      ...format,
      points: cPoints,
    })
  }

  return {
    id,
    title,
    spec: {
      x: { label: 'Percentile', ticks: levels },
      panels: [{ left: yLabel, fromZero: true, series }],
    },
  }
}

/**
 * Overlaid Percentile distribution charts (Latency, TTFT, TPOT, ITL, Throughput, Token Lengths)
 * comparing the selected Baseline run and Candidate run.
 */
export function buildPercentileCompareCharts(
  baselineRun: PerfRunItem | undefined,
  candidateRun: PerfRunItem | undefined,
  inputOnly: boolean,
  baselineName: string,
  candidateName: string,
): ChartDef[] {
  const bMap = percentileMapOf(baselineRun)
  const cMap = percentileMapOf(candidateRun)
  const levels = [...new Set([...bMap.keys(), ...cMap.keys()])]
  if (!levels.length) return []

  const make = (id: string, title: string, yLabel: string, col: string, fmt: Partial<Series>) =>
    buildPercentileOverlay(id, title, yLabel, col, levels, bMap, cMap, baselineName, candidateName, fmt)

  const charts = [
    make('cmp_pct_latency', 'Latency Percentiles', 'Latency (s)', 'Latency (s)', SECONDS),
    ...(inputOnly
      ? [make('cmp_pct_inp_tps', 'Input Throughput Percentiles', 'Throughput (tok/s)', 'Input (tok/s)', TOK_S_FMT)]
      : [
          make('cmp_pct_ttft', 'TTFT Percentiles', 'TTFT (ms)', 'TTFT (ms)', LARGE_MILLISECONDS),
          make('cmp_pct_tpot', 'TPOT Percentiles', 'TPOT (ms)', 'TPOT (ms)', SMALL_MILLISECONDS),
          make('cmp_pct_itl', 'ITL Percentiles', 'ITL (ms)', 'ITL (ms)', SMALL_MILLISECONDS),
          make('cmp_pct_out_tps', 'Output Throughput Percentiles', 'Throughput (tok/s)', 'Output (tok/s)', TOK_S_FMT),
        ]),
    make('cmp_pct_inp_tok', 'Input Tokens Percentiles', 'Tokens', 'Input tokens', TOKENS),
    ...(inputOnly ? [] : [make('cmp_pct_out_tok', 'Output Tokens Percentiles', 'Tokens', 'Output tokens', TOKENS)]),
  ].filter((c): c is ChartDef => c !== undefined)

  return charts
}

// ---------------------------------------------------------------------------
// Single-run grouped bar summary comparison
// ---------------------------------------------------------------------------

function buildGroupedBarChart(
  id: string,
  title: string,
  yLabel: string,
  items: Array<{ label: string; baseline: number | null; candidate: number | null }>,
  baselineName: string,
  candidateName: string,
  format: Partial<Series>,
): ChartDef | undefined {
  const valid = items.filter((item) => item.baseline !== null || item.candidate !== null)
  if (!valid.length) return undefined

  const ticks = valid.map((item) => item.label)
  const x: ChartSpec['x'] = { label: 'Metric', ticks }
  const series: Series[] = [
    {
      name: baselineName,
      kind: 'bar',
      color: BASELINE_COLORS.light,
      themeColors: BASELINE_COLORS,
      ...format,
      points: valid.map((item) => [item.label, item.baseline]),
    },
    {
      name: candidateName,
      kind: 'bar',
      color: CANDIDATE_COLORS.light,
      themeColors: CANDIDATE_COLORS,
      ...format,
      points: valid.map((item) => [item.label, item.candidate]),
    },
  ]

  return {
    id,
    title,
    spec: {
      x,
      panels: [{ left: yLabel, fromZero: true, series }],
    },
  }
}

/**
 * Grouped bar summary charts for comparing two individual runs side-by-side.
 * Ideal for single-run reports where a sweep line chart would only have 1 point.
 */
export function buildSummaryBarCompareCharts(
  baselineRow: PerfSummaryRow | undefined,
  candidateRow: PerfSummaryRow | undefined,
  inputOnly: boolean,
  baselineName: string,
  candidateName: string,
): ChartDef[] {
  if (!baselineRow && !candidateRow) return []
  const pick = (row: PerfSummaryRow | undefined, key: string) => num(row?.values[key])

  const charts: Array<ChartDef | undefined> = [
    buildGroupedBarChart(
      'cmp_bar_latency',
      'Latency Summary',
      'Latency (s)',
      [
        {
          label: 'Avg Latency',
          baseline: pick(baselineRow, 'avg_latency'),
          candidate: pick(candidateRow, 'avg_latency'),
        },
        {
          label: 'P99 Latency',
          baseline: pick(baselineRow, 'p99_latency'),
          candidate: pick(candidateRow, 'p99_latency'),
        },
      ],
      baselineName,
      candidateName,
      SECONDS,
    ),
  ]

  if (!inputOnly) {
    charts.push(
      buildGroupedBarChart(
        'cmp_bar_ttft',
        'TTFT Summary',
        'TTFT (ms)',
        [
          { label: 'Avg TTFT', baseline: pick(baselineRow, 'avg_ttft'), candidate: pick(candidateRow, 'avg_ttft') },
          { label: 'P99 TTFT', baseline: pick(baselineRow, 'p99_ttft'), candidate: pick(candidateRow, 'p99_ttft') },
        ],
        baselineName,
        candidateName,
        LARGE_MILLISECONDS,
      ),
      buildGroupedBarChart(
        'cmp_bar_tpot',
        'TPOT Summary',
        'TPOT (ms)',
        [
          { label: 'Avg TPOT', baseline: pick(baselineRow, 'avg_tpot'), candidate: pick(candidateRow, 'avg_tpot') },
          { label: 'P99 TPOT', baseline: pick(baselineRow, 'p99_tpot'), candidate: pick(candidateRow, 'p99_tpot') },
        ],
        baselineName,
        candidateName,
        SMALL_MILLISECONDS,
      ),
    )
  }

  charts.push(
    buildGroupedBarChart(
      'cmp_bar_throughput',
      'Throughput Summary',
      inputOnly ? 'Input Throughput (tok/s)' : 'Output Throughput (tok/s)',
      inputOnly
        ? [
            {
              label: 'Input tok/s',
              baseline: pick(baselineRow, 'input_token_throughput'),
              candidate: pick(candidateRow, 'input_token_throughput'),
            },
          ]
        : [
            {
              label: 'Gen. tok/s',
              baseline: pick(baselineRow, 'output_token_throughput'),
              candidate: pick(candidateRow, 'output_token_throughput'),
            },
          ],
      baselineName,
      candidateName,
      TOK_S_FMT,
    ),
  )

  return charts.filter((c): c is ChartDef => c !== undefined)
}
