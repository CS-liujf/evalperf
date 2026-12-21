/**
 * Input-shape bucketed performance comparison between Baseline and Candidate runs.
 *
 * Groups successful requests by token-length ranges so length-dependent regressions
 * (e.g. long-context KV cache bandwidth degradation on TPOT, or large-chunk prefill
 * regressions on TTFT) are surfaced instead of diluted into global averages.
 */
import type { PerfRequestMetrics } from '../../api/generated/contracts'
import type { ChartSpec, Series } from '../../charts/spec'
import { computeVerdict, type DeltaVerdict } from './compareModel'
import { LARGE_MILLISECONDS, SECONDS, SMALL_MILLISECONDS } from './requestCharts'

export type BucketStat = 'p50' | 'mean' | 'p90'

export interface BucketDef {
  label: string
  min: number
  /** Exclusive upper bound (`Infinity` for the open-ended top bucket). */
  max: number
}

export interface InputShapeBucketRow {
  key: string
  label: string
  baselineCount: number
  candidateCount: number
  /** True when at least one side is present with very few samples (< 5). */
  lowSample: boolean
  baselineValue: number | null
  candidateValue: number | null
  baselineText: string
  candidateText: string
  absDelta: number | null
  absDeltaText: string
  pctDelta: number | null
  pctDeltaText: string
  verdict: DeltaVerdict
}

export interface InputShapeSection {
  id: 'context_tpot' | 'uncached_ttft' | 'prompt_latency'
  tocId: string
  title: string
  subtitle: string
  bucketHeader: string
  metricLabel: string
  unit: string
  rows: InputShapeBucketRow[]
  chartTitle: string
  chartSpec: ChartSpec
  helpMarkdown: string
  totalBaseline: number
  totalCandidate: number
}

export interface InputShapeCompareResult {
  sections: InputShapeSection[]
  excludedBaselineFailed: number
  excludedCandidateFailed: number
}

const BASELINE_COLORS = { light: '#0284c7', dark: '#38bdf8' }
const CANDIDATE_COLORS = { light: '#ea580c', dark: '#fb923c' }
const LOW_SAMPLE_THRESHOLD = 5
const MISSING = '—'

const CONTEXT_BUCKETS: BucketDef[] = [
  { label: '0–2K', min: 0, max: 2048 },
  { label: '2K–4K', min: 2048, max: 4096 },
  { label: '4K–8K', min: 4096, max: 8192 },
  { label: '8K–16K', min: 8192, max: 16384 },
  { label: '16K–32K', min: 16384, max: 32768 },
  { label: '32K–64K', min: 32768, max: 65536 },
  { label: '64K–128K', min: 65536, max: 131072 },
  { label: '128K+', min: 131072, max: Number.POSITIVE_INFINITY },
]

const PREFILL_BUCKETS: BucketDef[] = [
  { label: '0–256', min: 0, max: 256 },
  { label: '256–512', min: 256, max: 512 },
  { label: '512–1K', min: 512, max: 1024 },
  { label: '1K–2K', min: 1024, max: 2048 },
  { label: '2K–4K', min: 2048, max: 4096 },
  { label: '4K–8K', min: 4096, max: 8192 },
  { label: '8K–16K', min: 8192, max: 16384 },
  { label: '16K–32K', min: 16384, max: 32768 },
  { label: '32K+', min: 32768, max: Number.POSITIVE_INFINITY },
]

const STAT_LABEL: Record<BucketStat, string> = {
  p50: 'P50',
  mean: 'Mean',
  p90: 'P90',
}

const CONTEXT_TPOT_HELP_MD = `### 这张分桶对比用来看什么？

按单次请求结束时的总上下文长度（\`Context Length = prompt_tokens + completion_tokens\`）分桶，对比 Baseline 与 Candidate 在每个长度区间的 **TPOT（ms）**。

- **定位长上下文解码退化**：如果短区间（如 \`0–4K\`）持平或更快，而 \`16K–32K\` / \`32K–64K\` 开始显著变红，通常指向 KV Cache 带宽瓶颈、Attention Kernel 分档、分页块大小或并发显存换出问题。
- **统计口径**：自动过滤失败请求与单 token 响应（无 TPOT），右上角可切换 \`P50\` / \`Mean\` / \`P90\`；单桶样本数 \`< 5\` 时会标注 \`Low N\` 提示谨慎解读。`

