/**
 * Pure comparison data model for 2-report performance comparison (Baseline vs Candidate).
 *
 * Computes direction-aware metric deltas, low-sample tiering, workload mismatch alerts,
 * and symmetric configuration diffs without any UI or network dependencies.
 */
import type {
  MetricSemantics,
  PerfDetailResponse,
  PerfInlineAccuracyResponse,
  PerfRunItem,
  PerfSummaryColumn,
  PerfSummaryRow,
  PerfTraceItem,
  PerfWorkloadThroughputRow,
} from '../../api/generated/contracts'
import { formatScore, MISSING, roundHalfUp } from '../report/metricFormat'
import { resolveProvider } from './providerResolution'
import { buildTraceIdentityMap, traceIdentityKey } from './traceMatch'

export type DeltaDirection = 'higher_is_better' | 'lower_is_better' | 'none'
export type DeltaVerdict = 'improvement' | 'regression' | 'neutral' | 'incomputable'
export type SampleTier = 'critical' | 'warn' | 'ok'

export interface MetricDeltaRow {
  key: string
  label: string
  group: 'core' | 'workload' | 'inline_accuracy'
  baselineValue: number | null
  candidateValue: number | null
  baselineText: string
  candidateText: string
  absDeltaText: string
  pctDeltaText: string
  direction: DeltaDirection
  verdict: DeltaVerdict
  sampleCounts: { baseline: number | null; candidate: number | null }
  /** True when the metric is a tail percentile (P90/P95/P99) with insufficient samples. */
  deEmphasized: boolean
}

export interface ConfigDiffRow {
  key: string
  baseline: string
  candidate: string
  differs: boolean
}

const CRITICAL_SAMPLE_THRESHOLD = 30
const WARN_SAMPLE_THRESHOLD = 100
const SKIP_SUMMARY_KEYS = new Set(['concurrency', 'request_rate'])

const CONFIG_LABELS: Record<string, string> = {
  dataset_path: 'Dataset Path',
  parallel: 'Parallel',
  number: 'Number',
  rate: 'Request Rate',
  max_output_tokens: 'Max Output Tokens',
  min_output_tokens: 'Min Output Tokens',
  max_prompt_length: 'Max Prompt Length',
  min_prompt_length: 'Min Prompt Length',
}

/** Basic-info keys that are report labels or runtime measurements rather than experiment configuration. */
const VOLATILE_BASIC_KEYS = new Set([
  'Alias',
  'Total Requests',
  'Succeed Requests',
  'Failed Requests',
  'Success Rate',
  'Total Test Time',
  'Total Input Tokens',
  'Total Output Tokens',
  'Test Duration',
  'Time Taken',
  'Time Taken (s)',
])

export function isInputOnlyDetail(detail: PerfDetailResponse): boolean {
  return detail.is_embedding || ['systemone', 'autotrust'].includes(detail.api_type || '')
}

export function classifySampleSize(n: number): SampleTier {
  if (!Number.isFinite(n) || n < CRITICAL_SAMPLE_THRESHOLD) return 'critical'
  if (n < WARN_SAMPLE_THRESHOLD) return 'warn'
  return 'ok'
}

function tierRank(tier: SampleTier): number {
  return tier === 'critical' ? 2 : tier === 'warn' ? 1 : 0
}

export function worstSampleTier(counts: number[]): SampleTier {
  if (!counts.length) return 'ok'
  return counts
    .map(classifySampleSize)
    .reduce<SampleTier>((worst, tier) => (tierRank(tier) > tierRank(worst) ? tier : worst), 'ok')
}

function percentileLevel(keyOrLabel: string): 90 | 95 | 99 | null {
  const match = keyOrLabel.match(/p\s*(90|95|99)/i)
  return match ? (Number(match[1]) as 90 | 95 | 99) : null
}

function isPercentileDeEmphasized(tier: SampleTier, keyOrLabel: string): boolean {
  const level = percentileLevel(keyOrLabel)
  if (!level) return false
  if (tier === 'critical') return true
  if (tier === 'warn') return level >= 95
  return false
}

export function reportDisplayName(detail: PerfDetailResponse): string {
  return detail.alias?.trim() || detail.model || detail.path
}

export function reportSubtitle(detail: PerfDetailResponse): string {
  const identity = resolveProvider(detail)
  const endpoint = detail.basic_info?.Endpoint?.trim() || detail.basic_info?.['API Host']?.trim()
  return [detail.model, detail.dataset, endpoint || identity.provider].filter(Boolean).join(' · ')
}

