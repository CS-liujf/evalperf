import type {
  PerfAiJudgeResponse,
  PerfAiJudgeTurn,
  PerfInlineAccuracyResponse,
  PerfInlineAccuracyTurn,
  PerfRequestMetrics,
} from '../../api/generated/contracts'
import type { MatchedTraceRow } from './compareModel'
import { traceIdentityKey } from './traceMatch'

export type HeatmapMetricKey = 'ttft' | 'tpot' | 'latency' | 'cache_hit' | 'semantic_score' | 'ai_score' | 'status'

export interface HeatmapCell {
  key: string
  traceKey: string
  traceDisplayName: string
  conversationId: string
  repeat: number
  turn: number
  baselineReq?: PerfRequestMetrics
  candidateReq?: PerfRequestMetrics
  baselineInline?: PerfInlineAccuracyTurn
  candidateInline?: PerfInlineAccuracyTurn
  baselineAi?: PerfAiJudgeTurn
  candidateAi?: PerfAiJudgeTurn
  baselineCachePct: number | null
  candidateCachePct: number | null
  baselineInlinePct: number | null
  candidateInlinePct: number | null
  baselineAiPct: number | null
  candidateAiPct: number | null
  hasFailure: boolean
  candidateFailed: boolean
  baselineFailed: boolean
  hasIntegrityWarning: boolean
  hasScoreDrop: boolean
  hasAnomaly: boolean
}

export interface HeatmapRow {
  traceKey: string
  displayName: string
  turnsText: string
  baselineTraceId: string
  candidateTraceId: string
  cells: Array<HeatmapCell | null>
  hasAnomaly: boolean
  anomalyCount: number
}

export interface HeatmapAnomaly {
  cellKey: string
  traceKey: string
  traceDisplayName: string
  turn: number
  severity: 'error' | 'warning'
  tag: string
  detail: string
  rankScore: number
  suggestedMetric: HeatmapMetricKey
}

export interface HeatmapMetricOption {
  key: HeatmapMetricKey
  label: string
}

export interface HeatmapData {
  turns: number[]
  rows: HeatmapRow[]
  cellByKey: Map<string, HeatmapCell>
  availableMetrics: HeatmapMetricOption[]
  defaultMetric: HeatmapMetricKey
  topAnomalies: HeatmapAnomaly[]
  inlineScoreLabel: string
}

export interface CellMetricDatum {
  /** Numeric value fed into ECharts visualMap (null when cell is absent). */
  value: number | null
  /** Human-readable delta summary shown in tooltips. */
  summary: string
  /** Optional anomaly overlay marker for non-status views. */
  badge: 'error' | 'warn' | null
}

/** Sentinel values used in quantitative ECharts heatmaps (always < -9000, outside real pct/pp ranges). */
export const HEATMAP_FAIL_SENTINEL = -9999
export const HEATMAP_NA_SENTINEL = -9998

