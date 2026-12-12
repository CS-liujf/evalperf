<script lang="ts" setup>
import type { DataTableColumns } from 'naive-ui'
import {
  NAlert,
  NButton,
  NCard,
  NCollapse,
  NCollapseItem,
  NDataTable,
  NDescriptions,
  NDescriptionsItem,
  NEmpty,
  NFlex,
  NPagination,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NSkeleton,
  NSpin,
  NStatistic,
  NTabPane,
  NTabs,
} from 'naive-ui'
import { computed, h, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, format } from '../../api/client'
import type {
  PerfDetailResponse,
  PerfInlineAccuracyResponse,
  PerfRequestMetricsResponse,
  PerfRequestsResponse,
  PerfRunItem,
  PerfRunsListResponse,
  PerfWorkloadThroughputRow,
} from '../../api/generated/contracts'
import ChartCard from '../../charts/ChartCard.vue'
import DataGrid from '../../components/DataGrid.vue'
import RequestConversation from '../../components/RequestConversation.vue'
import {
  TURN_PROFILE_GUIDE_MD,
  turnProfileContextSpec,
  turnProfileTimingSpec,
  WALL_CLOCK_TIMELINE_GUIDE_MD,
  wallClockTimelineSpec,
} from '../../domain/perf/multiTraceCharts'
import { percentileCharts as describePercentileCharts } from '../../domain/perf/percentileCharts'
import { resolveProvider } from '../../domain/perf/providerResolution'
import { requestCharts as describeRequestCharts } from '../../domain/perf/requestCharts'
import { sweepCharts as describeSweepCharts } from '../../domain/perf/sweepCharts'
import { buildTraceIdentityMap } from '../../domain/perf/traceMatch'
import { rootPath } from '../../state'
import InlineAccuracyCard from './InlineAccuracyCard.vue'
import TracesOverviewCard from './TracesOverviewCard.vue'

