<script lang="tsx" setup>
import { GitCompareOutline } from '@vicons/ionicons-v5'
import {
  type DataTableColumns,
  NAlert,
  NButton,
  NCard,
  NDataTable,
  NDivider,
  NEmpty,
  NFlex,
  NIcon,
  NInput,
  NInputGroup,
  NNumberAnimation,
  NSpace,
  NStatistic,
  NTag,
  NTooltip,
  useDialog,
  useMessage,
} from 'naive-ui'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, format } from '../../api/client'
import type { ListPerfRunsResponse, PerfRunSummary } from '../../api/generated/contracts'
import { rootPath } from '../../state'

const route = useRoute()
const router = useRouter()
const dialog = useDialog()
const message = useMessage()
if (typeof route.query.root_path === 'string') rootPath.value = route.query.root_path
const draftRoot = ref(rootPath.value)
const search = ref('')
const runs = ref<PerfRunSummary[]>([])
const checked = ref<Array<string | number>>([])
const loading = ref(false)
const error = ref('')
let controller: AbortController | undefined

const filtered = computed(() => {
  const q = search.value.toLowerCase().trim()
  return runs.value.filter(
    (run) =>
      !q ||
      [
        run.model,
        run.alias,
        run.description,
        run.path,
        run.dataset,
        run.api_type,
        run.api_host,
        run.provider,
        run.protocol,
      ].some((v) => v?.toLowerCase().includes(q)),
  )
})
const totalRequests = computed(() => runs.value.reduce((n, r) => n + r.total_requests, 0))
const modelCount = computed(() => new Set(runs.value.map((r) => r.model).filter(Boolean)).size)
const datasetCount = computed(() => new Set(runs.value.map((r) => r.dataset).filter(Boolean)).size)
function reportHref(run: PerfRunSummary): string {
  return router.resolve({ path: '/perf-report', query: { path: run.path, root_path: rootPath.value } }).href
}
const hasAnyDescription = computed(() => runs.value.some((r) => Boolean(r.description?.trim())))
const baseColumns: DataTableColumns<PerfRunSummary> = [
  {
    title: 'Report',
    key: 'model',
    minWidth: 270,
    align: 'center',
    cellProps: () => ({ class: 'report-link-cell' }),
    render: (row) => (
      <a href={reportHref(row)} target="_blank" rel="noopener" class="report-cell-link">
        <span class="model-name report-link-title">{row.alias || row.model || row.dataset}</span>
        <span class="table-caption">{row.path}</span>
      </a>
    ),
  },
  { title: 'Dataset', key: 'dataset', minWidth: 160, align: 'center', ellipsis: { tooltip: true } },
  {
    title: 'API',
    key: 'api_type',
    width: 80,
    align: 'center',
    render: (row) => (
      <NTag size="small" bordered={false}>
        {row.api_type}
      </NTag>
    ),
  },
  {
    title: 'Endpoint',
    key: 'api_host',
    minWidth: 165,
    align: 'center',
    ellipsis: { tooltip: true },
    render: (row) => row.api_host || '—',
  },
  {
    title: 'Requests',
    key: 'total_requests',
    width: 110,
    align: 'center',
    render: (row) => format(row.total_requests, 0),
  },
  {
    title: 'Success',
    key: 'success_rate',
    width: 105,
    align: 'center',
    render: (row) => `${format(row.success_rate, 1)}%`,
  },
  {
    title: 'Best RPS',
    key: 'best_rps',
    width: 110,
    align: 'center',
    sorter: (a: PerfRunSummary, b: PerfRunSummary) => a.best_rps - b.best_rps,
    render: (row) => format(row.best_rps, 3),
  },
  {
    title: 'Latency (s)',
    key: 'best_latency',
    width: 115,
    align: 'center',
    sorter: (a: PerfRunSummary, b: PerfRunSummary) => a.best_latency - b.best_latency,
    render: (row) => format(row.best_latency, 3),
  },
  {
    title: 'Created',
    key: 'timestamp',
    minWidth: 165,
    align: 'center',
    sorter: (a: PerfRunSummary, b: PerfRunSummary) => a.timestamp.localeCompare(b.timestamp),
    render: (row) => {
      // A run started from the Tasks page records its start with microseconds; a command-line run
      // does not. Show whole seconds either way.
      const [date = '—', time = ''] = (row.timestamp || '').split('T')
      return (
        <NFlex vertical align="center" size={2}>
          <span>{date}</span>
          <span>{time.slice(0, 8)}</span>
        </NFlex>
      )
    },
  },
]
const columns = computed<DataTableColumns<PerfRunSummary>>(() => {
  const leading: DataTableColumns<PerfRunSummary> = [{ type: 'selection' }]
  if (hasAnyDescription.value) {
    leading.push({
      type: 'expand',
      expandable: (row) => Boolean(row.description?.trim()),
      renderExpand: (row) => (
        <div class="report-description">
          <span class="report-description-label">Description</span>
          <p class="report-description-text">{row.description}</p>
        </div>
      ),
    })
  }
  return [...leading, ...baseColumns]
})
async function load() {
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  error.value = ''
  try {
    const result = await api<ListPerfRunsResponse>('/api/v1/perf/list', { root_path: rootPath.value }, current.signal)
    runs.value = result.runs
    checked.value = checked.value.filter((key) => runs.value.some((r) => r.path === key))
  } catch (e) {
    if (!current.signal.aborted) error.value = String(e instanceof Error ? e.message : e)
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}
function scan() {
  if (!draftRoot.value.trim()) return
  const next = draftRoot.value.trim()
  router.replace({ path: '/performance', query: { root_path: next } })
  if (rootPath.value === next) void load()
  else rootPath.value = next
}
function compareSelected() {
  if (checked.value.length !== 2) return
  const selectedRuns = checked.value
    .map((key) => runs.value.find((r) => r.path === String(key)))
    .filter((r): r is PerfRunSummary => Boolean(r))
  if (selectedRuns.length !== 2) return
  // Place the older run first so it defaults to Baseline.
  const ordered = [...selectedRuns].sort((a, b) => (a.timestamp || '').localeCompare(b.timestamp || ''))
  const resolved = router.resolve({
    path: '/perf-compare',
    query: {
      paths: ordered.map((r) => r.path).join(';'),
      baseline: ordered[0].path,
      root_path: rootPath.value,
    },
  })
  window.open(resolved.href, '_blank', 'noopener')
}
function remove() {
  dialog.warning({
    title: 'Delete performance reports',
    content: `Permanently delete ${checked.value.length} selected report(s) and their data. This cannot be undone.`,
    positiveText: 'Delete',
    negativeText: 'Cancel',
    onPositiveClick: async () => {
      let count = 0
      try {
        for (const path of [...checked.value]) {
          await api('/api/v1/perf/run', { root_path: rootPath.value, path }, undefined, 'DELETE')
          count++
        }
        message.success(`Deleted ${count} report(s)`)
      } catch (e) {
        message.error(`Deleted ${count} report(s); the rest were not deleted: ${e instanceof Error ? e.message : e}`)
      } finally {
        await load()
      }
    },
  })
}
watch(
  rootPath,
  () => {
    draftRoot.value = rootPath.value
    checked.value = []
    void load()
  },
  { immediate: true },
)
watch(
  () => route.query.root_path,
  (value) => {
    if (typeof value === 'string' && value !== rootPath.value) rootPath.value = value
  },
)
onBeforeUnmount(() => controller?.abort())
</script>
<template>
  <n-flex vertical :size="20">
    <div class="page-heading"><div><h1>Performance</h1><p class="muted">Browse performance test runs and inspect latency, throughput and per-request behaviour.</p></div></div>
    <n-card title="Overview" :bordered="false">
      <div class="overview-layout">
        <div class="overview-left">
          <label class="field-label" for="output-root">Outputs directory</label>
          <n-input-group class="scan-input-group">
            <n-input
              id="output-root"
              v-model:value="draftRoot"
              placeholder="Outputs directory on the server"
              @keyup.enter="scan"
            />
            <n-button type="info" :loading="loading" @click="scan">Scan</n-button>
          </n-input-group>
        </div>

        <n-flex align="center" :size="24" :wrap="true" class="stats-row">
          <n-statistic label="Reports"><n-number-animation :from="0" :to="runs.length" /></n-statistic>
          <n-divider vertical />
          <n-statistic label="Total requests"><n-number-animation :from="0" :to="totalRequests" /></n-statistic>
          <n-divider vertical />
          <n-statistic label="Models"><n-number-animation :from="0" :to="modelCount" /></n-statistic>
          <n-divider vertical />
          <n-statistic label="Datasets"><n-number-animation :from="0" :to="datasetCount" /></n-statistic>
        </n-flex>
      </div>
    </n-card>
    <n-alert v-if="error" type="error" title="Failed to load reports">{{ error }} <n-button size="small" @click="load">Retry</n-button></n-alert>
    <n-card title="Performance reports" :bordered="false">
      <div class="toolbar section"><n-input v-model:value="search" clearable placeholder="Search model or dataset…" style="max-width: 420px" /><n-space class="toolbar-actions"><n-tooltip :disabled="checked.length === 2" trigger="hover"><template #trigger><span style="display: inline-block"><n-button type="info" secondary :disabled="checked.length !== 2" @click="compareSelected"><template #icon><n-icon :component="GitCompareOutline" /></template>Compare {{ checked.length === 2 ? '(2)' : '' }}</n-button></span></template>Select exactly 2 reports to compare</n-tooltip><n-button type="error" secondary :disabled="!checked.length" @click="remove">Delete {{ checked.length || '' }}</n-button></n-space></div>
      <n-data-table v-model:checked-row-keys="checked" :row-key="(r: PerfRunSummary) => r.path" :columns="columns" :data="filtered" :loading="loading" :bordered="false" :pagination="{pageSize: 20}"><template #empty><n-empty description="No performance reports in this directory, or none match the search." /></template></n-data-table>
    </n-card>
  </n-flex>
</template>
<style scoped>
.page-heading { display: flex; align-items: center; justify-content: space-between; gap: 20px; }
h1 { margin: 8px 0; font-size: 30px; letter-spacing: -.7px; line-height: 1.3; overflow-wrap: anywhere; }
p { margin: 6px 0; }
.toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
.toolbar > .n-input { flex: 1; min-width: 180px; }
.toolbar-actions { margin-left: auto; }
.section { margin-bottom: 20px; }
/* Same metrics as n-statistic's label (14px, muted). */
.field-label { display: block; color: var(--muted); margin-bottom: 8px; font-size: 13px; }

.overview-layout {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px 36px;
  flex-wrap: wrap;
}
.overview-left {
  flex: 1 1 420px;
  min-width: 280px;
}
.scan-input-group {
  width: 90%;
}
.stats-row {
  flex-shrink: 0;
}
.stats-row :deep(.n-statistic__value) { font-variant-numeric: tabular-nums; }
:deep(.report-link-cell) {
  padding: 0 !important;
}
:deep(.report-cell-link) {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  width: 100%;
  height: 100%;
  padding: 12px;
  color: inherit;
  cursor: pointer;
}
:deep(.report-link-title) {
  transition: color 0.15s ease;
}
:deep(.report-cell-link:hover .report-link-title) {
  color: #2080f0;
  text-decoration: underline;
}
:global(.dark) :deep(.report-cell-link:hover .report-link-title) {
  color: #70c0e8;
}
:deep(.report-description) {
  padding: 4px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
:deep(.report-description-label) {
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
}
:deep(.report-description-text) {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
