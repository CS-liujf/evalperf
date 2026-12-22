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

/** Markdown guide displayed in the help modal of the Run-level Wall-Clock Timeline chart. */
export const WALL_CLOCK_TIMELINE_GUIDE_MD = `
### 这张图是干什么用的？

在多线程并发（\`parallel > 1\`）或多轨迹压测下，按请求序号（\`Request Index\`）排已经没有真实时间意义。本图将 **3 张共享同一条墙钟时间轴（\`Elapsed Time (s)\`）** 的子图竖向对齐，用来观察压测从第 \`0s\` 到结束整个过程中系统的真实负载演变，并在鼠标悬停时三图联动做根因定位：

| 子图 | 展示指标 | 用来诊断什么 |
| --- | --- | --- |
| **上层** | \`In-flight (peak)\`（左轴，仅 \`Parallel > 1\`）+ \`Completion tok/s\` | 看是否打满目标并发、何时进入尾部排空（Tail Drain），以及输出吞吐随时间的变化（\`Completion tok/s\` 按解码区间 \`[start + TTFT, completed_time]\` 均摊到所覆盖的时间桶；\`Parallel = 1\` 时省略恒 ≤ 1 的在途数，单轴展示 \`Completion tok/s\`） |
| **中层** | \`TTFT P50 / P90\`（左轴）+ \`TPOT P50\`（右轴） | 看稳态期延迟是否平稳、某段时间是否因排队或上下文变长出现延迟毛刺（\`TTFT\` 按首 token 时刻 \`start + TTFT\` 归桶，\`TPOT P50\` 汇总该窗口内正在解码的请求；\`TTFT P90\` 默认在图例中隐藏，可点击开启） |
| **下层** | \`Cache hit (%)\`（左轴面积）+ \`New Prompt tok/s\`（右轴柱子） | 给中层 \`TTFT\` 波动做归因：按首 token 时刻 \`start + TTFT\` 归桶；某时刻 \`Cache hit\` 下滑、柱子冒尖时，说明出现新轨迹冷启动或 KV Cache 驱逐，大量未命中 token 涌入 Prefill 拉高了 \`TTFT\` |

---

### \`In-flight\` 的含义

**\`In-flight\`（在途请求数 / 实时并发数）** 指某一时刻**已经发出、但推理服务尚未返回完毕**（\`start_time <= t < completed_time\`）的并发请求个数。

即使配置了 \`Parallel = 4\`，实际在途并发也未必全程等于 \`4\`：
- **轮间间隙**：Agentic 多轮轨迹在每轮收到回复后会等待工具执行（\`tool_call_latency\`），这期间对应 Worker 不会向模型发起请求；
- **启动爬坡与尾部排空（Tail Drain）**：压测后半段短轨迹陆续结束后，只剩 1~2 条长轨迹继续运行时，\`In-flight\` 会阶梯式回落到 \`3 → 2 → 1\`。

图上绘制的 \`In-flight (peak)\` 表示每个时间窗口内出现过的**峰值在途并发数**。

---

### 时间分桶与最下层柱子个数的由来

上、中、下三张子图共享同一组**等宽时间桶（Time Buckets）**，桶数按请求总数 \`N\` 自适应计算并限制在 \`10 ~ 48\` 之间：

\`\`\`text
bucketCount = clamp(round(sqrt(N) × 3), 10, 48)
dt = 总时长 / bucketCount
\`\`\`

- 例如 92 条请求、总时长 \`258.5s\` 时，会切分为 \`29\` 个时间桶（每桶宽约 \`8.9s\`）；
- 各指标按其真实发生的物理阶段归桶：**Prefill 阶段**（\`TTFT\`、\`Cache hit\`、\`New Prompt tok/s\`）按首 token 时刻 \`start + TTFT\` 归入对应时间桶；**Decode 阶段**（\`Completion tok/s\`、\`TPOT P50\`）按解码区间 \`[start + TTFT, completed_time]\` 覆盖到的时间桶统计（\`Completion tok/s\` 按重叠时长比例均摊）；
- 若某个时间桶内全程都在解码、没有任何新请求完成 Prefill，下层 \`New Prompt tok/s\` 柱子为 \`0\`、\`TTFT / Cache hit\` 留空断线，而上层 \`Completion tok/s\` 与中层 \`TPOT P50\` 仍如实反映该窗口内的解码状态。
`.trim()