export function evaluateCellMetric(cell: HeatmapCell | null, metric: HeatmapMetricKey): CellMetricDatum {
  if (!cell) return { value: null, summary: '—', badge: null }

  const overlayBadge: 'error' | 'warn' | null = cell.candidateFailed
    ? 'error'
    : cell.hasIntegrityWarning || cell.hasScoreDrop || cell.baselineFailed
      ? 'warn'
      : null

  if (metric === 'status') {
    if (cell.candidateFailed && !cell.baselineFailed) {
      return {
        value: 3,
        summary: cell.candidateReq?.status_code ? `FAIL (HTTP ${cell.candidateReq.status_code})` : 'Candidate failed',
        badge: null,
      }
    }
    if (cell.candidateFailed && cell.baselineFailed) {
      return { value: 2, summary: 'Both failed', badge: null }
    }
    if (cell.hasIntegrityWarning) {
      return { value: 1, summary: 'Output integrity warning', badge: null }
    }
    if (cell.baselineFailed && !cell.candidateFailed) {
      return { value: -1, summary: 'Fixed in Candidate', badge: null }
    }
    return { value: 0, summary: 'OK', badge: null }
  }

  if (metric === 'ttft' || metric === 'tpot' || metric === 'latency') {
    const pick = (r?: PerfRequestMetrics) =>
      metric === 'ttft' ? finite(r?.ttft_ms) : metric === 'tpot' ? finite(r?.tpot_ms) : finite(r?.latency_s)
    const bVal = pick(cell.baselineReq)
    const cVal = pick(cell.candidateReq)
    const pct = pctChange(bVal, cVal)
    if (pct == null) {
      if (cell.candidateFailed) {
        return {
          value: HEATMAP_FAIL_SENTINEL,
          summary: cell.candidateReq?.status_code
            ? `FAIL (HTTP ${cell.candidateReq.status_code})`
            : 'Candidate failed / missing',
          badge: overlayBadge,
        }
      }
      return {
        value: HEATMAP_NA_SENTINEL,
        summary: !cell.baselineReq || !cell.candidateReq ? 'Missing on one side' : 'N/A',
        badge: overlayBadge,
      }
    }
    return { value: Number(pct.toFixed(2)), summary: fmtSigned(pct, 1, '%'), badge: overlayBadge }
  }

  if (metric === 'cache_hit') {
    if (cell.baselineCachePct == null || cell.candidateCachePct == null) {
      return {
        value: cell.candidateFailed ? HEATMAP_FAIL_SENTINEL : HEATMAP_NA_SENTINEL,
        summary: cell.candidateFailed ? 'Candidate failed / missing' : 'N/A',
        badge: overlayBadge,
      }
    }
    const diff = cell.candidateCachePct - cell.baselineCachePct
    return { value: Number(diff.toFixed(2)), summary: fmtSigned(diff, 1, 'pp'), badge: overlayBadge }
  }

  if (metric === 'semantic_score' || metric === 'ai_score') {
    const bVal = metric === 'ai_score' ? cell.baselineAiPct : cell.baselineInlinePct
    const cVal = metric === 'ai_score' ? cell.candidateAiPct : cell.candidateInlinePct
    if (bVal == null || cVal == null) {
      return {
        value: cell.candidateFailed ? HEATMAP_FAIL_SENTINEL : HEATMAP_NA_SENTINEL,
        summary: cell.candidateFailed ? 'Candidate failed / missing' : 'N/A',
        badge: overlayBadge,
      }
    }
    const diff = cVal - bVal
    return { value: Number(diff.toFixed(2)), summary: fmtSigned(diff, 1, 'pp'), badge: overlayBadge }
  }

  return { value: null, summary: '—', badge: overlayBadge }
}

function finite(v: number | null | undefined): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

function cachePctOf(req?: PerfRequestMetrics): number | null {
  if (!req || req.cached_tokens == null || req.prompt_tokens <= 0) return null
  return (req.cached_tokens / req.prompt_tokens) * 100
}

function indexRequestsByTraceTurn(
  requests: PerfRequestMetrics[],
  allowedTraceIds: Set<string>,
): Map<string, Map<number, PerfRequestMetrics>> {
  const byTrace = new Map<string, PerfRequestMetrics[]>()
  for (const r of requests) {
    if (!r.trace_id || !allowedTraceIds.has(r.trace_id)) continue
    const list = byTrace.get(r.trace_id)
    if (list) list.push(r)
    else byTrace.set(r.trace_id, [r])
  }
  const out = new Map<string, Map<number, PerfRequestMetrics>>()
  for (const [tid, list] of byTrace) {
    const turnMap = new Map<number, PerfRequestMetrics>()
    list.forEach((req, idx) => {
      const turn = req.turn_index != null && req.turn_index > 0 ? req.turn_index : idx + 1
      if (!turnMap.has(turn)) turnMap.set(turn, req)
    })
    out.set(tid, turnMap)
  }
  return out
}

