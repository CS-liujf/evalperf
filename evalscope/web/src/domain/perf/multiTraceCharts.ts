/**
 * Global charts for multi-trace and multi-parallel runs:
 *   - Wall-Clock Concurrency, Throughput, Latency & Cache Timeline (Elapsed Time)
 *   - Turn Profile (P50 / P90 latency, context tokens & cache hit across turns)
 *   - In-flight concurrency calculation at request start times
 */
import type { PerfRequestMetrics } from '../../api/generated/contracts'
import type { ChartSpec, Series, TooltipDetail } from '../../charts/spec'
import { CHART_COLORS } from '../../charts/spec'

const TTFT_AXIS = 'TTFT (ms)'
const TPOT_AXIS = 'TPOT (ms)'
const LARGE_MS: Partial<Series> = { unit: 'ms', decimals: 0 }
const SMALL_MS: Partial<Series> = { unit: 'ms', decimals: 1 }
const TOK_S: Partial<Series> = { unit: 'tok/s', decimals: 1 }
const TOKENS: Partial<Series> = { unit: 'tokens', decimals: 0 }

function percentile(values: number[], p: number): number | null {
  if (!values.length) return null
  const sorted = [...values].sort((a, b) => a - b)
  if (sorted.length === 1) return sorted[0]
  const rank = (p / 100) * (sorted.length - 1)
  const lo = Math.floor(rank)
  const hi = Math.ceil(rank)
  if (lo === hi) return sorted[lo]
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (rank - lo)
}

/**
 * Compute how many requests were concurrently in-flight at each request's start time.
 * Uses a sweep-line over ``[start_offset_s, completed_offset_s]`` intervals.
 */
export function computeInFlightAtStart(requests: PerfRequestMetrics[]): Array<number | undefined> {
  const events: Array<{ t: number; delta: number }> = []
  let hasTiming = false
  for (const r of requests) {
    if (r.start_offset_s == null) continue
    const end = r.completed_offset_s ?? r.start_offset_s + Math.max(r.latency_s ?? 0, 0)
    if (end <= r.start_offset_s) continue
    hasTiming = true
    events.push({ t: r.start_offset_s, delta: 1 })
    events.push({ t: end, delta: -1 })
  }
  if (!hasTiming) return requests.map(() => undefined)
  // Process completions before new starts at identical timestamps so instantaneous handoffs don't double-count.
  events.sort((a, b) => (a.t !== b.t ? a.t - b.t : a.delta - b.delta))

  const queries = requests
    .map((r, idx) => ({ idx, t: r.start_offset_s }))
    .filter((q): q is { idx: number; t: number } => q.t != null)
    .sort((a, b) => a.t - b.t)

  const out: Array<number | undefined> = new Array(requests.length).fill(undefined)
  let active = 0
  let cursor = 0
  for (const q of queries) {
    while (cursor < events.length && events[cursor].t <= q.t) {
      active += events[cursor].delta
      cursor++
    }
    out[q.idx] = Math.max(1, active)
  }
  return out
}

function roundTime(seconds: number): number {
  return seconds >= 100 ? Math.round(seconds) : Math.round(seconds * 10) / 10
}

/**
 * Three-panel Wall-Clock Timeline over Elapsed Time (s):
 *   1. Peak In-flight Concurrency (left, step area) + Completion tok/s (right)
 *   2. TTFT P50 / P90 (left) + TPOT P50 (right) for requests completing in each window
 *   3. Cache Hit Rate % (left) + New Prompt tok/s (right)
 */