/** Markdown guide displayed in the help modal of Run-level Turn Profile charts. */
export const TURN_PROFILE_GUIDE_MD = `
### 按轮次聚合的轨迹剖面（Turn Profile）

本图**不是针对某一条单独的 Trace**，而是将当前 Run 内**所有 Trace 各自的第 \`k\` 轮**按轮次编号（\`Turn 1, 2, 3, ...\`）横向对齐后做分位数聚合：

- **\`Turn = 1\`**：汇总全部 Trace 的第 1 轮（冷启动 Prefill），计算该轮的 \`P50\`（中位数）与 \`P90\`；
- **\`Turn = k\`**：汇总所有至少运行到第 \`k\` 轮的 Trace 在第 \`k\` 轮的指标（悬停 Tooltip 中的 \`Traces reaching turn k\` 显示参与统计的 Trace 数量；仅 1 条 Trace 到达该轮时 \`P90\` 与 \`P50\` 重合）。

**用途**：把多条长短不一的轨迹压成一条典型多轮对话随轮次演进的生命周期曲线，方便对比「首轮冷启动 vs 后续命中 KV Cache」的延迟变化，以及上下文变长时 \`TPOT\` 与缓存命中率的演变趋势。
`.trim()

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

export interface RequestConcurrencyInfo {
  /** Number of requests concurrently in-flight across the whole run when this request started (>= 1). */
  inFlightAtStart: number
  /** Peak number of requests in-flight across the whole run during this request's lifetime. */
  peakInFlight: number
  /** Number of OTHER requests whose prefill interval overlapped this request's prefill window. */
  concurrentPrefills: number
  /** 1-based chronological order within the full run (by start_offset_s). */
  runOrder: number
  /** Total number of timed requests in the full run. */
  runTotal: number
}

/**
 * Compute per-request global concurrency context across the ENTIRE run (before any
 * single-trace filtering), so drilled-down single-trace views still reveal cross-trace
 * queuing, concurrent prefill collisions, and chronological warm-up order.
 */
