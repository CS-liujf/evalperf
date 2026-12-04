<script lang="tsx" setup>
import {
  type DataTableColumns,
  NAlert,
  NButton,
  NCard,
  NDataTable,
  NEmpty,
  NFlex,
  NInput,
  NSelect,
  NSpace,
  NStatistic,
  NTag,
  useDialog,
  useMessage,
} from 'naive-ui'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { format } from '../../api/client'
import type { ReportSummary } from '../../api/generated/contracts'
import { formatScore, metricLabel } from '../../domain/report/metricFormat'
import { rootPath } from '../../state'
import { deleteReport, listReports, rowKey, toRef } from './reportApi'

const PAGE_SIZE = 20
// Column key -> list API `sort_by` value (they differ only for the model column).
const SORT_API_FIELD: Record<string, 'model' | 'dataset' | 'time'> = {
  model_name: 'model',
  dataset_name: 'dataset',
  timestamp: 'time',
}
type SortOrder = 'ascend' | 'descend'
const route = useRoute()
const router = useRouter()
const dialog = useDialog()
const message = useMessage()
if (typeof route.query.root_path === 'string') rootPath.value = route.query.root_path

const draftRoot = ref(rootPath.value)
const search = ref(typeof route.query.search === 'string' ? route.query.search : '')
const debounced = ref('')
// null = the header shows no sorter and no sort params are sent; the backend then
// applies its own default (time, desc). Same meaning as an unsorted client-side table.
const sortColumn = ref<'model_name' | 'dataset_name' | 'timestamp' | null>(null)
const sortOrder = ref<SortOrder | null>(null)
const modelFilter = ref<string[]>([])
const datasetFilter = ref<string[]>([])
const reports = ref<ReportSummary[]>([])
const total = ref(0)
const availableModels = ref<string[]>([])
const availableDatasets = ref<string[]>([])
const page = ref(1)
const checked = ref<string[]>([])
const loading = ref(false)
const error = ref('')
let controller: AbortController | undefined
let searchTimer: ReturnType<typeof setTimeout> | undefined