export function formatReportCreatedAt(detail: PerfDetailResponse): string {
  const raw = (detail.generated_at || '').trim()
  if (!raw) return '—'
  const [date, time = ''] = raw.split('T')
  const hms = time.slice(0, 8)
  return hms ? `${date} ${hms}` : date
}

export interface MatchedRunPair {
  /** Stable key based on (parallel, normalized rate) so Swap keeps the same alignment. */
  key: string
  /** Concise label shown in the unified Run selector. */
  label: string
  /** Short badge text for card headers (e.g. 'Parallel 4'). */
  badge: string
  baselineIdx: number
  candidateIdx: number
  exactMatch: boolean
}

export interface RunPairingResult {
  pairs: MatchedRunPair[]
  /** True when at least one report has multiple runs and no (parallel, rate) matches exist. */
  noSharedMultiRuns: boolean
  /** Number of runs across both reports that do not have a matching counterpart. */
  unmatchedCount: number
}

function normalizeRate(rate: number | null | undefined): number {
  return rate == null || rate <= 0 ? -1 : rate
}

function formatRunCondition(parallel: number, rate: number | null | undefined): string {
  const pText = parallel === -1 ? 'Parallel INF' : `Parallel ${parallel}`
  const r = normalizeRate(rate)
  return r > 0 ? `${pText} · ${r} req/s` : pText
}

/**
 * Align runs between Baseline and Candidate by `(parallel, rate)`.
 *
 * - Single-run vs single-run: always yields 1 pair (allowing cross-parallel single-run
 *   comparisons with a mismatch warning).
 * - Multi-run: pairs only runs sharing the exact `(parallel, rate)` so Run-level metrics
 *   always compare equal concurrency points.
 */
export function matchRunPairs(bRuns: PerfRunItem[], cRuns: PerfRunItem[]): RunPairingResult {
  if (!bRuns.length || !cRuns.length) {
    return { pairs: [], noSharedMultiRuns: false, unmatchedCount: 0 }
  }
  if (bRuns.length === 1 && cRuns.length === 1) {
    const b = bRuns[0]
    const c = cRuns[0]
    const same = b.parallel === c.parallel && normalizeRate(b.rate) === normalizeRate(c.rate)
    const badge = same
      ? formatRunCondition(b.parallel, b.rate)
      : `${formatRunCondition(b.parallel, b.rate)} vs ${formatRunCondition(c.parallel, c.rate)}`
    return {
      pairs: [
        {
          key: 'single',
          label: badge,
          badge,
          baselineIdx: 0,
          candidateIdx: 0,
          exactMatch: same,
        },
      ],
      noSharedMultiRuns: false,
      unmatchedCount: 0,
    }
  }

  const usedC = new Set<number>()
  const pairs: MatchedRunPair[] = []
  for (let bi = 0; bi < bRuns.length; bi++) {
    const b = bRuns[bi]
    const bRate = normalizeRate(b.rate)
    const ci = cRuns.findIndex(
      (c, idx) => !usedC.has(idx) && c.parallel === b.parallel && normalizeRate(c.rate) === bRate,
    )
    if (ci < 0) continue
    usedC.add(ci)
    const c = cRuns[ci]
    const badge = formatRunCondition(b.parallel, b.rate)
    const reqInfo =
      b.total_requests === c.total_requests
        ? `${b.total_requests} reqs`
        : `B: ${b.total_requests} / C: ${c.total_requests} reqs`
    pairs.push({
      key: `p${b.parallel}_r${bRate}`,
      label: `${badge} (${reqInfo})`,
      badge,
      baselineIdx: bi,
      candidateIdx: ci,
      exactMatch: true,
    })
  }

  pairs.sort((a, b) => {
    const ba = bRuns[a.baselineIdx]
    const bb = bRuns[b.baselineIdx]
    const pa = ba.parallel === -1 ? Infinity : ba.parallel
    const pb = bb.parallel === -1 ? Infinity : bb.parallel
    if (pa !== pb) return pa - pb
    return normalizeRate(ba.rate) - normalizeRate(bb.rate)
  })

  const unmatchedCount = bRuns.length - pairs.length + (cRuns.length - pairs.length)
  return {
    pairs,
    noSharedMultiRuns: pairs.length === 0,
    unmatchedCount,
  }
}

export interface CrossRunMetricCell {
  baselineText: string
  candidateText: string
  pctDeltaText: string
  verdict: DeltaVerdict
}

