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
import { computeConcurrencyMap, type RequestConcurrencyInfo } from './multiTraceCharts'

type Requests = PerfRequestMetrics[]
type Pick = (request: PerfRequestMetrics) => number | null | undefined

export type TtftColorBy = 'default' | 'concurrency' | 'order' | 'prompt_len' | 'cache_hit'
export type TpotColorBy = 'default' | 'concurrency' | 'order' | 'output_len'

// The two axes of the time charts: TTFT on the left, the per-token timings, an order
// of magnitude smaller, on the right.
export const TTFT_AXIS = 'TTFT (ms)'
export const TOKEN_TIME_AXIS = 'TPOT / ITL (ms)'

/** Markdown guide displayed in the help modal of TTFT vs Uncached Prompt Tokens. */
export const TTFT_SCALING_GUIDE_MD = `
### 这张图是干什么用的？

横轴为单次请求实际新计算的提示词长度（\`Uncached Prompt Tokens = Prompt Tokens - Cached Tokens\`；未上报缓存时为 \`Prompt Tokens\`），纵轴为首 Token 延迟（\`TTFT (ms)\`）。

---

### 如何快速判断离群点属于哪类原因？

悬停任意散点查看 Tooltip 中的 **\`Prefill rate (ms/tok)\`**、**\`Prompt / Cached\`** 和 **\`In-flight\`**，并结合右上角 **\`Color\`** 切换快速分流：

| 现象 | 怎么通过着色与 Tooltip 确认 | 常见成因 |
| --- | --- | --- |
| **并发排队 / 撞 Prefill** | 切到 \`In-flight\`，高点显示为红（\`Prefill overlap\`）或高并发 | 多个 worker 同时发起 Prefill 或多路 Decode 争抢显存带宽 |
| **冷启动 / 首次 shape 编译** | 切到 \`Order\`，早期请求偏高、后期同长度明显回落 | Eager Prefill 下首次遇到新 token 长度触发内核/计划编译缓存 |
| **算子分档断崖** | 观察 Tooltip 中的 \`ms/tok\`，在某长度阈值两侧发生整段倍率跳变 | 底层 MoE / Attention 算子随 batch 大小切换不同实现（如 CU/TU 阈值） |
| **长上下文历史拖慢** | 切到 \`Prompt Len\`，同 Uncached 下更长 Prompt 明显偏高 | Attention / Indexer 扫描历史 KV Cache 开销随总上下文增长 |
`.trim()

