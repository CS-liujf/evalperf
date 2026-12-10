/**
 * The charts over the requests of one run, as chart descriptions.
 *
 * Everything about what these charts show is decided here: which series, which axis
 * each one is scaled against, how the x axis is labelled, in what order the cards
 * appear. Nothing here knows which library draws them.
 */

import type { PerfRequestMetrics, PerfTraceItem } from '../../api/generated/contracts'
import type { ChartDef, ChartSpec, Series, TooltipDetail } from '../../charts/spec'
import { CHART_COLORS } from '../../charts/spec'
import {
  computeInFlightAtStart,
  turnProfileContextSpec,
  turnProfileTimingSpec,
  wallClockTimelineSpec,
} from './multiTraceCharts'

type Requests = PerfRequestMetrics[]
type Pick = (request: PerfRequestMetrics) => number | null | undefined

// The two axes of the time charts: TTFT on the left, the per-token timings, an order
// of magnitude smaller, on the right.
export const TTFT_AXIS = 'TTFT (ms)'
export const TOKEN_TIME_AXIS = 'TPOT / ITL (ms)'

/** A missing timing is drawn as 0, so a failed request stays on the line. */
const orZero = (value: number | null | undefined) => value ?? 0

/** Requests are counted from 1, as the Index column of the table counts them. */
const requestNumber = (index: number) => index + 1

// How a value of each kind is written in a tooltip. Shared with the percentile charts,
// which show the same measures.
export const SECONDS: Partial<Series> = { unit: 's', decimals: 1 }
export const LARGE_MILLISECONDS: Partial<Series> = { unit: 'ms', decimals: 0 }
export const SMALL_MILLISECONDS: Partial<Series> = { unit: 'ms', decimals: 1 }
export const TOKENS: Partial<Series> = { unit: 'tokens', decimals: 0 }

interface SequenceContext {
  /** X coordinate for each item in ``requests`` (1..N for request index, or turn_index when drilled down). */
  xPositions: number[]
  xLabel: string
  /** Indices (into ``requests``) where a new trace starts (index > 0). */
  traceBreaks: Set<number>
  markLines?: Array<{ x: number; label?: string }>
  pointDetailsByX?: Record<number, TooltipDetail[] | undefined>
}

function shortTraceLabel(traceId: string, convId?: string | null): string {
  const raw = convId || traceId
  return raw.length > 22 ? `${raw.slice(0, 20)}…` : raw
}

function buildSequenceContext(
  requests: Requests,
  options: { drilledDown: boolean; multiTraceSequence: boolean },
): SequenceContext {
  const xPositions = options.drilledDown
    ? requests.map((r, i) => (r.turn_index != null && r.turn_index > 0 ? r.turn_index : i + 1))
    : requests.map((_, i) => requestNumber(i))
  const xLabel = options.drilledDown ? 'Turn' : 'Request Index'

  const traceBreaks = new Set<number>()
  const markLines: Array<{ x: number; label?: string }> = []
  if (options.multiTraceSequence) {
    let traceOrdinal = 1
    for (let i = 1; i < requests.length; i++) {
      const prevTid = requests[i - 1].trace_id
      const curTid = requests[i].trace_id
      if (curTid && curTid !== prevTid) {
        traceOrdinal += 1
        traceBreaks.add(i)
        markLines.push({ x: xPositions[i] - 0.5, label: `T${traceOrdinal}` })
      }
    }
  }

  let hasDetails = false
  const pointDetailsByX: Record<number, TooltipDetail[] | undefined> = {}
  requests.forEach((request, i) => {
    const details: TooltipDetail[] = []
    if (options.multiTraceSequence && request.trace_id) {
      const traceName = shortTraceLabel(request.trace_id, request.conversation_id)
      const turnPart = request.turn_index != null ? ` · Turn #${request.turn_index}` : ''
      details.push(`Trace: ${traceName}${turnPart}`)
    } else if (options.drilledDown) {
      details.push(`Global Request #${request.index + 1}`)
    }
    const chunkSummary =
      request.sse_chunks != null
        ? `${request.sse_chunks.toLocaleString('en-US')} chunks / ${request.completion_tokens.toLocaleString('en-US')} tokens`
        : undefined
    if (request.first_output_type) {
      details.push({
        label: 'First output:',
        code: request.first_output_type,
        ...(chunkSummary ? { lines: [chunkSummary] } : {}),
      })
    } else if (chunkSummary) {
      details.push(`Stream: ${chunkSummary}`)
    }
    if (details.length) {
      hasDetails = true
      pointDetailsByX[xPositions[i]] = details
    }
  })

  return {
    xPositions,
    xLabel,
    traceBreaks,
    ...(markLines.length ? { markLines } : {}),
    ...(hasDetails ? { pointDetailsByX } : {}),
  }
}