const route = useRoute()
const router = useRouter()
const root = computed(() => (typeof route.query.root_path === 'string' ? route.query.root_path : rootPath.value))
const path = computed(() => (typeof route.query.path === 'string' ? route.query.path : ''))
const detail = ref<PerfDetailResponse>()
const runs = ref<PerfRunItem[]>([])
const selected = ref('')
const tab = ref('runs')
const error = ref('')
const requestError = ref('')
const loading = ref(false)
const loadingRequests = ref(false)
const requests = ref<PerfRequestsResponse>()
const status = ref('all')
const page = ref(1)
const pageSize = ref(50)
const selectedTraceId = ref<string | null>(null)
const allViewMode = ref<'auto' | 'overview' | 'sequence'>('auto')
let detailController: AbortController | undefined
let requestController: AbortController | undefined
const run = computed(() => runs.value.find((r) => r.dir_name === selected.value))
// Fields already shown in the top report header card (or page title).
const HEADER_BASIC_KEYS = new Set([
  'Alias',
  'Model',
  'Model Name',
  'Provider',
  'Protocol',
  'Endpoint',
  'API URL',
  'API Host',
  'API Type',
  'Dataset',
  'Total Requests',
])
const HEADER_CONFIG_KEYS = new Set(['api', 'dataset'])
const CONFIG_LABELS: Record<string, string> = {
  parallel: 'Parallel',
  number: 'Number',
  rate: 'Request Rate',
  max_tokens: 'Max Tokens',
  min_tokens: 'Min Tokens',
  max_prompt_length: 'Max Prompt Length',
  min_prompt_length: 'Min Prompt Length',
}
const identity = computed(() => resolveProvider(detail.value ?? {}))
const endpoint = computed(() => readEndpoint(detail.value?.basic_info))
// Merge basic_info and configuration into one deduplicated Overview card.
const overviewBasicInfo = computed<Array<[string, string]>>(() => {
  const entries: Array<[string, string]> = []
  for (const [key, value] of Object.entries(detail.value?.basic_info || {})) {
    if (!HEADER_BASIC_KEYS.has(key)) entries.push([key, value])
  }
  for (const [key, rawValue] of Object.entries(detail.value?.configuration || {})) {
    if (HEADER_CONFIG_KEYS.has(key)) continue
    const label = CONFIG_LABELS[key] ?? key
    let value = String(rawValue)
    if (key === 'rate') {
      const parts = value.split(',').map((s) => s.trim())
      if (parts.length > 0 && parts.every((p) => Number(p) === -1)) value = 'Closed loop'
    }
    entries.push([label, value])
  }
  return entries
})
const inputOnly = computed(
  () => detail.value?.is_embedding || ['systemone', 'autotrust'].includes(detail.value?.api_type || ''),
)
const percentileColumns = computed(() =>
  (run.value?.percentile_columns || []).filter((c) => !inputOnly.value || !/TTFT|TPOT|ITL/i.test(c)),
)
const percentileRows = computed(() =>
  (run.value?.percentile_rows || []).map((row) =>
    Object.fromEntries((run.value?.percentile_columns || []).map((c, i) => [c, row[i]])),
  ),
)
// Rename the backend's '#' column to 'Index' for display and export.
const requestColumns = computed(() =>
  (requests.value?.columns || [])
    .map((c) => (c === '#' ? 'Index' : c))
    .filter((c) => !inputOnly.value || !/TTFT|TPOT|ITL/i.test(c)),
)
const summaryTable = ref<{ exportCsv: () => void } | null>(null)
function exportSummary() {
  summaryTable.value?.exportCsv()
}
const requestsTable = ref<{ exportCsv: () => void } | null>(null)
function exportRequests() {
  requestsTable.value?.exportCsv()
}
const requestRows = computed(() => (requests.value?.rows || []).map((row) => ({ ...row, Index: row['#'] })))
// What an expanded request row shows: its conversation, loaded when the row is opened.
// The row's database id is used rather than its position, which changes with the status filter.
function expandRequest(row: Record<string, unknown>) {
  return h(RequestConversation, { root: root.value, path: path.value, run: selected.value, rowId: Number(row._rowid) })
}
const SUMMARY_COLUMN_LABELS: Record<string, string> = {
  concurrency: 'Parallel',
  request_rate: 'Req. rate',
}
function summaryColumnLabel(col: { key: string; label: string }): string {
  return SUMMARY_COLUMN_LABELS[col.key] ?? col.label
}
const summaryColumns = computed(() => detail.value?.summary_columns.map(summaryColumnLabel) || [])
const summaryRows = computed(
  () =>
    detail.value?.summary_rows.map((row) =>
      Object.fromEntries(
        detail.value!.summary_columns.map((c) => {
          const raw = row.values[c.key]
          if (c.key === 'request_rate' && (raw === null || raw === undefined || Number(raw) === -1)) {
            return [summaryColumnLabel(c), 'Closed loop']
          }
          return [summaryColumnLabel(c), raw]
        }),
      ),
    ) || [],
)
// The request charts are drawn on the page from every request of the run; the table is paged.
const metrics = ref<PerfRequestMetricsResponse>()
const metricsError = ref('')
const loadingMetrics = ref(false)
let metricsController: AbortController | undefined
const inlineAccuracy = ref<PerfInlineAccuracyResponse>()
const inlineAccuracyError = ref('')
const loadingInlineAccuracy = ref(false)
let inlineAccuracyController: AbortController | undefined
const traces = computed(() => metrics.value?.traces ?? [])
const hasMultipleTraces = computed(() => traces.value.length > 1)
const traceIdentityMap = computed(() => buildTraceIdentityMap(traces.value))
const workloadThroughput = computed(() => metrics.value?.workload_throughput ?? [])
const workloadColumns: DataTableColumns<PerfWorkloadThroughputRow> = [
  { title: 'Throughput Metric', key: 'metric', minWidth: 180 },
  { title: 'Overall', key: 'overall', align: 'right', render: (r) => format(r.overall, 2) },
  { title: 'Steady State', key: 'steady_state', align: 'right', render: (r) => format(r.steady_state, 2) },
  { title: 'Last Window', key: 'last_window', align: 'right', render: (r) => format(r.last_window, 2) },
]
const effectiveParallel = computed(() => metrics.value?.parallel ?? run.value?.parallel ?? 1)
const runTimelineSpec = computed(() => {
  if (!metrics.value?.requests?.length) return undefined
  if (!hasMultipleTraces.value && effectiveParallel.value <= 1) return undefined
  return wallClockTimelineSpec(metrics.value.requests, {
    inputOnly: inputOnly.value,
    hasCachedTokens: metrics.value.has_cached_tokens ?? false,
  })
})
const runTimelineTitle = computed(() =>
  effectiveParallel.value > 1 ? 'Concurrency, Throughput & Latency over Time' : 'Throughput & Latency over Time',
)
const runTurnProfileCharts = computed(() => {
  if (!metrics.value?.requests?.length || !hasMultipleTraces.value || inputOnly.value) return []
  const out: Array<{ id: string; title: string; spec: NonNullable<ReturnType<typeof turnProfileTimingSpec>> }> = []
  const timing = turnProfileTimingSpec(metrics.value.requests)
  if (timing) out.push({ id: 'turn_timing', title: 'Turn Profile — TTFT & TPOT (P50 / P90)', spec: timing })
  const context = turnProfileContextSpec(metrics.value.requests, metrics.value.has_cached_tokens ?? false)
  if (context) {
    out.push({
      id: 'turn_context',
      title: metrics.value.has_cached_tokens
        ? 'Turn Profile — Prompt & Cache Hit (P50)'
        : 'Turn Profile — Tokens (P50)',
      spec: context,
    })
  }
  return out
})
const runMetricsExpanded = ref<string[]>([
  'workload_throughput',
  'run_timeline',
  'turn_profile',
  'percentile_charts',
  'percentile_table',
])
const showSequentialViewToggle = computed(
  () => hasMultipleTraces.value && !selectedTraceId.value && effectiveParallel.value <= 1,
)
const effectiveAllMode = computed<'overview' | 'sequence'>(() => {
  if (allViewMode.value !== 'auto') return allViewMode.value
  return effectiveParallel.value > 1 || traces.value.length > 5 ? 'overview' : 'sequence'
})
const traceOptions = computed(() => [
  { label: `All traces (${traces.value.length})`, value: '__all__' },
  ...traces.value.map((t, idx) => {
    const id = traceIdentityMap.value.get(t.trace_id)
    const rep = id && id.repeat > 1 ? ` #${id.repeat}` : ''
    return {
      label: `#${idx + 1} ${t.conversation_id || t.trace_id}${rep} · ${t.turn_count} turns · ${format(t.trace_latency_s, 1)}s`,
      value: t.trace_id,
    }
  }),
])
const traceSelectValue = computed(() => selectedTraceId.value ?? '__all__')
function changeTrace(value: string) {
  selectedTraceId.value = value === '__all__' ? null : value
}
const requestCharts = computed(() =>
  describeRequestCharts(metrics.value?.requests, {
    inputOnly: inputOnly.value,
    hasCachedTokens: metrics.value?.has_cached_tokens ?? false,
    parallel: effectiveParallel.value,
    traces: traces.value,
    selectedTraceId: selectedTraceId.value,
    allViewMode: allViewMode.value,
  }),
)
const percentileCharts = computed(() => describePercentileCharts(percentileRows.value, inputOnly.value))
const metricsCache = new Map<string, PerfRequestMetricsResponse>()
const inlineAccuracyCache = new Map<string, PerfInlineAccuracyResponse>()
function runCacheKey(runName: string): string {
  return `${root.value}\0${path.value}\0${runName}`
}
async function loadMetrics(force = false) {
  metricsController?.abort()
  if (!selected.value) return
  const key = runCacheKey(selected.value)
  if (!force) {
    const cached = metricsCache.get(key)
    if (cached) {
      metrics.value = cached
      metricsError.value = ''
      loadingMetrics.value = false
      return
    }
  }
  const current = new AbortController()
  metricsController = current
  loadingMetrics.value = true
  metricsError.value = ''
  try {
    const res = await api<PerfRequestMetricsResponse>(
      '/api/v1/perf/request-metrics',
      { root_path: root.value, path: path.value, run: selected.value },
      current.signal,
    )
    if (!current.signal.aborted) {
      metricsCache.set(key, res)
      metrics.value = res
    }
  } catch (e) {
    if (!current.signal.aborted) {
      metrics.value = undefined
      metricsError.value = e instanceof Error ? e.message : String(e)
    }
  } finally {
    if (!current.signal.aborted) loadingMetrics.value = false
  }
}
async function loadInlineAccuracy(force = false) {
  inlineAccuracyController?.abort()
  if (!selected.value || !run.value?.has_inline_accuracy) {
    inlineAccuracy.value = undefined
    inlineAccuracyError.value = ''
    loadingInlineAccuracy.value = false
    return
  }
  const key = runCacheKey(selected.value)
  if (!force) {
    const cached = inlineAccuracyCache.get(key)
    if (cached) {
      inlineAccuracy.value = cached
      inlineAccuracyError.value = ''
      loadingInlineAccuracy.value = false
      return
    }
  }
  const current = new AbortController()
  inlineAccuracyController = current
  loadingInlineAccuracy.value = true
  inlineAccuracyError.value = ''
  try {
    const res = await api<PerfInlineAccuracyResponse>(
      '/api/v1/perf/inline-accuracy',
      { root_path: root.value, path: path.value, run: selected.value },
      current.signal,
    )
    if (!current.signal.aborted) {
      inlineAccuracyCache.set(key, res)
      inlineAccuracy.value = res
    }
  } catch (e) {
    if (!current.signal.aborted) {
      inlineAccuracy.value = undefined
      inlineAccuracyError.value = e instanceof Error ? e.message : String(e)
    }
  } finally {
    if (!current.signal.aborted) loadingInlineAccuracy.value = false
  }
}
const sweepCharts = computed(() => describeSweepCharts(detail.value?.summary_rows ?? [], inputOnly.value))
async function load() {
  detailController?.abort()
  requestController?.abort()
  metricsController?.abort()
  inlineAccuracyController?.abort()
  const current = new AbortController()
  detailController = current
  loading.value = true
  error.value = ''
  detail.value = undefined
  runs.value = []
  selected.value = ''
  metricsCache.clear()
  inlineAccuracyCache.clear()
  requests.value = undefined
  metrics.value = undefined
  inlineAccuracy.value = undefined
  inlineAccuracyError.value = ''
  if (!path.value) {
    error.value = 'The URL is missing the path parameter'
    loading.value = false
    return
  }
  try {
    const [d, r] = await Promise.all([
      api<PerfDetailResponse>('/api/v1/perf/detail', { root_path: root.value, path: path.value }, current.signal),
      api<PerfRunsListResponse>('/api/v1/perf/runs', { root_path: root.value, path: path.value }, current.signal),
    ])
    if (current.signal.aborted) return
    detail.value = d
    runs.value = r.runs
    tab.value = d.num_runs > 1 ? 'overview' : 'runs'
    selected.value = r.runs[0]?.dir_name || ''
  } catch (e) {
    if (!current.signal.aborted) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}
async function loadRequests() {
  requestController?.abort()
  if (!selected.value) return
  const current = new AbortController()
  requestController = current
  loadingRequests.value = true
  requestError.value = ''
  try {
    requests.value = await api<PerfRequestsResponse>(
      '/api/v1/perf/requests',
      {
        root_path: root.value,
        path: path.value,
        run: selected.value,
        status: status.value === 'all' ? undefined : status.value,
        trace_id: selectedTraceId.value || undefined,
        page: page.value,
        page_size: pageSize.value,
      },
      current.signal,
    )
  } catch (e) {
    if (!current.signal.aborted) {
      requests.value = undefined
      requestError.value = e instanceof Error ? e.message : String(e)
    }
  } finally {
    if (!current.signal.aborted) loadingRequests.value = false
  }
}
watch(
  () => [root.value, path.value],
  () => {
    void load()
  },
  { immediate: true },
)
watch(selected, () => {
  page.value = 1
  status.value = 'all'
  selectedTraceId.value = null
  allViewMode.value = 'auto'
  runMetricsExpanded.value = [
    'workload_throughput',
    'run_timeline',
    'turn_profile',
    'percentile_charts',
    'percentile_table',
  ]
  // Keep previous run's metrics/inlineAccuracy mounted while fetching an uncached run
  // so Workload Throughput / Timeline / Turn Profile never unmount and jump the layout.
  const key = selected.value ? runCacheKey(selected.value) : ''
  const cachedMetrics = key ? metricsCache.get(key) : undefined
  if (cachedMetrics) metrics.value = cachedMetrics
  const cachedInline = key ? inlineAccuracyCache.get(key) : undefined
  if (cachedInline) inlineAccuracy.value = cachedInline
  inlineAccuracyError.value = ''
  void loadRequests()
  void loadMetrics()
  void loadInlineAccuracy()
})
watch(selectedTraceId, () => {
  page.value = 1
  void loadRequests()
})
watch([page, status, pageSize], () => {
  void loadRequests()
})
function changeStatus(value: string) {
  page.value = 1
  status.value = value
}
function changeSize(value: number) {
  page.value = 1
  pageSize.value = value
}
function readEndpoint(info?: Record<string, string> | null): string {
  return info?.Endpoint?.trim() || info?.['API Host']?.trim() || '—'
}
function back() {
  router.push({ path: '/performance', query: { root_path: root.value } })
}
onBeforeUnmount(() => {
  detailController?.abort()
  requestController?.abort()
  metricsController?.abort()
  inlineAccuracyController?.abort()
})
</script>
<template>
  <n-button text class="back-link" @click="back">← Performance reports</n-button>
  <n-alert v-if="error" type="error" title="Failed to load report">{{ error }} <n-button @click="load">Retry</n-button></n-alert>
  <n-spin :show="loading">
    <div v-if="detail">
      <n-card :bordered="false" class="section report-header-card">
        <div class="page-heading">
          <div>
            <h1>{{ detail?.alias || detail?.model || 'Performance report' }}</h1>
            <p class="muted report-path">{{ path }}</p>
          </div>
        </div>
        <n-descriptions label-placement="left" size="small" bordered :column="4">
          <n-descriptions-item label="Model Name">{{ detail.model || '—' }}</n-descriptions-item>
          <n-descriptions-item label="Provider">{{ identity.provider }}</n-descriptions-item>
          <n-descriptions-item label="Protocol">{{ identity.protocol }}</n-descriptions-item>
          <n-descriptions-item label="Endpoint">{{ endpoint }}</n-descriptions-item>
          <n-descriptions-item label="Dataset">{{ detail.dataset }}</n-descriptions-item>
          <n-descriptions-item label="API">{{ detail.api_type }}</n-descriptions-item>
          <n-descriptions-item label="Runs">{{ detail.num_runs }}</n-descriptions-item>
          <n-descriptions-item label="Requests">{{ format(detail.total_requests, 0) }}</n-descriptions-item>
          <n-descriptions-item v-for="[key, value] in overviewBasicInfo" :key="key" :label="key">{{
            value
          }}</n-descriptions-item>
        </n-descriptions>
      </n-card>
      <n-tabs v-model:value="tab" type="line" animated>
        <n-tab-pane name="overview" tab="Overview" display-directive="if">
          <n-card title="Summary" :bordered="false" class="section">
            <template #header-extra>
              <n-button size="small" quaternary type="info" @click="exportSummary">Download CSV</n-button>
            </template>
            <n-collapse :default-expanded-names="detail.num_runs > 1 ? ['summary_table', 'summary_charts'] : ['summary_table']">
              <n-collapse-item name="summary_table" title="Table">
                <data-grid :exportable="false" ref="summaryTable" name="summary" :columns="summaryColumns" :rows="summaryRows" />
              </n-collapse-item>
              <n-collapse-item v-if="detail.num_runs > 1" name="summary_charts" title="Charts">
                <div class="charts-grid">
                  <chart-card
                    v-for="chart in sweepCharts"
                    :key="chart.id"
                    :title="chart.title"
                    :spec="chart.spec"
                    :uid="chart.id"
                    :columns="summaryColumns"
                    :rows="summaryRows"
                  />
                </div>
              </n-collapse-item>
            </n-collapse>
          </n-card>
        </n-tab-pane>
        <n-tab-pane name="runs" tab="Runs" display-directive="if">
          <n-card :bordered="false" class="section">
            <n-flex justify="space-between" align="center" :size="32" :wrap="true"><n-select v-model:value="selected"
                :options="runs.map(r => ({ label: r.name, value: r.dir_name }))"
                style="min-width: 220px; max-width: 440px" /><n-flex v-if="run" align="center" :size="100" :wrap="true"
                class="run-stats"><n-statistic label="Parallel">{{ run.parallel === -1 ? 'INF' : run.parallel
                }}</n-statistic><n-statistic label="Number of requests" :value="run.total_requests" /><n-statistic
                label="Request rate">{{ run.rate === null || run.rate === -1 ? 'Closed loop' : `${run.rate} req/s`
                }}</n-statistic></n-flex></n-flex>
          </n-card>
          <template v-if="run">
            <n-card
              v-if="workloadThroughput.length || runTimelineSpec || runTurnProfileCharts.length || percentileRows.length"
              title="Run Metrics"
              :bordered="false"
              class="section"
            >
              <n-collapse v-model:expanded-names="runMetricsExpanded">
                <n-collapse-item v-if="workloadThroughput.length" name="workload_throughput" title="Workload Throughput">
                  <div v-if="loadingMetrics" class="table-skeleton">
                    <n-skeleton text :repeat="4" />
                  </div>
                  <n-data-table
                    v-else
                    size="small"
                    :columns="workloadColumns"
                    :data="workloadThroughput"
                    :row-key="(r: PerfWorkloadThroughputRow) => r.metric"
                    :bordered="false"
                  />
                </n-collapse-item>
                <n-collapse-item v-if="runTimelineSpec" name="run_timeline" title="Timeline">
                  <chart-card
                    :title="runTimelineTitle"
                    :spec="runTimelineSpec"
                    :uid="`${selected}-run-timeline`"
                    :loading="loadingMetrics"
                    :error="metricsError"
                    :columns="requestColumns"
                    :rows="requestRows"
                    :help-markdown="WALL_CLOCK_TIMELINE_GUIDE_MD"
                    @retry="loadMetrics(true)"
                  />
                </n-collapse-item>
                <n-collapse-item v-if="runTurnProfileCharts.length" name="turn_profile" title="Turn Profile">
                  <div class="charts-grid">
                    <chart-card
                      v-for="chart in runTurnProfileCharts"
                      :key="chart.id"
                      :title="chart.title"
                      :spec="chart.spec"
                      :uid="`${selected}-${chart.id}`"
                      :loading="loadingMetrics"
                      :error="metricsError"
                      :columns="requestColumns"
                      :rows="requestRows"
                      :help-markdown="TURN_PROFILE_GUIDE_MD"
                      @retry="loadMetrics(true)"
                    />
                  </div>
                </n-collapse-item>
                <n-collapse-item v-if="percentileRows.length" name="percentile_charts" title="Percentiles · Charts">
                  <div class="charts-grid"><chart-card v-for="chart in percentileCharts" :key="chart.id" :title="chart.title"
                      :spec="chart.spec" :columns="percentileColumns" :rows="percentileRows" /></div>
                </n-collapse-item>
                <n-collapse-item v-if="percentileRows.length" name="percentile_table" title="Percentiles · Table">
                  <data-grid name="percentiles" :columns="percentileColumns" :rows="percentileRows" />
                </n-collapse-item>
              </n-collapse>
            </n-card>
            <traces-overview-card
              v-if="hasMultipleTraces"
              class="section"
              :traces="traces"
              :parallel="effectiveParallel"
              :selected-trace-id="selectedTraceId"
              :trace-summary="metrics?.trace_summary"
              :inline-accuracy="inlineAccuracy"
              @update:selected-trace-id="selectedTraceId = $event"
            />
            <inline-accuracy-card
              v-if="run.has_inline_accuracy"
              class="section"
              :root="root"
              :path="path"
              :run="selected"
              :report="inlineAccuracy"
              :loading="loadingInlineAccuracy"
              :error="inlineAccuracyError"
              :traces="traces"
              :selected-trace-id="selectedTraceId"
              @retry="loadInlineAccuracy(true)"
              @update:selected-trace-id="selectedTraceId = $event"
            />
            <n-card title="Requests" :bordered="false">
              <template v-if="hasMultipleTraces" #header-extra>
                <n-flex align="center" :size="10" :wrap="true">
                  <n-radio-group
                    v-if="showSequentialViewToggle"
                    :value="effectiveAllMode"
                    size="small"
                    @update:value="allViewMode = $event"
                  >
                    <n-radio-button value="sequence">Sequence</n-radio-button>
                    <n-radio-button value="overview">Overview</n-radio-button>
                  </n-radio-group>
                  <n-select
                    :value="traceSelectValue"
                    :options="traceOptions"
                    size="small"
                    filterable
                    style="min-width: 240px; max-width: 380px"
                    @update:value="changeTrace"
                  />
                </n-flex>
              </template>
              <template v-if="run.has_requests">
                <n-collapse :default-expanded-names="['request_charts', 'requests_table']">
                  <n-collapse-item name="request_charts" title="Charts">
                    <div class="charts-grid"><chart-card v-for="chart in requestCharts" :key="`${selectedTraceId ?? 'all'}-${chart.id}`" :title="chart.title"
                        :class="{ 'wide-chart': chart.wide }" :spec="chart.spec" :note="chart.note" :uid="`${selectedTraceId ?? 'all'}-${chart.id}`"
                        :loading="loadingMetrics" :error="metricsError" :columns="requestColumns" :rows="requestRows"
                        @retry="loadMetrics(true)" /></div>
                  </n-collapse-item>
                  <n-collapse-item name="requests_table" title="Table">
                    <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="section"><n-select :value="status" @update:value="changeStatus" style="width:180px"
                        :options="[{ label: 'All requests', value: 'all' }, { label: 'Success', value: 'success' }, { label: 'Failed', value: 'failed' }]" /><span
                        class="muted">{{ requests?.total || 0 }} matching requests · {{ selectedTraceId ? 'Filtered to selected trace' : 'Charts show the complete run' }}</span><n-button size="small"
                        quaternary type="info" @click="exportRequests">Download CSV</n-button>
                    </n-flex>
                    <n-alert v-if="requestError" type="error" class="section">{{ requestError }} <n-button
                        @click="loadRequests">Retry</n-button></n-alert>
                    <data-grid ref="requestsTable" :exportable="false" :paged="false" row-key="Index" :expand="expandRequest" name="requests" :columns="requestColumns"
                      :rows="requestRows" :loading="loadingRequests" />
                    <n-pagination class="pagination" v-model:page="page" :page-size="pageSize"
                      :item-count="requests?.total || 0" show-size-picker :page-sizes="[25, 50, 100, 200]"
                      @update:page-size="changeSize" />
                  </n-collapse-item>
                </n-collapse>
              </template><n-empty v-else description="This run has no request database" />
            </n-card>
          </template><n-empty v-else description="No run is available" />
        </n-tab-pane>
      </n-tabs>
    </div>
    <div v-else class="loading-placeholder" />
  </n-spin>
</template>
<style scoped>
.page-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  margin-bottom: 18px;
}