export interface CrossRunSummaryRow {
  pairKey: string
  runBadge: string
  requestsText: string
  cells: Record<string, CrossRunMetricCell>
}

export interface CrossRunSummaryTable {
  columns: Array<{ key: string; label: string }>
  rows: CrossRunSummaryRow[]
}

const CROSS_RUN_PRIORITY_KEYS = [
  'request_throughput',
  'avg_latency',
  'p99_latency',
  'avg_ttft',
  'avg_tpot',
  'output_token_throughput',
  'input_token_throughput',
  'inline_accuracy',
  'success_rate',
]

/**
 * Build an overview matrix across all matched `(parallel, rate)` run pairs so users
 * can scan Baseline -> Candidate changes across every concurrency level at a glance.
 */
export function buildCrossRunSummaryTable(
  baseline: PerfDetailResponse,
  candidate: PerfDetailResponse,
  bRuns: PerfRunItem[],
  cRuns: PerfRunItem[],
  pairs: MatchedRunPair[],
): CrossRunSummaryTable {
  if (!pairs.length) return { columns: [], rows: [] }

  const colMap = new Map<string, PerfSummaryColumn>()
  for (const col of [...baseline.summary_columns, ...candidate.summary_columns]) {
    if (!colMap.has(col.key)) colMap.set(col.key, col)
  }

  const candidateCols = CROSS_RUN_PRIORITY_KEYS.map((key) => colMap.get(key)).filter(
    (c): c is PerfSummaryColumn => c !== undefined,
  )

  const activeCols = candidateCols.filter((col) =>
    pairs.some((pair) => {
      const bVal = toFiniteNumber(baseline.summary_rows[pair.baselineIdx]?.values[col.key])
      const cVal = toFiniteNumber(candidate.summary_rows[pair.candidateIdx]?.values[col.key])
      return bVal !== null || cVal !== null
    }),
  )

  const rows: CrossRunSummaryRow[] = pairs.map((pair) => {
    const bRow = baseline.summary_rows[pair.baselineIdx]
    const cRow = candidate.summary_rows[pair.candidateIdx]
    const bRun = bRuns[pair.baselineIdx]
    const cRun = cRuns[pair.candidateIdx]
    const requestsText =
      bRun && cRun
        ? bRun.total_requests === cRun.total_requests
          ? `${bRun.total_requests} reqs`
          : `B: ${bRun.total_requests} / C: ${cRun.total_requests} reqs`
        : ''

    const cells: Record<string, CrossRunMetricCell> = {}
    for (const col of activeCols) {
      const bVal = toFiniteNumber(bRow?.values[col.key])
      const cVal = toFiniteNumber(cRow?.values[col.key])
      const direction = normalizeDirection(col.semantics)
      const mult = col.semantics?.display_multiplier ?? 1
      const prec = col.semantics?.display_precision ?? 2
      const fmtUnitless = (val: number | null) =>
        val === null ? MISSING : formatPlainNumber(val * mult, prec, col.key === 'success_rate' ? '%' : undefined, true)
      cells[col.key] = {
        baselineText: fmtUnitless(bVal),
        candidateText: fmtUnitless(cVal),
        pctDeltaText: formatPercentChange(bVal, cVal),
        verdict: computeVerdict(bVal, cVal, direction),
      }
    }
    return {
      pairKey: pair.key,
      runBadge: pair.badge,
      requestsText,
      cells,
    }
  })

  return {
    columns: activeCols.map((c) => ({ key: c.key, label: c.label })),
    rows,
  }
}

// ---------------------------------------------------------------------------
// Matched Traces Comparison (Block 5)
// ---------------------------------------------------------------------------

export interface TraceMetricDelta {
  baselineValue: number | null
  candidateValue: number | null
  /** Numeric percent change for sorting; null when incomputable. */
  pctDelta: number | null
  baselineText: string
  candidateText: string
  pctDeltaText: string
  verdict: DeltaVerdict
}

export interface MatchedTraceRow {
  key: string
  displayName: string
  conversationId: string
  repeat: number
  baselineTraceId: string
  candidateTraceId: string
  baselineTurns: number
  candidateTurns: number
  turnsText: string
  latency: TraceMetricDelta
  firstTtft: TraceMetricDelta
  avgTtft: TraceMetricDelta
  avgTpot: TraceMetricDelta
  cacheHit: TraceMetricDelta
  semanticScore: TraceMetricDelta
  rawIou: TraceMetricDelta
}