/** Insert null gap markers before trace boundaries so line/area series never bridge unrelated traces. */
function pointsWithBreaks(ctx: SequenceContext, values: Array<number | null>): Array<[number, number | null]> {
  const out: Array<[number, number | null]> = []
  for (let i = 0; i < values.length; i++) {
    if (ctx.traceBreaks.has(i) && i > 0) {
      out.push([(ctx.xPositions[i - 1] + ctx.xPositions[i]) / 2, null])
    }
    out.push([ctx.xPositions[i], values[i]])
  }
  return out
}

function line(
  requests: Requests,
  ctx: SequenceContext,
  name: string,
  pick: Pick,
  color: string,
  extra: Partial<Series> = {},
): Series {
  const values = requests.map((request) => orZero(pick(request)))
  return { name, kind: 'line', color, points: pointsWithBreaks(ctx, values), ...extra }
}

/**
 * The x axis of the per-request / per-turn charts: starts at the first position
 * and carries at most ten round-numbered ticks.
 */
function sequenceAxis(ctx: SequenceContext): ChartSpec['x'] {
  const minX = ctx.xPositions.length ? Math.min(...ctx.xPositions) : 1
  const last = ctx.xPositions.length ? Math.max(...ctx.xPositions) : 1
  const span = Math.max(last - minX + 1, 1)
  const target = Math.ceil(span / 10)
  const magnitude = 10 ** (String(target).length - 1)
  const step =
    [1, 2, 5, 10].map((multiple) => multiple * magnitude).find((candidate) => candidate >= target) ?? 10 * magnitude
  const ticks: number[] = []
  if (step > 1 || minX !== step) ticks.push(minX)
  for (let tick = Math.ceil(minX / step) * step; tick <= last; tick += step) {
    if (tick > minX) ticks.push(tick)
  }
  return {
    label: ctx.xLabel,
    ticks,
    range: [minX, Math.max(last, minX + 1)],
    ...(ctx.markLines ? { markLines: ctx.markLines } : {}),
    ...(ctx.pointDetailsByX ? { pointDetailsByX: ctx.pointDetailsByX } : {}),
  }
}

/**
 * What each request sends that earlier requests in the SAME trace already sent
 * (history tokens) and what it adds on top. Resets at trace boundaries.
 */
function contextTokens(requests: Requests): { history: number[]; added: number[] } {
  const history: number[] = []
  const added: number[] = []
  let previous = 0
  let prevTrace: string | null | undefined
  for (const request of requests) {
    if (request.trace_id && request.trace_id !== prevTrace) {
      previous = 0
    }
    prevTrace = request.trace_id
    history.push(Math.min(previous, request.prompt_tokens))
    added.push(Math.max(request.prompt_tokens - previous, 0))
    previous = request.prompt_tokens + request.completion_tokens
  }
  return { history, added }
}

