<script lang="tsx" setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NAlert, NButton, NCard, NDescriptions, NDescriptionsItem, NDivider, NEmpty, NFlex, NPagination, NSelect, NSpin, NStatistic, NTabPane, NTabs, type DataTableColumns } from 'naive-ui'
import Vditor from 'vditor'
import type { AnalysisResponse, ChatMessage, DataFrameResponse, PredictionsResponse, PredictionRow, ReportData, ReportMetric } from '../../api/generated/contracts'
import { api } from '../../api/client'
import { rootPath, dark } from '../../state'
import { formatScore, metricKey, metricLabel } from '../../domain/report/metricFormat'
import { loadReport, reportPath, type ReportRef } from './reportApi'
import DataGrid from '../../components/DataGrid.vue'

type PreviewFn = (element: HTMLElement, markdown: string, options?: Record<string, unknown>) => void
const renderMarkdown = (Vditor as unknown as { preview: PreviewFn }).preview
const route = useRoute()
const router = useRouter()
const root = computed(() => typeof route.query.root_path === 'string' ? route.query.root_path : rootPath.value)
const reportRef = computed<ReportRef>(() => ({ runId: String(route.params.runId ?? ''), modelId: decodeURIComponent(String(route.params.modelId ?? '')) }))

const reportList = ref<ReportData[]>([])
const datasets = ref<string[]>([])
const taskConfig = ref<Record<string, unknown>>({})
const loading = ref(false)
const error = ref('')
const tab = ref('overview')
const dataset = ref('')
const detailLoading = ref(false)
const detailError = ref('')
const subsetColumns = ref<string[]>([])
const subsetRows = ref<Record<string, unknown>[]>([])
const analysis = ref('')
const analysisEl = ref<HTMLDivElement>()
const predictions = ref<PredictionRow[]>([])
const predTotal = ref(0)
const predPage = ref(1)
const predPageSize = ref(20)
const predLoading = ref(false)
const predError = ref('')
const PRED_PAGE_SIZE_OPTIONS = [20, 50, 100]
let controller: AbortController | undefined
let detailController: AbortController | undefined

const datasetLabel = (name: string) => reportList.value.find(r => r.dataset_name === name)?.dataset_pretty_name?.trim() || name
const datasetOptions = computed(() => datasets.value.map(name => ({ label: datasetLabel(name), value: name })))
const activeReport = computed(() => reportList.value.find(r => r.dataset_name === dataset.value))
function primaryMetricOf(report?: ReportData): ReportMetric | null {
  if (!report?.primary_metric_identity) return null
  return report.metrics.find(m => metricKey(m.identity) === metricKey(report.primary_metric_identity!)) ?? null
}
const primary = computed(() => primaryMetricOf(activeReport.value))
const totalSamples = computed(() => reportList.value.reduce((sum, r) => sum + (primaryMetricOf(r)?.categories.reduce((s, c) => s + c.num, 0) ?? 0), 0))
// Scores across datasets, for the best / worst statistics on multi-dataset runs.
const datasetScores = computed(() => reportList.value
  .map(r => ({ name: datasetLabel(r.dataset_name), metric: primaryMetricOf(r) }))
  .filter(entry => entry.metric && entry.metric.score !== null)
  .sort((a, b) => (b.metric!.score ?? 0) - (a.metric!.score ?? 0)))
const higherIsBetter = computed(() => primary.value?.semantics.direction !== 'lower_is_better')
const best = computed(() => datasetScores.value.length && higherIsBetter.value ? datasetScores.value[0] : [...datasetScores.value].reverse()[0])
const worst = computed(() => datasetScores.value.length && higherIsBetter.value ? [...datasetScores.value].reverse()[0] : datasetScores.value[0])