async function load() {
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  error.value = ''
  try {
    const sortBy = sortColumn.value ? SORT_API_FIELD[sortColumn.value] : undefined
    const order = sortOrder.value === 'ascend' ? 'asc' : sortOrder.value === 'descend' ? 'desc' : undefined
    const result = await listReports(
      {
        rootPath: rootPath.value,
        search: debounced.value || undefined,
        models: modelFilter.value,
        datasets: datasetFilter.value,
        sortBy,
        sortOrder: order,
        page: page.value,
        pageSize: PAGE_SIZE,
      },
      current.signal,
    )
    if (current.signal.aborted) return
    reports.value = result.reports
    total.value = result.total
    availableModels.value = result.filters.available_models
    availableDatasets.value = result.filters.available_datasets
    const keys = new Set(reports.value.map(rowKey))
    checked.value = checked.value.filter((key) => keys.has(key))
  } catch (e) {
    if (!current.signal.aborted) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}

function handleSorterChange(sorter: { columnKey?: string | number; order?: 'ascend' | 'descend' | false } | null) {
  const key = String(sorter?.columnKey ?? '') as 'model_name' | 'dataset_name' | 'timestamp'
  // Naive's header cycles ascend -> descend -> none. "none" clears our state, so
  // no sort params are sent and the header correctly shows an unsorted table.
  if ((sorter?.order === 'ascend' || sorter?.order === 'descend') && key in SORT_API_FIELD) {
    sortColumn.value = key
    sortOrder.value = sorter.order
  } else {
    sortColumn.value = null
    sortOrder.value = null
  }
  page.value = 1
  void load()
}

function scan() {
  if (!draftRoot.value.trim()) return
  const next = draftRoot.value.trim()
  router.replace({ path: '/reports', query: { root_path: next } })
  if (rootPath.value === next) void load()
  else rootPath.value = next
}
const open = (row: ReportSummary) =>
  router.push({
    path: `/reports/${encodeURIComponent(row.run_id)}/${encodeURIComponent(row.model_id)}`,
    query: { root_path: rootPath.value },
  })

function timestampCell(value: string) {
  const [date = '—', time = ''] = (value || '').split('T')
  return (
    <NFlex vertical align="center" size={2}>
      <span>{date}</span>
      <span>{time}</span>
    </NFlex>
  )
}

const columns = computed<DataTableColumns<ReportSummary>>(() => [
  { type: 'selection' },
  {
    title: 'Model',
    key: 'model_name',
    minWidth: 220,
    align: 'center',
    render: (row) => (
      <NFlex vertical align="center" size={2}>
        <span class="model-name">{row.alias || row.model_name}</span>
        {row.alias && <span class="table-caption">{row.model_name}</span>}
      </NFlex>
    ),
  },
  {
    title: 'Dataset',
    key: 'dataset_name',
    minWidth: 180,
    align: 'center',
    sorter: true,
    defaultSortOrder: false,
    render: (row) => row.dataset_pretty_name || row.dataset_name,
  },
  {
    title: 'Metric',
    key: 'metric',
    minWidth: 220,
    align: 'center',
    render: (row) => {
      const metrics = row.primary_metrics ?? []
      if (!metrics.length) return <span class="muted">No primary metric</span>
      return (
        <NFlex vertical size={2}>
          {metrics.map((metric) => (
            <span key={`${metric.dataset_name}-${metric.identity.name}-${metric.identity.aggregation}`}>
              {metricLabel(metric.identity.name, metric.semantics)}
            </span>
          ))}
        </NFlex>
      )
    },
  },
  {
    title: 'Score',
    key: 'score',
    minWidth: 150,
    align: 'center',
    render: (row) => {
      const metrics = row.primary_metrics ?? []
      if (!metrics.length) return <span class="muted">—</span>
      return (
        <NFlex vertical size={2}>
          {metrics.map((metric) => (
            <span key={`${metric.dataset_name}-${metric.identity.name}-${metric.identity.aggregation}`} class="score">
              {formatScore(metric.score, metric.semantics)}
            </span>
          ))}
        </NFlex>
      )
    },
  },
  { title: 'Samples', key: 'num_samples', width: 110, align: 'center', render: (row) => format(row.num_samples, 0) },
  {
    title: 'Status',
    key: 'status',
    width: 110,
    align: 'center',
    render: () => (
      <NTag size="small" type="success" bordered={false}>
        Completed
      </NTag>
    ),
  },
  {
    title: 'Created',
    key: 'timestamp',
    minWidth: 165,
    align: 'center',
    sorter: true,
    defaultSortOrder: false,
    render: (row) => timestampCell(row.timestamp),
  },
])

// Whole-row click opens the report. Clicks that end a text drag-selection, or
// land on the checkbox / interactive children, must not navigate.
const rowProps = (row: ReportSummary) => ({
  style: 'cursor: pointer;',
  onClick: (event: MouseEvent) => {
    const target = event.target as HTMLElement
    if (target.closest('.n-checkbox, button, a')) return
    const selection = window.getSelection()
    if (selection && !selection.isCollapsed) return
    open(row)
  },
})

function remove() {
  const targets = [...checked.value]
  dialog.warning({
    title: 'Delete evaluation reports',
    content: `Permanently delete ${targets.length} selected report(s). This cannot be undone.`,
    positiveText: 'Delete',
    negativeText: 'Cancel',
    onPositiveClick: async () => {
      let count = 0
      try {
        for (const key of targets) {
          const row = reports.value.find((r) => rowKey(r) === key)
          if (!row) continue
          await deleteReport(rootPath.value, toRef(row))
          count += 1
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

watch(search, (value) => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    debounced.value = value
    page.value = 1
  }, 300)
})
watch([debounced, modelFilter, datasetFilter], () => {
  page.value = 1
  void load()
})
watch(page, () => {
  void load()
})
watch(
  rootPath,
  () => {
    draftRoot.value = rootPath.value
    checked.value = []
    page.value = 1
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
onBeforeUnmount(() => {
  controller?.abort()
  clearTimeout(searchTimer)
})
</script>
<template>
  <n-flex vertical :size="20">
    <div><h1>Evaluations</h1><p class="muted">Browse evaluation reports and open one for scores, subsets and predictions.</p></div>
    <n-card title="Overview" :bordered="false">
      <n-flex justify="space-between" align="center" :size="80" :wrap="true">
        <n-flex vertical :size="10" class="scan-group">
          <div><label class="field-label" for="eval-root">Outputs directory</label><n-input id="eval-root" v-model:value="draftRoot" placeholder="Outputs directory on the server" @keyup.enter="scan" /></div>
          <n-flex justify="start"><n-button type="info" :loading="loading" @click="scan">Scan directory</n-button></n-flex>
        </n-flex>
        <n-flex align="center" :size="28" :wrap="true">
          <n-statistic label="Reports" :value="total" /><n-divider vertical /><n-statistic label="Models" :value="availableModels.length" /><n-divider vertical /><n-statistic label="Datasets" :value="availableDatasets.length" />
        </n-flex>
      </n-flex>
    </n-card>
    <n-alert v-if="error" type="error" title="Failed to load reports">{{ error }} <n-button size="small" @click="load">Retry</n-button></n-alert>
    <n-card title="Evaluation reports" :bordered="false">
      <div class="toolbar reports-toolbar">
        <n-input v-model:value="search" clearable placeholder="Search model or dataset…" class="search-input" />
        <n-select v-model:value="modelFilter" multiple clearable max-tag-count="responsive" :options="availableModels.map(m => ({ label: m, value: m }))" placeholder="Model" class="filter-select" />
        <n-select v-model:value="datasetFilter" multiple clearable max-tag-count="responsive" :options="availableDatasets.map(d => ({ label: d, value: d }))" placeholder="Dataset" class="filter-select" />
        <n-space class="toolbar-actions"><n-button type="error" secondary :disabled="!checked.length" @click="remove">Delete {{ checked.length || '' }}</n-button></n-space>
      </div>
      <n-data-table v-model:checked-row-keys="checked" :row-key="rowKey" :columns="columns" :data="reports" :loading="loading" :bordered="false" :scroll-x="1250" remote :pagination="{ page, pageSize: PAGE_SIZE, itemCount: total, showSizePicker: false }" :row-props="rowProps" @update:page="(p: number) => (page = p)" @update:sorter="handleSorterChange">
        <template #empty><n-empty :description="error ? 'Reports could not be loaded.' : 'No evaluation reports in this directory.'" /></template>
      </n-data-table>
    </n-card>
  </n-flex>
</template>
<style scoped>
h1 { margin: 8px 0; font-size: 30px; letter-spacing: -.7px; }
p { margin: 6px 0; }
.field-label { display: block; color: var(--muted); margin-bottom: 10px; font-size: 14px; }
.scan-group { flex: 1; min-width: 280px; }
.reports-toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 20px; }
/* Filters keep a fixed, compact width; they must not stretch with the row. */
.search-input { flex: 0 0 300px; width: 300px; }
.filter-select { flex: 0 0 200px; width: 200px; }
.toolbar-actions { margin-left: auto; }
.score { font-weight: 600; font-variant-numeric: tabular-nums; }
@media (max-width: 640px) { .search-input { flex: 1 1 100%; width: auto; } .filter-select { flex: 1 1 45%; width: auto; } }
</style>
