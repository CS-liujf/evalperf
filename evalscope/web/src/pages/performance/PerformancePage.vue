<script lang="tsx" setup>
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NAlert, NButton, NCard, NDataTable, NDivider, NEmpty, NFlex, NInput, NSelect, NSpace, NStatistic, NTag, useDialog, useMessage, type DataTableColumns } from 'naive-ui'
import { api, format } from '../../api/client'
import { rootPath } from '../../state'
import type { ListPerfRunsResponse, PerfRunSummary } from '../../api/generated/contracts'
const route = useRoute()
const router = useRouter()
const dialog = useDialog()
const message = useMessage()
if (typeof route.query.root_path === 'string') rootPath.value = route.query.root_path
const draftRoot = ref(rootPath.value)
const search = ref('')
const sort = ref('timestamp')
const runs = ref<PerfRunSummary[]>([])
const checked = ref<Array<string | number>>([])
const loading = ref(false)
const error = ref('')
let controller: AbortController | undefined
const filtered = computed(() => {
  const q = search.value.toLowerCase().trim()
  return runs.value.filter(run => !q || [run.model, run.alias, run.path, run.dataset, run.api_type, run.api_host, run.provider, run.protocol].some(v => v?.toLowerCase().includes(q))).sort((a,b) => sort.value === 'rps' ? b.best_rps-a.best_rps : sort.value === 'latency' ? a.best_latency-b.best_latency : b.timestamp.localeCompare(a.timestamp))
})
const totalRequests = computed(() => runs.value.reduce((n, r) => n + r.total_requests, 0))
function open(run: PerfRunSummary) { router.push({ path: '/perf-report', query: { path: run.path, root_path: rootPath.value } }) }
const columns: DataTableColumns<PerfRunSummary> = [
  { type: 'selection' },
  {
    title: 'Model / Report',
    key: 'model',
    minWidth: 270,
    align: 'center',
    render: row => (
      <NFlex vertical align="center" size={4}>
        <span class="model-name">{row.alias || row.model || row.dataset}</span>
        <span class="table-caption">{row.path}</span>
      </NFlex>
    ),
  },
  { title: 'Dataset', key: 'dataset', minWidth: 160, align: 'center', ellipsis: { tooltip: true } },
  {
    title: 'API',
    key: 'api_type',
    width: 130,
    align: 'center',
    render: row => (
      <NTag size="small" bordered={false}>
        {row.api_type}
      </NTag>
    ),
  },
  { title: 'Endpoint', key: 'api_host', minWidth: 165, align: 'center', ellipsis: { tooltip: true }, render: row => row.api_host || '—' },
  { title: 'Requests', key: 'total_requests', width: 110, align: 'center', render: row => format(row.total_requests, 0) },
  { title: 'Success', key: 'success_rate', width: 105, align: 'center', render: row => `${format(row.success_rate, 1)}%` },
  { title: 'Best RPS', key: 'best_rps', width: 110, align: 'center', render: row => format(row.best_rps, 3) },
  { title: 'Latency (s)', key: 'best_latency', width: 115, align: 'center', render: row => format(row.best_latency, 3) },
  {
    title: 'Created',
    key: 'timestamp',
    minWidth: 165,
    align: 'center',
    render: row => {
      const [date = '—', time = ''] = (row.timestamp || '').split('T')
      return (
        <NFlex vertical align="center" size={2}>
          <span>{date}</span>
          <span>{time}</span>
        </NFlex>
      )
    },
  },
]
// Whole-row click opens the report; clicks on the selection checkbox (and on
// interactive children like buttons/links) must not trigger navigation.
const rowProps = (row: PerfRunSummary) => ({
  style: 'cursor: pointer;',
  onClick: (event: MouseEvent) => {
    const target = event.target as HTMLElement
    if (target.closest('.n-checkbox, button, a')) return
    // A click that ends a drag-selection must not navigate: the user is
    // copying cell text, not opening the report.
    const selection = window.getSelection()
    if (selection && !selection.isCollapsed) return
    open(row)
  },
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
    checked.value = checked.value.filter(key => runs.value.some(r => r.path === key))
  } catch (e) { if (!current.signal.aborted) error.value = String(e instanceof Error ? e.message : e) }
  finally { if (!current.signal.aborted) loading.value = false }
}
function scan() {
  if (!draftRoot.value.trim()) return
  const next = draftRoot.value.trim()
  router.replace({ path: '/performance', query: { root_path: next } })
  if (rootPath.value === next) void load()
  else rootPath.value = next
}
function remove() {
  dialog.warning({ title: '删除性能报告', content: `将永久删除选中的 ${checked.value.length} 个报告目录及其中的数据。此操作不可撤销。`, positiveText: '确认删除', negativeText: '取消', onPositiveClick: async () => {
    let count = 0
    try { for (const path of [...checked.value]) { await api('/api/v1/perf/run', { root_path: rootPath.value, path }, undefined, 'DELETE'); count++ } message.success(`已删除 ${count} 个报告`) }
    catch (e) { message.error(`已删除 ${count} 个报告，其余未完成：${e instanceof Error ? e.message : e}`) }
    finally { await load() }
  } })
}
watch(rootPath, () => { draftRoot.value = rootPath.value; checked.value = []; void load() }, { immediate: true })
watch(() => route.query.root_path, value => { if (typeof value === 'string' && value !== rootPath.value) rootPath.value = value })
onBeforeUnmount(() => controller?.abort())
</script>
<template>
  <n-flex vertical :size="20">
    <div class="page-heading"><div><h1>Performance</h1><p class="muted">浏览性能测试记录，检查延迟、吞吐量和逐请求表现。</p></div></div>
    <n-card title="Overview" :bordered="false">
      <n-flex justify="space-between" align="center" :size="80" :wrap="true">
        <n-flex vertical :size="10" class="scan-group">
          <div><label class="field-label" for="output-root">Outputs directory</label><n-input id="output-root" v-model:value="draftRoot" placeholder="服务端 outputs 目录" @keyup.enter="scan" /></div>
          <n-flex justify="start"><n-button type="info" :loading="loading" @click="scan">扫描目录</n-button></n-flex>
        </n-flex>
        <n-flex align="center" :size="28" :wrap="true" class="stats-row">
          <n-statistic label="Reports" :value="runs.length" /><n-divider vertical /><n-statistic label="Total requests" :value="format(totalRequests, 0)" /><n-divider vertical /><n-statistic label="Models" :value="new Set(runs.map(r => r.model)).size" />
        </n-flex>
      </n-flex>
    </n-card>
    <n-alert v-if="error" type="error" title="无法加载报告">{{ error }} <n-button size="small" @click="load">重试</n-button></n-alert>
    <n-card title="Performance reports" :bordered="false">
      <div class="toolbar section"><n-input v-model:value="search" clearable placeholder="搜索模型、数据集、Endpoint…" style="max-width: 420px" /><n-select v-model:value="sort" style="width: 180px" :options="[{label:'最新测试优先',value:'timestamp'},{label:'最高 RPS 优先',value:'rps'},{label:'最低延迟优先',value:'latency'}]" /><n-space class="toolbar-actions"><n-button type="error" secondary :disabled="!checked.length" @click="remove">删除 {{ checked.length || '' }}</n-button></n-space></div>
      <n-data-table v-model:checked-row-keys="checked" :row-key="(r: PerfRunSummary) => r.path" :columns="columns" :data="filtered" :loading="loading" :bordered="false" :scroll-x="1420" :pagination="{pageSize: 20}" :row-props="rowProps"><template #empty><n-empty description="此目录没有性能报告，或没有匹配的搜索结果。" /></template></n-data-table>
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
.field-label { display: block; color: var(--muted); margin-bottom: 10px; font-size: 14px; }

.scan-group { flex: 1; min-width: 280px; }
.stats-row :deep(.n-statistic__value) { font-variant-numeric: tabular-nums; }
</style>
