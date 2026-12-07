/**
 * The charts over the requests of one run, as chart descriptions.
 *
 * Everything about what these charts show is decided here: which series, which axis
 * each one is scaled against, how the x axis is labelled, in what order the cards
 * appear. Nothing here knows which library draws them.
 */

import type { PerfRequestMetrics } from '../../api/generated/contracts'
import type { ChartDef, ChartSpec, Series, TooltipDetail } from '../../charts/spec'
import { CHART_COLORS } from '../../charts/spec'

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

function line(requests: Requests, name: string, pick: Pick, color: string, extra: Partial<Series> = {}): Series {
  const points = requests.map((request, index): [number, number] => [requestNumber(index), orZero(pick(request))])
  return { name, kind: 'line', color, points, ...extra }
}

/**
 * The x axis of the per-request charts: it starts at request 1, which is always labelled
 * so that the start of the axis is readable, and then carries at most ten more labels, at
 * round numbers whatever the number of requests.
 */
function requestAxis(count: number): ChartSpec['x'] {
  const last = Math.max(count, 1)
  const target = Math.ceil(last / 10)
  const magnitude = 10 ** (String(target).length - 1)
  const step =
    [1, 2, 5, 10].map((multiple) => multiple * magnitude).find((candidate) => candidate >= target) ?? 10 * magnitude
  const ticks: number[] = []
  // The first request is not a round number once the step is wider than one.
  if (step > 1) ticks.push(1)
  for (let tick = step; tick <= last; tick += step) ticks.push(tick)
  // An axis needs two distinct ends; a single request is shown next to an empty place.
  return { label: 'Request Index', ticks, range: [1, Math.max(last, 2)] }
}

/**
 * What each request sends that earlier requests already sent (its history, the model's
 * replies included, i.e. what its KV cache holds) and what it adds on top of it.
 *
 * Requests are taken in order, so this is only right for a run with one conversation.
 */
function contextTokens(requests: Requests): { history: number[]; added: number[] } {
  const history: number[] = []
  const added: number[] = []
  // Prompt plus completion tokens of the previous request.
  let previous = 0
  for (const request of requests) {
    history.push(Math.min(previous, request.prompt_tokens))
    added.push(Math.max(request.prompt_tokens - previous, 0))
    previous = request.prompt_tokens + request.completion_tokens
  }
  return { history, added }
}

/** Concise SSE stream summary for axis tooltips (only when chunk or first-output metadata is present). */
function streamDetails(requests: Requests): Array<TooltipDetail[] | undefined> | undefined {
  let hasAny = false
  const rows = requests.map((request): TooltipDetail[] | undefined => {
    const chunkSummary =
      request.sse_chunks != null
        ? `${request.sse_chunks.toLocaleString('en-US')} chunks / ${request.completion_tokens.toLocaleString('en-US')} tokens`
        : undefined
    if (request.first_output_type) {
      hasAny = true
      return [
        {
          label: 'First output:',
          code: request.first_output_type,
          ...(chunkSummary ? { lines: [chunkSummary] } : {}),
        },
      ]
    }
    if (chunkSummary) {
      hasAny = true
      return [`Stream: ${chunkSummary}`]
    }
    return undefined
  })
  return hasAny ? rows : undefined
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

function latencySpec(requests: Requests): ChartSpec {
  return {
    x: requestAxis(requests.length),
    panels: [
      {
        left: 'Latency (s)',
        series: [line(requests, 'Latency', (request) => request.latency_s, CHART_COLORS.latency, SECONDS)],
      },
    ],
  }
}

/**
 * Total request latency stacked into its two phases: time to first token (Prefill / queue)
 * and the subsequent decode time (Latency - TTFT). Total latency is included in the tooltip.
 */
function latencyBreakdownSpec(requests: Requests): ChartSpec {
  const ttftPoints: Array<[number, number]> = []
  const decodePoints: Array<[number, number]> = []
  const totalPoints: Array<[number, number]> = []
  requests.forEach((request, index) => {
    const pos = requestNumber(index)
    const total = Math.max(orZero(request.latency_s), 0)
    const rawTtft = request.ttft_ms != null ? request.ttft_ms / 1000 : 0
    const ttft = Math.min(Math.max(rawTtft, 0), total)
    const decode = Math.max(total - ttft, 0)
    ttftPoints.push([pos, ttft])
    decodePoints.push([pos, decode])
    totalPoints.push([pos, total])
  })
  const pointDetails = streamDetails(requests)
  return {
    x: { ...requestAxis(requests.length), ...(pointDetails ? { pointDetails } : {}) },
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
            points: totalPoints,
          },
        ],
      },
    ],
  }
}

/**
 * Share of each request's prompt that the server served from its KV cache, in percent.
 * Null where the server reported nothing for that request.
 */
function cacheHitRates(requests: Requests): Array<[number, number | null]> {
  return requests.map((request, index): [number, number | null] => [
    requestNumber(index),
    request.cached_tokens === null || !request.prompt_tokens
      ? null
      : (request.cached_tokens / request.prompt_tokens) * 100,
  ])
}

function cacheHitSpec(requests: Requests): ChartSpec {
  return {
    x: requestAxis(requests.length),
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
            points: cacheHitRates(requests),
          },
        ],
      },
    ],
  }
}

/**
 * Prompt and completion tokens of each request. They differ by orders of magnitude
 * (a prompt carries the whole history, a completion is one reply), so each has its
 * own axis; drawn together, the reply would be a flat line at the bottom.
 */
