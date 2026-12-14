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
  NSelect,
  NSkeleton,
  NSpin,
  NSwitch,
  NTag,
  NTooltip,
} from 'naive-ui'
import { computed, h, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api/client'
import type {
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
import {
  buildPercentileCompareCharts,
  buildSummaryBarCompareCharts,
  buildSweepCompareCharts,
} from '../../domain/perf/compareCharts'
import {
  buildConfigDiff,
  buildInlineAccuracyDeltas,
  buildSummaryDeltas,
  buildWorkloadThroughputDeltas,
  type ConfigDiffRow,
  type DeltaVerdict,
  evaluateCompareAlerts,
  isInputOnlyDetail,
  type MetricDeltaRow,
  pickDefaultRunPair,
  reportDisplayName,
  reportSubtitle,
} from '../../domain/perf/compareModel'
import { dark, rootPath } from '../../state'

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
const baselineRunIdx = ref(0)
const candidateRunIdx = ref(0)
const showDiffOnly = ref(true)
const deltaExpanded = ref<string[]>(['delta_core', 'delta_workload', 'delta_inline'])
const chartsExpanded = ref<string[]>([
  'charts_sweep_latency',
  'charts_sweep_throughput',
  'charts_percentiles',
  'charts_bars',
])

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
      const b = ok.find((r) => r.path === baselinePath.value) ?? ok[0]
      const c = ok.find((r) => r.path !== b.path) ?? ok[1]
      const [bi, ci] = pickDefaultRunPair(b.runs, c.runs)
      baselineRunIdx.value = bi
      candidateRunIdx.value = ci
    }
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}

