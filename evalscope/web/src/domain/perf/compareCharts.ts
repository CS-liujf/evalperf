/**
 * Client-side ECharts chart specifications for 2-report performance comparison
 * (Baseline vs Candidate).
 *
 * - Multi-run sweep reports produce overlaid Latency and Throughput line charts across
 *   the union of tested Parallel / Req. rate points.
 * - Selected runs produce overlaid Percentile distribution curves (Latency, TTFT, TPOT,
 *   ITL, Throughput, Token Lengths).
 */
import type {
  PerfDetailResponse,
  PerfInlineAccuracyResponse,
  PerfRequestMetrics,
  PerfRunItem,
  PerfSummaryRow,
} from '../../api/generated/contracts'
import type { ChartDef, Series } from '../../charts/spec'
import { isInputOnlyDetail, type MatchedTraceRow } from './compareModel'
import { LARGE_MILLISECONDS, SECONDS, SMALL_MILLISECONDS, TOKENS } from './requestCharts'
import { traceIdentityKey } from './traceMatch'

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
// Matched Traces Turn Profile overlay (Baseline vs Candidate)
// ---------------------------------------------------------------------------

function medianOf(values: number[]): number | null {
  if (!values.length) return null
  const sorted = [...values].sort((a, b) => a - b)
  const mid = Math.floor(sorted.length / 2)
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2
}

function meanOf(values: number[]): number | null {
  if (!values.length) return null
  return values.reduce((a, b) => a + b, 0) / values.length
}

interface TurnBuckets {
  latency: Map<number, number[]>
  ttft: Map<number, number[]>
  tpot: Map<number, number[]>
  cacheHit: Map<number, number[]>
}

function collectRequestTurns(requests: PerfRequestMetrics[], allowedTraceIds: Set<string>): TurnBuckets {
  const latency = new Map<number, number[]>()
  const ttft = new Map<number, number[]>()
  const tpot = new Map<number, number[]>()
  const cacheHit = new Map<number, number[]>()
  const fallbackTurnCounter = new Map<string, number>()

  const push = (map: Map<number, number[]>, turn: number, value: number | null | undefined) => {
    if (value == null || !Number.isFinite(value)) return
    const list = map.get(turn)
    if (list) list.push(value)
    else map.set(turn, [value])
  }

  for (const r of requests) {
    if (!r.trace_id || !allowedTraceIds.has(r.trace_id)) continue
    const nextFallback = (fallbackTurnCounter.get(r.trace_id) ?? 0) + 1
    fallbackTurnCounter.set(r.trace_id, nextFallback)
    const turn = r.turn_index != null && r.turn_index > 0 ? r.turn_index : nextFallback
    push(latency, turn, r.latency_s)
    push(ttft, turn, r.ttft_ms)
    push(tpot, turn, r.tpot_ms)
    if (r.cached_tokens != null && r.prompt_tokens > 0) {
      push(cacheHit, turn, (r.cached_tokens / r.prompt_tokens) * 100)
    }
  }
  return { latency, ttft, tpot, cacheHit }
}

interface InlineTurnBuckets {
  semantic: Map<number, number[]>
  rawIou: Map<number, number[]>
}

function collectInlineTurns(
  report: PerfInlineAccuracyResponse | null | undefined,
  allowedTraceIds: Set<string>,
  allowedKeys: Set<string>,
  allowedConvs: Set<string>,
): InlineTurnBuckets {
  const semantic = new Map<number, number[]>()
  const rawIou = new Map<number, number[]>()
  const perTurn = report?.per_turn ?? []
  if (!perTurn.length) return { semantic, rawIou }

  // Match exact trace_id first, then (conversation_id, repeat), then conversation_id fallback.
  const traceMatched = perTurn.filter((t) => t.trace_id && allowedTraceIds.has(t.trace_id))
  const exactMatched = traceMatched.length
    ? traceMatched
    : perTurn.filter((t) => allowedKeys.has(traceIdentityKey(t.conversation_id, t.repeat)))
  const scoped = exactMatched.length ? exactMatched : perTurn.filter((t) => allowedConvs.has(t.conversation_id))

  const push = (map: Map<number, number[]>, turn: number, score: number | null | undefined) => {
    if (score == null || !Number.isFinite(score)) return
    const pct = score * 100
    const list = map.get(turn)
    if (list) list.push(pct)
    else map.set(turn, [pct])
  }

  for (const turn of scoped) {
    push(semantic, turn.turn, turn.semantic_score)
    push(rawIou, turn.turn, turn.score)
  }
  return { semantic, rawIou }
}