export function computeConcurrencyMap(requests: PerfRequestMetrics[]): Map<PerfRequestMetrics, RequestConcurrencyInfo> {
  const out = new Map<PerfRequestMetrics, RequestConcurrencyInfo>()
  interface TimedItem {
    req: PerfRequestMetrics
    idx: number
    start: number
    end: number
    prefillEnd: number | null
  }
  const timed: TimedItem[] = []
  for (let i = 0; i < requests.length; i++) {
    const r = requests[i]
    if (r.start_offset_s == null) continue
    const start = r.start_offset_s
    const end = r.completed_offset_s ?? start + Math.max(r.latency_s ?? 0, 0)
    if (end <= start) continue
    const prefillEnd = r.ttft_ms != null && r.ttft_ms > 0 ? Math.min(end, start + r.ttft_ms / 1000) : null
    timed.push({ req: r, idx: i, start, end, prefillEnd })
  }
  if (!timed.length) return out

  // 1. Sort chronologically for runOrder and sweep-line concurrency.
  timed.sort((a, b) => (a.start !== b.start ? a.start - b.start : a.idx - b.idx))

  const events: Array<{ t: number; delta: number }> = []
  for (const item of timed) {
    events.push({ t: item.start, delta: 1 })
    events.push({ t: item.end, delta: -1 })
  }
  events.sort((a, b) => (a.t !== b.t ? a.t - b.t : a.delta - b.delta))

  // Build active count after each event so we can read inFlightAtStart and peakInFlight.
  const activeAfter = new Int32Array(events.length)
  let running = 0
  for (let i = 0; i < events.length; i++) {
    running += events[i].delta
    activeAfter[i] = running
  }

  // 2. Count pairwise overlapping prefill windows (other requests prefilling during [start, prefillEnd]).
  const concurrentPrefills = new Int32Array(timed.length)
  const activePrefills: Array<{ pos: number; prefillEnd: number }> = []
  for (let i = 0; i < timed.length; i++) {
    const item = timed[i]
    if (item.prefillEnd == null) continue
    // Drop prefills that already finished at or before item.start.
    let write = 0
    for (let j = 0; j < activePrefills.length; j++) {
      if (activePrefills[j].prefillEnd > item.start) {
        activePrefills[write++] = activePrefills[j]
      }
    }
    activePrefills.length = write
    for (let j = 0; j < activePrefills.length; j++) {
      concurrentPrefills[i] += 1
      concurrentPrefills[activePrefills[j].pos] += 1
    }
    activePrefills.push({ pos: i, prefillEnd: item.prefillEnd })
  }

  // 3. Sweep-line for inFlightAtStart + bounded scan for peakInFlight.
  let cursor = 0
  const scanPeak = timed.length <= 5000
  for (let i = 0; i < timed.length; i++) {
    const item = timed[i]
    while (cursor < events.length && events[cursor].t <= item.start) {
      cursor++
    }
    const atStart = cursor > 0 ? Math.max(1, activeAfter[cursor - 1]) : 1
    let peak = atStart
    if (scanPeak) {
      for (let k = cursor; k < events.length && events[k].t < item.end; k++) {
        if (activeAfter[k] > peak) peak = activeAfter[k]
      }
    }
    out.set(item.req, {
      inFlightAtStart: atStart,
      peakInFlight: peak,
      concurrentPrefills: concurrentPrefills[i],
      runOrder: i + 1,
      runTotal: timed.length,
    })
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
  options: { inputOnly: boolean; hasCachedTokens: boolean; parallel?: number | null },
): ChartSpec | undefined {
  const timed = requests.filter((r) => r.start_offset_s != null)
  if (timed.length < 2) return undefined
  const showConcurrency = (options.parallel ?? 1) > 1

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

  // Bucket metrics by the physical execution phase in which they occur:
  // - Prefill metrics (TTFT, Cache hit, New Prompt tok/s): bucketed at first-token
  //   time `start + TTFT` (or `start` when TTFT is absent / input-only).
  // - Decode metrics (Completion tok/s, TPOT P50): attributed across every bucket
  //   overlapped by the decode interval `[start + TTFT, completed_time]`, with
  //   completion tokens split proportionally by overlap duration so total tokens
  //   are conserved without zero dips or completion-bucket spikes.
  const bucketCompTokens = new Array<number>(bucketCount).fill(0)
  const bucketPrefills: PerfRequestMetrics[][] = Array.from({ length: bucketCount }, () => [])
  const bucketTpots: number[][] = Array.from({ length: bucketCount }, () => [])

  for (const iv of intervals) {
    const r = iv.req
    const ttftS = r.ttft_ms != null && r.ttft_ms > 0 ? r.ttft_ms / 1000 : 0
    const decodeStart = Math.min(iv.start + ttftS, iv.end)
    const decodeEnd = iv.end
    const decodeDur = decodeEnd - decodeStart

    const prefillIdx = Math.min(bucketCount - 1, Math.max(0, Math.floor(decodeStart / dt)))
    bucketPrefills[prefillIdx].push(r)

    const tokens = r.completion_tokens
    const hasTpot = r.tpot_ms != null && r.tpot_ms > 0
    if (decodeDur <= 1e-6) {
      const idx = Math.min(bucketCount - 1, Math.max(0, Math.floor(decodeEnd / dt)))
      if (tokens && tokens > 0) bucketCompTokens[idx] += tokens
      if (hasTpot) bucketTpots[idx].push(r.tpot_ms!)
      continue
    }

    const firstB = Math.min(bucketCount - 1, Math.max(0, Math.floor(decodeStart / dt)))
    const lastB = Math.min(bucketCount - 1, Math.max(0, Math.floor(decodeEnd / dt)))
    for (let b = firstB; b <= lastB; b++) {
      const b0 = b * dt
      const b1 = b === bucketCount - 1 ? Math.max((b + 1) * dt, decodeEnd) : (b + 1) * dt
      const overlap = Math.max(0, Math.min(decodeEnd, b1) - Math.max(decodeStart, b0))
      if (overlap > 0) {
        if (tokens && tokens > 0) bucketCompTokens[b] += tokens * (overlap / decodeDur)
        if (hasTpot) bucketTpots[b].push(r.tpot_ms!)
      }
    }
  }

  // Sweep-line events for O(n log n + B) peak in-flight concurrency per bucket.
  const events: Array<{ time: number; delta: number }> = []
  const bucketCompleted = new Array<number>(bucketCount).fill(0)
  for (const iv of intervals) {
    if (iv.end > iv.start) {
      events.push({ time: iv.start, delta: 1 }, { time: iv.end, delta: -1 })
    }
    if (iv.end >= 0) {
      let b = Math.floor(iv.end / dt)
      if (b === bucketCount && iv.end <= bucketCount * dt + 1e-6) b = bucketCount - 1
      if (b >= 0 && b < bucketCount) bucketCompleted[b]++
    }
  }
  events.sort((a, b) => a.time - b.time || a.delta - b.delta)

  const inflightPts: Array<[number, number | null]> = []
  const compTpsPts: Array<[number, number | null]> = []
  const newPromptTpsPts: Array<[number, number | null]> = []
  const ttftP50Pts: Array<[number, number | null]> = []
  const ttftP90Pts: Array<[number, number | null]> = []
  const tpotP50Pts: Array<[number, number | null]> = []
  const cacheHitPts: Array<[number, number | null]> = []
  const pointDetailsByX: Record<number, TooltipDetail[]> = {}

  let eIdx = 0
  let active = 0

  for (let b = 0; b < bucketCount; b++) {
    const t0 = b * dt
    const t1 = (b + 1) * dt
    const x = roundTime(t0 + dt / 2)

    // Advance all events at or before t0 so `active` equals exact overlap at t0.
    while (eIdx < events.length && events[eIdx].time <= t0) {
      active += events[eIdx].delta
      eIdx++
    }
    let peakActive = active
    // Evaluate at every distinct start timestamp in (t0, t1], grouping equal timestamps.
    while (eIdx < events.length && events[eIdx].time <= t1) {
      const ts = events[eIdx].time
      let hasStart = false
      while (eIdx < events.length && events[eIdx].time === ts) {
        if (events[eIdx].delta > 0) hasStart = true
        active += events[eIdx].delta
        eIdx++
      }
      if (hasStart && active > peakActive) peakActive = active
    }

    const prefills = bucketPrefills[b]
    const completedCount = bucketCompleted[b]

    let newPromptTokens = 0
    let reportedPrompt = 0
    let totalCached = 0
    let hasCachedInBucket = false
    const ttfts: number[] = []

    for (const r of prefills) {
      const uncached = r.cached_tokens != null ? Math.max(r.prompt_tokens - r.cached_tokens, 0) : r.prompt_tokens
      newPromptTokens += uncached
      if (r.cached_tokens != null) {
        reportedPrompt += r.prompt_tokens
        totalCached += r.cached_tokens
        hasCachedInBucket = true
      }
      if (r.ttft_ms != null) ttfts.push(r.ttft_ms)
    }

    const tpots = bucketTpots[b]

    inflightPts.push([x, peakActive])
    compTpsPts.push([x, dt > 0 ? bucketCompTokens[b] / dt : 0])
    newPromptTpsPts.push([x, dt > 0 ? newPromptTokens / dt : 0])
    ttftP50Pts.push([x, percentile(ttfts, 50)])
    ttftP90Pts.push([x, percentile(ttfts, 90)])
    tpotP50Pts.push([x, percentile(tpots, 50)])
    cacheHitPts.push([x, hasCachedInBucket && reportedPrompt > 0 ? (totalCached / reportedPrompt) * 100 : null])
    const details: TooltipDetail[] = [
      options.inputOnly
        ? `Window: ${roundTime(t0)}s – ${roundTime(t1)}s (${completedCount} completed)`
        : `Window: ${roundTime(t0)}s – ${roundTime(t1)}s (${prefills.length} prefills · ${completedCount} completed)`,
    ]
    if (!options.inputOnly && prefills.length === 0) {
      if (bucketCompTokens[b] > 0 || tpots.length > 0) {
        details.push('Decode-only window (no new prefills; TTFT & Cache hit N/A)')
      } else if (peakActive === 0) {
        details.push('Idle window (no active requests)')
      }
    }
    pointDetailsByX[x] = details
  }

  const panels: ChartSpec['panels'] = []
  if (showConcurrency) {
    panels.push({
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
    })
  } else if (!options.inputOnly) {
    panels.push({
      left: 'Completion (tok/s)',
      fromZero: true,
      weight: 1.2,
      series: [
        {
          name: 'Completion tok/s',
          kind: 'line',
          markers: false,
          color: CHART_COLORS.green,
          ...TOK_S,
          points: compTpsPts,
        },
      ],
    })
  }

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
    ttftP90.push([turn, percentile(ttfts, 90)])
    tpotP50.push([turn, percentile(tpots, 50)])
    tpotP90.push([turn, percentile(tpots, 90)])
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