const metricRows = computed(() => (activeReport.value?.metrics ?? []).map(metric => ({
  Metric: metricLabel(metric.identity.name, metric.semantics),
  Score: formatScore(metric.score, metric.semantics),
  Correct: metric.num_correct ?? '—',
  Samples: metric.num,
  'Macro score': formatScore(metric.macro_score, metric.semantics),
})))
const descriptionEl = ref<HTMLDivElement>()
const configEntries = computed(() => Object.entries(taskConfig.value).filter(([, v]) => v !== null && v !== undefined && v !== ''))

async function load() {
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  error.value = ''
  reportList.value = []
  try {
    const data = await loadReport(root.value, reportRef.value, current.signal)
    if (current.signal.aborted) return
    reportList.value = data.report_list
    datasets.value = data.datasets
    taskConfig.value = data.task_config
    if (!datasets.value.includes(dataset.value)) dataset.value = datasets.value[0] ?? ''
  } catch (e) {
    if (!current.signal.aborted) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}

async function renderAnalysis() {
  if (!analysisEl.value || !analysis.value) return
  renderMarkdown(analysisEl.value, analysis.value, {
    cdn: '/vditor', lang: 'en_US', mode: 'light',
    theme: { current: dark.value ? 'dark' : 'light' },
    hljs: { lineNumber: false, style: dark.value ? 'github-dark' : 'github' },
  })
}
async function renderDescription() {
  const text = activeReport.value?.dataset_description
  await nextTick()
  if (!descriptionEl.value || !text) return
  renderMarkdown(descriptionEl.value, text, {
    cdn: '/vditor', lang: 'en_US', mode: 'light',
    theme: { current: dark.value ? 'dark' : 'light' },
    hljs: { lineNumber: false, style: dark.value ? 'github-dark' : 'github' },
  })
}
async function loadDetails() {
  // Subset table + analysis text depend on the selected dataset only.
  if (!dataset.value) { subsetColumns.value = []; subsetRows.value = []; analysis.value = ''; return }
  detailController?.abort()
  const current = new AbortController()
  detailController = current
  detailLoading.value = true
  detailError.value = ''
  try {
    const [frame, text] = await Promise.all([
      api<DataFrameResponse>(`${reportPath(reportRef.value)}/table`, { root_path: root.value, view: 'dataset', dataset_name: dataset.value }, current.signal),
      api<AnalysisResponse>(`${reportPath(reportRef.value)}/analysis`, { root_path: root.value, dataset_name: dataset.value }, current.signal).catch(() => ({ analysis: '' })),
    ])
    if (current.signal.aborted) return
    subsetColumns.value = frame.columns
    subsetRows.value = frame.data
    analysis.value = text.analysis
    await nextTick()
    await renderAnalysis()
    await renderDescription()
  } catch (e) {
    if (!current.signal.aborted) detailError.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!current.signal.aborted) detailLoading.value = false
  }
}
const subsetHref = (row: Record<string, unknown>) => {
  // The dataset frame exposes a subset column under either name depending on the adapter.
  const subset = (row.Subset ?? row.subset ?? '') as string
  return subset || ''
}
function openSubset(row: Record<string, unknown>) {
  const subset = subsetHref(row)
  if (!subset) return
  tab.value = 'predictions'
  void loadPredictions()
}

