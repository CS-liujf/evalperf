<script lang="ts" setup>
import {
  NAlert,
  NButton,
  NCard,
  NCollapse,
  NCollapseItem,
  NDescriptions,
  NDescriptionsItem,
  NEmpty,
  NFlex,
  NPagination,
  NSelect,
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
} from '../../api/generated/contracts'
import ChartCard from '../../charts/ChartCard.vue'
import DataGrid from '../../components/DataGrid.vue'
import PerfChart from '../../components/PerfChart.vue'
import RequestConversation from '../../components/RequestConversation.vue'
import { percentileCharts as describePercentileCharts } from '../../domain/perf/percentileCharts'
import { resolveProvider } from '../../domain/perf/providerResolution'
import { requestCharts as describeRequestCharts } from '../../domain/perf/requestCharts'
import { rootPath } from '../../state'
import InlineAccuracyCard from './InlineAccuracyCard.vue'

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
let detailController: AbortController | undefined
let requestController: AbortController | undefined
const run = computed(() => runs.value.find((r) => r.dir_name === selected.value))
// Identity fields shown in the header descriptions block.
const IDENTITY_KEYS = ['Model Name', 'Provider', 'Protocol', 'Endpoint', 'API URL', 'API Host']
const identity = computed(() => resolveProvider(detail.value ?? {}))
const endpoint = computed(() => readEndpoint(detail.value?.basic_info))
// Overview card shows the remaining basic_info entries only (no duplication with the header).
const overviewBasicInfo = computed(() =>
  Object.entries(detail.value?.basic_info || {}).filter(([key]) => !IDENTITY_KEYS.includes(key)),
)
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
const summaryColumns = computed(() => detail.value?.summary_columns.map((c) => c.label) || [])
const summaryRows = computed(
  () =>
    detail.value?.summary_rows.map((row) =>
      Object.fromEntries(detail.value!.summary_columns.map((c) => [c.label, row.values[c.key]])),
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
const requestCharts = computed(() =>
  describeRequestCharts(metrics.value?.requests, {
    inputOnly: inputOnly.value,
    hasCachedTokens: metrics.value?.has_cached_tokens ?? false,
  }),
)
const percentileCharts = computed(() => describePercentileCharts(percentileRows.value, inputOnly.value))
async function loadMetrics() {
  metricsController?.abort()
  if (!selected.value) return
  const current = new AbortController()
  metricsController = current
  loadingMetrics.value = true
  metricsError.value = ''
  try {
    metrics.value = await api<PerfRequestMetricsResponse>(
      '/api/v1/perf/request-metrics',
      { root_path: root.value, path: path.value, run: selected.value },
      current.signal,
    )
  } catch (e) {
    if (!current.signal.aborted) {
      metrics.value = undefined
      metricsError.value = e instanceof Error ? e.message : String(e)
    }
  } finally {
    if (!current.signal.aborted) loadingMetrics.value = false
  }
}
async function loadInlineAccuracy() {
  inlineAccuracyController?.abort()
  if (!selected.value || !run.value?.has_inline_accuracy) {
    inlineAccuracy.value = undefined
    inlineAccuracyError.value = ''
    loadingInlineAccuracy.value = false
    return
  }
  const current = new AbortController()
  inlineAccuracyController = current
  loadingInlineAccuracy.value = true
  inlineAccuracyError.value = ''
  try {
    inlineAccuracy.value = await api<PerfInlineAccuracyResponse>(
      '/api/v1/perf/inline-accuracy',
      { root_path: root.value, path: path.value, run: selected.value },
      current.signal,
    )
  } catch (e) {
    if (!current.signal.aborted) {
      inlineAccuracy.value = undefined
      inlineAccuracyError.value = e instanceof Error ? e.message : String(e)
    }
  } finally {
    if (!current.signal.aborted) loadingInlineAccuracy.value = false
  }
}
const sweepCharts = computed(() => [
  { id: 'latency', title: 'Latency' },
  { id: 'rps', title: 'Request throughput' },
  { id: 'throughput', title: 'Token throughput' },
  { id: 'success', title: 'Success rate' },
  ...(!inputOnly.value
    ? [
        { id: 'ttft', title: 'TTFT' },
        { id: 'tpot', title: 'TPOT' },
      ]
    : []),
])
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
  requests.value = undefined
  metrics.value = undefined
  inlineAccuracy.value = undefined
  inlineAccuracyError.value = ''
  void loadRequests()
  void loadMetrics()
  void loadInlineAccuracy()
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
        </n-descriptions>
      </n-card>
      <n-tabs v-model:value="tab" type="line" animated>
        <n-tab-pane name="overview" tab="Overview" display-directive="if">
          <n-card v-if="overviewBasicInfo.length" title="Basic information" :bordered="false"
            class="section"><n-descriptions label-placement="left" bordered :column="3"><n-descriptions-item
                v-for="[key, value] in overviewBasicInfo" :key="key" :label="key">{{ value
                }}</n-descriptions-item></n-descriptions></n-card>
          <n-card title="Summary" :bordered="false" class="section"><template #header-extra><n-button size="small"
                quaternary type="info" @click="exportSummary">Download CSV</n-button></template><data-grid
              :exportable="false" ref="summaryTable" name="summary" :columns="summaryColumns"
              :rows="summaryRows" /></n-card>
          <n-card v-if="detail.configuration" title="Configuration" :bordered="false" class="section"><n-descriptions
              label-placement="left" size="small" bordered :column="4"><n-descriptions-item
                v-for="(value, key) in detail.configuration" :key="key" :label="String(key)">{{ value
              }}</n-descriptions-item></n-descriptions></n-card>
          <n-card v-if="detail.recommendations.length" title="Recommendations" :bordered="false">
            <ul>
              <li v-for="item in detail.recommendations" :key="item">{{ item }}</li>
            </ul>
          </n-card>
        </n-tab-pane>
        <n-tab-pane v-if="detail.num_runs > 1" name="charts" tab="Charts" display-directive="if">
          <div class="charts-grid"><perf-chart v-for="chart in sweepCharts" :key="chart.id" :root="root" :path="path"
              :chart="chart.id" :title="chart.title" :columns="summaryColumns" :rows="summaryRows" /></div>
        </n-tab-pane>
        <n-tab-pane name="runs" tab="Runs" display-directive="if">
          <n-card :bordered="false" class="section">
            <n-flex justify="space-between" align="center" :size="32" :wrap="true"><n-select v-model:value="selected"
                :options="runs.map(r => ({ label: r.name, value: r.dir_name }))"
                style="min-width: 220px; max-width: 440px" /><n-flex v-if="run" align="center" :size="100" :wrap="true"
                class="run-stats"><n-statistic label="Concurrency">{{ run.parallel === -1 ? 'INF' : run.parallel
                }}</n-statistic><n-statistic label="Number of requests" :value="run.total_requests" /><n-statistic
                label="Request rate">{{ run.rate === null || run.rate === -1 ? 'Closed loop' : `${run.rate} req/s`
                }}</n-statistic></n-flex></n-flex>
          </n-card>
          <template v-if="run">
            <inline-accuracy-card v-if="run.has_inline_accuracy" class="section" :root="root" :path="path"
              :run="selected" :report="inlineAccuracy" :loading="loadingInlineAccuracy" :error="inlineAccuracyError"
              @retry="loadInlineAccuracy" />
            <n-card title="Percentiles" :bordered="false" class="section">
              <n-collapse v-if="percentileRows.length" :default-expanded-names="['percentile_charts', 'percentile_table']">
                <n-collapse-item name="percentile_charts" title="Charts">
                  <div class="charts-grid"><chart-card v-for="chart in percentileCharts" :key="chart.id" :title="chart.title"
                      :spec="chart.spec" :columns="percentileColumns" :rows="percentileRows" /></div>
                </n-collapse-item>
                <n-collapse-item name="percentile_table" title="Table">
                  <data-grid name="percentiles" :columns="percentileColumns" :rows="percentileRows" />
                </n-collapse-item>
              </n-collapse>
            </n-card>
            <n-card title="Requests" :bordered="false">
              <template v-if="run.has_requests">
                <n-collapse :default-expanded-names="['request_charts', 'requests_table']">
                  <n-collapse-item name="request_charts" title="Charts">
                    <div class="charts-grid"><chart-card v-for="chart in requestCharts" :key="chart.id" :title="chart.title"
                        :class="{ 'wide-chart': chart.wide }" :spec="chart.spec" :note="chart.note" :uid="chart.id"
                        :loading="loadingMetrics" :error="metricsError" :columns="requestColumns" :rows="requestRows"
                        @retry="loadMetrics" /></div>
                  </n-collapse-item>
                  <n-collapse-item name="requests_table" title="Table">
                    <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="section"><n-select :value="status" @update:value="changeStatus" style="width:180px"
                        :options="[{ label: 'All requests', value: 'all' }, { label: 'Success', value: 'success' }, { label: 'Failed', value: 'failed' }]" /><span
                        class="muted">{{ requests?.total || 0 }} matching requests · Charts show the complete run</span><n-button size="small"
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