/** Completion token + SSE chunk line for scatter point tooltips. */
function completionDetail(request: PerfRequestMetrics): string {
  const tokens = request.completion_tokens.toLocaleString('en-US')
  return request.sse_chunks != null
    ? `Completion: ${tokens} tokens (${request.sse_chunks.toLocaleString('en-US')} SSE chunks)`
    : `Completion: ${tokens} tokens`
}

const TOOL_FIRST_COLORS = { light: '#EA580C', dark: '#FB923C' } as const
const TEXT_TTFT_COLORS = { light: '#16A34A', dark: '#34D399' } as const
const TEXT_TPOT_COLORS = { light: '#2563EB', dark: '#60A5FA' } as const
const MEDIAN_ITL_COLORS = { light: '#0D9488', dark: '#2DD4BF' } as const

function latencySpec(requests: Requests, ctx: SequenceContext): ChartSpec {
  return {
    x: sequenceAxis(ctx),
    panels: [
      {
        left: 'Latency (s)',
        series: [line(requests, ctx, 'Latency', (request) => request.latency_s, CHART_COLORS.latency, SECONDS)],
      },
    ],
  }
}

/**
 * Total request latency stacked into its two phases: time to first token (Prefill / queue)
 * and the subsequent decode time (Latency - TTFT). Total latency is included in the tooltip.
 */
function latencyBreakdownSpec(requests: Requests, ctx: SequenceContext): ChartSpec {
  const ttftPoints: Array<[number, number]> = []
  const decodePoints: Array<[number, number]> = []
  const totalValues: Array<number | null> = []
  requests.forEach((request, index) => {
    const pos = ctx.xPositions[index]
    const total = Math.max(orZero(request.latency_s), 0)
    const rawTtft = request.ttft_ms != null ? request.ttft_ms / 1000 : 0
    const ttft = Math.min(Math.max(rawTtft, 0), total)
    const decode = Math.max(total - ttft, 0)
    ttftPoints.push([pos, ttft])
    decodePoints.push([pos, decode])
    totalValues.push(total)
  })
  return {
    x: sequenceAxis(ctx),
    panels: [
      {
        left: 'Latency (s)',
        fromZero: true,
        series: [
          {
            name: 'TTFT',
            kind: 'bar',
            stack: 'latency',
            color: '#F0A04B',
            themeColors: { light: '#F0A04B', dark: '#F4B852' },
            ...SECONDS,
            points: ttftPoints,
          },
          {
            name: 'Decode',
            kind: 'bar',
            stack: 'latency',
            color: '#5B9BD5',
            themeColors: { light: '#5B9BD5', dark: '#4F95FF' },
            ...SECONDS,
            points: decodePoints,
          },
          {
            name: 'Total',
            kind: 'line',
            color: CHART_COLORS.purple,
            tooltipOnly: true,
            ...SECONDS,
            points: pointsWithBreaks(ctx, totalValues),
          },
        ],
      },
    ],
  }
}

function cacheHitValues(requests: Requests): Array<number | null> {
  return requests.map((request) =>
    request.cached_tokens === null || !request.prompt_tokens
      ? null
      : (request.cached_tokens / request.prompt_tokens) * 100,
  )
}

function cacheHitSpec(requests: Requests, ctx: SequenceContext): ChartSpec {
  return {
    x: sequenceAxis(ctx),
    panels: [
      {
        left: 'Cache hit rate (%)',
        range: [0, 100],
        series: [
          {
            name: 'Cache hit rate',
            kind: 'area',
            color: CHART_COLORS.green,
            decimals: 1,
            points: pointsWithBreaks(ctx, cacheHitValues(requests)),
          },
        ],
      },
    ],
  }
}