async function loadPredictions() {
  detailController?.abort()
  if (!dataset.value) return
  const current = new AbortController()
  detailController = current
  predLoading.value = true
  predError.value = ''
  try {
    const data = await api<PredictionsResponse>(`${reportPath(reportRef.value)}/predictions`, { root_path: root.value, dataset_name: dataset.value }, current.signal)
    if (current.signal.aborted) return
    predictions.value = data.predictions ?? []
    predTotal.value = predictions.value.length
    if ((predPage.value - 1) * predPageSize.value >= predTotal.value) predPage.value = 1
  } catch (e) {
    if (!current.signal.aborted) { predictions.value = []; predTotal.value = 0; predError.value = e instanceof Error ? e.message : String(e) }
  } finally {
    if (!current.signal.aborted) predLoading.value = false
  }
}
const pagedPredictions = computed(() => predictions.value.slice((predPage.value - 1) * predPageSize.value, predPage.value * predPageSize.value))
function messageText(message: ChatMessage): string {
  if (typeof message.content === 'string') return message.content
  return (message.content ?? []).map(block => block.text ?? block.reasoning ?? '').filter(Boolean).join('\n')
}
function predictionMainScore(row: PredictionRow): string {
  const name = row.Score?.main_score_name
  const value = name ? row.Score?.value?.[name] : undefined
  const main = primary.value
  if (typeof value === 'number') return formatScore(value, main?.semantics)
  return typeof row.NScore === 'number' ? formatScore(row.NScore, main?.semantics) : '—'
}
const predictionColumns = computed<DataTableColumns<PredictionRow>>(() => [
  { title: 'Index', key: 'Index', width: 90, align: 'center' },
  { title: 'Score', key: 'score', width: 120, align: 'center', render: row => <span class="score">{predictionMainScore(row)}</span> },
  { title: 'Prediction', key: 'Pred', minWidth: 260, render: row => <pre class="cell-pre">{row.Pred}</pre> },
  { title: 'Gold', key: 'Gold', minWidth: 200, render: row => <pre class="cell-pre">{Array.isArray(row.Gold) ? row.Gold.join('\n') : row.Gold}</pre> },
  { title: 'Input', key: 'Input', minWidth: 320, render: row => <pre class="cell-pre">{row.Input}</pre> },
])
const back = () => router.push({ path: '/reports', query: { root_path: root.value } })