export interface MatchedTracesResult {
  rows: MatchedTraceRow[]
  unmatchedBaseline: number
  unmatchedCandidate: number
  hasCacheHit: boolean
  hasSemanticScore: boolean
  hasRawIou: boolean
}

function buildTraceInlineScoreMaps(report?: PerfInlineAccuracyResponse | null): {
  semanticExact: Map<string, number>
  semanticFallback: Map<string, number>
  rawExact: Map<string, number>
  rawFallback: Map<string, number>
} {
  const perTurn = report?.per_turn ?? []
  const empty = () => ({
    semanticExact: new Map<string, number>(),
    semanticFallback: new Map<string, number>(),
    rawExact: new Map<string, number>(),
    rawFallback: new Map<string, number>(),
  })
  if (!perTurn.length) return empty()

  const acc = () => new Map<string, { sum: number; count: number }>()
  const add = (map: Map<string, { sum: number; count: number }>, key: string, val: number) => {
    const prev = map.get(key)
    if (prev) {
      prev.sum += val
      prev.count += 1
    } else {
      map.set(key, { sum: val, count: 1 })
    }
  }
  const finalize = (map: Map<string, { sum: number; count: number }>) => {
    const out = new Map<string, number>()
    for (const [k, v] of map) out.set(k, (v.sum / v.count) * 100)
    return out
  }

  const semExactAcc = acc()
  const semConvAcc = acc()
  const rawExactAcc = acc()
  const rawConvAcc = acc()

  for (const turn of perTurn) {
    const key = traceIdentityKey(turn.conversation_id, turn.repeat)
    if (typeof turn.semantic_score === 'number' && Number.isFinite(turn.semantic_score)) {
      add(semExactAcc, key, turn.semantic_score)
      add(semConvAcc, turn.conversation_id, turn.semantic_score)
    }
    if (typeof turn.score === 'number' && Number.isFinite(turn.score)) {
      add(rawExactAcc, key, turn.score)
      add(rawConvAcc, turn.conversation_id, turn.score)
    }
  }

  return {
    semanticExact: finalize(semExactAcc),
    semanticFallback: finalize(semConvAcc),
    rawExact: finalize(rawExactAcc),
    rawFallback: finalize(rawConvAcc),
  }
}

function makeTraceMetricDelta(
  bRaw: number | null | undefined,
  cRaw: number | null | undefined,
  precision: number,
  direction: DeltaDirection,
  suffix?: string,
): TraceMetricDelta {
  const bVal = toFiniteNumber(bRaw)
  const cVal = toFiniteNumber(cRaw)
  const pctDelta =
    bVal !== null && cVal !== null && Math.abs(bVal) >= 1e-12 ? ((cVal - bVal) / Math.abs(bVal)) * 100 : null
  return {
    baselineValue: bVal,
    candidateValue: cVal,
    pctDelta,
    baselineText: formatPlainNumber(bVal, precision, suffix, true),
    candidateText: formatPlainNumber(cVal, precision, suffix, true),
    pctDeltaText: formatPercentChange(bVal, cVal),
    verdict: computeVerdict(bVal, cVal, direction),
  }
}

/**
 * Intersect traces between Baseline and Candidate runs by `(conversation_id, repeat)`
 * and compute per-trace metric deltas (latency, TTFT, TPOT, cache hit, inline score).
 */