export function wallClockTimelineSpec(
  requests: PerfRequestMetrics[],
  options: { inputOnly: boolean; hasCachedTokens: boolean },
): ChartSpec | undefined {
  const timed = requests.filter((r) => r.start_offset_s != null)
  if (timed.length < 2) return undefined

  let maxEnd = 0
  const intervals: Array<{ start: number; end: number; req: PerfRequestMetrics }> = []
  for (const r of timed) {
    const start = r.start_offset_s!
    const end = Math.max(start, r.completed_offset_s ?? start + Math.max(r.latency_s ?? 0, 0))
    if (end > maxEnd) maxEnd = end
    intervals.push({ start, end, req: r })
  }
  if (maxEnd <= 0) return undefined

  const bucketCount = Math.min(48, Math.max(10, Math.round(Math.sqrt(timed.length) * 3)))
  const dt = maxEnd / bucketCount

  const inflightPts: Array<[number, number | null]> = []
  const compTpsPts: Array<[number, number | null]> = []
  const newPromptTpsPts: Array<[number, number | null]> = []
  const ttftP50Pts: Array<[number, number | null]> = []
  const ttftP90Pts: Array<[number, number | null]> = []
  const tpotP50Pts: Array<[number, number | null]> = []
  const cacheHitPts: Array<[number, number | null]> = []
  const pointDetailsByX: Record<number, TooltipDetail[]> = {}

  for (let b = 0; b < bucketCount; b++) {
    const t0 = b * dt
    const t1 = (b + 1) * dt
    const x = roundTime(t0 + dt / 2)

    // Peak concurrent requests overlapping [t0, t1]: evaluate at t0 and every start inside (t0, t1].
    const checkTimes = [t0]
    for (const iv of intervals) {
      if (iv.start > t0 && iv.start <= t1) checkTimes.push(iv.start)
    }
    let peakActive = 0
    for (const ts of checkTimes) {
      let count = 0
      for (const iv of intervals) {
        if (iv.start <= ts && iv.end > ts) count++
      }
      if (count > peakActive) peakActive = count
    }

    const completed = intervals
      .filter((iv) => (b === bucketCount - 1 ? iv.end >= t0 && iv.end <= t1 + 1e-6 : iv.end >= t0 && iv.end < t1))
      .map((iv) => iv.req)

    let compTokens = 0
    let newPromptTokens = 0
    let totalPrompt = 0
    let totalCached = 0
    let hasCachedInBucket = false
    const ttfts: number[] = []
    const tpots: number[] = []

    for (const r of completed) {
      compTokens += r.completion_tokens
      const uncached = r.cached_tokens != null ? Math.max(r.prompt_tokens - r.cached_tokens, 0) : r.prompt_tokens
      newPromptTokens += uncached
      totalPrompt += r.prompt_tokens
      if (r.cached_tokens != null) {
        totalCached += r.cached_tokens
        hasCachedInBucket = true
      }
      if (r.ttft_ms != null) ttfts.push(r.ttft_ms)
      if (r.tpot_ms != null && r.tpot_ms > 0) tpots.push(r.tpot_ms)
    }

    inflightPts.push([x, peakActive])
    compTpsPts.push([x, dt > 0 ? compTokens / dt : 0])
    newPromptTpsPts.push([x, dt > 0 ? newPromptTokens / dt : 0])
    ttftP50Pts.push([x, percentile(ttfts, 50)])
    ttftP90Pts.push([x, ttfts.length >= 2 ? percentile(ttfts, 90) : null])
    tpotP50Pts.push([x, percentile(tpots, 50)])
    cacheHitPts.push([x, hasCachedInBucket && totalPrompt > 0 ? (totalCached / totalPrompt) * 100 : null])
    pointDetailsByX[x] = [`Window: ${roundTime(t0)}s – ${roundTime(t1)}s (${completed.length} completed)`]
  }

  const panels: ChartSpec['panels'] = [
    {
      left: 'In-flight Requests',
      ...(options.inputOnly ? {} : { right: 'Completion (tok/s)' }),
      fromZero: true,
      weight: 1.4,
      series: [
        {
          name: 'In-flight (peak)',
          kind: 'area',
          step: 'middle',
          markers: false,
          color: CHART_COLORS.latency,
          decimals: 0,
          points: inflightPts,
        },
        ...(!options.inputOnly
          ? [
              {
                name: 'Completion tok/s',
                kind: 'line' as const,
                side: 'right' as const,
                markers: false,
                color: CHART_COLORS.green,
                ...TOK_S,
                points: compTpsPts,
              },
            ]
          : []),
      ],
    },
  ]

  if (!options.inputOnly) {
    panels.push({
      left: TTFT_AXIS,
      right: TPOT_AXIS,
      fromZero: true,
      weight: 1.4,
      series: [
        { name: 'TTFT P50', kind: 'line', color: CHART_COLORS.green, ...LARGE_MS, points: ttftP50Pts },
        { name: 'TTFT P90', kind: 'line', color: CHART_COLORS.red, hidden: true, ...LARGE_MS, points: ttftP90Pts },
        { name: 'TPOT P50', kind: 'line', side: 'right', color: CHART_COLORS.yellow, ...SMALL_MS, points: tpotP50Pts },
      ],
    })
  }

  if (options.hasCachedTokens) {
    panels.push({
      left: 'Cache hit (%)',
      right: 'New Prompt (tok/s)',
      range: [0, 100],
      weight: 1.0,
      series: [
        {
          name: 'Cache hit',
          kind: 'area',
          markers: false,
          color: CHART_COLORS.green,
          unit: '%',
          decimals: 1,
          points: cacheHitPts,
        },
        {
          name: 'New Prompt tok/s',
          kind: 'bar',
          side: 'right',
          color: CHART_COLORS.purple,
          ...TOK_S,
          points: newPromptTpsPts,
        },
      ],
    })
  } else {
    panels.push({
      left: 'Prompt (tok/s)',
      fromZero: true,
      weight: 1.0,
      series: [{ name: 'Prompt tok/s', kind: 'bar', color: CHART_COLORS.purple, ...TOK_S, points: newPromptTpsPts }],
    })
  }

  return {
    x: {
      label: 'Elapsed Time (s)',
      unit: 's',
      decimals: maxEnd >= 100 ? 0 : 1,
      range: [0, roundTime(maxEnd)],
      pointDetailsByX,
    },
    panels,
  }
}