const UNCACHED_TTFT_HELP_MD = `### 这张分桶对比用来看什么？

按单次请求实际需要新计算的提示词长度（\`Uncached Prompt = max(0, prompt_tokens - cached_tokens)\`；若未上报 \`cached_tokens\` 则按 \`prompt_tokens\` 计）分桶，对比 Baseline 与 Candidate 在每个区间的 **TTFT（ms）**。

- **定位 Prefill 分档退化**：可直观观察跨过 \`max-num-batched-tokens\`（如 \`4K\`）或不同 CUDA Graph capture 尺寸区间时，Prefill 算子是否出现分段跳变。
- **注意 Cache 差异**：若一侧开启 Prefix Caching 而另一侧关闭，两侧请求会自然落在不同桶中（例如开启侧大量落在 \`0–1K\`，关闭侧落在 \`4K–32K\`），可结合样本数列 \`N (Base / Cand)\` 一起解读。`

const PROMPT_LATENCY_HELP_MD = `### 这张分桶对比用来看什么？

针对仅输入型模型（Embedding / Rerank），按 \`Prompt Tokens\` 分桶对比 Baseline 与 Candidate 在不同输入长度区间的端到端 **Latency（s）**。`

function finite(v: number | null | undefined): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

function percentileOf(values: number[], q: number): number | null {
  if (!values.length) return null
  const sorted = [...values].sort((a, b) => a - b)
  if (sorted.length === 1) return sorted[0]
  const pos = (sorted.length - 1) * q
  const lo = Math.floor(pos)
  const hi = Math.ceil(pos)
  if (lo === hi) return sorted[lo]
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo)
}

function aggregate(values: number[], stat: BucketStat): number | null {
  if (!values.length) return null
  if (stat === 'mean') return values.reduce((a, b) => a + b, 0) / values.length
  return percentileOf(values, stat === 'p90' ? 0.9 : 0.5)
}

function fmtNum(val: number | null, digits: number, unit: string): string {
  if (val == null || !Number.isFinite(val)) return MISSING
  const formatted = val.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
  return unit ? `${formatted} ${unit}` : formatted
}

function fmtSignedNum(val: number | null, digits: number, unit: string): string {
  if (val == null || !Number.isFinite(val)) return MISSING
  const safe = Math.abs(val) < 10 ** -(digits + 2) ? 0 : val
  const sign = safe > 0 ? '+' : safe < 0 ? '-' : ''
  const abs = Math.abs(safe).toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
  return unit ? `${sign}${abs} ${unit}` : `${sign}${abs}`
}

function fmtSignedPct(val: number | null): string {
  if (val == null || !Number.isFinite(val)) return MISSING
  const safe = Math.abs(val) < 0.005 ? 0 : val
  const sign = safe > 0 ? '+' : safe < 0 ? '-' : ''
  return `${sign}${Math.abs(safe).toFixed(1)}%`
}

function findBucketIdx(value: number, defs: BucketDef[]): number {
  for (let i = 0; i < defs.length; i++) {
    if (value >= defs[i].min && value < defs[i].max) return i
  }
  return defs.length - 1
}

function bucketize(
  requests: PerfRequestMetrics[],
  defs: BucketDef[],
  pickX: (r: PerfRequestMetrics) => number | null,
  pickY: (r: PerfRequestMetrics) => number | null,
): { buckets: number[][]; total: number } {
  const buckets = defs.map(() => [] as number[])
  let total = 0
  for (const r of requests) {
    if (!r.success) continue
    const x = pickX(r)
    const y = pickY(r)
    if (x == null || x < 0 || y == null) continue
    buckets[findBucketIdx(x, defs)].push(y)
    total += 1
  }
  return { buckets, total }
}