h1 {
  margin: 8px 0;
  font-size: 30px;
  letter-spacing: -.7px;
  line-height: 1.3;
  overflow-wrap: anywhere;
}

p {
  margin: 6px 0;
}

.eyebrow {
  color: var(--muted);
  letter-spacing: 2px;
  font-size: 10px;
  font-weight: 600;
}

.report-path {
  overflow-wrap: anywhere;
  font-size: 14px;
  font-family: v-mono, ui-monospace, Consolas, monospace;
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}

.toolbar>.n-input {
  flex: 1;
  min-width: 180px;
}

.toolbar-actions {
  margin-left: auto;
}

.run-stats :deep(.n-statistic__value) { font-variant-numeric: tabular-nums; }
.section {
  margin-bottom: 20px;
}

.inner-section {
  margin-top: 22px;
}

.charts-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
  align-items: start;
}

/* A chart with stacked panels reads better across the whole row. */
.charts-grid > .wide-chart {
  grid-column: 1 / -1;
}

.pagination {
  margin-top: 18px;
  justify-content: flex-end;
}

.back-link {
  margin-bottom: 20px;
  font-size: 16px;
}

.loading-placeholder {
  min-height: 250px;
}
.table-skeleton {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 8px 4px;
}

@media (max-width: 1000px) {
  .charts-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 600px) {
  h1 {
    font-size: 24px;
  }

  .page-heading {
    align-items: flex-start;
  }
}
</style>