watch(
  () => [root.value, reportPaths.value.join(';')],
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

const baselineRun = computed<PerfRunItem | undefined>(
  () => baselineReport.value?.runs[baselineRunIdx.value] ?? baselineReport.value?.runs[0],
)
const candidateRun = computed<PerfRunItem | undefined>(
  () => candidateReport.value?.runs[candidateRunIdx.value] ?? candidateReport.value?.runs[0],
)

function swapSides(): void {
  if (!baselineReport.value || !candidateReport.value) return
  const nextBaseline = candidateReport.value.path
  const prevBIdx = baselineRunIdx.value
  const prevCIdx = candidateRunIdx.value
  baselinePath.value = nextBaseline
  baselineRunIdx.value = prevCIdx
  candidateRunIdx.value = prevBIdx
  void router.replace({
    path: '/perf-compare',
    query: { ...route.query, baseline: nextBaseline },
  })
}

// Optional run-level enrichments (workload throughput + inline accuracy), cached via useCachedQuery.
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

const loadingEnrichment = computed(
  () =>
    baselineMetricsQuery.loading.value ||
    candidateMetricsQuery.loading.value ||
    baselineInlineQuery.loading.value ||
    candidateInlineQuery.loading.value,
)

const hasRunSelectors = computed(
  () => (baselineReport.value?.runs.length ?? 0) > 1 || (candidateReport.value?.runs.length ?? 0) > 1,
)

const baselineRunOptions = computed(() =>
  (baselineReport.value?.runs ?? []).map((r, idx) => ({
    label: `${r.name} (${r.total_requests} reqs)`,
    value: idx,
  })),
)
const candidateRunOptions = computed(() =>
  (candidateReport.value?.runs ?? []).map((r, idx) => ({
    label: `${r.name} (${r.total_requests} reqs)`,
    value: idx,
  })),
)

const baselineLabel = computed(() =>
  baselineReport.value ? `Baseline · ${reportDisplayName(baselineReport.value.detail)}` : 'Baseline',
)
const candidateLabel = computed(() =>
  candidateReport.value ? `Candidate · ${reportDisplayName(candidateReport.value.detail)}` : 'Candidate',
)

const alerts = computed(() => {
  if (!baselineReport.value || !candidateReport.value) return null
  return evaluateCompareAlerts(
    baselineReport.value.detail,
    candidateReport.value.detail,
    baselineRun.value,
    candidateRun.value,
  )
})

const coreDeltas = computed<MetricDeltaRow[]>(() => {
  if (!baselineReport.value || !candidateReport.value) return []
  return buildSummaryDeltas(
    baselineReport.value.detail,
    candidateReport.value.detail,
    baselineRunIdx.value,
    candidateRunIdx.value,
  )
})

const workloadDeltas = computed<MetricDeltaRow[]>(() =>
  buildWorkloadThroughputDeltas(
    baselineMetricsQuery.data.value?.workload_throughput,
    candidateMetricsQuery.data.value?.workload_throughput,
  ),
)

const inlineDeltas = computed<MetricDeltaRow[]>(() =>
  buildInlineAccuracyDeltas(baselineInlineQuery.data.value, candidateInlineQuery.data.value),
)

const configDiffRows = computed<ConfigDiffRow[]>(() => {
  if (!baselineReport.value || !candidateReport.value) return []
  return buildConfigDiff(baselineReport.value.detail, candidateReport.value.detail)
})

const visibleConfigRows = computed<ConfigDiffRow[]>(() =>
  showDiffOnly.value ? configDiffRows.value.filter((row) => row.differs) : configDiffRows.value,
)

const diffCount = computed(() => configDiffRows.value.filter((row) => row.differs).length)

const sweepCharts = computed(() => {
  if (!baselineReport.value || !candidateReport.value) return { latency: [], throughput: [] }
  return buildSweepCompareCharts(
    baselineReport.value.detail,
    candidateReport.value.detail,
    baselineLabel.value,
    candidateLabel.value,
  )
})

const isSweepCompare = computed(() => sweepCharts.value.latency.length > 0 || sweepCharts.value.throughput.length > 0)

const percentileCharts = computed(() => {
  if (!baselineReport.value || !candidateReport.value || alerts.value?.modeConflict) return []
  const inputOnly = isInputOnlyDetail(baselineReport.value.detail)
  return buildPercentileCompareCharts(
    baselineRun.value,
    candidateRun.value,
    inputOnly,
    baselineLabel.value,
    candidateLabel.value,
  )
})

const summaryBarCharts = computed(() => {
  if (!baselineReport.value || !candidateReport.value || alerts.value?.modeConflict || isSweepCompare.value) return []
  const inputOnly = isInputOnlyDetail(baselineReport.value.detail)
  return buildSummaryBarCompareCharts(
    baselineReport.value.detail.summary_rows[baselineRunIdx.value],
    candidateReport.value.detail.summary_rows[candidateRunIdx.value],
    inputOnly,
    baselineLabel.value,
    candidateLabel.value,
  )
})

const hasAnyCharts = computed(
  () =>
    sweepCharts.value.latency.length > 0 ||
    sweepCharts.value.throughput.length > 0 ||
    percentileCharts.value.length > 0 ||
    summaryBarCharts.value.length > 0,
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
      const arrow = row.direction === 'higher_is_better' ? ' ↑' : row.direction === 'lower_is_better' ? ' ↓' : ''
      const content = h('span', { class: row.deEmphasized ? 'metric-muted' : 'metric-name' }, `${row.label}${arrow}`)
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
  const allRows = [...coreDeltas.value, ...workloadDeltas.value, ...inlineDeltas.value]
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
  const sections: TocSection[] = [{ id: 'toc-compare-header', label: 'Comparison Overview' }]

  const deltaChildren: TocSubItem[] = [
    {
      id: 'toc-delta-core',
      label: 'Core Performance',
      ensureExpanded: () => ensureExpanded(deltaExpanded, 'delta_core'),
    },
  ]
  if (workloadDeltas.value.length) {
    deltaChildren.push({
      id: 'toc-delta-workload',
      label: 'Workload Throughput',
      ensureExpanded: () => ensureExpanded(deltaExpanded, 'delta_workload'),
    })
  }
  if (inlineDeltas.value.length) {
    deltaChildren.push({
      id: 'toc-delta-inline',
      label: 'Inline Accuracy',
      ensureExpanded: () => ensureExpanded(deltaExpanded, 'delta_inline'),
    })
  }
  sections.push({ id: 'toc-compare-deltas', label: 'Key Metrics Delta', children: deltaChildren })

  sections.push({
    id: 'toc-compare-config',
    label: 'Configuration Diff',
    badge: diffCount.value ? `${diffCount.value} diff` : 'Same',
  })

  if (hasAnyCharts.value) {
    const chartChildren: TocSubItem[] = []
    if (sweepCharts.value.latency.length) {
      chartChildren.push({
        id: 'toc-charts-sweep-lat',
        label: 'Sweep · Latency',
        ensureExpanded: () => ensureExpanded(chartsExpanded, 'charts_sweep_latency'),
      })
    }
    if (sweepCharts.value.throughput.length) {
      chartChildren.push({
        id: 'toc-charts-sweep-tps',
        label: 'Sweep · Throughput',
        ensureExpanded: () => ensureExpanded(chartsExpanded, 'charts_sweep_throughput'),
      })
    }
    if (percentileCharts.value.length) {
      chartChildren.push({
        id: 'toc-charts-percentiles',
        label: 'Percentile Distributions',
        ensureExpanded: () => ensureExpanded(chartsExpanded, 'charts_percentiles'),
      })
    }
    if (summaryBarCharts.value.length) {
      chartChildren.push({
        id: 'toc-charts-bars',
        label: 'Summary Comparison',
        ensureExpanded: () => ensureExpanded(chartsExpanded, 'charts_bars'),
      })
    }
    sections.push({ id: 'toc-compare-charts', label: 'Comparison Charts', children: chartChildren })
  }
  return sections
})

onBeforeUnmount(() => {
  loadController?.abort()
})
</script>

