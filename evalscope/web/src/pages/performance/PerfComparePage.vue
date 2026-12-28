<script lang="ts" setup>
import { OpenOutline, SwapHorizontalOutline } from '@vicons/ionicons-v5'
import type { DataTableColumns } from 'naive-ui'
import {
  NAlert,
  NButton,
  NCard,
  NCollapse,
  NCollapseItem,
  NDataTable,
  NEmpty,
  NFlex,
  NIcon,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NSpin,
  NStatistic,
  NSwitch,
  NTabPane,
  NTabs,
  NTag,
  NTooltip,
} from 'naive-ui'
import { computed, h, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api/client'
import type {
  PerfAiJudgeResponse,
  PerfDetailResponse,
  PerfInlineAccuracyResponse,
  PerfRequestMetricsResponse,
  PerfRunItem,
  PerfRunsListResponse,
} from '../../api/generated/contracts'
import { buildQueryKey, useCachedQuery } from '../../api/useCachedQuery'
import ChartCard from '../../charts/ChartCard.vue'
import type { ChartSpec } from '../../charts/spec'
import FloatingToc, { type TocSection, type TocSubItem } from '../../components/FloatingToc.vue'
import { buildPercentileCompareCharts, buildSweepCompareCharts } from '../../domain/perf/compareCharts'
import {
  buildConfigDiff,
  buildCrossRunSummaryTable,
  buildInlineAccuracyDeltas,
  buildSummaryDeltas,
  type ConfigDiffRow,
  type CrossRunSummaryRow,
  type DeltaVerdict,
  evaluateCompareAlerts,
  formatReportCreatedAt,
  isInputOnlyDetail,
  type MatchedRunPair,
  type MetricDeltaRow,
  matchRunPairs,
  matchTraces,
  reportDisplayName,
  reportSubtitle,
} from '../../domain/perf/compareModel'
import { dark, rootPath } from '../../state'
import InputShapeCompareCard from './InputShapeCompareCard.vue'
import MatchedTracesCompareCard from './MatchedTracesCompareCard.vue'

interface LoadedReport {
  path: string
  detail: PerfDetailResponse
  runs: PerfRunItem[]
}

const route = useRoute()
const router = useRouter()

const root = computed(() => (typeof route.query.root_path === 'string' ? route.query.root_path : rootPath.value))
const reportPaths = computed<string[]>(() => {
  const raw = typeof route.query.paths === 'string' ? route.query.paths : ''
  return raw
    .split(';')
    .map((p) => p.trim())
    .filter(Boolean)
    .slice(0, 2)
})
const baselineQuery = computed(() => (typeof route.query.baseline === 'string' ? route.query.baseline.trim() : ''))

const loading = ref(false)
const loadError = ref('')
const loadedReports = ref<LoadedReport[]>([])
const baselinePath = ref('')
const compareTab = ref<'overview' | 'runs'>('overview')
const selectedPairKey = ref('')
const showDiffOnly = ref(true)
const deltaExpanded = ref<string[]>(['delta_core', 'delta_inline'])
const scalingExpanded = ref<string[]>(['charts_sweep_latency', 'charts_sweep_throughput'])
const percentileExpanded = ref<string[]>(['pct_time', 'pct_throughput', 'pct_tokens'])
const inputShapeCardRef = ref<{ expandSection: (name: string) => void } | null>(null)
const matchedTracesCardRef = ref<{ expandSection: (name: string) => void } | null>(null)

let loadController: AbortController | undefined

function ensureExpanded(list: typeof deltaExpanded, name: string): void {
  if (!list.value.includes(name)) {
    list.value = [...list.value, name]
  }
}

async function loadReports(): Promise<void> {
  loadController?.abort()
  const paths = reportPaths.value
  loadedReports.value = []
  loadError.value = ''
  if (paths.length < 2) {
    loading.value = false
    return
  }

  const controller = new AbortController()
  loadController = controller
  loading.value = true
  try {
    const settled = await Promise.allSettled(
      paths.map(async (relPath): Promise<LoadedReport> => {
        const [detail, runsRes] = await Promise.all([
          api<PerfDetailResponse>('/api/v1/perf/detail', { root_path: root.value, path: relPath }, controller.signal),
          api<PerfRunsListResponse>('/api/v1/perf/runs', { root_path: root.value, path: relPath }, controller.signal),
        ])
        return { path: relPath, detail, runs: runsRes.runs }
      }),
    )
    if (controller.signal.aborted) return

    const ok: LoadedReport[] = []
    const failures: string[] = []
    settled.forEach((result, i) => {
      if (result.status === 'fulfilled') ok.push(result.value)
      else
        failures.push(`${paths[i]}: ${result.reason instanceof Error ? result.reason.message : String(result.reason)}`)
    })
    if (failures.length) {
      loadError.value = `Failed to load report(s): ${failures.join(' | ')}`
    }
    loadedReports.value = ok

    if (ok.length === 2) {
      const explicit = baselineQuery.value
      if (explicit && ok.some((r) => r.path === explicit)) {
        baselinePath.value = explicit
      } else {
        // Default the older report as Baseline (consistent with original EvalScope).
        const [first, second] = ok
        const firstOlder = (first.detail.generated_at || '').localeCompare(second.detail.generated_at || '') <= 0
        baselinePath.value = firstOlder ? first.path : second.path
      }
      compareTab.value = 'overview'
      selectedPairKey.value = ''
    }
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}

const loadKey = computed(() => `${root.value}\0${reportPaths.value.join(';')}`)

watch(
  loadKey,
  () => {
    void loadReports()
  },
  { immediate: true },
)

const baselineReport = computed<LoadedReport | undefined>(() => {
  if (loadedReports.value.length < 2) return undefined
  return loadedReports.value.find((r) => r.path === baselinePath.value) ?? loadedReports.value[0]
})

const candidateReport = computed<LoadedReport | undefined>(() => {
  if (loadedReports.value.length < 2 || !baselineReport.value) return undefined
  return loadedReports.value.find((r) => r.path !== baselineReport.value!.path) ?? loadedReports.value[1]
})

const isMultiRun = computed(
  () => (baselineReport.value?.runs.length ?? 0) > 1 || (candidateReport.value?.runs.length ?? 0) > 1,
)

const runPairing = computed(() => matchRunPairs(baselineReport.value?.runs ?? [], candidateReport.value?.runs ?? []))

const activePair = computed<MatchedRunPair | undefined>(() => {
  const pairs = runPairing.value.pairs
  if (!pairs.length) return undefined
  return pairs.find((p) => p.key === selectedPairKey.value) ?? pairs[0]
})

watch(
  () => runPairing.value.pairs,
  (pairs) => {
    if (!pairs.length) {
      selectedPairKey.value = ''
    } else if (!pairs.some((p) => p.key === selectedPairKey.value)) {
      selectedPairKey.value = pairs[0].key
    }
  },
  { immediate: true },
)

const baselineRunIdx = computed(() => activePair.value?.baselineIdx ?? 0)
const candidateRunIdx = computed(() => activePair.value?.candidateIdx ?? 0)

const baselineRun = computed<PerfRunItem | undefined>(() =>
  activePair.value ? baselineReport.value?.runs[activePair.value.baselineIdx] : undefined,
)
const candidateRun = computed<PerfRunItem | undefined>(() =>
  activePair.value ? candidateReport.value?.runs[activePair.value.candidateIdx] : undefined,
)

const matchedRunOptions = computed(() =>
  runPairing.value.pairs.map((pair) => ({
    label: pair.label,
    badge: pair.badge,
    value: pair.key,
  })),
)

function formatRateStat(rate: number | null | undefined): string {
  return rate == null || rate === -1 ? 'Closed loop' : `${rate} req/s`
}

function swapSides(): void {
  if (!baselineReport.value || !candidateReport.value) return
  const nextBaseline = candidateReport.value.path
  baselinePath.value = nextBaseline
  void router.replace({
    path: '/perf-compare',
    query: { ...route.query, baseline: nextBaseline },
  })
}

// Optional run-level enrichments (request metrics/traces + inline accuracy), cached via useCachedQuery.
const baselineMetricsQuery = useCachedQuery<PerfRequestMetricsResponse>(
  () =>
    baselineReport.value && baselineRun.value?.has_requests
      ? buildQueryKey('/api/v1/perf/request-metrics', {
          root_path: root.value,
          path: baselineReport.value.path,
          run: baselineRun.value.dir_name,
        })
      : null,
  (signal) =>
    api<PerfRequestMetricsResponse>(
      '/api/v1/perf/request-metrics',
      { root_path: root.value, path: baselineReport.value!.path, run: baselineRun.value!.dir_name },
      signal,
    ),
  { keepPreviousData: true },
)

const candidateMetricsQuery = useCachedQuery<PerfRequestMetricsResponse>(
  () =>
    candidateReport.value && candidateRun.value?.has_requests
      ? buildQueryKey('/api/v1/perf/request-metrics', {
          root_path: root.value,
          path: candidateReport.value.path,
          run: candidateRun.value.dir_name,
        })
      : null,
  (signal) =>
    api<PerfRequestMetricsResponse>(
      '/api/v1/perf/request-metrics',
      { root_path: root.value, path: candidateReport.value!.path, run: candidateRun.value!.dir_name },
      signal,
    ),
  { keepPreviousData: true },
)

const baselineInlineQuery = useCachedQuery<PerfInlineAccuracyResponse>(
  () =>
    baselineReport.value && baselineRun.value?.has_inline_accuracy
      ? buildQueryKey('/api/v1/perf/inline-accuracy', {
          root_path: root.value,
          path: baselineReport.value.path,
          run: baselineRun.value.dir_name,
        })
      : null,
  (signal) =>
    api<PerfInlineAccuracyResponse>(
      '/api/v1/perf/inline-accuracy',
      { root_path: root.value, path: baselineReport.value!.path, run: baselineRun.value!.dir_name },
      signal,
    ),
  { keepPreviousData: true },
)

const candidateInlineQuery = useCachedQuery<PerfInlineAccuracyResponse>(
  () =>
    candidateReport.value && candidateRun.value?.has_inline_accuracy
      ? buildQueryKey('/api/v1/perf/inline-accuracy', {
          root_path: root.value,
          path: candidateReport.value.path,
          run: candidateRun.value.dir_name,
        })
      : null,
  (signal) =>
    api<PerfInlineAccuracyResponse>(
      '/api/v1/perf/inline-accuracy',
      { root_path: root.value, path: candidateReport.value!.path, run: candidateRun.value!.dir_name },
      signal,
    ),
  { keepPreviousData: true },
)

const baselineAiJudgeQuery = useCachedQuery<PerfAiJudgeResponse>(
  () =>
    baselineReport.value && baselineRun.value?.has_inline_accuracy
      ? buildQueryKey('/api/v1/perf/ai-judge', {
          root_path: root.value,
          path: baselineReport.value.path,
          run: baselineRun.value.dir_name,
        })
      : null,
  (signal) =>
    api<PerfAiJudgeResponse>(
      '/api/v1/perf/ai-judge',
      { root_path: root.value, path: baselineReport.value!.path, run: baselineRun.value!.dir_name },
      signal,
    ),
  { keepPreviousData: true },
)

const candidateAiJudgeQuery = useCachedQuery<PerfAiJudgeResponse>(
  () =>
    candidateReport.value && candidateRun.value?.has_inline_accuracy
      ? buildQueryKey('/api/v1/perf/ai-judge', {
          root_path: root.value,
          path: candidateReport.value.path,
          run: candidateRun.value.dir_name,
        })
      : null,
  (signal) =>
    api<PerfAiJudgeResponse>(
      '/api/v1/perf/ai-judge',
      { root_path: root.value, path: candidateReport.value!.path, run: candidateRun.value!.dir_name },
      signal,
    ),
  { keepPreviousData: true },
)

const BASELINE_SERIES_NAME = 'Baseline'
const CANDIDATE_SERIES_NAME = 'Candidate'

const alerts = computed(() => {
  if (!baselineReport.value || !candidateReport.value) return null
  return evaluateCompareAlerts(
    baselineReport.value.detail,
    candidateReport.value.detail,
    baselineRun.value,
    candidateRun.value,
  )
})

const hasInlineAccuracyReport = computed(() =>
  Boolean(baselineRun.value?.has_inline_accuracy || candidateRun.value?.has_inline_accuracy),
)

const coreDeltas = computed<MetricDeltaRow[]>(() => {
  if (!baselineReport.value || !candidateReport.value || !activePair.value) return []
  const rows = buildSummaryDeltas(
    baselineReport.value.detail,
    candidateReport.value.detail,
    activePair.value.baselineIdx,
    activePair.value.candidateIdx,
  )
  return hasInlineAccuracyReport.value ? rows.filter((r) => r.key !== 'core:inline_accuracy') : rows
})

const inlineDeltas = computed<MetricDeltaRow[]>(() =>
  buildInlineAccuracyDeltas(baselineInlineQuery.data.value, candidateInlineQuery.data.value),
)

const matchedTraces = computed(() =>
  matchTraces(
    baselineMetricsQuery.data.value?.traces,
    candidateMetricsQuery.data.value?.traces,
    baselineInlineQuery.data.value,
    candidateInlineQuery.data.value,
  ),
)

const hasMatchedTraces = computed(() => matchedTraces.value.rows.length > 0 && !alerts.value?.modeConflict)

const compareHasCachedTokens = computed(
  () =>
    Boolean(baselineMetricsQuery.data.value?.has_cached_tokens) ||
    Boolean(candidateMetricsQuery.data.value?.has_cached_tokens),
)

const compareInputOnly = computed(() => (baselineReport.value ? isInputOnlyDetail(baselineReport.value.detail) : false))

const inputShapeMetricsPending = computed(() => {
  const bPending = Boolean(
    baselineRun.value?.has_requests && !baselineMetricsQuery.data.value && baselineMetricsQuery.fetching.value,
  )
  const cPending = Boolean(
    candidateRun.value?.has_requests && !candidateMetricsQuery.data.value && candidateMetricsQuery.fetching.value,
  )
  return bPending || cPending
})

const inputShapeTocChildren = computed<TocSubItem[]>(() => {
  if (alerts.value?.modeConflict || inputShapeMetricsPending.value) return []
  const bReqs = baselineMetricsQuery.data.value?.requests ?? []
  const cReqs = candidateMetricsQuery.data.value?.requests ?? []
  const all = [...bReqs, ...cReqs]
  if (!all.length) return []
  if (compareInputOnly.value) {
    return all.some((r) => r.success && r.latency_s != null)
      ? [
          {
            id: 'toc-is-latency',
            label: 'Latency by Prompt Length',
            ensureExpanded: () => inputShapeCardRef.value?.expandSection('prompt_latency'),
          },
        ]
      : []
  }
  const items: TocSubItem[] = []
  if (all.some((r) => r.success && r.tpot_ms != null)) {
    items.push({
      id: 'toc-is-tpot',
      label: 'TPOT by Context Length',
      ensureExpanded: () => inputShapeCardRef.value?.expandSection('context_tpot'),
    })
  }
  if (all.some((r) => r.success && r.ttft_ms != null)) {
    const useUncached = compareHasCachedTokens.value || all.some((r) => r.cached_tokens != null)
    items.push({
      id: 'toc-is-ttft',
      label: useUncached ? 'TTFT by Uncached Prompt' : 'TTFT by Prompt Length',
      ensureExpanded: () => inputShapeCardRef.value?.expandSection('uncached_ttft'),
    })
  }
  return items
})

const hasInputShapeScaling = computed(() => inputShapeTocChildren.value.length > 0)

const configDiffRows = computed<ConfigDiffRow[]>(() => {
  if (!baselineReport.value || !candidateReport.value) return []
  return buildConfigDiff(baselineReport.value.detail, candidateReport.value.detail)
})

const visibleConfigRows = computed<ConfigDiffRow[]>(() =>
  showDiffOnly.value ? configDiffRows.value.filter((row) => row.differs) : configDiffRows.value,
)

const diffCount = computed(() => configDiffRows.value.filter((row) => row.differs).length)

const crossRunSummary = computed(() => {
  if (!baselineReport.value || !candidateReport.value || !isMultiRun.value) {
    return { columns: [], rows: [] as CrossRunSummaryRow[] }
  }
  return buildCrossRunSummaryTable(
    baselineReport.value.detail,
    candidateReport.value.detail,
    baselineReport.value.runs,
    candidateReport.value.runs,
    runPairing.value.pairs,
  )
})

const crossRunColumns = computed<DataTableColumns<CrossRunSummaryRow>>(() => [
  {
    key: 'runBadge',
    title: 'Run',
    width: 128,
    render: (row) =>
      h('div', { class: 'cross-run-label' }, [
        h('span', { class: 'metric-name' }, row.runBadge),
        ...(row.requestsText ? [h('span', { class: 'muted cross-run-sub' }, row.requestsText)] : []),
      ]),
  },
  ...crossRunSummary.value.columns.map((col) => ({
    key: col.key,
    title: col.label,
    minWidth: 132,
    align: 'right' as const,
    render: (row: CrossRunSummaryRow) => {
      const cell = row.cells[col.key]
      if (!cell) return '—'
      const deltaClass =
        cell.verdict === 'improvement' ? 'delta-good' : cell.verdict === 'regression' ? 'delta-bad' : 'delta-neutral'
      return h('div', { class: 'cross-run-cell tabular' }, [
        h('span', { class: 'cross-run-vals' }, `${cell.baselineText} → ${cell.candidateText}`),
        h('span', { class: ['cross-run-pct', deltaClass] }, cell.pctDeltaText),
      ])
    },
  })),
])

const crossRunRowProps = (row: CrossRunSummaryRow) => ({
  style: 'cursor: pointer;',
  onClick: () => {
    selectedPairKey.value = row.pairKey
    compareTab.value = 'runs'
  },
})

const sweepCharts = computed(() => {
  if (!baselineReport.value || !candidateReport.value) return { latency: [], throughput: [] }
  return buildSweepCompareCharts(
    baselineReport.value.detail,
    candidateReport.value.detail,
    BASELINE_SERIES_NAME,
    CANDIDATE_SERIES_NAME,
  )
})

const hasSweepCharts = computed(() => sweepCharts.value.latency.length > 0 || sweepCharts.value.throughput.length > 0)

const percentileCharts = computed(() => {
  if (!baselineReport.value || !candidateReport.value || !activePair.value || alerts.value?.modeConflict) {
    return { time: [], throughput: [], tokens: [] }
  }
  const inputOnly = isInputOnlyDetail(baselineReport.value.detail)
  return buildPercentileCompareCharts(
    baselineRun.value,
    candidateRun.value,
    inputOnly,
    BASELINE_SERIES_NAME,
    CANDIDATE_SERIES_NAME,
  )
})

const hasPercentileCharts = computed(
  () =>
    percentileCharts.value.time.length > 0 ||
    percentileCharts.value.throughput.length > 0 ||
    percentileCharts.value.tokens.length > 0,
)

function specToTable(spec?: ChartSpec): { columns: string[]; rows: Record<string, unknown>[] } {
  if (!spec?.panels.length) return { columns: [], rows: [] }
  const series = spec.panels.flatMap((p) => p.series.filter((s) => !s.tooltipOnly))
  if (!series.length) return { columns: [], rows: [] }
  const xHeader = spec.x.label || 'X'
  const columns = [xHeader, ...series.map((s) => s.name)]
  const ticks = spec.x.ticks ?? series[0].points.map(([x]) => x)
  const rows = ticks.map((tick, idx) => {
    const row: Record<string, unknown> = { [xHeader]: tick }
    for (const s of series) {
      row[s.name] = s.points[idx]?.[1] ?? null
    }
    return row
  })
  return { columns, rows }
}

const VERDICT_META: Record<DeltaVerdict, { label: string; type: 'success' | 'error' | 'default' | 'warning' }> = {
  improvement: { label: 'Improvement', type: 'success' },
  regression: { label: 'Regression', type: 'error' },
  neutral: { label: 'Neutral', type: 'default' },
  incomputable: { label: 'N/A', type: 'warning' },
}

const deltaColumns = computed<DataTableColumns<MetricDeltaRow>>(() => [
  {
    key: 'label',
    title: 'Metric',
    minWidth: 195,
    render: (row) => {
      const content = h('span', { class: row.deEmphasized ? 'metric-muted' : 'metric-name' }, row.label)
      if (!row.deEmphasized) return content
      return h(
        NTooltip,
        { trigger: 'hover' },
        {
          trigger: () =>
            h(NFlex, { align: 'center', size: 6, inline: true }, () => [
              content,
              h(NTag, { size: 'tiny', type: 'warning', bordered: false }, () => 'Low N'),
            ]),
          default: () =>
            `Low sample size (Baseline N=${row.sampleCounts.baseline ?? '—'}, Candidate N=${row.sampleCounts.candidate ?? '—'}). Tail percentiles may be noisy.`,
        },
      )
    },
  },
  {
    key: 'baselineText',
    title: 'Baseline',
    minWidth: 120,
    align: 'right',
    render: (row) => h('span', { class: ['tabular', row.deEmphasized && 'metric-muted'] }, row.baselineText),
  },
  {
    key: 'candidateText',
    title: 'Candidate',
    minWidth: 120,
    align: 'right',
    render: (row) => h('span', { class: ['tabular', row.deEmphasized && 'metric-muted'] }, row.candidateText),
  },
  {
    key: 'absDeltaText',
    title: 'Δ (Abs)',
    minWidth: 120,
    align: 'right',
    render: (row) => h('span', { class: ['tabular', row.deEmphasized && 'metric-muted'] }, row.absDeltaText),
  },
  {
    key: 'pctDeltaText',
    title: 'Δ (%)',
    minWidth: 110,
    align: 'right',
    render: (row) => {
      const cls =
        row.verdict === 'improvement' ? 'delta-good' : row.verdict === 'regression' ? 'delta-bad' : 'delta-neutral'
      return h('span', { class: ['tabular', cls, row.deEmphasized && 'metric-muted'] }, row.pctDeltaText)
    },
  },
  {
    key: 'verdict',
    title: 'Verdict',
    width: 126,
    align: 'right',
    render: (row) => {
      const meta = VERDICT_META[row.verdict]
      return h(
        NTag,
        { size: 'small', type: meta.type, bordered: false, class: row.deEmphasized ? 'tag-muted' : undefined },
        () => meta.label,
      )
    },
  },
])

const configColumns: DataTableColumns<ConfigDiffRow> = [
  { key: 'key', title: 'Configuration Key', width: 220 },
  { key: 'baseline', title: 'Baseline', minWidth: 220, ellipsis: { tooltip: true } },
  { key: 'candidate', title: 'Candidate', minWidth: 220, ellipsis: { tooltip: true } },
]

const configRowProps = (row: ConfigDiffRow) => ({
  class: row.differs ? 'config-diff-row' : undefined,
})

function csvCell(value: unknown): string {
  const s = String(value ?? '')
  return /[",\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s
}

function exportDeltasCsv(): void {
  const allRows = [...coreDeltas.value, ...inlineDeltas.value]
  if (!allRows.length) return
  const header = ['Group', 'Metric', 'Baseline', 'Candidate', 'Delta (Abs)', 'Delta (%)', 'Verdict']
  const lines = [
    header.map(csvCell).join(','),
    ...allRows.map((row) =>
      [row.group, row.label, row.baselineText, row.candidateText, row.absDeltaText, row.pctDeltaText, row.verdict]
        .map(csvCell)
        .join(','),
    ),
  ]
  const blob = new Blob([`${lines.join('\n')}\n`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = 'perf_compare_deltas.csv'
  link.click()
  URL.revokeObjectURL(url)
}

function openSingleReport(relPath: string): void {
  const resolved = router.resolve({ path: '/perf-report', query: { path: relPath, root_path: root.value } })
  window.open(resolved.href, '_blank', 'noopener')
}

function back(): void {
  void router.push({ path: '/performance', query: { root_path: root.value } })
}

const tocSections = computed<TocSection[]>(() => {
  if (!baselineReport.value || !candidateReport.value) return []
  const sections: TocSection[] = [
    { id: 'toc-compare-header', label: 'Comparison Overview' },
    {
      id: 'toc-compare-config',
      label: 'Configuration Diff',
      badge: diffCount.value ? `${diffCount.value} diff` : 'Same',
    },
  ]

  const showScaling = isMultiRun.value && compareTab.value === 'overview'
  const showRunDetails = !isMultiRun.value || compareTab.value === 'runs'

  if (showScaling) {
    sections.push({
      id: 'toc-compare-cross-run',
      label: 'Cross-Run Summary',
      badge: runPairing.value.pairs.length ? `${runPairing.value.pairs.length} runs` : undefined,
    })
  }

  if (showScaling && hasSweepCharts.value) {
    const scalingChildren: TocSubItem[] = []
    if (sweepCharts.value.latency.length) {
      scalingChildren.push({
        id: 'toc-charts-sweep-lat',
        label: 'Latency',
        ensureExpanded: () => ensureExpanded(scalingExpanded, 'charts_sweep_latency'),
      })
    }
    if (sweepCharts.value.throughput.length) {
      scalingChildren.push({
        id: 'toc-charts-sweep-tps',
        label: 'Throughput',
        ensureExpanded: () => ensureExpanded(scalingExpanded, 'charts_sweep_throughput'),
      })
    }
    sections.push({
      id: 'toc-compare-scaling',
      label: 'Concurrency Scaling',
      badge: 'All runs',
      children: scalingChildren,
    })
  }

  if (showRunDetails && activePair.value) {
    const deltaChildren: TocSubItem[] = [
      {
        id: 'toc-delta-core',
        label: 'Core Performance',
        ensureExpanded: () => ensureExpanded(deltaExpanded, 'delta_core'),
      },
    ]
    if (inlineDeltas.value.length) {
      deltaChildren.push({
        id: 'toc-delta-inline',
        label: 'Inline Accuracy',
        ensureExpanded: () => ensureExpanded(deltaExpanded, 'delta_inline'),
      })
    }
    sections.push({ id: 'toc-compare-deltas', label: 'Key Metrics Delta', children: deltaChildren })

    if (hasPercentileCharts.value) {
      const pctChildren: TocSubItem[] = []
      if (percentileCharts.value.time.length) {
        pctChildren.push({
          id: 'toc-pct-time',
          label: 'Time',
          ensureExpanded: () => ensureExpanded(percentileExpanded, 'pct_time'),
        })
      }
      if (percentileCharts.value.throughput.length) {
        pctChildren.push({
          id: 'toc-pct-throughput',
          label: 'Throughput',
          ensureExpanded: () => ensureExpanded(percentileExpanded, 'pct_throughput'),
        })
      }
      if (percentileCharts.value.tokens.length) {
        pctChildren.push({
          id: 'toc-pct-tokens',
          label: 'Tokens',
          ensureExpanded: () => ensureExpanded(percentileExpanded, 'pct_tokens'),
        })
      }
      sections.push({
        id: 'toc-compare-percentiles',
        label: 'Percentile Distributions',
        children: pctChildren,
      })
    }

    if (hasInputShapeScaling.value) {
      sections.push({
        id: 'toc-compare-input-shape',
        label: 'Input-Shape Scaling',
        children: inputShapeTocChildren.value,
      })
    }

    if (hasMatchedTraces.value) {
      sections.push({
        id: 'toc-compare-traces',
        label: 'Matched Traces',
        badge: `${matchedTraces.value.rows.length}`,
        children: [
          {
            id: 'toc-mt-table',
            label: 'Per-Trace Delta',
            ensureExpanded: () => matchedTracesCardRef.value?.expandSection('per_trace_delta'),
          },
          {
            id: 'toc-mt-heatmap',
            label: 'Trace × Turn Matrix',
            ensureExpanded: () => matchedTracesCardRef.value?.expandSection('trace_heatmap'),
          },
          {
            id: 'toc-mt-turns',
            label: 'Turn Line Chart',
            ensureExpanded: () => matchedTracesCardRef.value?.expandSection('turn_profile'),
          },
        ],
      })
    }
  }
  return sections
})

onBeforeUnmount(() => {
  loadController?.abort()
})
</script>

<template>
  <n-empty
    v-if="reportPaths.length < 2"
    description="Select 2 performance reports on the Performance page to compare them."
    class="empty-state"
  >
    <template #extra>
      <n-button type="info" @click="back">Go to Performance reports</n-button>
    </template>
  </n-empty>

  <n-spin v-else :show="loading">
    <n-alert v-if="loadError" type="error" title="Failed to load comparison" class="section">
      {{ loadError }}
      <n-button size="tiny" style="margin-left: 8px" @click="loadReports">Retry</n-button>
    </n-alert>

    <div v-if="baselineReport && candidateReport">
      <!-- Block 1: Comparison Header -->
      <div id="toc-compare-header" class="section toc-anchor">
        <div class="compare-header-grid">
          <n-card
            :bordered="false"
            :segmented="{ content: 'soft' }"
            :theme-overrides="{ borderColor: dark ? '#70c0e8' : '#2080f0' }"
            size="small"
            class="side-card"
          >
            <template #header>
              <n-flex align="center" :size="8" :wrap="false">
                <n-tag size="small" type="info" :bordered="false">Baseline</n-tag>
                <span class="side-title">{{ reportDisplayName(baselineReport.detail) }}</span>
              </n-flex>
            </template>
            <template #header-extra>
              <n-button
                text
                size="tiny"
                class="open-btn"
                title="Open single report in new tab"
                @click="openSingleReport(baselineReport.path)"
              >
                <template #icon><n-icon :component="OpenOutline" /></template>
                Open
              </n-button>
            </template>
            <div class="muted side-sub">{{ reportSubtitle(baselineReport.detail) }}</div>
            <div class="muted side-meta">
              <span class="side-path">{{ baselineReport.path }}</span>
              <span class="side-time tabular">Created {{ formatReportCreatedAt(baselineReport.detail) }}</span>
            </div>
          </n-card>

          <div class="swap-col">
            <n-tooltip trigger="hover">
              <template #trigger>
                <n-button circle secondary type="info" aria-label="Swap Baseline and Candidate" @click="swapSides">
                  <template #icon><n-icon :component="SwapHorizontalOutline" /></template>
                </n-button>
              </template>
              Swap Baseline &amp; Candidate
            </n-tooltip>
          </div>

          <n-card
            :bordered="false"
            :segmented="{ content: 'soft' }"
            :theme-overrides="{ borderColor: dark ? '#f2c97d' : '#f0a020' }"
            size="small"
            class="side-card"
          >
            <template #header>
              <n-flex align="center" :size="8" :wrap="false">
                <n-tag size="small" type="warning" :bordered="false">Candidate</n-tag>
                <span class="side-title">{{ reportDisplayName(candidateReport.detail) }}</span>
              </n-flex>
            </template>
            <template #header-extra>
              <n-button
                text
                size="tiny"
                class="open-btn"
                title="Open single report in new tab"
                @click="openSingleReport(candidateReport.path)"
              >
                <template #icon><n-icon :component="OpenOutline" /></template>
                Open
              </n-button>
            </template>
            <div class="muted side-sub">{{ reportSubtitle(candidateReport.detail) }}</div>
            <div class="muted side-meta">
              <span class="side-path">{{ candidateReport.path }}</span>
              <span class="side-time tabular">Created {{ formatReportCreatedAt(candidateReport.detail) }}</span>
            </div>
          </n-card>
        </div>

        <div v-if="alerts && (alerts.modeConflict || alerts.mismatchReasons.length)" class="alerts-stack">
          <n-alert v-if="alerts.modeConflict" type="error" :bordered="false">
            Cannot overlay charts between an input-only (embedding/rerank) report and a token-generation report.
          </n-alert>
          <n-alert v-if="alerts.mismatchReasons.length" type="warning" :bordered="false">
            Workload / configuration mismatch: {{ alerts.mismatchReasons.join(' · ') }}. Interpret metric deltas with care.
          </n-alert>
        </div>
      </div>

      <!-- Always visible: Configuration Diff -->
      <n-card id="toc-compare-config" title="Configuration Diff" :bordered="false" class="section toc-anchor">
        <template #header-extra>
          <n-flex align="center" :size="10">
            <n-tag size="small" :type="diffCount ? 'warning' : 'success'" :bordered="false">
              {{ diffCount ? `${diffCount} difference${diffCount > 1 ? 's' : ''}` : 'Identical' }}
            </n-tag>
            <span class="muted switch-label">Differences only</span>
            <n-switch v-model:value="showDiffOnly" size="small" />
          </n-flex>
        </template>

        <n-data-table
          v-if="visibleConfigRows.length"
          size="small"
          :columns="configColumns"
          :data="visibleConfigRows"
          :row-key="(r: ConfigDiffRow) => r.key"
          :row-props="configRowProps"
          :bordered="false"
          :scroll-x="680"
        />
        <n-empty
          v-else
          description="No configuration differences detected between Baseline and Candidate."
          class="config-empty"
        />
      </n-card>

      <!-- Multi-run reports: Overview | Runs tabs matching PerfReportPage -->
      <n-tabs v-if="isMultiRun" v-model:value="compareTab" type="line" animated>
        <n-tab-pane name="overview" tab="Overview" display-directive="if">
          <n-card
            id="toc-compare-cross-run"
            title="Cross-Run Summary"
            :bordered="false"
            class="section toc-anchor"
          >
            <template v-if="crossRunSummary.rows.length" #header-extra>
              <n-tag size="small" :bordered="false">
                {{ crossRunSummary.rows.length }} matched run{{ crossRunSummary.rows.length > 1 ? 's' : '' }}
              </n-tag>
            </template>

            <template v-if="crossRunSummary.rows.length">
              <p class="muted cross-run-hint">
                Baseline → Candidate across all matched concurrency points. Click any row to inspect full deltas and percentiles in Runs.
              </p>
              <n-data-table
                size="small"
                :columns="crossRunColumns"
                :data="crossRunSummary.rows"
                :row-key="(r: CrossRunSummaryRow) => r.pairKey"
                :row-props="crossRunRowProps"
                :bordered="false"
                :scroll-x="Math.max(760, 128 + crossRunSummary.columns.length * 136)"
              />
            </template>
            <n-empty
              v-else
              description="No matching (Parallel, Request Rate) runs found between Baseline and Candidate."
              class="config-empty"
            />
          </n-card>

          <n-card
            v-if="hasSweepCharts"
            id="toc-compare-scaling"
            title="Concurrency Scaling"
            :bordered="false"
            class="section toc-anchor"
          >
            <template #header-extra>
              <n-tag size="small" :bordered="false">All runs</n-tag>
            </template>

            <n-collapse v-model:expanded-names="scalingExpanded">
              <n-collapse-item
                v-if="sweepCharts.latency.length"
                id="toc-charts-sweep-lat"
                name="charts_sweep_latency"
                title="Latency"
                class="toc-anchor"
              >
                <div class="charts-grid">
                  <chart-card
                    v-for="chart in sweepCharts.latency"
                    :key="chart.id"
                    :title="chart.title"
                    :spec="chart.spec"
                    :uid="`${baselineReport.path}-${candidateReport.path}-${chart.id}`"
                    :columns="specToTable(chart.spec).columns"
                    :rows="specToTable(chart.spec).rows"
                  />
                </div>
              </n-collapse-item>

              <n-collapse-item
                v-if="sweepCharts.throughput.length"
                id="toc-charts-sweep-tps"
                name="charts_sweep_throughput"
                title="Throughput"
                class="toc-anchor"
              >
                <div class="charts-grid">
                  <chart-card
                    v-for="chart in sweepCharts.throughput"
                    :key="chart.id"
                    :title="chart.title"
                    :spec="chart.spec"
                    :uid="`${baselineReport.path}-${candidateReport.path}-${chart.id}`"
                    :columns="specToTable(chart.spec).columns"
                    :rows="specToTable(chart.spec).rows"
                  />
                </div>
              </n-collapse-item>
            </n-collapse>
          </n-card>
        </n-tab-pane>

        <n-tab-pane name="runs" tab="Runs" display-directive="if">
          <n-card :bordered="false" class="section">
            <n-empty
              v-if="runPairing.noSharedMultiRuns"
              description="No matching (Parallel, Request Rate) runs found between Baseline and Candidate. Compare their scaling curves in the Overview tab."
              class="config-empty"
            />
            <n-flex v-else justify="space-between" align="center" :size="24" :wrap="true">
              <n-flex align="center" :size="12" :wrap="true">
                <n-radio-group
                  v-if="matchedRunOptions.length > 1 && matchedRunOptions.length <= 4"
                  v-model:value="selectedPairKey"
                  size="small"
                >
                  <n-radio-button v-for="opt in matchedRunOptions" :key="opt.value" :value="opt.value">
                    {{ opt.badge }}
                  </n-radio-button>
                </n-radio-group>
                <n-select
                  v-else-if="matchedRunOptions.length > 4"
                  v-model:value="selectedPairKey"
                  size="small"
                  :options="matchedRunOptions"
                  style="min-width: 240px; max-width: 360px"
                />
                <n-tag v-else-if="activePair" size="small" type="info" :bordered="false">
                  {{ activePair.badge }}
                </n-tag>
                <span v-if="runPairing.unmatchedCount > 0" class="muted run-unmatched-note">
                  {{ runPairing.unmatchedCount }} unmatched run{{ runPairing.unmatchedCount > 1 ? 's' : '' }} in Overview
                </span>
              </n-flex>

              <n-flex v-if="baselineRun && candidateRun" align="center" :size="48" :wrap="true" class="run-stats">
                <n-statistic label="Parallel">
                  {{ baselineRun.parallel === -1 ? 'INF' : baselineRun.parallel }}
                </n-statistic>
                <n-statistic label="Baseline requests" :value="baselineRun.total_requests" />
                <n-statistic label="Candidate requests" :value="candidateRun.total_requests" />
                <n-statistic label="Request rate">
                  {{ formatRateStat(baselineRun.rate) }}
                </n-statistic>
              </n-flex>
            </n-flex>
          </n-card>

          <n-card
            v-if="activePair"
            id="toc-compare-deltas"
            title="Key Metrics Delta"
            :bordered="false"
            class="section toc-anchor"
          >
            <template #header-extra>
              <n-button size="small" quaternary type="info" @click="exportDeltasCsv">Download CSV</n-button>
            </template>

            <div v-if="alerts && alerts.sampleTier !== 'ok'" class="run-sample-alert">
              <n-alert v-if="alerts.sampleTier === 'critical'" type="warning" :bordered="false">
                Low sample count (min N = {{ alerts.minSamples }} &lt; 30). P90 / P95 / P99 tail percentiles are de-emphasized.
              </n-alert>
              <n-alert v-else-if="alerts.sampleTier === 'warn'" type="info" :bordered="false">
                Moderate sample count (min N = {{ alerts.minSamples }} &lt; 100). P95 / P99 tail percentiles are de-emphasized.
              </n-alert>
            </div>

            <n-collapse v-model:expanded-names="deltaExpanded">
              <n-collapse-item id="toc-delta-core" name="delta_core" title="Core Performance" class="toc-anchor">
                <n-data-table
                  v-if="coreDeltas.length"
                  size="small"
                  :columns="deltaColumns"
                  :data="coreDeltas"
                  :row-key="(r: MetricDeltaRow) => r.key"
                  :bordered="false"
                  :scroll-x="780"
                />
                <n-empty v-else description="No comparable summary metrics found" />
              </n-collapse-item>

              <n-collapse-item
                v-if="inlineDeltas.length"
                id="toc-delta-inline"
                name="delta_inline"
                title="Inline Accuracy"
                class="toc-anchor"
              >
                <n-data-table
                  size="small"
                  :columns="deltaColumns"
                  :data="inlineDeltas"
                  :row-key="(r: MetricDeltaRow) => r.key"
                  :bordered="false"
                  :scroll-x="780"
                />
              </n-collapse-item>
            </n-collapse>

            <p class="muted delta-footnote">
              Verdict is an informational directional indicator comparing Candidate against Baseline.
            </p>
          </n-card>

          <n-card
            v-if="activePair && hasPercentileCharts"
            id="toc-compare-percentiles"
            title="Percentile Distributions"
            :bordered="false"
            class="section toc-anchor"
          >
            <n-collapse v-model:expanded-names="percentileExpanded">
              <n-collapse-item
                v-if="percentileCharts.time.length"
                id="toc-pct-time"
                name="pct_time"
                title="Time"
                class="toc-anchor"
              >
                <div class="charts-grid">
                  <chart-card
                    v-for="chart in percentileCharts.time"
                    :key="chart.id"
                    :title="chart.title"
                    :spec="chart.spec"
                    :uid="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}-${chart.id}`"
                    :columns="specToTable(chart.spec).columns"
                    :rows="specToTable(chart.spec).rows"
                  />
                </div>
              </n-collapse-item>

              <n-collapse-item
                v-if="percentileCharts.throughput.length"
                id="toc-pct-throughput"
                name="pct_throughput"
                title="Throughput"
                class="toc-anchor"
              >
                <div class="charts-grid">
                  <chart-card
                    v-for="chart in percentileCharts.throughput"
                    :key="chart.id"
                    :title="chart.title"
                    :spec="chart.spec"
                    :uid="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}-${chart.id}`"
                    :columns="specToTable(chart.spec).columns"
                    :rows="specToTable(chart.spec).rows"
                  />
                </div>
              </n-collapse-item>

              <n-collapse-item
                v-if="percentileCharts.tokens.length"
                id="toc-pct-tokens"
                name="pct_tokens"
                title="Tokens"
                class="toc-anchor"
              >
                <div class="charts-grid">
                  <chart-card
                    v-for="chart in percentileCharts.tokens"
                    :key="chart.id"
                    :title="chart.title"
                    :spec="chart.spec"
                    :uid="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}-${chart.id}`"
                    :columns="specToTable(chart.spec).columns"
                    :rows="specToTable(chart.spec).rows"
                  />
                </div>
              </n-collapse-item>
            </n-collapse>
          </n-card>

          <input-shape-compare-card
            v-if="activePair && hasInputShapeScaling"
            ref="inputShapeCardRef"
            :baseline-requests="baselineMetricsQuery.data.value?.requests ?? []"
            :candidate-requests="candidateMetricsQuery.data.value?.requests ?? []"
            :input-only="compareInputOnly"
            :has-cached-tokens="compareHasCachedTokens"
            :uid-prefix="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}`"
          />

          <matched-traces-compare-card
            v-if="activePair && hasMatchedTraces"
            ref="matchedTracesCardRef"
            :matched="matchedTraces"
            :baseline-requests="baselineMetricsQuery.data.value?.requests ?? []"
            :candidate-requests="candidateMetricsQuery.data.value?.requests ?? []"
            :baseline-inline="baselineInlineQuery.data.value"
            :candidate-inline="candidateInlineQuery.data.value"
            :baseline-ai-judge="baselineAiJudgeQuery.data.value"
            :candidate-ai-judge="candidateAiJudgeQuery.data.value"
            :root="root"
            :baseline-path="baselineReport.path"
            :candidate-path="candidateReport.path"
            :baseline-run="baselineRun?.dir_name ?? ''"
            :candidate-run="candidateRun?.dir_name ?? ''"
            :input-only="compareInputOnly"
            :has-cached-tokens="compareHasCachedTokens"
            :uid-prefix="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}`"
          />
        </n-tab-pane>
      </n-tabs>

      <!-- Single-run reports: direct vertical flow without extra tab chrome -->
      <template v-else>
        <n-card
          v-if="activePair"
          id="toc-compare-deltas"
          title="Key Metrics Delta"
          :bordered="false"
          class="section toc-anchor"
        >
          <template #header-extra>
            <n-button size="small" quaternary type="info" @click="exportDeltasCsv">Download CSV</n-button>
          </template>

          <div v-if="alerts && alerts.sampleTier !== 'ok'" class="run-sample-alert">
            <n-alert v-if="alerts.sampleTier === 'critical'" type="warning" :bordered="false">
              Low sample count (min N = {{ alerts.minSamples }} &lt; 30). P90 / P95 / P99 tail percentiles are de-emphasized.
            </n-alert>
            <n-alert v-else-if="alerts.sampleTier === 'warn'" type="info" :bordered="false">
              Moderate sample count (min N = {{ alerts.minSamples }} &lt; 100). P95 / P99 tail percentiles are de-emphasized.
            </n-alert>
          </div>

          <n-collapse v-model:expanded-names="deltaExpanded">
            <n-collapse-item id="toc-delta-core" name="delta_core" title="Core Performance" class="toc-anchor">
              <n-data-table
                v-if="coreDeltas.length"
                size="small"
                :columns="deltaColumns"
                :data="coreDeltas"
                :row-key="(r: MetricDeltaRow) => r.key"
                :bordered="false"
                :scroll-x="780"
              />
              <n-empty v-else description="No comparable summary metrics found" />
            </n-collapse-item>

            <n-collapse-item
              v-if="inlineDeltas.length"
              id="toc-delta-inline"
              name="delta_inline"
              title="Inline Accuracy"
              class="toc-anchor"
            >
              <n-data-table
                size="small"
                :columns="deltaColumns"
                :data="inlineDeltas"
                :row-key="(r: MetricDeltaRow) => r.key"
                :bordered="false"
                :scroll-x="780"
              />
            </n-collapse-item>
          </n-collapse>

          <p class="muted delta-footnote">
            Verdict is an informational directional indicator comparing Candidate against Baseline.
          </p>
        </n-card>

        <n-card
          v-if="activePair && hasPercentileCharts"
          id="toc-compare-percentiles"
          title="Percentile Distributions"
          :bordered="false"
          class="section toc-anchor"
        >
          <n-collapse v-model:expanded-names="percentileExpanded">
            <n-collapse-item
              v-if="percentileCharts.time.length"
              id="toc-pct-time"
              name="pct_time"
              title="Time"
              class="toc-anchor"
            >
              <div class="charts-grid">
                <chart-card
                  v-for="chart in percentileCharts.time"
                  :key="chart.id"
                  :title="chart.title"
                  :spec="chart.spec"
                  :uid="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}-${chart.id}`"
                  :columns="specToTable(chart.spec).columns"
                  :rows="specToTable(chart.spec).rows"
                />
              </div>
            </n-collapse-item>

            <n-collapse-item
              v-if="percentileCharts.throughput.length"
              id="toc-pct-throughput"
              name="pct_throughput"
              title="Throughput"
              class="toc-anchor"
            >
              <div class="charts-grid">
                <chart-card
                  v-for="chart in percentileCharts.throughput"
                  :key="chart.id"
                  :title="chart.title"
                  :spec="chart.spec"
                  :uid="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}-${chart.id}`"
                  :columns="specToTable(chart.spec).columns"
                  :rows="specToTable(chart.spec).rows"
                />
              </div>
            </n-collapse-item>

            <n-collapse-item
              v-if="percentileCharts.tokens.length"
              id="toc-pct-tokens"
              name="pct_tokens"
              title="Tokens"
              class="toc-anchor"
            >
              <div class="charts-grid">
                <chart-card
                  v-for="chart in percentileCharts.tokens"
                  :key="chart.id"
                  :title="chart.title"
                  :spec="chart.spec"
                  :uid="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}-${chart.id}`"
                  :columns="specToTable(chart.spec).columns"
                  :rows="specToTable(chart.spec).rows"
                />
              </div>
            </n-collapse-item>
          </n-collapse>
        </n-card>

        <input-shape-compare-card
          v-if="activePair && hasInputShapeScaling"
          ref="inputShapeCardRef"
          :baseline-requests="baselineMetricsQuery.data.value?.requests ?? []"
          :candidate-requests="candidateMetricsQuery.data.value?.requests ?? []"
          :input-only="compareInputOnly"
          :has-cached-tokens="compareHasCachedTokens"
          :uid-prefix="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}`"
        />

        <matched-traces-compare-card
          v-if="activePair && hasMatchedTraces"
          ref="matchedTracesCardRef"
          :matched="matchedTraces"
          :baseline-requests="baselineMetricsQuery.data.value?.requests ?? []"
          :candidate-requests="candidateMetricsQuery.data.value?.requests ?? []"
          :baseline-inline="baselineInlineQuery.data.value"
          :candidate-inline="candidateInlineQuery.data.value"
          :baseline-ai-judge="baselineAiJudgeQuery.data.value"
          :candidate-ai-judge="candidateAiJudgeQuery.data.value"
          :root="root"
          :baseline-path="baselineReport.path"
          :candidate-path="candidateReport.path"
          :baseline-run="baselineRun?.dir_name ?? ''"
          :candidate-run="candidateRun?.dir_name ?? ''"
          :input-only="compareInputOnly"
          :has-cached-tokens="compareHasCachedTokens"
          :uid-prefix="`${baselineReport.path}-${candidateReport.path}-${baselineRunIdx}-${candidateRunIdx}`"
        />
      </template>

      <floating-toc :sections="tocSections" />
    </div>
    <div v-else-if="!loadError" class="loading-placeholder" />
  </n-spin>
</template>

<style scoped>
.toc-anchor {
  scroll-margin-top: 16px;
}

.section {
  margin-bottom: 20px;
}

.empty-state {
  padding: 64px 0;
}

.loading-placeholder {
  min-height: 260px;
}

.compare-header-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  gap: 16px;
  align-items: stretch;
}

.side-card {
  min-width: 0;
}

.open-btn {
  font-size: 12px;
}

.side-title {
  font-size: 16px;
  font-weight: 700;
  line-height: 1.3;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.side-sub {
  font-size: 13px;
  overflow-wrap: anywhere;
}

.side-meta {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-top: 4px;
  font-size: 12px;
}

.side-path {
  font-family: v-mono, ui-monospace, Consolas, monospace;
  overflow-wrap: anywhere;
}

.side-time {
  white-space: nowrap;
}

.run-stats :deep(.n-statistic__value) {
  font-variant-numeric: tabular-nums;
}

.run-unmatched-note {
  font-size: 12px;
}

.run-sample-alert {
  margin-bottom: 14px;
}

.cross-run-hint {
  margin: 0 0 10px;
  font-size: 12px;
}

:deep(.cross-run-label) {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

:deep(.cross-run-sub) {
  font-size: 11px;
  line-height: 1.3;
}

:deep(.cross-run-cell) {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
  white-space: nowrap;
}

:deep(.cross-run-vals) {
  font-size: 12.5px;
  line-height: 1.35;
}

:deep(.cross-run-pct) {
  font-size: 11.5px;
  line-height: 1.25;
}

.swap-col {
  display: flex;
  align-items: center;
  justify-content: center;
}

.run-select-label {
  font-size: 12px;
  white-space: nowrap;
}

.alerts-stack {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

:deep(.tabular) {
  font-variant-numeric: tabular-nums;
}

:deep(.metric-name) {
  font-weight: 500;
}

:deep(.metric-muted) {
  opacity: 0.58;
}

:deep(.tag-muted) {
  opacity: 0.6;
}

:deep(.delta-good) {
  color: #16a34a;
  font-weight: 600;
}

:deep(.delta-bad) {
  color: #dc2626;
  font-weight: 600;
}

:deep(.delta-neutral) {
  color: var(--muted);
}

:global(.dark) :deep(.delta-good) {
  color: #4ade80;
}

:global(.dark) :deep(.delta-bad) {
  color: #f87171;
}

.delta-footnote {
  margin: 12px 0 0;
  font-size: 12px;
}

.switch-label {
  font-size: 12px;
}

.config-empty {
  padding: 20px 0;
}

:deep(.config-diff-row td) {
  background: rgba(245, 158, 11, 0.08) !important;
}

.charts-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
  align-items: start;
}

@media (max-width: 1000px) {
  .charts-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 780px) {
  .compare-header-grid {
    grid-template-columns: 1fr;
  }
}
</style>