function groupByTurn(requests: PerfRequestMetrics[]): Map<number, PerfRequestMetrics[]> {
  const groups = new Map<number, PerfRequestMetrics[]>()
  for (const r of requests) {
    if (r.turn_index == null || r.turn_index < 1) continue
    const bucket = groups.get(r.turn_index)
    if (bucket) bucket.push(r)
    else groups.set(r.turn_index, [r])
  }
  return groups
}

function turnAxis(maxTurn: number, pointDetailsByX: Record<number, TooltipDetail[]>): ChartSpec['x'] {
  const last = Math.max(maxTurn, 1)
  const target = Math.ceil(last / 10)
  const magnitude = 10 ** (String(target).length - 1)
  const step =
    [1, 2, 5, 10].map((multiple) => multiple * magnitude).find((candidate) => candidate >= target) ?? 10 * magnitude
  const ticks: number[] = []
  if (step > 1) ticks.push(1)
  for (let tick = step; tick <= last; tick += step) ticks.push(tick)
  return { label: 'Turn', ticks, range: [1, Math.max(last, 2)], pointDetailsByX }
}

/** Aggregated P50 / P90 latency across turns for multi-trace runs. */
export function turnProfileTimingSpec(requests: PerfRequestMetrics[]): ChartSpec | undefined {
  const groups = groupByTurn(requests)
  if (groups.size < 2) return undefined

  const turns = [...groups.keys()].sort((a, b) => a - b)
  const ttftP50: Array<[number, number | null]> = []
  const ttftP90: Array<[number, number | null]> = []
  const tpotP50: Array<[number, number | null]> = []
  const tpotP90: Array<[number, number | null]> = []
  const pointDetailsByX: Record<number, TooltipDetail[]> = {}

  for (const turn of turns) {
    const list = groups.get(turn)!
    const ttfts = list.map((r) => r.ttft_ms).filter((v): v is number => v != null)
    const tpots = list.map((r) => r.tpot_ms).filter((v): v is number => v != null && v > 0)
    ttftP50.push([turn, percentile(ttfts, 50)])
    ttftP90.push([turn, ttfts.length >= 2 ? percentile(ttfts, 90) : null])
    tpotP50.push([turn, percentile(tpots, 50)])
    tpotP90.push([turn, tpots.length >= 2 ? percentile(tpots, 90) : null])
    pointDetailsByX[turn] = [`Traces reaching turn ${turn}: ${list.length}`]
  }

  return {
    x: turnAxis(turns[turns.length - 1], pointDetailsByX),
    panels: [
      {
        left: TTFT_AXIS,
        right: TPOT_AXIS,
        fromZero: true,
        series: [
          { name: 'TTFT P50', kind: 'line', color: CHART_COLORS.green, ...LARGE_MS, points: ttftP50 },
          { name: 'TTFT P90', kind: 'line', color: CHART_COLORS.red, ...LARGE_MS, points: ttftP90 },
          { name: 'TPOT P50', kind: 'line', side: 'right', color: CHART_COLORS.yellow, ...SMALL_MS, points: tpotP50 },
          {
            name: 'TPOT P90',
            kind: 'line',
            side: 'right',
            color: CHART_COLORS.purple,
            hidden: true,
            ...SMALL_MS,
            points: tpotP90,
          },
        ],
      },
    ],
  }
}