function buildTurnOverlayChart(
  id: string,
  title: string,
  yLabel: string,
  turns: number[],
  bMap: Map<number, number[]>,
  cMap: Map<number, number[]>,
  agg: (vals: number[]) => number | null,
  baselineName: string,
  candidateName: string,
  format: Partial<Series>,
  range?: [number, number],
  kind: 'line' | 'bar' = 'line',
  wide?: boolean,
): ChartDef | undefined {
  const ticks = turns.map(String)
  const bPoints = turns.map((t, i): [string, number | null] => [ticks[i], agg(bMap.get(t) ?? [])])
  const cPoints = turns.map((t, i): [string, number | null] => [ticks[i], agg(cMap.get(t) ?? [])])
  const hasB = bPoints.some(([, v]) => v !== null)
  const hasC = cPoints.some(([, v]) => v !== null)
  if (!hasB && !hasC) return undefined

  const series: Series[] = []
  if (hasB) {
    series.push({
      name: baselineName,
      kind,
      color: BASELINE_COLORS.light,
      themeColors: BASELINE_COLORS,
      ...format,
      points: bPoints,
    })
  }
  if (hasC) {
    series.push({
      name: candidateName,
      kind,
      color: CANDIDATE_COLORS.light,
      themeColors: CANDIDATE_COLORS,
      ...format,
      points: cPoints,
    })
  }

  return {
    id,
    title,
    ...(wide ? { wide: true } : {}),
    spec: {
      x: { label: 'Turn', ticks },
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

export interface TurnProfileCompareOptions {
  inputOnly: boolean
  hasCachedTokens: boolean
  baselineName?: string
  candidateName?: string
}

/**
 * Overlaid per-turn progression charts across matched traces (P50 / Mean) or for
 * a single drilled-down trace (exact per-turn values).
 */
export function buildTurnProfileCompareCharts(
  matchedRows: MatchedTraceRow[],
  selectedTraceKey: string | null,
  baselineRequests: PerfRequestMetrics[],
  candidateRequests: PerfRequestMetrics[],
  baselineInline: PerfInlineAccuracyResponse | null | undefined,
  candidateInline: PerfInlineAccuracyResponse | null | undefined,
  options: TurnProfileCompareOptions,
): ChartDef[] {
  const activeRows = selectedTraceKey ? matchedRows.filter((r) => r.key === selectedTraceKey) : matchedRows
  if (!activeRows.length) return []

  const isSingle = activeRows.length === 1
  const bName = options.baselineName ?? 'Baseline'
  const cName = options.candidateName ?? 'Candidate'

  const bTraceIds = new Set(activeRows.map((r) => r.baselineTraceId))
  const cTraceIds = new Set(activeRows.map((r) => r.candidateTraceId))
  const traceKeys = new Set(activeRows.map((r) => r.key))
  const convIds = new Set(activeRows.map((r) => r.conversationId))

  const bReqTurns = collectRequestTurns(baselineRequests, bTraceIds)
  const cReqTurns = collectRequestTurns(candidateRequests, cTraceIds)
  const bInlineTurns = isSingle ? collectInlineTurns(baselineInline, bTraceIds, traceKeys, convIds) : null
  const cInlineTurns = isSingle ? collectInlineTurns(candidateInline, cTraceIds, traceKeys, convIds) : null

  const reqTurnSet = new Set<number>()
  for (const m of [
    bReqTurns.latency,
    cReqTurns.latency,
    bReqTurns.ttft,
    cReqTurns.ttft,
    bReqTurns.tpot,
    cReqTurns.tpot,
    bReqTurns.cacheHit,
    cReqTurns.cacheHit,
  ]) {
    for (const t of m.keys()) reqTurnSet.add(t)
  }
  const reqTurns = [...reqTurnSet].sort((a, b) => a - b)

  const semTurnSet = new Set<number>()
  const rawTurnSet = new Set<number>()
  if (bInlineTurns && cInlineTurns) {
    for (const m of [bInlineTurns.semantic, cInlineTurns.semantic]) {
      for (const t of m.keys()) semTurnSet.add(t)
    }
    for (const m of [bInlineTurns.rawIou, cInlineTurns.rawIou]) {
      for (const t of m.keys()) rawTurnSet.add(t)
    }
  }
  const semTurns = [...semTurnSet].sort((a, b) => a - b)
  const rawTurns = [...rawTurnSet].sort((a, b) => a - b)

  if (!reqTurns.length && !semTurns.length && !rawTurns.length) return []

  const p50Suffix = isSingle ? '' : ' (P50)'

  if (options.inputOnly) {
    if (!reqTurns.length) return []
    const lat = buildTurnOverlayChart(
      'cmp_turn_latency',
      `Latency by Turn${p50Suffix}`,
      'Latency (s)',
      reqTurns,
      bReqTurns.latency,
      cReqTurns.latency,
      medianOf,
      bName,
      cName,
      SECONDS,
    )
    return lat ? [lat] : []
  }

  const charts: Array<ChartDef | undefined> = []
  if (reqTurns.length) {
    charts.push(
      buildTurnOverlayChart(
        'cmp_turn_ttft',
        `TTFT by Turn${p50Suffix}`,
        'TTFT (ms)',
        reqTurns,
        bReqTurns.ttft,
        cReqTurns.ttft,
        medianOf,
        bName,
        cName,
        LARGE_MILLISECONDS,
      ),
      buildTurnOverlayChart(
        'cmp_turn_tpot',
        `TPOT by Turn${p50Suffix}`,
        'TPOT (ms)',
        reqTurns,
        bReqTurns.tpot,
        cReqTurns.tpot,
        medianOf,
        bName,
        cName,
        SMALL_MILLISECONDS,
      ),
    )

    if (options.hasCachedTokens) {
      charts.push(
        buildTurnOverlayChart(
          'cmp_turn_cache',
          `Cache Hit by Turn${p50Suffix}`,
          'Cache Hit (%)',
          reqTurns,
          bReqTurns.cacheHit,
          cReqTurns.cacheHit,
          medianOf,
          bName,
          cName,
          PCT_FMT,
          [0, 100],
        ),
      )
    }
  }

  if (bInlineTurns && cInlineTurns && semTurns.length) {
    charts.push(
      buildTurnOverlayChart(
        'cmp_turn_semantic',
        'Semantic Score by Turn',
        'Score (%)',
        semTurns,
        bInlineTurns.semantic,
        cInlineTurns.semantic,
        meanOf,
        bName,
        cName,
        PCT_FMT,
        [0, 100],
        'bar',
        true,
      ),
    )
  }

  if (bInlineTurns && cInlineTurns && rawTurns.length) {
    charts.push(
      buildTurnOverlayChart(
        'cmp_turn_raw_iou',
        `${semTurns.length ? 'Raw IoU' : 'Inline Accuracy'} by Turn`,
        'Score (%)',
        rawTurns,
        bInlineTurns.rawIou,
        cInlineTurns.rawIou,
        meanOf,
        bName,
        cName,
        PCT_FMT,
        [0, 100],
        'bar',
        true,
      ),
    )
  }

  return charts.filter((c): c is ChartDef => c !== undefined)
}