function tokensSpec(requests: Requests, ctx: SequenceContext, withCompletion: boolean): ChartSpec {
  const series = [line(requests, ctx, 'Prompt Tokens', (request) => request.prompt_tokens, CHART_COLORS.purple, TOKENS)]
  const panel: ChartSpec['panels'][number] = { left: 'Prompt Tokens', series }
  if (withCompletion) {
    series.push(
      line(requests, ctx, 'Completion Tokens', (request) => request.completion_tokens, CHART_COLORS.green, {
        side: 'right',
        ...TOKENS,
      }),
    )
    panel.right = 'Completion Tokens'
  }
  return { x: sequenceAxis(ctx), panels: [panel] }
}

function contextSpec(requests: Requests, ctx: SequenceContext, withCacheHit: boolean): ChartSpec {
  const estimated = withCacheHit ? undefined : contextTokens(requests)
  const uncachedValues = withCacheHit
    ? requests.map((request) =>
        request.cached_tokens !== null
          ? Math.max(request.prompt_tokens - request.cached_tokens, 0)
          : request.prompt_tokens,
      )
    : estimated!.added
  const cachedValues = withCacheHit ? requests.map((request) => request.cached_tokens ?? 0) : estimated!.history
  const middleLabel = withCacheHit ? 'Uncached tokens' : 'New tokens'
  const bottomLabel = withCacheHit ? 'Cached tokens' : 'History tokens'

  const right: Partial<Series> = { side: 'right', ...SMALL_MILLISECONDS }
  const barPoints = (values: number[]): Array<[number, number]> =>
    values.map((value, index) => [ctx.xPositions[index], value])

  const bottomSeries: Series[] = [
    {
      name: bottomLabel,
      kind: 'area',
      color: CHART_COLORS.latency,
      markers: false,
      decimals: 0,
      points: pointsWithBreaks(ctx, cachedValues),
    },
    {
      name: 'Prompt tokens',
      kind: 'line',
      color: CHART_COLORS.purple,
      decimals: 0,
      tooltipOnly: true,
      points: pointsWithBreaks(
        ctx,
        requests.map((request) => request.prompt_tokens),
      ),
    },
  ]
  if (withCacheHit) {
    bottomSeries.push({
      name: 'Cache hit',
      kind: 'line',
      color: CHART_COLORS.green,
      unit: '%',
      decimals: 1,
      tooltipOnly: true,
      points: pointsWithBreaks(ctx, cacheHitValues(requests)),
    })
  }
  const hasMedianItl = requests.some((request) => request.median_itl_ms != null)
  const topSeries: Series[] = [
    line(requests, ctx, 'TTFT', (request) => request.ttft_ms, CHART_COLORS.green, LARGE_MILLISECONDS),
    line(requests, ctx, 'TPOT', (request) => request.tpot_ms, CHART_COLORS.yellow, right),
  ]
  if (hasMedianItl) {
    topSeries.push(
      line(requests, ctx, 'Median ITL', (request) => request.median_itl_ms, MEDIAN_ITL_COLORS.dark, {
        ...right,
        themeColors: MEDIAN_ITL_COLORS,
      }),
    )
  }
  topSeries.push(line(requests, ctx, 'Avg ITL', (request) => request.avg_itl_ms, CHART_COLORS.purple, right))
  return {
    x: sequenceAxis(ctx),
    panels: [
      {
        left: TTFT_AXIS,
        right: TOKEN_TIME_AXIS,
        weight: 2,
        series: topSeries,
      },
      {
        left: middleLabel,
        fromZero: true,
        series: [
          {
            name: middleLabel,
            kind: 'bar',
            color: CHART_COLORS.purple,
            decimals: 0,
            points: barPoints(uncachedValues),
          },
        ],
      },
      { left: bottomLabel, fromZero: true, series: bottomSeries },
    ],
  }
}

function scatterPointLabel(request: PerfRequestMetrics, fallbackIndex: number, showTrace: boolean): string {
  if (showTrace && request.trace_id) {
    const name = shortTraceLabel(request.trace_id, request.conversation_id)
    const turn = request.turn_index != null ? ` · Turn #${request.turn_index}` : ''
    return `${name}${turn} (Req #${request.index + 1})`
  }
  return `Request #${requestNumber(fallbackIndex)}`
}