<template>
  <n-button text class="back-link" @click="back">← Performance reports</n-button>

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
            <div class="muted side-path">{{ baselineReport.path }}</div>
            <div v-if="hasRunSelectors" class="side-run-select">
              <span class="muted run-select-label">Run</span>
              <n-select v-model:value="baselineRunIdx" size="small" :options="baselineRunOptions" />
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
            <div class="muted side-path">{{ candidateReport.path }}</div>
            <div v-if="hasRunSelectors" class="side-run-select">
              <span class="muted run-select-label">Run</span>
              <n-select v-model:value="candidateRunIdx" size="small" :options="candidateRunOptions" />
            </div>
          </n-card>
        </div>

        <div v-if="alerts && (alerts.modeConflict || alerts.mismatchReasons.length || alerts.sampleTier !== 'ok')" class="alerts-stack">
          <n-alert v-if="alerts.modeConflict" type="error" :bordered="false">
            Cannot overlay charts between an input-only (embedding/rerank) report and a token-generation report.
          </n-alert>
          <n-alert v-if="alerts.mismatchReasons.length" type="warning" :bordered="false">
            Workload / configuration mismatch: {{ alerts.mismatchReasons.join(' · ') }}. Interpret metric deltas with care.
          </n-alert>
          <n-alert v-if="alerts.sampleTier === 'critical'" type="warning" :bordered="false">
            Low sample count (min N = {{ alerts.minSamples }} &lt; 30). P90 / P95 / P99 tail percentiles are de-emphasized.
          </n-alert>
          <n-alert v-else-if="alerts.sampleTier === 'warn'" type="info" :bordered="false">
            Moderate sample count (min N = {{ alerts.minSamples }} &lt; 100). P95 / P99 tail percentiles are de-emphasized.
          </n-alert>
        </div>
      </div>

      <!-- Block 2: Key Metrics Delta -->
      <n-card id="toc-compare-deltas" title="Key Metrics Delta" :bordered="false" class="section toc-anchor">
        <template #header-extra>
          <n-button size="small" quaternary type="info" @click="exportDeltasCsv">Download CSV</n-button>
        </template>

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
            v-if="workloadDeltas.length || loadingEnrichment"
            id="toc-delta-workload"
            name="delta_workload"
            title="Workload Throughput"
            class="toc-anchor"
          >
            <div v-if="loadingEnrichment && !workloadDeltas.length" class="table-skeleton">
              <n-skeleton text :repeat="3" />
            </div>
            <n-data-table
              v-else-if="workloadDeltas.length"
              size="small"
              :columns="deltaColumns"
              :data="workloadDeltas"
              :row-key="(r: MetricDeltaRow) => r.key"
              :bordered="false"
              :scroll-x="780"
            />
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
          Verdict is an informational directional indicator (↑ higher is better, ↓ lower is better) comparing Candidate against Baseline.
        </p>
      </n-card>

      <!-- Block 3: Configuration Diff -->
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
        <div v-else class="muted">No configuration differences detected between Baseline and Candidate.</div>
      </n-card>

      <!-- Block 4: Comparison Charts -->
      <n-card
        v-if="hasAnyCharts"
        id="toc-compare-charts"
        title="Comparison Charts"
        :bordered="false"
        class="section toc-anchor"
      >
        <n-collapse v-model:expanded-names="chartsExpanded">
          <n-collapse-item
            v-if="sweepCharts.latency.length"
            id="toc-charts-sweep-lat"
            name="charts_sweep_latency"
            title="Sweep · Latency"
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
            title="Sweep · Throughput"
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

          <n-collapse-item
            v-if="percentileCharts.length"
            id="toc-charts-percentiles"
            name="charts_percentiles"
            title="Percentile Distributions"
            class="toc-anchor"
          >
            <div class="charts-grid">
              <chart-card
                v-for="chart in percentileCharts"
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
            v-if="summaryBarCharts.length"
            id="toc-charts-bars"
            name="charts_bars"
            title="Summary Comparison"
            class="toc-anchor"
          >
            <div class="charts-grid">
              <chart-card
                v-for="chart in summaryBarCharts"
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

      <floating-toc :sections="tocSections" />
    </div>
    <div v-else-if="!loadError" class="loading-placeholder" />
  </n-spin>
</template>

<style scoped>
.toc-anchor {
  scroll-margin-top: 16px;
}

.back-link {
  margin-bottom: 20px;
  font-size: 16px;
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

.side-path {
  margin-top: 4px;
  font-size: 12px;
  font-family: v-mono, ui-monospace, Consolas, monospace;
  overflow-wrap: anywhere;
}

.side-run-select {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid rgba(128, 128, 128, 0.14);
  display: flex;
  align-items: center;
  gap: 10px;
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

.tabular {
  font-variant-numeric: tabular-nums;
}

.metric-name {
  font-weight: 500;
}

.metric-muted {
  opacity: 0.58;
}

.tag-muted {
  opacity: 0.6;
}

.delta-good {
  color: #16a34a;
  font-weight: 600;
}

.delta-bad {
  color: #dc2626;
  font-weight: 600;
}

.delta-neutral {
  color: var(--muted);
}

.delta-footnote {
  margin: 12px 0 0;
  font-size: 12px;
}

.switch-label {
  font-size: 12px;
}

.table-skeleton {
  padding: 8px 4px;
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