/** Markdown guide displayed in the help modal of TPOT vs Context Length. */
export const TPOT_SCALING_GUIDE_MD = `
### 这张图是干什么用的？

横轴为单次请求结束时的总上下文长度（\`Context Length = Prompt Tokens + Completion Tokens\`），纵轴为单 token 解码耗时（\`ms\`）。用于观察随着上下文变长（每步 Decode 读取的 KV Cache 增大），模型解码速度的退化斜率以及并发竞争带来的额外开销。

---

### \`TPOT\` 与 \`Median ITL\` 的区别

| 系列 | 计算方式 | 反映什么 |
| --- | --- | --- |
| **\`TPOT\`**（默认展示） | \`(Latency - TTFT) / (Completion Tokens - 1)\` | 后端模型每生成一个输出 token 的**平均真实解码耗时** |
| **\`Median ITL\`**（图例可开启） | 客户端相邻两个 SSE chunk 到达时间间隔的中位数 | 客户端实际感知到的**流式输出节奏** |

- 当存在以 \`tool_call\` 作为首个输出 chunk 的请求（即 \`first_output_type = tool_call\`）时，才会按首输出类型拆分为 \`Text / Reasoning first\` 与 \`Tool-call first\` 两种颜色；若每轮都先输出思考或文本（如开启 thinking 时顺序为 \`reasoning → tool_calls\`），则所有点均属于 \`Text / Reasoning first\`，合并显示为单一的 \`TPOT\`；
- 悬停 Tooltip 会显示实时解码速率（\`tok/s\`）以及并发压测（\`Parallel > 1\`）下的在途请求数（\`In-flight\`）；右上角 **\`Color\`** 下拉框支持按 \`In-flight\`（并发度）、\`Order\`（执行顺序）或 \`Output Len\`（输出长度）着色分流。

---

### 为什么 \`Median ITL\` 可能出现 \`2× / 3× TPOT\` 的离群点？

当压测开启 \`ignore_eos: true\`（例如 \`trie_*\` 轨迹回放）且服务端默认开启 \`skip_special_tokens=True\` 时：

1. 模型在自然想结束却被强制继续生成后，可能反复输出模板特殊 token（如 \`<|im_end|>\`、\`<|im_start|>\`）夹杂换行符；
2. 特殊 token 同样消耗正常的 GPU 解码步，但会被服务端过滤、不推送 SSE chunk，客户端每 2~3 个 decode step 才收到 1 个 SSE chunk；
3. 当这类循环占比超过一半时，按 SSE chunk 间隔统计的 \`Median ITL\` 会放大为 \`TPOT\` 的整数倍（\`2×\`、\`3×\`），而 \`TPOT\` 本身仍紧贴主曲线。

**排查方法**：悬停离群点查看 Tooltip 中的 \`Completion: X tokens (Y SSE chunks)\`——若 \`Y\` 显著小于 \`X\` 且对应 \`TPOT\` 正常，即属于特殊 token 吞包现象，而非 GPU 推理变慢。
`.trim()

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
  pointDetailsByX?: Record<number, TooltipDetail[] | undefined>
}

function shortTraceLabel(traceId: string, convId?: string | null): string {
  const raw = convId || traceId
  return raw.length > 22 ? `${raw.slice(0, 20)}…` : raw
}