/** Aggregated median prompt length & cache hit rate across turns for multi-trace runs. */
export function turnProfileContextSpec(
  requests: PerfRequestMetrics[],
  hasCachedTokens: boolean,
): ChartSpec | undefined {
  const groups = groupByTurn(requests)
  if (groups.size < 2) return undefined

  const turns = [...groups.keys()].sort((a, b) => a - b)
  const promptP50: Array<[number, number | null]> = []
  const secondaryP50: Array<[number, number | null]> = []
  const pointDetailsByX: Record<number, TooltipDetail[]> = {}

  for (const turn of turns) {
    const list = groups.get(turn)!
    promptP50.push([
      turn,
      percentile(
        list.map((r) => r.prompt_tokens),
        50,
      ),
    ])
    if (hasCachedTokens) {
      const rates = list
        .filter((r) => r.cached_tokens != null && r.prompt_tokens > 0)
        .map((r) => (r.cached_tokens! / r.prompt_tokens) * 100)
      secondaryP50.push([turn, percentile(rates, 50)])
    } else {
      secondaryP50.push([
        turn,
        percentile(
          list.map((r) => r.completion_tokens),
          50,
        ),
      ])
    }
    pointDetailsByX[turn] = [`Traces reaching turn ${turn}: ${list.length}`]
  }

  return {
    x: turnAxis(turns[turns.length - 1], pointDetailsByX),
    panels: [
      {
        left: 'Prompt Tokens (P50)',
        right: hasCachedTokens ? 'Cache Hit % (P50)' : 'Completion Tokens (P50)',
        fromZero: true,
        series: [
          { name: 'Prompt Tokens P50', kind: 'line', color: CHART_COLORS.purple, ...TOKENS, points: promptP50 },
          hasCachedTokens
            ? {
                name: 'Cache Hit % P50',
                kind: 'line',
                side: 'right',
                color: CHART_COLORS.green,
                unit: '%',
                decimals: 1,
                points: secondaryP50,
              }
            : {
                name: 'Completion Tokens P50',
                kind: 'line',
                side: 'right',
                color: CHART_COLORS.green,
                ...TOKENS,
                points: secondaryP50,
              },
        ],
      },
    ],
  }
}