/** Scatter plot of TTFT against uncached prompt tokens (or total prompt tokens when cache data is absent). */
function ttftScalingSpec(
  requests: Requests,
  withCacheHit: boolean,
  options: { showTrace: boolean; inFlight?: Array<number | undefined> },
): ChartSpec | undefined {
  const hasToolFirst = requests.some((request) => request.first_output_type === 'tool_call')
  const regularPoints: Array<[number, number]> = []
  const regularLabels: string[] = []
  const regularDetails: string[][] = []
  const toolPoints: Array<[number, number]> = []
  const toolLabels: string[] = []
  const toolDetails: string[][] = []

  requests.forEach((request, index) => {
    if (request.ttft_ms === null || request.ttft_ms === undefined) return
    const xValue =
      withCacheHit && request.cached_tokens !== null
        ? Math.max(request.prompt_tokens - request.cached_tokens, 0)
        : request.prompt_tokens
    const label = scatterPointLabel(request, index, options.showTrace)
    const detail = [completionDetail(request)]
    const active = options.inFlight?.[index]
    if (active != null) detail.push(`In-flight at start: ${active}`)
    if (hasToolFirst && request.first_output_type === 'tool_call') {
      toolPoints.push([xValue, request.ttft_ms])
      toolLabels.push(label)
      toolDetails.push(detail)
    } else {
      regularPoints.push([xValue, request.ttft_ms])
      regularLabels.push(label)
      regularDetails.push(detail)
    }
  })

  const series: Series[] = []
  if (hasToolFirst) {
    if (regularPoints.length) {
      series.push({
        name: 'TTFT (Text / Reasoning first)',
        kind: 'scatter',
        color: TEXT_TTFT_COLORS.dark,
        themeColors: TEXT_TTFT_COLORS,
        ...LARGE_MILLISECONDS,
        points: regularPoints,
        labels: regularLabels,
        details: regularDetails,
      })
    }
    if (toolPoints.length) {
      series.push({
        name: 'TTFT (Tool-call first)',
        kind: 'scatter',
        color: TOOL_FIRST_COLORS.dark,
        themeColors: TOOL_FIRST_COLORS,
        ...LARGE_MILLISECONDS,
        points: toolPoints,
        labels: toolLabels,
        details: toolDetails,
      })
    }
  } else if (regularPoints.length) {
    series.push({
      name: 'TTFT',
      kind: 'scatter',
      color: CHART_COLORS.green,
      ...LARGE_MILLISECONDS,
      points: regularPoints,
      labels: regularLabels,
      details: regularDetails,
    })
  }
  if (!series.length) return undefined
  return {
    x: { label: withCacheHit ? 'Uncached Prompt Tokens' : 'Prompt Tokens', unit: 'tokens', decimals: 0 },
    panels: [{ left: TTFT_AXIS, fromZero: true, series }],
  }
}