export function matchTraces(
  baselineTraces?: PerfTraceItem[] | null,
  candidateTraces?: PerfTraceItem[] | null,
  baselineInline?: PerfInlineAccuracyResponse | null,
  candidateInline?: PerfInlineAccuracyResponse | null,
): MatchedTracesResult {
  const bList = baselineTraces ?? []
  const cList = candidateTraces ?? []
  if (!bList.length || !cList.length) {
    return {
      rows: [],
      unmatchedBaseline: bList.length,
      unmatchedCandidate: cList.length,
      hasCacheHit: false,
      hasSemanticScore: false,
      hasRawIou: false,
    }
  }

  const bIdMap = buildTraceIdentityMap(bList)
  const cIdMap = buildTraceIdentityMap(cList)
  const cByKey = new Map<string, PerfTraceItem>()
  for (const trace of cList) {
    const id = cIdMap.get(trace.trace_id)
    if (!id) continue
    const key = traceIdentityKey(id.conversationId, id.repeat)
    if (!cByKey.has(key)) cByKey.set(key, trace)
  }

  const bInlineMaps = buildTraceInlineScoreMaps(baselineInline)
  const cInlineMaps = buildTraceInlineScoreMaps(candidateInline)

  const rows: MatchedTraceRow[] = []
  let hasCacheHit = false
  let hasSemanticScore = false
  let hasRawIou = false

  for (const bTrace of bList) {
    const id = bIdMap.get(bTrace.trace_id)
    if (!id) continue
    const key = traceIdentityKey(id.conversationId, id.repeat)
    const cTrace = cByKey.get(key)
    if (!cTrace) continue

    const bSemVal = bInlineMaps.semanticExact.get(key) ?? bInlineMaps.semanticFallback.get(id.conversationId) ?? null
    const cSemVal = cInlineMaps.semanticExact.get(key) ?? cInlineMaps.semanticFallback.get(id.conversationId) ?? null
    const bRawVal = bInlineMaps.rawExact.get(key) ?? bInlineMaps.rawFallback.get(id.conversationId) ?? null
    const cRawVal = cInlineMaps.rawExact.get(key) ?? cInlineMaps.rawFallback.get(id.conversationId) ?? null

    const cacheHit = makeTraceMetricDelta(bTrace.cache_hit_rate, cTrace.cache_hit_rate, 1, 'higher_is_better', '%')
    const semanticScore = makeTraceMetricDelta(bSemVal, cSemVal, 1, 'higher_is_better', '%')
    const rawIou = makeTraceMetricDelta(bRawVal, cRawVal, 1, 'higher_is_better', '%')
    if (cacheHit.baselineValue !== null || cacheHit.candidateValue !== null) hasCacheHit = true
    if (semanticScore.baselineValue !== null || semanticScore.candidateValue !== null) hasSemanticScore = true
    if (rawIou.baselineValue !== null || rawIou.candidateValue !== null) hasRawIou = true

    const displayName = id.repeat > 1 ? `${id.conversationId} #${id.repeat}` : id.conversationId
    const turnsText =
      bTrace.turn_count === cTrace.turn_count
        ? `${bTrace.turn_count} turns`
        : `B: ${bTrace.turn_count} / C: ${cTrace.turn_count} turns`

    rows.push({
      key,
      displayName,
      conversationId: id.conversationId,
      repeat: id.repeat,
      baselineTraceId: bTrace.trace_id,
      candidateTraceId: cTrace.trace_id,
      baselineTurns: bTrace.turn_count,
      candidateTurns: cTrace.turn_count,
      turnsText,
      latency: makeTraceMetricDelta(bTrace.trace_latency_s, cTrace.trace_latency_s, 1, 'lower_is_better'),
      firstTtft: makeTraceMetricDelta(bTrace.first_turn_ttft_ms, cTrace.first_turn_ttft_ms, 0, 'lower_is_better'),
      avgTtft: makeTraceMetricDelta(bTrace.avg_ttft_ms, cTrace.avg_ttft_ms, 0, 'lower_is_better'),
      avgTpot: makeTraceMetricDelta(bTrace.avg_tpot_ms, cTrace.avg_tpot_ms, 1, 'lower_is_better'),
      cacheHit,
      semanticScore,
      rawIou,
    })
  }

  return {
    rows,
    unmatchedBaseline: Math.max(0, bList.length - rows.length),
    unmatchedCandidate: Math.max(0, cList.length - rows.length),
    hasCacheHit,
    hasSemanticScore,
    hasRawIou,
  }
}

function toFiniteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function normalizeDirection(semantics?: MetricSemantics | null): DeltaDirection {
  if (semantics?.direction === 'higher_is_better') return 'higher_is_better'
  if (semantics?.direction === 'lower_is_better') return 'lower_is_better'
  return 'none'
}

export function computeVerdict(
  baseline: number | null,
  candidate: number | null,
  direction: DeltaDirection,
): DeltaVerdict {
  if (baseline === null || candidate === null) return 'incomputable'
  const diff = candidate - baseline
  if (direction === 'none' || Math.abs(diff) < 1e-12) return 'neutral'
  if (direction === 'higher_is_better') return diff > 0 ? 'improvement' : 'regression'
  return diff < 0 ? 'improvement' : 'regression'
}

function formatSignedNumber(value: number, precision: number, unit?: string | null, compactUnit = false): string {
  if (!Number.isFinite(value)) return MISSING
  const rounded = roundHalfUp(value, precision)
  const safe = Object.is(rounded, -0) ? 0 : rounded
  const sign = safe > 0 ? '+' : safe < 0 ? '-' : ''
  const absText = Math.abs(safe).toLocaleString('en-US', {
    minimumFractionDigits: precision,
    maximumFractionDigits: precision,
  })
  if (!unit) return `${sign}${absText}`
  return compactUnit ? `${sign}${absText}${unit}` : `${sign}${absText} ${unit}`
}

