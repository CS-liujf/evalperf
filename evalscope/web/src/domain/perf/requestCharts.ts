/**
 * The charts over the requests of one run, as chart descriptions.
 *
 * Everything about what these charts show is decided here: which series, which axis
 * each one is scaled against, how the x axis is labelled, in what order the cards
 * appear. Nothing here knows which library draws them.
 */

import type { PerfRequestMetrics } from '../../api/generated/contracts'
import type { ChartDef, ChartSpec, Series } from '../../charts/spec'
import { CHART_COLORS } from '../../charts/spec'

type Requests = PerfRequestMetrics[]
type Pick = (request: PerfRequestMetrics) => number | null | undefined

// The two axes of the time charts: TTFT on the left, the per-token timings, an order
// of magnitude smaller, on the right.
export const TTFT_AXIS = 'TTFT (ms)'
export const TOKEN_TIME_AXIS = 'TPOT / ITL (ms)'

/** A missing timing is drawn as 0, so a failed request stays on the line. */
const orZero = (value: number | null | undefined) => value ?? 0

function line(requests: Requests, name: string, pick: Pick, color: string, extra: Partial<Series> = {}): Series {
  const points = requests.map((request, index): [number, number] => [index, orZero(pick(request))])
  return { name, kind: 'line', color, points, ...extra }
}

/**
 * The x axis of the per-request charts: it starts at request 0 and labels at most ten
 * intervals, whatever the number of requests.
 */
function requestAxis(count: number): ChartSpec['x'] {
  const top = Math.max(count - 1, 1)
  const target = Math.ceil(top / 10)
  const magnitude = 10 ** (String(target).length - 1)
  const step =
    [1, 2, 5, 10].map((multiple) => multiple * magnitude).find((candidate) => candidate >= target) ?? 10 * magnitude
  const ticks: number[] = []
  for (let tick = 0; tick <= top; tick += step) ticks.push(tick)
  return { label: 'Request Index', ticks, range: [0, top] }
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

function latencySpec(requests: Requests): ChartSpec {
  return {
    x: requestAxis(requests.length),
    panels: [
      {
        left: 'Latency (s)',
        series: [line(requests, 'Latency', (request) => request.latency_s, CHART_COLORS.latency)],
      },
    ],
  }
}

function timeSpec(requests: Requests): ChartSpec {
  const right: Partial<Series> = { side: 'right' }
  return {
    x: requestAxis(requests.length),
    panels: [
      {
        left: TTFT_AXIS,
        right: TOKEN_TIME_AXIS,
        series: [
          line(requests, 'TTFT', (request) => request.ttft_ms, CHART_COLORS.green),
          line(requests, 'TPOT', (request) => request.tpot_ms, CHART_COLORS.yellow, right),
          line(requests, 'Avg ITL', (request) => request.avg_itl_ms, CHART_COLORS.purple, right),
        ],
      },
    ],
  }
}

/** Share of a request's prompt that the server served from its KV cache, in percent. */
function cacheHitSpec(requests: Requests): ChartSpec {
  const points = requests.map((request, index): [number, number | null] => [
    index,
    request.cached_tokens === null || !request.prompt_tokens
      ? null
      : (request.cached_tokens / request.prompt_tokens) * 100,
  ])
  return {
    x: requestAxis(requests.length),
    panels: [
      {
        left: 'Cache hit rate (%)',
        range: [0, 100],
        series: [{ name: 'Cache hit rate', kind: 'area', color: CHART_COLORS.green, points }],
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
  const series = [line(requests, 'Prompt Tokens', (request) => request.prompt_tokens, CHART_COLORS.purple)]
  const panel: ChartSpec['panels'][number] = { left: 'Prompt Tokens', fromZero: true, series }
  if (withCompletion) {
    series.push(
      line(requests, 'Completion Tokens', (request) => request.completion_tokens, CHART_COLORS.green, {
        side: 'right',
      }),
    )
    panel.right = 'Completion Tokens'
  }
  return { x: requestAxis(requests.length), panels: [panel] }
}

/**
 * Three stacked panels that share the x axis, so a request sits under the same
 * position in all of them and zooming one zooms the others: timing, the tokens each
 * request adds, and the history tokens it carries.
 */
function contextSpec(requests: Requests): ChartSpec {
  const { history, added } = contextTokens(requests)
  const right: Partial<Series> = { side: 'right' }
  const tokens = (values: number[]): Array<[number, number]> => values.map((value, index) => [index, value])
  return {
    x: requestAxis(requests.length),
    panels: [
      {
        left: TTFT_AXIS,
        right: TOKEN_TIME_AXIS,
        weight: 2,
        series: [
          line(requests, 'TTFT', (request) => request.ttft_ms, CHART_COLORS.green),
          line(requests, 'TPOT', (request) => request.tpot_ms, CHART_COLORS.yellow, right),
          line(requests, 'Avg ITL', (request) => request.avg_itl_ms, CHART_COLORS.purple, right),
        ],
      },
      {
        left: 'New tokens',
        fromZero: true,
        series: [{ name: 'New tokens', kind: 'bar', color: CHART_COLORS.purple, points: tokens(added) }],
      },
      {
        left: 'History tokens',
        fromZero: true,
        series: [
          {
            name: 'History tokens',
            kind: 'area',
            color: CHART_COLORS.latency,
            markers: false,
            points: tokens(history),
          },
        ],
      },
    ],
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
    { id: 'latency', title: 'Latency vs Request Index', spec: requests && latencySpec(requests) },
  ]
  if (!options.inputOnly)
    charts.push({ id: 'time', title: 'Time vs Request Index', spec: requests && timeSpec(requests) })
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
  if (!options.inputOnly)
    charts.push({ id: 'context', title: 'Time vs Context Tokens', wide: true, spec: requests && contextSpec(requests) })
  return charts
}