/** Scatter plot of TPOT against total context length (prompt + completion tokens). */
function tpotScalingSpec(
  requests: Requests,
  options: { showTrace: boolean; inFlight?: Array<number | undefined> },
): ChartSpec | undefined {
  const hasToolFirst = requests.some((request) => request.first_output_type === 'tool_call')
  const regularPoints: Array<[number, number]> = []
  const regularLabels: string[] = []
  const regularDetails: string[][] = []
  const toolPoints: Array<[number, number]> = []
  const toolLabels: string[] = []
  const toolDetails: string[][] = []
  const medianPoints: Array<[number, number]> = []
  const medianLabels: string[] = []
  const medianDetails: string[][] = []

  requests.forEach((request, index) => {
    const contextLen = request.prompt_tokens + request.completion_tokens
    const label = scatterPointLabel(request, index, options.showTrace)
    const active = options.inFlight?.[index]
    if (request.tpot_ms !== null && request.tpot_ms !== undefined && request.tpot_ms > 0) {
      const detail = [completionDetail(request)]
      if (request.median_itl_ms != null) detail.push(`Median ITL: ${request.median_itl_ms.toFixed(1)} ms`)
      if (active != null) detail.push(`In-flight at start: ${active}`)
      if (hasToolFirst && request.first_output_type === 'tool_call') {
        toolPoints.push([contextLen, request.tpot_ms])
        toolLabels.push(label)
        toolDetails.push(detail)
      } else {
        regularPoints.push([contextLen, request.tpot_ms])
        regularLabels.push(label)
        regularDetails.push(detail)
      }
    }
    if (request.median_itl_ms != null && request.median_itl_ms > 0) {
      const detail = [completionDetail(request)]
      if (request.tpot_ms != null && request.tpot_ms > 0) detail.push(`TPOT: ${request.tpot_ms.toFixed(1)} ms`)
      if (active != null) detail.push(`In-flight at start: ${active}`)
      medianPoints.push([contextLen, request.median_itl_ms])
      medianLabels.push(label)
      medianDetails.push(detail)
    }
  })

  const series: Series[] = []
  if (hasToolFirst) {
    if (regularPoints.length) {
      series.push({
        name: 'TPOT (Text / Reasoning first)',
        kind: 'scatter',
        color: TEXT_TPOT_COLORS.dark,
        themeColors: TEXT_TPOT_COLORS,
        ...SMALL_MILLISECONDS,
        points: regularPoints,
        labels: regularLabels,
        details: regularDetails,
      })
    }
    if (toolPoints.length) {
      series.push({
        name: 'TPOT (Tool-call first)',
        kind: 'scatter',
        color: TOOL_FIRST_COLORS.dark,
        themeColors: TOOL_FIRST_COLORS,
        ...SMALL_MILLISECONDS,
        points: toolPoints,
        labels: toolLabels,
        details: toolDetails,
      })
    }
  } else if (regularPoints.length) {
    series.push({
      name: 'TPOT',
      kind: 'scatter',
      color: CHART_COLORS.yellow,
      ...SMALL_MILLISECONDS,
      points: regularPoints,
      labels: regularLabels,
      details: regularDetails,
    })
  }
  if (medianPoints.length) {
    series.push({
      name: 'Median ITL',
      kind: 'scatter',
      color: MEDIAN_ITL_COLORS.dark,
      themeColors: MEDIAN_ITL_COLORS,
      hidden: series.length > 0,
      ...SMALL_MILLISECONDS,
      points: medianPoints,
      labels: medianLabels,
      details: medianDetails,
    })
  }
  if (!series.length) return undefined
  return {
    x: { label: 'Context Length (Prompt + Completion)', unit: 'tokens', decimals: 0 },
    panels: [{ left: 'TPOT / ITL (ms)', series }],
  }
}

export interface RequestChartsOptions {
  inputOnly: boolean
  hasCachedTokens: boolean
  parallel?: number | null
  traces?: PerfTraceItem[] | null
  selectedTraceId?: string | null
  /** Multi-trace All-scope mode: 'auto' chooses overview for parallel>1 or >5 traces, sequence for <=5 sequential traces. */
  allViewMode?: 'auto' | 'overview' | 'sequence'
}

/**
 * The chart cards of the Requests section, in the order they are shown.
 *
 * Adapts automatically between single-trace (or drilled-down trace), sequential
 * multi-trace, and concurrent multi-parallel runs.
 */