function formatPlainNumber(value: number | null, precision: number, unit?: string | null, compactUnit = false): string {
  if (value === null || !Number.isFinite(value)) return MISSING
  const rounded = roundHalfUp(value, precision)
  const safe = Object.is(rounded, -0) ? 0 : rounded
  const text = safe.toLocaleString('en-US', {
    minimumFractionDigits: precision,
    maximumFractionDigits: precision,
  })
  if (!unit) return text
  return compactUnit ? `${text}${unit}` : `${text} ${unit}`
}

function formatPercentChange(baseline: number | null, candidate: number | null): string {
  if (baseline === null || candidate === null) return MISSING
  if (Math.abs(baseline) < 1e-12) {
    return Math.abs(candidate) < 1e-12 ? '0.00%' : MISSING
  }
  const pct = ((candidate - baseline) / Math.abs(baseline)) * 100
  return formatSignedNumber(pct, 2, '%', true)
}

function formatAbsDeltaWithSemantics(
  baseline: number | null,
  candidate: number | null,
  semantics?: MetricSemantics | null,
): string {
  if (baseline === null || candidate === null) return MISSING
  const diff = (candidate - baseline) * (semantics?.display_multiplier ?? 1)
  const precision = semantics?.display_precision ?? 2
  const unit = semantics?.display_unit === '%' ? 'pp' : semantics?.display_unit
  return formatSignedNumber(diff, precision, unit, false)
}

/**
 * Build Core Performance delta rows across the union of `summary_columns` for the
 * selected Baseline and Candidate run indices.
 */
export function buildSummaryDeltas(
  baseline: PerfDetailResponse,
  candidate: PerfDetailResponse,
  baselineRowIdx = 0,
  candidateRowIdx = 0,
): MetricDeltaRow[] {
  const bRow: PerfSummaryRow | undefined = baseline.summary_rows[baselineRowIdx] ?? baseline.summary_rows[0]
  const cRow: PerfSummaryRow | undefined = candidate.summary_rows[candidateRowIdx] ?? candidate.summary_rows[0]

  const orderedCols: PerfSummaryColumn[] = []
  const seen = new Set<string>()
  for (const col of [...baseline.summary_columns, ...candidate.summary_columns]) {
    if (SKIP_SUMMARY_KEYS.has(col.key) || seen.has(col.key)) continue
    seen.add(col.key)
    orderedCols.push(col)
  }

  const rows: MetricDeltaRow[] = []
  for (const col of orderedCols) {
    const bVal = toFiniteNumber(bRow?.values[col.key])
    const cVal = toFiniteNumber(cRow?.values[col.key])
    if (bVal === null && cVal === null) continue

    const bCount = toFiniteNumber(bRow?.sample_counts[col.key])
    const cCount = toFiniteNumber(cRow?.sample_counts[col.key])
    const countsForTier = [bCount, cCount].filter((n): n is number => n !== null)
    const tier = countsForTier.length ? worstSampleTier(countsForTier) : 'ok'
    const direction = normalizeDirection(col.semantics)

    rows.push({
      key: `core:${col.key}`,
      label: col.label,
      group: 'core',
      baselineValue: bVal,
      candidateValue: cVal,
      baselineText: formatScore(bVal, col.semantics),
      candidateText: formatScore(cVal, col.semantics),
      absDeltaText: formatAbsDeltaWithSemantics(bVal, cVal, col.semantics),
      pctDeltaText: formatPercentChange(bVal, cVal),
      direction,
      verdict: computeVerdict(bVal, cVal, direction),
      sampleCounts: { baseline: bCount, candidate: cCount },
      deEmphasized: isPercentileDeEmphasized(tier, `${col.key} ${col.label}`),
    })
  }
  return rows
}

/**
 * Build Workload Throughput delta rows (Overall & Steady State) when both runs supply
 * `workload_throughput` from `/api/v1/perf/request-metrics`.
 */