function buildSection(params: {
  id: InputShapeSection['id']
  tocId: string
  title: string
  subtitle: string
  bucketHeader: string
  metricLabel: string
  yAxisLabel: string
  unit: string
  digits: number
  seriesFmt: Partial<Series>
  defs: BucketDef[]
  stat: BucketStat
  baselineRequests: PerfRequestMetrics[]
  candidateRequests: PerfRequestMetrics[]
  pickX: (r: PerfRequestMetrics) => number | null
  pickY: (r: PerfRequestMetrics) => number | null
  helpMarkdown: string
  baselineName: string
  candidateName: string
}): InputShapeSection | null {
  const bRes = bucketize(params.baselineRequests, params.defs, params.pickX, params.pickY)
  const cRes = bucketize(params.candidateRequests, params.defs, params.pickX, params.pickY)
  if (bRes.total === 0 && cRes.total === 0) return null

  const rows: InputShapeBucketRow[] = []
  params.defs.forEach((def, idx) => {
    const bVals = bRes.buckets[idx]
    const cVals = cRes.buckets[idx]
    if (!bVals.length && !cVals.length) return

    const bVal = aggregate(bVals, params.stat)
    const cVal = aggregate(cVals, params.stat)
    const absDelta = bVal != null && cVal != null ? cVal - bVal : null
    const pctDelta =
      bVal != null && cVal != null && Math.abs(bVal) > 1e-12 ? ((cVal - bVal) / Math.abs(bVal)) * 100 : null
    const verdict = computeVerdict(bVal, cVal, 'lower_is_better')
    const lowSample =
      (bVals.length > 0 && bVals.length < LOW_SAMPLE_THRESHOLD) ||
      (cVals.length > 0 && cVals.length < LOW_SAMPLE_THRESHOLD)

    rows.push({
      key: def.label,
      label: def.label,
      baselineCount: bVals.length,
      candidateCount: cVals.length,
      lowSample,
      baselineValue: bVal,
      candidateValue: cVal,
      baselineText: fmtNum(bVal, params.digits, params.unit),
      candidateText: fmtNum(cVal, params.digits, params.unit),
      absDelta,
      absDeltaText: fmtSignedNum(absDelta, params.digits, params.unit),
      pctDelta,
      pctDeltaText: fmtSignedPct(pctDelta),
      verdict,
    })
  })

  if (!rows.length) return null

  const ticks = rows.map((r) => r.label)
  const bPoints = rows.map((r): [string, number | null] => [r.label, r.baselineValue])
  const cPoints = rows.map((r): [string, number | null] => [r.label, r.candidateValue])
  const hasB = bPoints.some(([, v]) => v !== null)
  const hasC = cPoints.some(([, v]) => v !== null)

  const series: Series[] = []
  if (hasB) {
    series.push({
      name: params.baselineName,
      kind: 'line',
      color: BASELINE_COLORS.light,
      themeColors: BASELINE_COLORS,
      ...params.seriesFmt,
      points: bPoints,
    })
  }
  if (hasC) {
    series.push({
      name: params.candidateName,
      kind: 'line',
      color: CANDIDATE_COLORS.light,
      themeColors: CANDIDATE_COLORS,
      ...params.seriesFmt,
      points: cPoints,
    })
  }

  const pointDetails = rows.map((r) => {
    const lines = [`Samples: Baseline N=${r.baselineCount}, Candidate N=${r.candidateCount}`]
    if (r.pctDeltaText !== MISSING) {
      lines.push(`Delta: ${r.absDeltaText} (${r.pctDeltaText})`)
    }
    return lines
  })

  const statTag = STAT_LABEL[params.stat]
  return {
    id: params.id,
    tocId: params.tocId,
    title: params.title,
    subtitle: params.subtitle,
    bucketHeader: params.bucketHeader,
    metricLabel: `${params.metricLabel} (${statTag})`,
    unit: params.unit,
    rows,
    chartTitle: `${params.title} (${statTag})`,
    chartSpec: {
      x: { label: params.bucketHeader, ticks, pointDetails },
      panels: [{ left: params.yAxisLabel, fromZero: true, series }],
    },
    helpMarkdown: params.helpMarkdown,
    totalBaseline: bRes.total,
    totalCandidate: cRes.total,
  }
}