export function requestCharts(requests: Requests | undefined, options: RequestChartsOptions): ChartDef[] {
  const nTraces = options.traces?.length ?? 0
  const isMultiTrace = nTraces > 1
  const isConcurrent = (options.parallel ?? 1) > 1
  const selectedTrace = options.selectedTraceId || null

  // Loading placeholder: preserve stable layout skeleton.
  if (!requests) {
    const placeholders: ChartDef[] = [
      {
        id: 'latency',
        title: options.inputOnly ? 'Latency vs Request Index' : 'Latency breakdown vs Request Index',
        wide: !options.inputOnly,
      },
      { id: 'cache', title: 'Cache hit rate vs Request Index' },
      { id: 'tokens', title: 'Tokens vs Request Index' },
    ]
    if (!options.inputOnly) {
      placeholders.push(
        { id: 'context', title: 'Time vs Context Tokens', wide: true },
        {
          id: 'ttft_scaling',
          title: options.hasCachedTokens ? 'TTFT vs Uncached Prompt Tokens' : 'TTFT vs Prompt Tokens',
        },
        { id: 'tpot_scaling', title: 'TPOT vs Context Length' },
      )
    }
    return placeholders
  }

  // Case A: Single-trace (either 1x1 run or drilled down into a single trace).
  if (!isMultiTrace || selectedTrace) {
    const scoped = selectedTrace
      ? requests
          .filter((r) => r.trace_id === selectedTrace)
          .sort((a, b) => (a.turn_index ?? a.index) - (b.turn_index ?? b.index))
      : requests
    const ctx = buildSequenceContext(scoped, { drilledDown: Boolean(selectedTrace), multiTraceSequence: false })
    const axisName = selectedTrace ? 'Turn' : 'Request Index'
    const charts: ChartDef[] = [
      options.inputOnly
        ? { id: 'latency', title: `Latency vs ${axisName}`, spec: latencySpec(scoped, ctx) }
        : {
            id: 'latency',
            title: `Latency breakdown vs ${axisName}`,
            wide: true,
            spec: latencyBreakdownSpec(scoped, ctx),
          },
      {
        id: 'cache',
        title: `Cache hit rate vs ${axisName}`,
        spec: options.hasCachedTokens ? cacheHitSpec(scoped, ctx) : undefined,
        note: !options.hasCachedTokens ? 'The server did not report cached tokens for this run.' : undefined,
      },
      { id: 'tokens', title: `Tokens vs ${axisName}`, spec: tokensSpec(scoped, ctx, !options.inputOnly) },
    ]
    if (!options.inputOnly) {
      charts.push({
        id: 'context',
        title: 'Time vs Context Tokens',
        wide: true,
        spec: contextSpec(scoped, ctx, options.hasCachedTokens),
      })
      const ttftScaling = ttftScalingSpec(scoped, options.hasCachedTokens, { showTrace: false })
      charts.push({
        id: 'ttft_scaling',
        title: options.hasCachedTokens ? 'TTFT vs Uncached Prompt Tokens' : 'TTFT vs Prompt Tokens',
        spec: ttftScaling,
        note: !ttftScaling ? 'No completed requests with TTFT measurements in this run.' : undefined,
      })
      const tpotScaling = tpotScalingSpec(scoped, { showTrace: false })
      charts.push({
        id: 'tpot_scaling',
        title: 'TPOT vs Context Length',
        spec: tpotScaling,
        note: !tpotScaling ? 'No completed requests with TPOT measurements in this run.' : undefined,
      })
    }
    return charts
  }

  // Multi-trace All-scope: choose between Overview (Wall-Clock + Turn Profile + Scatters)
  // vs Sequence (boundary-marked Request Index charts + Turn Profile + Scatters).
  const mode = options.allViewMode ?? 'auto'
  const useOverview = mode === 'overview' || (mode === 'auto' && (isConcurrent || nTraces > 5))
  const inFlight = isConcurrent ? computeInFlightAtStart(requests) : undefined

  if (useOverview) {
    const charts: ChartDef[] = []
    const timeline = wallClockTimelineSpec(requests, {
      inputOnly: options.inputOnly,
      hasCachedTokens: options.hasCachedTokens,
    })
    if (timeline) {
      charts.push({
        id: 'wall_timeline',
        title: isConcurrent ? 'Concurrency, Throughput & Latency over Time' : 'Throughput & Latency over Time',
        wide: true,
        spec: timeline,
      })
    }
    if (!options.inputOnly) {
      const turnTiming = turnProfileTimingSpec(requests)
      if (turnTiming) {
        charts.push({
          id: 'turn_timing',
          title: 'Turn Profile — TTFT & TPOT (P50 / P90)',
          wide: true,
          spec: turnTiming,
        })
      }
      const turnContext = turnProfileContextSpec(requests, options.hasCachedTokens)
      if (turnContext) {
        charts.push({
          id: 'turn_context',
          title: options.hasCachedTokens ? 'Turn Profile — Prompt & Cache Hit (P50)' : 'Turn Profile — Tokens (P50)',
          spec: turnContext,
        })
      }
      const ttftScaling = ttftScalingSpec(requests, options.hasCachedTokens, { showTrace: true, inFlight })
      charts.push({
        id: 'ttft_scaling',
        title: options.hasCachedTokens ? 'TTFT vs Uncached Prompt Tokens' : 'TTFT vs Prompt Tokens',
        spec: ttftScaling,
        note: !ttftScaling ? 'No completed requests with TTFT measurements in this run.' : undefined,
      })
      const tpotScaling = tpotScalingSpec(requests, { showTrace: true, inFlight })
      charts.push({
        id: 'tpot_scaling',
        title: 'TPOT vs Context Length',
        spec: tpotScaling,
        note: !tpotScaling ? 'No completed requests with TPOT measurements in this run.' : undefined,
      })
    }
    return charts
  }

  // Sequential small multi-trace (parallel <= 1, 2..5 traces) in Sequence view:
  // break lines and mark trace boundaries cleanly, plus include Turn Profile & Scatters.
  const ctx = buildSequenceContext(requests, { drilledDown: false, multiTraceSequence: true })
  const charts: ChartDef[] = [
    options.inputOnly
      ? { id: 'latency', title: 'Latency vs Request Index', spec: latencySpec(requests, ctx) }
      : {
          id: 'latency',
          title: 'Latency breakdown vs Request Index',
          wide: true,
          spec: latencyBreakdownSpec(requests, ctx),
        },
    {
      id: 'cache',
      title: 'Cache hit rate vs Request Index',
      spec: options.hasCachedTokens ? cacheHitSpec(requests, ctx) : undefined,
      note: !options.hasCachedTokens ? 'The server did not report cached tokens for this run.' : undefined,
    },
    { id: 'tokens', title: 'Tokens vs Request Index', spec: tokensSpec(requests, ctx, !options.inputOnly) },
  ]
  if (!options.inputOnly) {
    charts.push({
      id: 'context',
      title: 'Time vs Context Tokens',
      wide: true,
      spec: contextSpec(requests, ctx, options.hasCachedTokens),
    })
    const turnTiming = turnProfileTimingSpec(requests)
    if (turnTiming) {
      charts.push({ id: 'turn_timing', title: 'Turn Profile — TTFT & TPOT (P50 / P90)', wide: true, spec: turnTiming })
    }
    const ttftScaling = ttftScalingSpec(requests, options.hasCachedTokens, { showTrace: true })
    charts.push({
      id: 'ttft_scaling',
      title: options.hasCachedTokens ? 'TTFT vs Uncached Prompt Tokens' : 'TTFT vs Prompt Tokens',
      spec: ttftScaling,
      note: !ttftScaling ? 'No completed requests with TTFT measurements in this run.' : undefined,
    })
    const tpotScaling = tpotScalingSpec(requests, { showTrace: true })
    charts.push({
      id: 'tpot_scaling',
      title: 'TPOT vs Context Length',
      spec: tpotScaling,
      note: !tpotScaling ? 'No completed requests with TPOT measurements in this run.' : undefined,
    })
  }
  return charts
}