function indexInlineTurns(report?: PerfInlineAccuracyResponse | null): {
  byTraceId: Map<string, Map<number, PerfInlineAccuracyTurn>>
  byExact: Map<string, Map<number, PerfInlineAccuracyTurn>>
  byConv: Map<string, Map<number, PerfInlineAccuracyTurn>>
  useSemantic: boolean
} {
  const byTraceId = new Map<string, Map<number, PerfInlineAccuracyTurn>>()
  const byExact = new Map<string, Map<number, PerfInlineAccuracyTurn>>()
  const byConv = new Map<string, Map<number, PerfInlineAccuracyTurn>>()
  const perTurn = report?.per_turn ?? []
  const useSemantic = report?.semantic_score != null

  const put = (
    outer: Map<string, Map<number, PerfInlineAccuracyTurn>>,
    k: string,
    turn: number,
    item: PerfInlineAccuracyTurn,
  ) => {
    let inner = outer.get(k)
    if (!inner) {
      inner = new Map<number, PerfInlineAccuracyTurn>()
      outer.set(k, inner)
    }
    if (!inner.has(turn)) inner.set(turn, item)
  }

  for (const item of perTurn) {
    if (item.trace_id) put(byTraceId, item.trace_id, item.turn, item)
    put(byExact, traceIdentityKey(item.conversation_id, item.repeat), item.turn, item)
    put(byConv, item.conversation_id, item.turn, item)
  }
  return { byTraceId, byExact, byConv, useSemantic }
}

function indexAiJudgeTurns(report?: PerfAiJudgeResponse | null): Map<string, Map<number, PerfAiJudgeTurn>> {
  const out = new Map<string, Map<number, PerfAiJudgeTurn>>()
  for (const item of report?.per_turn ?? []) {
    const key = traceIdentityKey(item.conversation_id, item.repeat)
    let inner = out.get(key)
    if (!inner) {
      inner = new Map<number, PerfAiJudgeTurn>()
      out.set(key, inner)
    }
    inner.set(item.turn, item)
  }
  return out
}

function resolveInlineTurnMap(
  idx: ReturnType<typeof indexInlineTurns>,
  traceId: string,
  traceKey: string,
  convId: string,
): Map<number, PerfInlineAccuracyTurn> | undefined {
  return idx.byTraceId.get(traceId) ?? idx.byExact.get(traceKey) ?? idx.byConv.get(convId)
}

function pctChange(base: number | null, cand: number | null): number | null {
  if (base == null || cand == null || Math.abs(base) < 1e-12) return null
  return ((cand - base) / Math.abs(base)) * 100
}

function fmtSigned(val: number, digits: number, suffix: string): string {
  const sign = val > 0 ? '+' : ''
  return `${sign}${val.toFixed(digits)}${suffix}`
}