export function buildInputShapeComparison(
  baselineRequests: PerfRequestMetrics[],
  candidateRequests: PerfRequestMetrics[],
  options: {
    inputOnly: boolean
    hasCachedTokens: boolean
    stat: BucketStat
    baselineName?: string
    candidateName?: string
  },
): InputShapeCompareResult {
  const bName = options.baselineName ?? 'Baseline'
  const cName = options.candidateName ?? 'Candidate'
  const excludedBaselineFailed = baselineRequests.filter((r) => !r.success).length
  const excludedCandidateFailed = candidateRequests.filter((r) => !r.success).length

  const sections: InputShapeSection[] = []

  if (options.inputOnly) {
    const lat = buildSection({
      id: 'prompt_latency',
      tocId: 'toc-is-latency',
      title: 'Latency by Prompt Length',
      subtitle: 'Bucketed by prompt_tokens across successful requests.',
      bucketHeader: 'Prompt Length (tokens)',
      metricLabel: 'Latency',
      yAxisLabel: 'Latency (s)',
      unit: 's',
      digits: 3,
      seriesFmt: SECONDS,
      defs: CONTEXT_BUCKETS,
      stat: options.stat,
      baselineRequests,
      candidateRequests,
      pickX: (r) => finite(r.prompt_tokens),
      pickY: (r) => finite(r.latency_s),
      helpMarkdown: PROMPT_LATENCY_HELP_MD,
      baselineName: bName,
      candidateName: cName,
    })
    if (lat) sections.push(lat)
    return { sections, excludedBaselineFailed, excludedCandidateFailed }
  }

  const tpot = buildSection({
    id: 'context_tpot',
    tocId: 'toc-is-tpot',
    title: 'TPOT by Context Length',
    subtitle:
      'Bucketed by Context Length (prompt_tokens + completion_tokens). Measures decode scaling as KV cache grows.',
    bucketHeader: 'Context Length (tokens)',
    metricLabel: 'TPOT',
    yAxisLabel: 'TPOT (ms)',
    unit: 'ms',
    digits: 1,
    seriesFmt: SMALL_MILLISECONDS,
    defs: CONTEXT_BUCKETS,
    stat: options.stat,
    baselineRequests,
    candidateRequests,
    pickX: (r) => {
      const p = finite(r.prompt_tokens)
      const c = finite(r.completion_tokens)
      return p != null && c != null ? p + c : null
    },
    pickY: (r) => finite(r.tpot_ms),
    helpMarkdown: CONTEXT_TPOT_HELP_MD,
    baselineName: bName,
    candidateName: cName,
  })
  if (tpot) sections.push(tpot)

  const bHasCache = baselineRequests.some((r) => r.cached_tokens != null)
  const cHasCache = candidateRequests.some((r) => r.cached_tokens != null)
  const useUncached = options.hasCachedTokens || bHasCache || cHasCache
  const mixedCacheNote =
    bHasCache !== cHasCache
      ? ' Note: only one side reported cached_tokens; the other side counts full prompt_tokens as uncached.'
      : ''

  const ttft = buildSection({
    id: 'uncached_ttft',
    tocId: 'toc-is-ttft',
    title: useUncached ? 'TTFT by Uncached Prompt' : 'TTFT by Prompt Length',
    subtitle: useUncached
      ? `Bucketed by newly computed prompt tokens (prompt_tokens − cached_tokens).${mixedCacheNote}`
      : 'Bucketed by prompt_tokens across successful requests.',
    bucketHeader: useUncached ? 'Uncached Prompt (tokens)' : 'Prompt Length (tokens)',
    metricLabel: 'TTFT',
    yAxisLabel: 'TTFT (ms)',
    unit: 'ms',
    digits: 0,
    seriesFmt: LARGE_MILLISECONDS,
    defs: PREFILL_BUCKETS,
    stat: options.stat,
    baselineRequests,
    candidateRequests,
    pickX: (r) => {
      const p = finite(r.prompt_tokens)
      if (p == null) return null
      if (!useUncached) return p
      const cached = finite(r.cached_tokens) ?? 0
      return Math.max(0, p - cached)
    },
    pickY: (r) => finite(r.ttft_ms),
    helpMarkdown: UNCACHED_TTFT_HELP_MD,
    baselineName: bName,
    candidateName: cName,
  })
  if (ttft) sections.push(ttft)

  return { sections, excludedBaselineFailed, excludedCandidateFailed }
}