export function buildWorkloadThroughputDeltas(
  baselineRows?: PerfWorkloadThroughputRow[] | null,
  candidateRows?: PerfWorkloadThroughputRow[] | null,
): MetricDeltaRow[] {
  if (!baselineRows?.length && !candidateRows?.length) return []
  const bMap = new Map((baselineRows ?? []).map((r) => [r.metric, r]))
  const cMap = new Map((candidateRows ?? []).map((r) => [r.metric, r]))
  const metrics = [...new Set([...bMap.keys(), ...cMap.keys()])]
  const out: MetricDeltaRow[] = []

  for (const metric of metrics) {
    const b = bMap.get(metric)
    const c = cMap.get(metric)
    for (const [field, suffix] of [
      ['overall', 'Overall'],
      ['steady_state', 'Steady State'],
    ] as const) {
      const bVal = toFiniteNumber(b?.[field])
      const cVal = toFiniteNumber(c?.[field])
      if (bVal === null && cVal === null) continue
      const direction: DeltaDirection = 'higher_is_better'
      out.push({
        key: `workload:${metric}:${field}`,
        label: `${metric} (${suffix})`,
        group: 'workload',
        baselineValue: bVal,
        candidateValue: cVal,
        baselineText: formatPlainNumber(bVal, 2),
        candidateText: formatPlainNumber(cVal, 2),
        absDeltaText: bVal !== null && cVal !== null ? formatSignedNumber(cVal - bVal, 2) : MISSING,
        pctDeltaText: formatPercentChange(bVal, cVal),
        direction,
        verdict: computeVerdict(bVal, cVal, direction),
        sampleCounts: { baseline: null, candidate: null },
        deEmphasized: false,
      })
    }
  }
  return out
}

/**
 * Build Inline Accuracy delta rows (Semantic Score, Raw IoU, Tool-Call Validity, Mean OSL, Output/GT Ratio)
 * when at least one side has an inline accuracy report.
 */
export function buildInlineAccuracyDeltas(
  baseline?: PerfInlineAccuracyResponse | null,
  candidate?: PerfInlineAccuracyResponse | null,
): MetricDeltaRow[] {
  if (!baseline && !candidate) return []

  const specs: Array<{
    key: string
    label: string
    pick: (r?: PerfInlineAccuracyResponse | null) => number | null
    scale: number
    precision: number
    unit: string
    absUnit: string
    compactUnit: boolean
    direction: DeltaDirection
  }> = [
    {
      key: 'semantic_score',
      label: 'Semantic Score',
      pick: (r) => toFiniteNumber(r?.semantic_score),
      scale: 100,
      precision: 2,
      unit: '%',
      absUnit: 'pp',
      compactUnit: true,
      direction: 'higher_is_better',
    },
    {
      key: 'raw_iou',
      label: 'Raw IoU',
      pick: (r) => toFiniteNumber(r?.score),
      scale: 100,
      precision: 2,
      unit: '%',
      absUnit: 'pp',
      compactUnit: true,
      direction: 'higher_is_better',
    },
    {
      key: 'tool_call_valid',
      label: 'Tool-Call Valid',
      pick: (r) => toFiniteNumber(r?.tool_call_validity_rate),
      scale: 100,
      precision: 1,
      unit: '%',
      absUnit: 'pp',
      compactUnit: true,
      direction: 'higher_is_better',
    },
    {
      key: 'mean_osl',
      label: 'Mean OSL',
      pick: (r) => toFiniteNumber(r?.osl?.mean_completion_tokens),
      scale: 1,
      precision: 1,
      unit: 'tok',
      absUnit: 'tok',
      compactUnit: false,
      direction: 'none',
    },
    {
      key: 'osl_ratio',
      label: 'Output / GT Ratio',
      pick: (r) => toFiniteNumber(r?.osl?.token_length_ratio ?? r?.osl?.char_length_ratio),
      scale: 1,
      precision: 2,
      unit: '×',
      absUnit: '×',
      compactUnit: true,
      direction: 'none',
    },
  ]

  const out: MetricDeltaRow[] = []
  const bScored = toFiniteNumber(baseline?.turns?.scored)
  const cScored = toFiniteNumber(candidate?.turns?.scored)

  for (const spec of specs) {
    const bRaw = spec.pick(baseline)
    const cRaw = spec.pick(candidate)
    if (bRaw === null && cRaw === null) continue
    const bVal = bRaw !== null ? bRaw * spec.scale : null
    const cVal = cRaw !== null ? cRaw * spec.scale : null
    out.push({
      key: `inline:${spec.key}`,
      label: spec.label,
      group: 'inline_accuracy',
      baselineValue: bVal,
      candidateValue: cVal,
      baselineText: formatPlainNumber(bVal, spec.precision, spec.unit, spec.compactUnit),
      candidateText: formatPlainNumber(cVal, spec.precision, spec.unit, spec.compactUnit),
      absDeltaText:
        bVal !== null && cVal !== null
          ? formatSignedNumber(cVal - bVal, spec.precision, spec.absUnit, spec.absUnit === '×')
          : MISSING,
      pctDeltaText: formatPercentChange(bVal, cVal),
      direction: spec.direction,
      verdict: computeVerdict(bVal, cVal, spec.direction),
      sampleCounts: { baseline: bScored, candidate: cScored },
      deEmphasized: false,
    })
  }
  return out
}