watch([root, reportRef], () => { tab.value = 'overview'; dataset.value = ''; void load() }, { immediate: true })
watch(dataset, () => { predPage.value = 1; predictions.value = []; void loadDetails() })
watch(tab, value => { if (value === 'predictions') void loadPredictions() })
watch(dark, () => { void renderAnalysis(); void renderDescription() })
onBeforeUnmount(() => { controller?.abort(); detailController?.abort() })
</script>
<template>
  <n-button text class="back-link" @click="back">← Evaluation reports</n-button>
  <n-alert v-if="error" type="error" title="Failed to load report">{{ error }} <n-button size="small" @click="load">Retry</n-button></n-alert>
  <n-spin :show="loading">
    <n-flex v-if="reportList.length" vertical :size="20">
      <n-card :bordered="false">
        <div class="page-heading">
          <div><h1>{{ reportList[0]?.model_name || reportRef.modelId }}</h1><p class="muted report-path">{{ reportRef.runId }}</p></div>
          <n-button dashed @click="load">Refresh</n-button>
        </div>
        <n-descriptions label-placement="left" size="small" bordered :column="4">
          <n-descriptions-item label="Model Name">{{ reportList[0]?.model_name || '—' }}</n-descriptions-item>
          <n-descriptions-item label="Datasets">{{ datasets.length }}</n-descriptions-item>
          <n-descriptions-item label="Samples">{{ totalSamples }}</n-descriptions-item>
          <n-descriptions-item label="Run ID"><span class="mono">{{ reportRef.runId }}</span></n-descriptions-item>
        </n-descriptions>
      </n-card>
      <n-card :bordered="false">
        <n-flex justify="space-between" align="center" :size="32" :wrap="true">
          <n-select v-model:value="dataset" :options="datasetOptions" class="dataset-select" />
          <n-flex align="center" :size="48" :wrap="true">
            <n-statistic label="Metric">{{ primary ? metricLabel(primary.identity.name, primary.semantics) : '—' }}</n-statistic>
            <n-statistic label="Score">{{ formatScore(primary?.score, primary?.semantics) }}</n-statistic>
            <n-statistic v-if="best" :label="higherIsBetter ? 'Best dataset' : 'Lowest dataset'">{{ best.name }}</n-statistic>
            <n-statistic v-if="worst" :label="higherIsBetter ? 'Worst dataset' : 'Highest dataset'">{{ worst.name }}</n-statistic>
          </n-flex>
        </n-flex>
      </n-card>
      <n-card :bordered="false">
        <n-tabs v-model:value="tab" type="line" animated>
          <n-tab-pane name="overview" tab="Overview" display-directive="if">
            <n-flex vertical :size="20">
              <n-card v-if="configEntries.length" title="Task configuration" size="small" :bordered="false">
                <n-descriptions label-placement="left" size="small" bordered :column="4">
                  <n-descriptions-item v-for="[key, value] in configEntries" :key="key" :label="String(key)">{{ Array.isArray(value) ? value.join(', ') : typeof value === 'object' ? JSON.stringify(value) : String(value) }}</n-descriptions-item>
                </n-descriptions>
              </n-card>
              <n-card v-if="metricRows.length" title="Metrics" size="small" :bordered="false">
                <data-grid name="report-metrics" :columns="['Metric', 'Score', 'Correct', 'Samples', 'Macro score']" :rows="metricRows" />
              </n-card>
              <n-card v-if="activeReport?.dataset_description" title="Dataset" size="small" :bordered="false"><div ref="descriptionEl" class="vditor-body" /></n-card>
            </n-flex>
          </n-tab-pane>
          <n-tab-pane name="details" tab="Details" display-directive="if">
            <n-spin :show="detailLoading">
              <n-alert v-if="detailError" type="error">{{ detailError }}</n-alert>
              <n-empty v-if="!subsetRows.length && !detailLoading" description="No subset scores for this dataset." />
              <data-grid v-else name="subset-scores" :columns="subsetColumns" :rows="subsetRows" />
              <n-divider />
              <n-card title="Analysis" size="small" :bordered="false"><div ref="analysisEl" class="vditor-body" /></n-card>
            </n-spin>
          </n-tab-pane>
          <n-tab-pane name="predictions" tab="Predictions" display-directive="if">
            <n-alert v-if="predError" type="error">{{ predError }}</n-alert>
            <n-empty v-if="!predictions.length && !predLoading" description="No predictions for this dataset." />
            <template v-else>
              <n-data-table :columns="predictionColumns" :data="pagedPredictions" :loading="predLoading" :bordered="false" size="small" :scroll-x="1100" />
              <n-flex v-if="predTotal > predPageSize" align="center" justify="space-between" class="pred-pager">
                <n-select v-model:value="predPageSize" :options="PRED_PAGE_SIZE_OPTIONS.map(n => ({ label: `${n} / page`, value: n }))" style="width: 120px" @update:value="predPage = 1" />
                <n-pagination v-model:page="predPage" :page-size="predPageSize" :item-count="predTotal" />
              </n-flex>
            </template>
          </n-tab-pane>
        </n-tabs>
      </n-card>
    </n-flex>
    <div v-else class="loading-placeholder" />
  </n-spin>
</template>
<style scoped>
h1 { margin: 8px 0; font-size: 30px; letter-spacing: -.7px; }
p { margin: 6px 0; }
.page-heading { display: flex; align-items: center; justify-content: space-between; gap: 20px; margin-bottom: 18px; }
.report-path { overflow-wrap: anywhere; font-size: 14px; font-family: v-mono, ui-monospace, Consolas, monospace; }
.mono { font-family: v-mono, ui-monospace, Consolas, monospace; }
.back-link { margin-bottom: 20px; font-size: 16px; }
.dataset-select { min-width: 280px; }
.score { font-weight: 600; font-variant-numeric: tabular-nums; }
.cell-pre { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font: 12px/1.55 v-mono, monospace; }
.loading-placeholder { min-height: 250px; }
.pred-pager { margin-top: 16px; }
.vditor-body :deep(.vditor-reset) { font-size: 14px; padding: 0; }
.vditor-body :deep(.vditor-reset > :first-child) { margin-top: 0; }
</style>