function tokensSpec(requests: Requests, withCompletion: boolean): ChartSpec {
  const series = [line(requests, 'Prompt Tokens', (request) => request.prompt_tokens, CHART_COLORS.purple, TOKENS)]
  const panel: ChartSpec['panels'][number] = { left: 'Prompt Tokens', series }
  if (withCompletion) {
    series.push(
      line(requests, 'Completion Tokens', (request) => request.completion_tokens, CHART_COLORS.green, {
        side: 'right',
        ...TOKENS,
      }),
    )
    panel.right = 'Completion Tokens'
  }
  return { x: requestAxis(requests.length), panels: [panel] }
}

/**
 * Three stacked panels that share the x axis, so a request sits under the same
 * position in all of them and zooming one zooms the others: timing, the uncached
 * (or newly added) prompt tokens, and the cached (or estimated history) tokens.
 *
 * When the server reported cached_tokens, the middle and bottom panels show the
 * actual uncached / cached prompt split (accurate for both single- and multi-session
 * runs). Otherwise they fall back to estimating history / new tokens from the
 * preceding request.
 */
function contextSpec(requests: Requests, withCacheHit: boolean): ChartSpec {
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
  // The names of these two say that they are tokens, so their values carry no unit.
  const tokens = (values: number[]): Array<[number, number]> =>
    values.map((value, index) => [requestNumber(index), value])
  const bottomSeries: Series[] = [
    {
      name: bottomLabel,
      kind: 'area',
      color: CHART_COLORS.latency,
      markers: false,
      decimals: 0,
      points: tokens(cachedValues),
    },
    {
      name: 'Prompt tokens',
      kind: 'line',
      color: CHART_COLORS.purple,
      decimals: 0,
      tooltipOnly: true,
      points: tokens(requests.map((request) => request.prompt_tokens)),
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
      points: cacheHitRates(requests),
    })
  }
  const hasMedianItl = requests.some((request) => request.median_itl_ms != null)
  const topSeries: Series[] = [
    line(requests, 'TTFT', (request) => request.ttft_ms, CHART_COLORS.green, LARGE_MILLISECONDS),
    line(requests, 'TPOT', (request) => request.tpot_ms, CHART_COLORS.yellow, right),
  ]
  if (hasMedianItl) {
    topSeries.push(
      line(requests, 'Median ITL', (request) => request.median_itl_ms, MEDIAN_ITL_COLORS.dark, {
        ...right,
        themeColors: MEDIAN_ITL_COLORS,
      }),
    )
  }
  topSeries.push(line(requests, 'Avg ITL', (request) => request.avg_itl_ms, CHART_COLORS.purple, right))
  const pointDetails = streamDetails(requests)
  return {
    x: { ...requestAxis(requests.length), ...(pointDetails ? { pointDetails } : {}) },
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
          { name: middleLabel, kind: 'bar', color: CHART_COLORS.purple, decimals: 0, points: tokens(uncachedValues) },
        ],
      },
      { left: bottomLabel, fromZero: true, series: bottomSeries },
    ],
  }
}

/** Scatter plot of TTFT against uncached prompt tokens (or total prompt tokens when cache data is absent). */
function ttftScalingSpec(requests: Requests, withCacheHit: boolean): ChartSpec | undefined {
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
    const label = `Request #${requestNumber(index)}`
    const detail = [completionDetail(request)]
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
function tpotScalingSpec(requests: Requests): ChartSpec | undefined {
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
    const label = `Request #${requestNumber(index)}`
    if (request.tpot_ms !== null && request.tpot_ms !== undefined && request.tpot_ms > 0) {
      const detail = [completionDetail(request)]
      if (request.median_itl_ms != null) detail.push(`Median ITL: ${request.median_itl_ms.toFixed(1)} ms`)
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

/**
 * The chart cards of the Requests section, in the order they are shown.
 *
 * Without requests (the data is still loading) the cards come without a chart.
 */
export function requestCharts(
  requests: Requests | undefined,
  options: { inputOnly: boolean; hasCachedTokens: boolean },
): ChartDef[] {
  const charts: ChartDef[] = [
    options.inputOnly
      ? { id: 'latency', title: 'Latency vs Request Index', spec: requests && latencySpec(requests) }
      : {
          id: 'latency',
          title: 'Latency breakdown vs Request Index',
          wide: true,
          spec: requests && latencyBreakdownSpec(requests),
        },
  ]
  charts.push({
    id: 'cache',
    title: 'Cache hit rate vs Request Index',
    spec: requests && options.hasCachedTokens ? cacheHitSpec(requests) : undefined,
    note: requests && !options.hasCachedTokens ? 'The server did not report cached tokens for this run.' : undefined,
  })
  charts.push({
    id: 'tokens',
    title: 'Tokens vs Request Index',
    spec: requests && tokensSpec(requests, !options.inputOnly),
  })
  if (!options.inputOnly) {
    const context = requests && contextSpec(requests, options.hasCachedTokens)
    charts.push({ id: 'context', title: 'Time vs Context Tokens', wide: true, spec: context })

    const ttftScaling = requests ? ttftScalingSpec(requests, options.hasCachedTokens) : undefined
    charts.push({
      id: 'ttft_scaling',
      title: options.hasCachedTokens ? 'TTFT vs Uncached Prompt Tokens' : 'TTFT vs Prompt Tokens',
      spec: ttftScaling,
      note: requests && !ttftScaling ? 'No completed requests with TTFT measurements in this run.' : undefined,
    })

    const tpotScaling = requests ? tpotScalingSpec(requests) : undefined
    charts.push({
      id: 'tpot_scaling',
      title: 'TPOT vs Context Length',
      spec: tpotScaling,
      note: requests && !tpotScaling ? 'No completed requests with TPOT measurements in this run.' : undefined,
    })
  }
  return charts
}