function normalizeConfigMap(detail: PerfDetailResponse): Map<string, string> {
  const map = new Map<string, string>()
  const identity = resolveProvider(detail)
  map.set('Model', detail.model || '—')
  map.set('Dataset', detail.dataset || '—')
  map.set('API Type', detail.api_type || '—')
  if (identity.provider && identity.provider !== '—') map.set('Provider', identity.provider)
  if (identity.protocol && identity.protocol !== '—') map.set('Protocol', identity.protocol)
  const endpoint = detail.basic_info?.Endpoint?.trim() || detail.basic_info?.['API Host']?.trim()
  if (endpoint) map.set('Endpoint', endpoint)

  for (const [key, value] of Object.entries(detail.basic_info ?? {})) {
    if (VOLATILE_BASIC_KEYS.has(key) || map.has(key)) continue
    if (key === 'Model Name' || key === 'API Host' || key === 'API URL') continue
    if (value !== undefined && String(value).trim() !== '') {
      map.set(key, String(value))
    }
  }

  for (const [key, rawValue] of Object.entries(detail.configuration ?? {})) {
    if (key === 'api' || key === 'dataset') continue
    const label = CONFIG_LABELS[key] ?? key
    let value = String(rawValue ?? '')
    if (key === 'rate') {
      const parts = value.split(',').map((s) => s.trim())
      if (parts.length > 0 && parts.every((p) => Number(p) === -1)) value = 'Closed loop'
    }
    if (value.trim() !== '') {
      map.set(label, value)
    }
  }
  return map
}

export function buildConfigDiff(baseline: PerfDetailResponse, candidate: PerfDetailResponse): ConfigDiffRow[] {
  const bMap = normalizeConfigMap(baseline)
  const cMap = normalizeConfigMap(candidate)
  const keys = [...new Set([...bMap.keys(), ...cMap.keys()])]
  return keys.map((key) => {
    const b = bMap.get(key) ?? ''
    const c = cMap.get(key) ?? ''
    return {
      key,
      baseline: b || MISSING,
      candidate: c || MISSING,
      differs: b !== c,
    }
  })
}

export interface CompareAlerts {
  modeConflict: boolean
  mismatchReasons: string[]
  sampleTier: SampleTier
  minSamples: number | null
}

export function evaluateCompareAlerts(
  baseline: PerfDetailResponse,
  candidate: PerfDetailResponse,
  baselineRun?: PerfRunItem,
  candidateRun?: PerfRunItem,
): CompareAlerts {
  const bInputOnly = isInputOnlyDetail(baseline)
  const cInputOnly = isInputOnlyDetail(candidate)
  const modeConflict = bInputOnly !== cInputOnly

  const mismatchReasons: string[] = []
  if (baseline.dataset !== candidate.dataset) {
    mismatchReasons.push(`Dataset differs (${baseline.dataset} vs ${candidate.dataset})`)
  }
  if (baseline.api_type !== candidate.api_type) {
    mismatchReasons.push(`API type differs (${baseline.api_type} vs ${candidate.api_type})`)
  }
  if (baselineRun && candidateRun && baselineRun.parallel !== candidateRun.parallel) {
    const fmtP = (p: number) => (p === -1 ? 'INF' : String(p))
    mismatchReasons.push(`Parallel differs (${fmtP(baselineRun.parallel)} vs ${fmtP(candidateRun.parallel)})`)
  }

  const sampleCandidates = [
    baselineRun?.total_requests ?? baseline.total_requests,
    candidateRun?.total_requests ?? candidate.total_requests,
  ].filter((n): n is number => typeof n === 'number' && Number.isFinite(n))
  const minSamples = sampleCandidates.length ? Math.min(...sampleCandidates) : null
  const sampleTier = sampleCandidates.length ? worstSampleTier(sampleCandidates) : 'ok'

  return { modeConflict, mismatchReasons, sampleTier, minSamples }
}