export function buildTraceTurnHeatmap(
  matchedRows: MatchedTraceRow[],
  baselineRequests: PerfRequestMetrics[],
  candidateRequests: PerfRequestMetrics[],
  baselineInline?: PerfInlineAccuracyResponse | null,
  candidateInline?: PerfInlineAccuracyResponse | null,
  baselineAi?: PerfAiJudgeResponse | null,
  candidateAi?: PerfAiJudgeResponse | null,
  options?: { inputOnly?: boolean; hasCachedTokens?: boolean },
): HeatmapData {
  const bTraceIds = new Set(matchedRows.map((r) => r.baselineTraceId))
  const cTraceIds = new Set(matchedRows.map((r) => r.candidateTraceId))

  const bReqIdx = indexRequestsByTraceTurn(baselineRequests, bTraceIds)
  const cReqIdx = indexRequestsByTraceTurn(candidateRequests, cTraceIds)
  const bInlineIdx = indexInlineTurns(baselineInline)
  const cInlineIdx = indexInlineTurns(candidateInline)
  const bAiIdx = indexAiJudgeTurns(baselineAi)
  const cAiIdx = indexAiJudgeTurns(candidateAi)

  const useSemantic = bInlineIdx.useSemantic || cInlineIdx.useSemantic
  const inlineScoreLabel = useSemantic ? 'Semantic' : 'Raw IoU'

  let hasAnyInline = false
  let hasAnyAi = false
  let hasAnyCache = Boolean(options?.hasCachedTokens)
  const allTurnsSet = new Set<number>()

  const rawRowCells: Array<{ row: MatchedTraceRow; byTurn: Map<number, HeatmapCell> }> = []
  const cellByKey = new Map<string, HeatmapCell>()
  const anomalies: HeatmapAnomaly[] = []

  for (const row of matchedRows) {
    const bReqs = bReqIdx.get(row.baselineTraceId)
    const cReqs = cReqIdx.get(row.candidateTraceId)
    const idKey = traceIdentityKey(row.conversationId, row.repeat)
    const bInlines = resolveInlineTurnMap(bInlineIdx, row.baselineTraceId, idKey, row.conversationId)
    const cInlines = resolveInlineTurnMap(cInlineIdx, row.candidateTraceId, idKey, row.conversationId)
    const bAis = bAiIdx.get(idKey)
    const cAis = cAiIdx.get(idKey)

    const turnNums = new Set<number>()
    for (const m of [bReqs, cReqs, bInlines, cInlines, bAis, cAis]) {
      if (!m) continue
      for (const t of m.keys()) {
        turnNums.add(t)
        allTurnsSet.add(t)
      }
    }

    const byTurn = new Map<number, HeatmapCell>()
    for (const turn of turnNums) {
      const bReq = bReqs?.get(turn)
      const cReq = cReqs?.get(turn)
      const bInl = bInlines?.get(turn)
      const cInl = cInlines?.get(turn)
      const bAi = bAis?.get(turn)
      const cAi = cAis?.get(turn)

      const bCache = cachePctOf(bReq)
      const cCache = cachePctOf(cReq)
      if (bCache != null || cCache != null) hasAnyCache = true

      const pickInline = (t?: PerfInlineAccuracyTurn): number | null => {
        if (!t) return null
        const raw = useSemantic && t.semantic_score != null ? t.semantic_score : t.score
        return finite(raw) != null ? (raw as number) * 100 : null
      }
      const bInlPct = pickInline(bInl)
      const cInlPct = pickInline(cInl)
      if (bInlPct != null || cInlPct != null) hasAnyInline = true

      const bAiPct = finite(bAi?.score) != null ? (bAi!.score as number) * 100 : null
      const cAiPct = finite(cAi?.score) != null ? (cAi!.score as number) * 100 : null
      if (bAiPct != null || cAiPct != null) hasAnyAi = true

      const baselineFailed = (bReq != null && !bReq.success) || Boolean(bInl?.missing)
      const candidateFailed = (cReq != null && !cReq.success) || Boolean(cInl?.missing) || (bReq != null && !cReq)
      const hasFailure = baselineFailed || candidateFailed

      const cDecodeErr = cReq?.decode_errors ?? 0
      const cSseErr = cReq?.sse_parse_errors ?? 0
      const bDecodeErr = bReq?.decode_errors ?? 0
      const bSseErr = bReq?.sse_parse_errors ?? 0
      const hasIntegrityWarning = cDecodeErr > 0 || cSseErr > 0 || bDecodeErr > 0 || bSseErr > 0

      const aiDrop = bAi?.grade != null && cAi?.grade != null ? bAi.grade - cAi.grade : 0
      const inlineDrop = bInlPct != null && cInlPct != null ? bInlPct - cInlPct : 0
      const hasScoreDrop = aiDrop >= 1 || inlineDrop >= 15

      const ttftPct = pctChange(finite(bReq?.ttft_ms), finite(cReq?.ttft_ms))
      const tpotPct = pctChange(finite(bReq?.tpot_ms), finite(cReq?.tpot_ms))
      const latPct = pctChange(finite(bReq?.latency_s), finite(cReq?.latency_s))
      const cacheDiff = bCache != null && cCache != null ? cCache - bCache : null

      const perfSpike =
        (ttftPct != null && ttftPct >= 25) ||
        (tpotPct != null && tpotPct >= 25) ||
        (latPct != null && latPct >= 25) ||
        (cacheDiff != null && cacheDiff <= -15)

      const hasAnomaly = hasFailure || hasIntegrityWarning || hasScoreDrop || perfSpike
      const key = `${row.key}::${turn}`
      const cell: HeatmapCell = {
        key,
        traceKey: row.key,
        traceDisplayName: row.displayName,
        conversationId: row.conversationId,
        repeat: row.repeat,
        turn,
        baselineReq: bReq,
        candidateReq: cReq,
        baselineInline: bInl,
        candidateInline: cInl,
        baselineAi: bAi,
        candidateAi: cAi,
        baselineCachePct: bCache,
        candidateCachePct: cCache,
        baselineInlinePct: bInlPct,
        candidateInlinePct: cInlPct,
        baselineAiPct: bAiPct,
        candidateAiPct: cAiPct,
        hasFailure,
        candidateFailed,
        baselineFailed,
        hasIntegrityWarning,
        hasScoreDrop,
        hasAnomaly,
      }
      byTurn.set(turn, cell)
      cellByKey.set(key, cell)

      // Collect ranked anomaly cards for quick triage above the matrix.
      if (candidateFailed && !baselineFailed) {
        const statusLabel = cReq?.status_code ? `HTTP ${cReq.status_code}` : cReq ? 'FAIL' : 'MISSING'
        const waitTxt = cReq && finite(cReq.latency_s) ? ` (${(cReq.latency_s as number).toFixed(1)}s)` : ''
        anomalies.push({
          cellKey: key,
          traceKey: row.key,
          traceDisplayName: row.displayName,
          turn,
          severity: 'error',
          tag: statusLabel,
          detail: `Candidate failed${waitTxt}`,
          rankScore: 10_000,
          suggestedMetric: 'status',
        })
      } else if (cDecodeErr > 0 || cSseErr > 0) {
        const parts: string[] = []
        if (cDecodeErr > 0) parts.push(`UTF-8×${cDecodeErr}`)
        if (cSseErr > 0) parts.push(`SSE×${cSseErr}`)
        anomalies.push({
          cellKey: key,
          traceKey: row.key,
          traceDisplayName: row.displayName,
          turn,
          severity: 'error',
          tag: parts.join(' '),
          detail: 'Candidate streaming output integrity error',
          rankScore: 8_000 + cDecodeErr * 10 + cSseErr * 10,
          suggestedMetric: 'status',
        })
      } else if (aiDrop >= 1) {
        anomalies.push({
          cellKey: key,
          traceKey: row.key,
          traceDisplayName: row.displayName,
          turn,
          severity: aiDrop >= 2 ? 'error' : 'warning',
          tag: `AI ${bAi!.grade}/3→${cAi!.grade}/3`,
          detail: `AI Judge dropped by ${aiDrop} grade(s)`,
          rankScore: 5_000 + aiDrop * 500,
          suggestedMetric: 'ai_score',
        })
      } else if (inlineDrop >= 20) {
        anomalies.push({
          cellKey: key,
          traceKey: row.key,
          traceDisplayName: row.displayName,
          turn,
          severity: inlineDrop >= 50 ? 'error' : 'warning',
          tag: `${inlineScoreLabel} -${inlineDrop.toFixed(0)}pp`,
          detail: `${bInlPct!.toFixed(0)}% → ${cInlPct!.toFixed(0)}%`,
          rankScore: 4_000 + inlineDrop * 10,
          suggestedMetric: 'semantic_score',
        })
      } else if (perfSpike) {
        const candidates: Array<{ score: number; tag: string; detail: string; metric: HeatmapMetricKey }> = []
        if (ttftPct != null && ttftPct >= 25) {
          candidates.push({
            score: ttftPct,
            tag: `TTFT ${fmtSigned(ttftPct, 0, '%')}`,
            detail: `${(bReq!.ttft_ms as number).toFixed(0)} → ${(cReq!.ttft_ms as number).toFixed(0)} ms`,
            metric: 'ttft',
          })
        }
        if (tpotPct != null && tpotPct >= 25) {
          candidates.push({
            score: tpotPct,
            tag: `TPOT ${fmtSigned(tpotPct, 0, '%')}`,
            detail: `${(bReq!.tpot_ms as number).toFixed(1)} → ${(cReq!.tpot_ms as number).toFixed(1)} ms`,
            metric: 'tpot',
          })
        }
        if (latPct != null && latPct >= 25) {
          candidates.push({
            score: latPct * 0.9,
            tag: `Lat ${fmtSigned(latPct, 0, '%')}`,
            detail: `${(bReq!.latency_s as number).toFixed(2)} → ${(cReq!.latency_s as number).toFixed(2)} s`,
            metric: 'latency',
          })
        }
        if (cacheDiff != null && cacheDiff <= -15) {
          candidates.push({
            score: Math.abs(cacheDiff) * 2,
            tag: `Cache ${fmtSigned(cacheDiff, 0, 'pp')}`,
            detail: `${bCache!.toFixed(0)}% → ${cCache!.toFixed(0)}%`,
            metric: 'cache_hit',
          })
        }
        candidates.sort((a, b) => b.score - a.score)
        if (candidates.length) {
          const top = candidates[0]
          anomalies.push({
            cellKey: key,
            traceKey: row.key,
            traceDisplayName: row.displayName,
            turn,
            severity: top.score >= 100 ? 'error' : 'warning',
            tag: top.tag,
            detail: top.detail,
            rankScore: 1_000 + top.score,
            suggestedMetric: top.metric,
          })
        }
      }
    }
    rawRowCells.push({ row, byTurn })
  }

  const turns = [...allTurnsSet].sort((a, b) => a - b)
  const rows: HeatmapRow[] = rawRowCells.map(({ row, byTurn }) => {
    const cells = turns.map((t) => byTurn.get(t) ?? null)
    let anomalyCount = 0
    for (const c of cells) {
      if (c?.hasAnomaly) anomalyCount += 1
    }
    return {
      traceKey: row.key,
      displayName: row.displayName,
      turnsText: row.turnsText,
      baselineTraceId: row.baselineTraceId,
      candidateTraceId: row.candidateTraceId,
      cells,
      hasAnomaly: anomalyCount > 0,
      anomalyCount,
    }
  })

  anomalies.sort((a, b) => b.rankScore - a.rankScore || a.turn - b.turn)

  const availableMetrics: HeatmapMetricOption[] = []
  if (!options?.inputOnly) {
    availableMetrics.push({ key: 'ttft', label: 'ΔTTFT' }, { key: 'tpot', label: 'ΔTPOT' })
  }
  availableMetrics.push({ key: 'latency', label: 'ΔLatency' })
  if (hasAnyCache) availableMetrics.push({ key: 'cache_hit', label: 'ΔCache Hit' })
  if (hasAnyInline) availableMetrics.push({ key: 'semantic_score', label: `Δ${inlineScoreLabel}` })
  if (hasAnyAi) availableMetrics.push({ key: 'ai_score', label: 'ΔAI Judge' })
  availableMetrics.push({ key: 'status', label: 'Errors & Integrity' })

  const defaultMetric: HeatmapMetricKey = options?.inputOnly ? 'latency' : 'ttft'

  return {
    turns,
    rows,
    cellByKey,
    availableMetrics,
    defaultMetric,
    topAnomalies: anomalies.slice(0, 12),
    inlineScoreLabel,
  }
}