function buildSequenceContext(requests: Requests, drilledDown: boolean): SequenceContext {
  const xPositions = drilledDown
    ? requests.map((r, i) => (r.turn_index != null && r.turn_index > 0 ? r.turn_index : i + 1))
    : requests.map((_, i) => requestNumber(i))
  const xLabel = drilledDown ? 'Turn' : 'Request Index'

  let hasDetails = false
  const pointDetailsByX: Record<number, TooltipDetail[] | undefined> = {}
  requests.forEach((request, i) => {
    const details: TooltipDetail[] = []
    if (drilledDown) {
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
    ...(hasDetails ? { pointDetailsByX } : {}),
  }
}

function sequencePoints(ctx: SequenceContext, values: Array<number | null>): Array<[number, number | null]> {
  return values.map((value, i) => [ctx.xPositions[i], value])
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
  return { name, kind: 'line', color, points: sequencePoints(ctx, values), ...extra }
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
            points: sequencePoints(ctx, totalValues),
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
            points: sequencePoints(ctx, cacheHitValues(requests)),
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
      points: sequencePoints(ctx, cachedValues),
    },
    {
      name: 'Prompt tokens',
      kind: 'line',
      color: CHART_COLORS.purple,
      decimals: 0,
      tooltipOnly: true,
      points: sequencePoints(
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
      points: sequencePoints(ctx, cacheHitValues(requests)),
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
  topSeries.push(
    line(requests, ctx, 'Avg ITL', (request) => request.avg_itl_ms, CHART_COLORS.purple, { ...right, hidden: true }),
  )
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
  const reqNum = request.index + 1
  if (showTrace && request.trace_id) {
    const name = shortTraceLabel(request.trace_id, request.conversation_id)
    const turn = request.turn_index != null ? ` · Turn #${request.turn_index}` : ''
    return `${name}${turn} (Req #${reqNum})`
  }
  if (request.turn_index != null) {
    return `Turn #${request.turn_index} (Req #${reqNum})`
  }
  return `Request #${requestNumber(fallbackIndex)}`
}

interface ColorBucketSpec {
  key: string
  name: string
  light: string
  dark: string
}

const CONCURRENCY_BUCKETS: ColorBucketSpec[] = [
  { key: 'isolated', name: 'Isolated (1)', light: '#10b981', dark: '#34d399' },
  { key: 'c2', name: '2 in-flight', light: '#0284c7', dark: '#38bdf8' },
  { key: 'c3_4', name: '3–4 in-flight', light: '#d97706', dark: '#fbbf24' },
  { key: 'c5p', name: '5+ in-flight', light: '#ea580c', dark: '#fb923c' },
  { key: 'prefill_overlap', name: 'Prefill overlap', light: '#dc2626', dark: '#f87171' },
]

const ORDER_BUCKETS: ColorBucketSpec[] = [
  { key: 'q1', name: 'Early (0–25%)', light: '#7c3aed', dark: '#a78bfa' },
  { key: 'q2', name: '25–50%', light: '#0284c7', dark: '#38bdf8' },
  { key: 'q3', name: '50–75%', light: '#0d9488', dark: '#2dd4bf' },
  { key: 'q4', name: 'Late (75–100%)', light: '#16a34a', dark: '#4ade80' },
]

const PROMPT_LEN_BUCKETS: ColorBucketSpec[] = [
  { key: 'p_4k', name: '< 4K prompt', light: '#0284c7', dark: '#38bdf8' },
  { key: 'p_8k', name: '4K–8K prompt', light: '#0d9488', dark: '#2dd4bf' },
  { key: 'p_16k', name: '8K–16K prompt', light: '#d97706', dark: '#fbbf24' },
  { key: 'p_32k', name: '16K–32K prompt', light: '#ea580c', dark: '#fb923c' },
  { key: 'p_32kp', name: '32K+ prompt', light: '#dc2626', dark: '#f87171' },
]

const CACHE_HIT_BUCKETS: ColorBucketSpec[] = [
  { key: 'ch_0', name: '0% (Cold)', light: '#dc2626', dark: '#f87171' },
  { key: 'ch_low', name: '< 80% cache', light: '#ea580c', dark: '#fb923c' },
  { key: 'ch_mid', name: '80–95% cache', light: '#0284c7', dark: '#38bdf8' },
  { key: 'ch_hi', name: '≥ 95% cache', light: '#16a34a', dark: '#4ade80' },
]

const OUTPUT_LEN_BUCKETS: ColorBucketSpec[] = [
  { key: 'o_64', name: '< 64 out tok', light: '#7c3aed', dark: '#a78bfa' },
  { key: 'o_256', name: '64–256 out tok', light: '#0284c7', dark: '#38bdf8' },
  { key: 'o_1k', name: '256–1K out tok', light: '#0d9488', dark: '#2dd4bf' },
  { key: 'o_1kp', name: '1K+ out tok', light: '#ea580c', dark: '#fb923c' },
]

function concurrencyBucketKey(info: RequestConcurrencyInfo | undefined, highlightPrefillOverlap: boolean): string {
  if (!info) return 'isolated'
  if (highlightPrefillOverlap && info.concurrentPrefills > 0) return 'prefill_overlap'
  const n = highlightPrefillOverlap ? info.inFlightAtStart : info.peakInFlight
  if (n <= 1) return 'isolated'
  if (n === 2) return 'c2'
  if (n <= 4) return 'c3_4'
  return 'c5p'
}

function orderBucketKey(pos: number, total: number): string {
  const frac = total <= 1 ? 0 : pos / total
  if (frac < 0.25) return 'q1'
  if (frac < 0.5) return 'q2'
  if (frac < 0.75) return 'q3'
  return 'q4'
}

function promptLenBucketKey(promptTokens: number): string {
  if (promptTokens < 4096) return 'p_4k'
  if (promptTokens < 8192) return 'p_8k'
  if (promptTokens < 16384) return 'p_16k'
  if (promptTokens < 32768) return 'p_32k'
  return 'p_32kp'
}

function cacheHitBucketKey(request: PerfRequestMetrics): string {
  if (request.cached_tokens == null || request.prompt_tokens <= 0 || request.cached_tokens <= 0) return 'ch_0'
  const pct = (request.cached_tokens / request.prompt_tokens) * 100
  if (pct < 80) return 'ch_low'
  if (pct < 95) return 'ch_mid'
  return 'ch_hi'
}

function outputLenBucketKey(completionTokens: number): string {
  if (completionTokens < 64) return 'o_64'
  if (completionTokens < 256) return 'o_256'
  if (completionTokens < 1024) return 'o_1k'
  return 'o_1kp'
}

function formatTtftInFlightLine(info: RequestConcurrencyInfo): string {
  if (info.concurrentPrefills > 0) {
    const noun = info.concurrentPrefills === 1 ? 'concurrent prefill' : 'concurrent prefills'
    return `In-flight at start: ${info.inFlightAtStart} (${info.concurrentPrefills} ${noun})`
  }
  if (info.inFlightAtStart <= 1) return 'In-flight at start: 1 (isolated)'
  return `In-flight at start: ${info.inFlightAtStart} (others decoding)`
}

function formatTpotInFlightLine(info: RequestConcurrencyInfo): string {
  if (info.peakInFlight <= 1 && info.inFlightAtStart <= 1) return 'In-flight: 1 (isolated)'
  if (info.peakInFlight > info.inFlightAtStart) {
    return `In-flight: ${info.inFlightAtStart} at start (peak ${info.peakInFlight})`
  }
  return `In-flight: ${info.inFlightAtStart}`
}

function buildBucketedScatterSeries(
  buckets: ColorBucketSpec[],
  grouped: Map<string, { points: Array<[number, number]>; labels: string[]; details: string[][] }>,
  fmt: Partial<Series>,
): Series[] {
  const out: Series[] = []
  for (const spec of buckets) {
    const data = grouped.get(spec.key)
    if (!data?.points.length) continue
    out.push({
      name: spec.name,
      kind: 'scatter',
      color: spec.dark,
      themeColors: { light: spec.light, dark: spec.dark },
      ...fmt,
      points: data.points,
      labels: data.labels,
      details: data.details,
    })
  }
  return out
}

const TREND_LINE_COLORS = { light: '#334155', dark: '#cbd5e1' }

export interface LinearFitResult {
  slope: number
  intercept: number
  /** Clamped segment endpoints [[xMin, yMin], [xMax, yMax]] for plotting. */
  endpoints: Array<[number, number]>
}

/**
 * Theil–Sen robust linear regression (median of pairwise slopes, median intercept).
 * Tolerates up to ~29.3% extreme outliers (cold-start spikes, occasional pauses)
 * without tilting the trend line. Returns undefined when fewer than 3 distinct-x points exist.
 */
export function theilSenLinearFit(points: Array<[number, number]>, clampMinZero = true): LinearFitResult | undefined {
  const valid = points.filter(([x, y]) => Number.isFinite(x) && Number.isFinite(y))
  if (valid.length < 3) return undefined
  const sorted = [...valid].sort((a, b) => a[0] - b[0])
  const xMin = sorted[0][0]
  const xMax = sorted[sorted.length - 1][0]
  if (xMax <= xMin) return undefined

  const MAX_SAMPLE = 250
  let sample = sorted
  if (sorted.length > MAX_SAMPLE) {
    sample = []
    for (let i = 0; i < MAX_SAMPLE; i++) {
      const idx = Math.min(sorted.length - 1, Math.round((i * (sorted.length - 1)) / (MAX_SAMPLE - 1)))
      sample.push(sorted[idx])
    }
  }

  const slopes: number[] = []
  for (let i = 0; i < sample.length; i++) {
    const [xi, yi] = sample[i]
    for (let j = i + 1; j < sample.length; j++) {
      const dx = sample[j][0] - xi
      if (dx <= 0) continue
      slopes.push((sample[j][1] - yi) / dx)
    }
  }
  if (!slopes.length) return undefined
  slopes.sort((a, b) => a - b)
  const midS = slopes.length >> 1
  const slope = slopes.length % 2 === 1 ? slopes[midS] : 0.5 * (slopes[midS - 1] + slopes[midS])

  const intercepts = valid.map(([x, y]) => y - slope * x).sort((a, b) => a - b)
  const midI = intercepts.length >> 1
  const intercept = intercepts.length % 2 === 1 ? intercepts[midI] : 0.5 * (intercepts[midI - 1] + intercepts[midI])

  let p0x = xMin
  let p0y = slope * p0x + intercept
  let p1x = xMax
  let p1y = slope * p1x + intercept
  if (clampMinZero) {
    if (p0y < 0 && p1y < 0) return undefined
    if (p0y < 0 && slope > 0) {
      p0x = -intercept / slope
      p0y = 0
    } else if (p1y < 0 && slope < 0) {
      p1x = -intercept / slope
      p1y = 0
    }
  }
  return {
    slope,
    intercept,
    endpoints: [
      [p0x, p0y],
      [p1x, p1y],
    ],
  }
}

/** Scatter plot of TTFT against uncached prompt tokens (or total prompt tokens when cache data is absent). */
function ttftScalingSpec(
  requests: Requests,
  withCacheHit: boolean,
  options: {
    showTrace: boolean
    showConcurrency: boolean
    showTrendLine?: boolean
    concurrencyMap?: Map<PerfRequestMetrics, RequestConcurrencyInfo>
    colorBy?: TtftColorBy
  },
): ChartSpec | undefined {
  const colorBy = options.colorBy ?? 'default'
  const hasToolFirst = colorBy === 'default' && requests.some((request) => request.first_output_type === 'tool_call')
  const regularPoints: Array<[number, number]> = []
  const regularLabels: string[] = []
  const regularDetails: string[][] = []
  const toolPoints: Array<[number, number]> = []
  const toolLabels: string[] = []
  const toolDetails: string[][] = []
  const allPoints: Array<[number, number]> = []
  const grouped = new Map<string, { points: Array<[number, number]>; labels: string[]; details: string[][] }>()

  const total = requests.length
  requests.forEach((request, index) => {
    if (request.ttft_ms === null || request.ttft_ms === undefined) return
    const xValue =
      withCacheHit && request.cached_tokens !== null
        ? Math.max(request.prompt_tokens - request.cached_tokens, 0)
        : request.prompt_tokens
    allPoints.push([xValue, request.ttft_ms])
    const label = scatterPointLabel(request, index, options.showTrace)
    const detail: string[] = []
    if (xValue > 0 && request.ttft_ms > 0) {
      const msPerTok = request.ttft_ms / xValue
      const tokPerSec = (xValue * 1000) / request.ttft_ms
      detail.push(
        `Prefill rate: ${msPerTok.toFixed(2)} ms/tok (${Math.round(tokPerSec).toLocaleString('en-US')} tok/s)`,
      )
    }
    if (withCacheHit && request.cached_tokens !== null && request.prompt_tokens > 0) {
      const hitPct = ((request.cached_tokens / request.prompt_tokens) * 100).toFixed(1)
      detail.push(
        `Prompt: ${request.prompt_tokens.toLocaleString('en-US')} tok (Cached: ${request.cached_tokens.toLocaleString('en-US')} · ${hitPct}%)`,
      )
    } else if (request.prompt_tokens > 0 && withCacheHit) {
      detail.push(`Prompt: ${request.prompt_tokens.toLocaleString('en-US')} tok`)
    }
    const info = options.concurrencyMap?.get(request)
    if (options.showConcurrency && info) {
      detail.push(formatTtftInFlightLine(info))
    }
    detail.push(completionDetail(request))

    if (colorBy !== 'default') {
      const bucketKey =
        colorBy === 'concurrency'
          ? concurrencyBucketKey(info, true)
          : colorBy === 'order'
            ? options.showTrace && info
              ? orderBucketKey(info.runOrder - 1, info.runTotal)
              : orderBucketKey(index, total)
            : colorBy === 'prompt_len'
              ? promptLenBucketKey(request.prompt_tokens)
              : cacheHitBucketKey(request)
      let entry = grouped.get(bucketKey)
      if (!entry) {
        entry = { points: [], labels: [], details: [] }
        grouped.set(bucketKey, entry)
      }
      entry.points.push([xValue, request.ttft_ms])
      entry.labels.push(label)
      entry.details.push(detail)
      return
    }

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

  let series: Series[] = []
  if (colorBy !== 'default') {
    const specs =
      colorBy === 'concurrency'
        ? CONCURRENCY_BUCKETS
        : colorBy === 'order'
          ? ORDER_BUCKETS
          : colorBy === 'prompt_len'
            ? PROMPT_LEN_BUCKETS
            : CACHE_HIT_BUCKETS
    series = buildBucketedScatterSeries(specs, grouped, LARGE_MILLISECONDS)
  } else if (hasToolFirst) {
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
  if (options.showTrendLine) {
    const fit = theilSenLinearFit(allPoints, true)
    if (fit) {
      const sign = fit.intercept >= 0 ? '+' : '−'
      const absB = Math.round(Math.abs(fit.intercept))
      const tokPerSec = fit.slope > 0 ? ` (${Math.round(1000 / fit.slope).toLocaleString('en-US')} tok/s)` : ''
      series.push({
        name: `Linear fit: ${fit.slope.toFixed(2)} ms/tok${tokPerSec} ${sign} ${absB} ms`,
        kind: 'line',
        color: TREND_LINE_COLORS.dark,
        themeColors: TREND_LINE_COLORS,
        dashed: true,
        reference: true,
        hidden: true,
        ...LARGE_MILLISECONDS,
        points: fit.endpoints,
      })
    }
  }
  return {
    x: { label: withCacheHit ? 'Uncached Prompt Tokens' : 'Prompt Tokens', unit: 'tokens', decimals: 0 },
    panels: [{ left: TTFT_AXIS, fromZero: true, series }],
  }
}

/** Scatter plot of TPOT against total context length (prompt + completion tokens). */
function tpotScalingSpec(
  requests: Requests,
  options: {
    showTrace: boolean
    showConcurrency: boolean
    showTrendLine?: boolean
    concurrencyMap?: Map<PerfRequestMetrics, RequestConcurrencyInfo>
    colorBy?: TpotColorBy
  },
): ChartSpec | undefined {
  const colorBy = options.colorBy ?? 'default'
  const hasToolFirst = colorBy === 'default' && requests.some((request) => request.first_output_type === 'tool_call')
  const regularPoints: Array<[number, number]> = []
  const regularLabels: string[] = []
  const regularDetails: string[][] = []
  const toolPoints: Array<[number, number]> = []
  const toolLabels: string[] = []
  const toolDetails: string[][] = []
  const allTpotPoints: Array<[number, number]> = []
  const medianPoints: Array<[number, number]> = []
  const medianLabels: string[] = []
  const medianDetails: string[][] = []
  const grouped = new Map<string, { points: Array<[number, number]>; labels: string[]; details: string[][] }>()

  const total = requests.length
  requests.forEach((request, index) => {
    const contextLen = request.prompt_tokens + request.completion_tokens
    const label = scatterPointLabel(request, index, options.showTrace)
    const info = options.concurrencyMap?.get(request)
    if (request.tpot_ms !== null && request.tpot_ms !== undefined && request.tpot_ms > 0) {
      allTpotPoints.push([contextLen, request.tpot_ms])
      const tokPerSec = 1000 / request.tpot_ms
      const detail: string[] = [`Decode speed: ${tokPerSec.toFixed(1)} tok/s`]
      if (request.median_itl_ms != null) detail.push(`Median ITL: ${request.median_itl_ms.toFixed(1)} ms`)
      if (options.showConcurrency && info) detail.push(formatTpotInFlightLine(info))
      detail.push(completionDetail(request))
      if (colorBy !== 'default') {
        const bucketKey =
          colorBy === 'concurrency'
            ? concurrencyBucketKey(info, false)
            : colorBy === 'order'
              ? options.showTrace && info
                ? orderBucketKey(info.runOrder - 1, info.runTotal)
                : orderBucketKey(index, total)
              : outputLenBucketKey(request.completion_tokens)
        let entry = grouped.get(bucketKey)
        if (!entry) {
          entry = { points: [], labels: [], details: [] }
          grouped.set(bucketKey, entry)
        }
        entry.points.push([contextLen, request.tpot_ms])
        entry.labels.push(label)
        entry.details.push(detail)
      } else if (hasToolFirst && request.first_output_type === 'tool_call') {
        toolPoints.push([contextLen, request.tpot_ms])
        toolLabels.push(label)
        toolDetails.push(detail)
      } else {
        regularPoints.push([contextLen, request.tpot_ms])
        regularLabels.push(label)
        regularDetails.push(detail)
      }
    }
    if (colorBy === 'default' && request.median_itl_ms != null && request.median_itl_ms > 0) {
      const detail: string[] = []
      if (request.tpot_ms != null && request.tpot_ms > 0) {
        detail.push(`TPOT: ${request.tpot_ms.toFixed(1)} ms (${(1000 / request.tpot_ms).toFixed(1)} tok/s)`)
      }
      if (options.showConcurrency && info) detail.push(formatTpotInFlightLine(info))
      detail.push(completionDetail(request))
      medianPoints.push([contextLen, request.median_itl_ms])
      medianLabels.push(label)
      medianDetails.push(detail)
    }
  })

  let series: Series[] = []
  if (colorBy !== 'default') {
    const specs =
      colorBy === 'concurrency'
        ? CONCURRENCY_BUCKETS.filter((b) => b.key !== 'prefill_overlap')
        : colorBy === 'order'
          ? ORDER_BUCKETS
          : OUTPUT_LEN_BUCKETS
    series = buildBucketedScatterSeries(specs, grouped, SMALL_MILLISECONDS)
  } else if (hasToolFirst) {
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
  if (colorBy === 'default' && medianPoints.length) {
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
  if (options.showTrendLine) {
    const fit = theilSenLinearFit(allTpotPoints, true)
    if (fit) {
      const per1k = fit.slope * 1000
      const slopeSign = per1k >= 0 ? '+' : '−'
      const interceptSign = fit.intercept >= 0 ? '+' : '−'
      series.push({
        name: `Linear fit: ${slopeSign}${Math.abs(per1k).toFixed(2)} ms/1K tok ${interceptSign} ${Math.abs(fit.intercept).toFixed(1)} ms`,
        kind: 'line',
        color: TREND_LINE_COLORS.dark,
        themeColors: TREND_LINE_COLORS,
        dashed: true,
        reference: true,
        hidden: true,
        ...SMALL_MILLISECONDS,
        points: fit.endpoints,
      })
    }
  }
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
  ttftColorBy?: TtftColorBy
  tpotColorBy?: TpotColorBy
}

/**
 * The chart cards of the Requests section, in the order they are shown.
 *
 * - Single-trace run (or drilled down into a specific trace): full per-turn / per-request
 *   sequence charts plus scaling scatters.
 * - Multi-trace run in All traces scope (both Parallel = 1 and Parallel > 1): unified
 *   cross-trace scaling scatters.
 */
const SCALING_SCATTER_HEIGHT = Math.round(335 * 1.5)

export function requestCharts(requests: Requests | undefined, options: RequestChartsOptions): ChartDef[] {
  const nTraces = options.traces?.length ?? 0
  const isMultiTrace = nTraces > 1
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
          wide: true,
          height: SCALING_SCATTER_HEIGHT,
          helpMarkdown: TTFT_SCALING_GUIDE_MD,
        },
        {
          id: 'tpot_scaling',
          title: 'TPOT vs Context Length',
          wide: true,
          height: SCALING_SCATTER_HEIGHT,
          helpMarkdown: TPOT_SCALING_GUIDE_MD,
        },
      )
    }
    return placeholders
  }

  // Compute global concurrency across the ENTIRE run BEFORE filtering to a single trace,
  // so drilled-down traces still show true cross-trace in-flight & prefill overlap context.
  const concurrencyMap = computeConcurrencyMap(requests)
  let showConcurrency = (options.parallel ?? 1) > 1 || (options.parallel ?? 1) === -1
  if (!showConcurrency) {
    for (const info of concurrencyMap.values()) {
      if (info.inFlightAtStart > 1 || info.peakInFlight > 1) {
        showConcurrency = true
        break
      }
    }
  }
  const showTrendLine = (options.parallel ?? 1) === 1 && !showConcurrency

  // Single-trace (either 1x1 run or drilled down into a single trace).
  if (!isMultiTrace || selectedTrace) {
    const scoped = selectedTrace
      ? requests
          .filter((r) => r.trace_id === selectedTrace)
          .sort((a, b) => (a.turn_index ?? a.index) - (b.turn_index ?? b.index))
      : requests
    const ctx = buildSequenceContext(scoped, Boolean(selectedTrace))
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
      const ttftScaling = ttftScalingSpec(scoped, options.hasCachedTokens, {
        showTrace: false,
        showConcurrency,
        showTrendLine,
        concurrencyMap,
        colorBy: options.ttftColorBy,
      })
      charts.push({
        id: 'ttft_scaling',
        title: options.hasCachedTokens ? 'TTFT vs Uncached Prompt Tokens' : 'TTFT vs Prompt Tokens',
        wide: true,
        height: SCALING_SCATTER_HEIGHT,
        spec: ttftScaling,
        note: !ttftScaling ? 'No completed requests with TTFT measurements in this run.' : undefined,
        helpMarkdown: TTFT_SCALING_GUIDE_MD,
      })
      const tpotScaling = tpotScalingSpec(scoped, {
        showTrace: false,
        showConcurrency,
        showTrendLine,
        concurrencyMap,
        colorBy: options.tpotColorBy,
      })
      charts.push({
        id: 'tpot_scaling',
        title: 'TPOT vs Context Length',
        wide: true,
        height: SCALING_SCATTER_HEIGHT,
        spec: tpotScaling,
        note: !tpotScaling ? 'No completed requests with TPOT measurements in this run.' : undefined,
        helpMarkdown: TPOT_SCALING_GUIDE_MD,
      })
    }
    return charts
  }

  // Multi-trace All-traces scope (unified across Parallel = 1 and Parallel > 1):
  // show cross-trace scaling scatters; users drill down into a trace for per-turn sequence charts.
  const charts: ChartDef[] = []
  if (!options.inputOnly) {
    const ttftScaling = ttftScalingSpec(requests, options.hasCachedTokens, {
      showTrace: true,
      showConcurrency,
      showTrendLine,
      concurrencyMap,
      colorBy: options.ttftColorBy,
    })
    charts.push({
      id: 'ttft_scaling',
      title: options.hasCachedTokens ? 'TTFT vs Uncached Prompt Tokens' : 'TTFT vs Prompt Tokens',
      wide: true,
      height: SCALING_SCATTER_HEIGHT,
      spec: ttftScaling,
      note: !ttftScaling ? 'No completed requests with TTFT measurements in this run.' : undefined,
      helpMarkdown: TTFT_SCALING_GUIDE_MD,
    })
    const tpotScaling = tpotScalingSpec(requests, {
      showTrace: true,
      showConcurrency,
      showTrendLine,
      concurrencyMap,
      colorBy: options.tpotColorBy,
    })
    charts.push({
      id: 'tpot_scaling',
      title: 'TPOT vs Context Length',
      wide: true,
      height: SCALING_SCATTER_HEIGHT,
      spec: tpotScaling,
      note: !tpotScaling ? 'No completed requests with TPOT measurements in this run.' : undefined,
      helpMarkdown: TPOT_SCALING_GUIDE_MD,
    })
  }
  return charts
}
