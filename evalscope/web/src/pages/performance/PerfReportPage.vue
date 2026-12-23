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
import { useRoute } from 'vue-router'
import { api, format } from '../../api/client'
import type {
  PerfDetailResponse,
  PerfInlineAccuracyResponse,
  PerfRequestMetricsResponse,
  PerfRequestsResponse,
  PerfRunItem,
  PerfRunsListResponse,
  PerfTracePercentilesResponse,
} from '../../api/generated/contracts'
import { buildQueryKey, useCachedQuery } from '../../api/useCachedQuery'
import ChartCard from '../../charts/ChartCard.vue'
import type { ChartDef } from '../../charts/spec'
import DataGrid from '../../components/DataGrid.vue'
import FloatingToc, { type TocSection, type TocSubItem } from '../../components/FloatingToc.vue'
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
import {
  requestCharts as describeRequestCharts,
  type TpotColorBy,
  type TtftColorBy,
} from '../../domain/perf/requestCharts'
import { sweepCharts as describeSweepCharts } from '../../domain/perf/sweepCharts'
import { buildTraceIdentityMap } from '../../domain/perf/traceMatch'
import { rootPath } from '../../state'
import InlineAccuracyCard from './InlineAccuracyCard.vue'
import TracesOverviewCard from './TracesOverviewCard.vue'

const route = useRoute()
const root = computed(() => (typeof route.query.root_path === 'string' ? route.query.root_path : rootPath.value))
const path = computed(() => (typeof route.query.path === 'string' ? route.query.path : ''))
const detail = ref<PerfDetailResponse>()
const runs = ref<PerfRunItem[]>([])
const selected = ref('')
const tab = ref('runs')
const error = ref('')
const loading = ref(false)
const status = ref('all')
const page = ref(1)
const pageSize = ref(50)
const selectedTraceId = ref<string | null>(null)
const ttftColorBy = ref<TtftColorBy>('default')
const tpotColorBy = ref<TpotColorBy>('default')
const summaryExpanded = ref<string[]>(['summary_table'])
const runMetricsExpanded = ref<string[]>(['run_timeline', 'turn_profile', 'percentile_charts', 'percentile_table'])
const requestsExpanded = ref<string[]>(['request_charts', 'requests_table'])
const tracesCardRef = ref<{ expandSection: (name: string) => void } | null>(null)
const inlineAccuracyCardRef = ref<{ expandSection: (name: string) => void } | null>(null)

function ensureExpanded(list: typeof runMetricsExpanded, name: string): void {
  if (!list.value.includes(name)) {
    list.value = [...list.value, name]
  }
}
let detailController: AbortController | undefined
const run = computed(() => runs.value.find((r) => r.dir_name === selected.value))

// Reset filter/pagination state before the cached queries evaluate their next keys.
watch(selected, () => {
  page.value = 1
  status.value = 'all'
  selectedTraceId.value = null
  runMetricsExpanded.value = ['run_timeline', 'turn_profile', 'percentile_charts', 'percentile_table']
  requestsExpanded.value = ['request_charts', 'requests_table']
})
watch(selectedTraceId, () => {
  page.value = 1
})

// The request charts are drawn on the page from every request of the run; the table is paged.
const requestsQuery = useCachedQuery<PerfRequestsResponse>(
  () =>
    selected.value
      ? buildQueryKey('/api/v1/perf/requests', {
          root_path: root.value,
          path: path.value,
          run: selected.value,
          status: status.value === 'all' ? undefined : status.value,
          trace_id: selectedTraceId.value || undefined,
          page: page.value,
          page_size: pageSize.value,
        })
      : null,
  (signal) =>
    api<PerfRequestsResponse>(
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
      signal,
    ),
  { keepPreviousData: true },
)
const { data: requests, error: requestError, loading: loadingRequests } = requestsQuery

const metricsQuery = useCachedQuery<PerfRequestMetricsResponse>(
  () =>
    selected.value
      ? buildQueryKey('/api/v1/perf/request-metrics', {
          root_path: root.value,
          path: path.value,
          run: selected.value,
        })
      : null,
  (signal) =>
    api<PerfRequestMetricsResponse>(
      '/api/v1/perf/request-metrics',
      { root_path: root.value, path: path.value, run: selected.value },
      signal,
    ),
  { keepPreviousData: true },
)
const { data: metrics, error: metricsError, loading: loadingMetrics } = metricsQuery

const inlineAccuracyQuery = useCachedQuery<PerfInlineAccuracyResponse>(
  () =>
    selected.value && run.value?.has_inline_accuracy
      ? buildQueryKey('/api/v1/perf/inline-accuracy', {
          root_path: root.value,
          path: path.value,
          run: selected.value,
        })
      : null,
  (signal) =>
    api<PerfInlineAccuracyResponse>(
      '/api/v1/perf/inline-accuracy',
      { root_path: root.value, path: path.value, run: selected.value },
      signal,
    ),
  { keepPreviousData: true },
)
const { data: inlineAccuracy, error: inlineAccuracyError, loading: loadingInlineAccuracy } = inlineAccuracyQuery

const tracePercentilesQuery = useCachedQuery<PerfTracePercentilesResponse>(
  () =>
    selected.value && selectedTraceId.value && run.value?.has_requests
      ? buildQueryKey('/api/v1/perf/trace-percentiles', {
          root_path: root.value,
          path: path.value,
          run: selected.value,
          trace_id: selectedTraceId.value,
        })
      : null,
  (signal) =>
    api<PerfTracePercentilesResponse>(
      '/api/v1/perf/trace-percentiles',
      {
        root_path: root.value,
        path: path.value,
        run: selected.value,
        trace_id: selectedTraceId.value!,
      },
      signal,
    ),
)
const { data: tracePercentiles, error: tracePercentilesError, loading: loadingTracePercentiles } = tracePercentilesQuery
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
  dataset_path: 'Dataset Path',
  parallel: 'Parallel',
  number: 'Number',
  rate: 'Request Rate',
  max_output_tokens: 'Max Output Tokens',
  min_output_tokens: 'Min Output Tokens',
  max_prompt_length: 'Max Prompt Length',
  min_prompt_length: 'Min Prompt Length',
}
const identity = computed(() => resolveProvider(detail.value ?? {}))
const endpoint = computed(() => readEndpoint(detail.value?.basic_info))
// Merge basic_info and configuration into one deduplicated Overview card.
// Keep Dataset Path separate so it renders on its own full-width bottom row without distorting column widths.
const overviewDatasetPath = computed(() => detail.value?.configuration?.dataset_path?.trim() || '')
const overviewBasicInfo = computed<Array<[string, string]>>(() => {
  const entries: Array<[string, string]> = []
  for (const [key, value] of Object.entries(detail.value?.basic_info || {})) {
    if (!HEADER_BASIC_KEYS.has(key)) entries.push([key, value])
  }
  for (const [key, rawValue] of Object.entries(detail.value?.configuration || {})) {
    if (HEADER_CONFIG_KEYS.has(key) || key === 'dataset_path') continue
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
function exportRequests() {
  if (!path.value || !selected.value) return
  const params = new URLSearchParams({ path: path.value, run: selected.value })
  if (root.value) params.set('root_path', root.value)
  if (status.value !== 'all') params.set('status', status.value)
  if (selectedTraceId.value) params.set('trace_id', selectedTraceId.value)
  const link = document.createElement('a')
  link.href = `/api/v1/perf/requests/csv?${params.toString()}`
  link.download = `requests_${selected.value}.csv`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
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
const traces = computed(() => metrics.value?.traces ?? [])
const hasMultipleTraces = computed(() => traces.value.length > 1)
const traceIdentityMap = computed(() => buildTraceIdentityMap(traces.value))
interface RunStatItem {
  key: string
  label: string
  value: string
}
const runThroughputStats = computed<RunStatItem[]>(() => {
  const idx = runs.value.findIndex((r) => r.dir_name === selected.value)
  const vals = idx >= 0 ? detail.value?.summary_rows[idx]?.values : undefined
  if (!vals) return []
  const items: RunStatItem[] = []
  if (inputOnly.value) {
    if (vals.input_token_throughput !== null && vals.input_token_throughput !== undefined) {
      items.push({ key: 'input_tps', label: 'Avg Inp.TPS', value: format(vals.input_token_throughput, 2) })
    }
    return items
  }
  if (vals.output_token_throughput !== null && vals.output_token_throughput !== undefined) {
    items.push({ key: 'gen_tps', label: 'Gen. tok/s', value: format(vals.output_token_throughput, 2) })
  }
  if (vals.input_token_throughput !== null && vals.input_token_throughput !== undefined) {
    items.push({ key: 'prompt_tps', label: 'Prompt tok/s', value: format(vals.input_token_throughput, 2) })
  }
  if (vals.avg_cached_percent !== null && vals.avg_cached_percent !== undefined) {
    items.push({ key: 'cache_hit', label: 'KV Cache Hit', value: `${format(vals.avg_cached_percent, 2)}%` })
  }
  return items
})
const effectiveParallel = computed(() => metrics.value?.parallel ?? run.value?.parallel ?? 1)
const hasRunConcurrency = computed(() => effectiveParallel.value > 1 || effectiveParallel.value === -1)
const ttftColorOptions = computed<Array<{ label: string; value: TtftColorBy }>>(() => {
  const opts: Array<{ label: string; value: TtftColorBy }> = [{ label: 'Color: Default', value: 'default' }]
  if (hasRunConcurrency.value) opts.push({ label: 'Color: In-flight', value: 'concurrency' })
  opts.push({ label: 'Color: Order', value: 'order' }, { label: 'Color: Prompt Len', value: 'prompt_len' })
  if (metrics.value?.has_cached_tokens) opts.push({ label: 'Color: Cache Hit', value: 'cache_hit' })
  return opts
})
const tpotColorOptions = computed<Array<{ label: string; value: TpotColorBy }>>(() => {
  const opts: Array<{ label: string; value: TpotColorBy }> = [{ label: 'Color: Default', value: 'default' }]
  if (hasRunConcurrency.value) opts.push({ label: 'Color: In-flight', value: 'concurrency' })
  opts.push({ label: 'Color: Order', value: 'order' }, { label: 'Color: Output Len', value: 'output_len' })
  return opts
})
watch(ttftColorOptions, (opts) => {
  if (!opts.some((o) => o.value === ttftColorBy.value)) ttftColorBy.value = 'default'
})
watch(tpotColorOptions, (opts) => {
  if (!opts.some((o) => o.value === tpotColorBy.value)) tpotColorBy.value = 'default'
})
const runTimelineSpec = computed(() => {
  if (!metrics.value?.requests?.length) return undefined
  if (!hasMultipleTraces.value && effectiveParallel.value <= 1) return undefined
  return wallClockTimelineSpec(metrics.value.requests, {
    inputOnly: inputOnly.value,
    hasCachedTokens: metrics.value.has_cached_tokens ?? false,
    parallel: effectiveParallel.value,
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
    ttftColorBy: ttftColorBy.value,
    tpotColorBy: tpotColorBy.value,
  }),
)
const percentileCharts = computed(() => describePercentileCharts(percentileRows.value, inputOnly.value))
const TRACE_PERCENTILE_CHART_IDS = new Set(['percentile_latency', 'percentile_token'])
const activeTracePercentiles = computed(() =>
  selectedTraceId.value && tracePercentiles.value?.trace_id === selectedTraceId.value
    ? tracePercentiles.value
    : undefined,
)
const tracePercentileColumns = computed(() =>
  (activeTracePercentiles.value?.percentile_columns || []).filter((c) => !inputOnly.value || !/TTFT|TPOT|ITL/i.test(c)),
)
const tracePercentileRows = computed(() => {
  const cols = activeTracePercentiles.value?.percentile_columns || []
  return (activeTracePercentiles.value?.percentile_rows || []).map((row) =>
    Object.fromEntries(cols.map((c, i) => [c, row[i]])),
  )
})
const tracePercentileCharts = computed<ChartDef[]>(() => {
  if (!selectedTraceId.value || !run.value?.has_requests) return []
  if (tracePercentilesError.value || (loadingTracePercentiles.value && !activeTracePercentiles.value)) {
    return [
      { id: 'percentile_latency', title: 'Latency percentiles' },
      ...(!inputOnly.value ? [{ id: 'percentile_token', title: 'TTFT / TPOT / ITL percentiles' }] : []),
    ]
  }
  return describePercentileCharts(tracePercentileRows.value, inputOnly.value).filter((c) =>
    TRACE_PERCENTILE_CHART_IDS.has(c.id),
  )
})
const sweepCharts = computed(() => describeSweepCharts(detail.value?.summary_rows ?? [], inputOnly.value))

const activeTraceIdentity = computed(() =>
  selectedTraceId.value ? (traceIdentityMap.value.get(selectedTraceId.value) ?? null) : null,
)
const inlineScopedCounts = computed(() => {
  const report = inlineAccuracy.value
  if (!report) return { turns: 0, excluded: 0 }
  const target = activeTraceIdentity.value
  const allTurns = report.per_turn ?? []
  const allExcluded = report.excluded_turns ?? []
  if (!target) return { turns: allTurns.length, excluded: allExcluded.length }
  const exactTurns = allTurns.filter(
    (row) => row.conversation_id === target.conversationId && (row.repeat ?? 1) === target.repeat,
  )
  const turns = exactTurns.length
    ? exactTurns.length
    : allTurns.filter((row) => row.conversation_id === target.conversationId).length
  const exactExcluded = allExcluded.filter(
    (item) => item.conversation_id === target.conversationId && (item.repeat ?? 1) === target.repeat,
  )
  const excluded = exactExcluded.length
    ? exactExcluded.length
    : allExcluded.filter((item) => item.conversation_id === target.conversationId).length
  return { turns, excluded }
})

const tocSections = computed<TocSection[]>(() => {
  if (!detail.value) return []
  const sections: TocSection[] = [{ id: 'toc-report-header', label: 'Report Overview' }]

  if (tab.value === 'overview') {
    const summaryChildren: TocSubItem[] = [
      {
        id: 'toc-summary-table',
        label: 'Table',
        ensureExpanded: () => ensureExpanded(summaryExpanded, 'summary_table'),
      },
    ]
    if (detail.value.num_runs > 1) {
      summaryChildren.push({
        id: 'toc-summary-charts',
        label: 'Charts',
        ensureExpanded: () => ensureExpanded(summaryExpanded, 'summary_charts'),
      })
    }
    sections.push({ id: 'toc-summary', label: 'Summary', children: summaryChildren })
    return sections
  }

  sections.push({ id: 'toc-run-selector', label: 'Run Selector' })
  if (!run.value) return sections

  const runMetricChildren: TocSubItem[] = []
  if (runTimelineSpec.value) {
    runMetricChildren.push({
      id: 'toc-rm-timeline',
      label: 'Timeline',
      ensureExpanded: () => ensureExpanded(runMetricsExpanded, 'run_timeline'),
    })
  }
  if (runTurnProfileCharts.value.length) {
    runMetricChildren.push({
      id: 'toc-rm-turn-profile',
      label: 'Turn Profile',
      ensureExpanded: () => ensureExpanded(runMetricsExpanded, 'turn_profile'),
    })
  }
  if (percentileRows.value.length) {
    runMetricChildren.push({
      id: 'toc-rm-pct-charts',
      label: 'Percentiles · Charts',
      ensureExpanded: () => ensureExpanded(runMetricsExpanded, 'percentile_charts'),
    })
    runMetricChildren.push({
      id: 'toc-rm-pct-table',
      label: 'Percentiles · Table',
      ensureExpanded: () => ensureExpanded(runMetricsExpanded, 'percentile_table'),
    })
  }
  if (runMetricChildren.length) {
    sections.push({ id: 'toc-run-metrics', label: 'Run Metrics', children: runMetricChildren })
  }

  if (hasMultipleTraces.value) {
    const traceChildren: TocSubItem[] = []
    if (metrics.value?.trace_summary?.length) {
      traceChildren.push({
        id: 'toc-tr-summary',
        label: 'Trace-Level Distribution',
        ensureExpanded: () => tracesCardRef.value?.expandSection('trace_summary'),
      })
    }
    traceChildren.push({
      id: 'toc-tr-timeline',
      label: effectiveParallel.value > 1 ? 'Worker Execution Timeline' : 'Trace Timeline',
      ensureExpanded: () => tracesCardRef.value?.expandSection('trace_timeline'),
    })
    traceChildren.push({
      id: 'toc-tr-table',
      label: 'Per-Trace Summary',
      ensureExpanded: () => tracesCardRef.value?.expandSection('trace_table'),
    })
    sections.push({
      id: 'toc-traces',
      label: 'Traces',
      badge: `${traces.value.length}`,
      children: traceChildren,
    })
  }

  if (run.value.has_inline_accuracy) {
    const showPerTrace = hasMultipleTraces.value && !selectedTraceId.value
    const iaChildren: TocSubItem[] = []
    if (inlineAccuracy.value && !showPerTrace) {
      if (inlineScopedCounts.value.turns > 0) {
        iaChildren.push({
          id: 'toc-ia-chart',
          label: 'Per-turn Score',
          ensureExpanded: () => inlineAccuracyCardRef.value?.expandSection('inline_chart'),
        })
      }
      iaChildren.push({
        id: 'toc-ia-turns',
        label: 'Turn Verification Details',
        ensureExpanded: () => inlineAccuracyCardRef.value?.expandSection('inline_turns'),
      })
      if (inlineScopedCounts.value.excluded > 0) {
        iaChildren.push({
          id: 'toc-ia-excluded',
          label: `Excluded Turns (${inlineScopedCounts.value.excluded})`,
          ensureExpanded: () => inlineAccuracyCardRef.value?.expandSection('inline_excluded'),
        })
      }
    }
    sections.push({
      id: 'toc-inline-accuracy',
      label: 'Inline Accuracy',
      children: iaChildren.length ? iaChildren : undefined,
    })
  }

  const reqChildren: TocSubItem[] = []
  if (run.value.has_requests) {
    if (requestCharts.value.length || tracePercentileCharts.value.length) {
      reqChildren.push({
        id: 'toc-req-charts',
        label: 'Charts',
        ensureExpanded: () => ensureExpanded(requestsExpanded, 'request_charts'),
      })
    }
    reqChildren.push({
      id: 'toc-req-table',
      label: 'Table',
      ensureExpanded: () => ensureExpanded(requestsExpanded, 'requests_table'),
    })
  }
  sections.push({
    id: 'toc-requests',
    label: 'Requests',
    badge: selectedTraceId.value ? 'Filtered' : undefined,
    children: reqChildren.length ? reqChildren : undefined,
  })

  return sections
})
async function load() {
  detailController?.abort()
  requestsQuery.reset()
  metricsQuery.reset()
  inlineAccuracyQuery.reset()
  tracePercentilesQuery.reset()
  const current = new AbortController()
  detailController = current
  loading.value = true
  error.value = ''
  detail.value = undefined
  runs.value = []
  selected.value = ''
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
    summaryExpanded.value = d.num_runs > 1 ? ['summary_table', 'summary_charts'] : ['summary_table']
    selected.value = r.runs[0]?.dir_name || ''
  } catch (e) {
    if (!current.signal.aborted) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}
watch(
  () => [root.value, path.value],
  () => {
    void load()
  },
  { immediate: true },
)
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
onBeforeUnmount(() => {
  detailController?.abort()
})
</script>
<template>
  <n-alert v-if="error" type="error" title="Failed to load report">{{ error }} <n-button @click="load">Retry</n-button></n-alert>
  <n-spin :show="loading">
    <div v-if="detail">
      <n-card id="toc-report-header" :bordered="false" class="section report-header-card toc-anchor">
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
          <n-descriptions-item v-if="overviewDatasetPath" label="Dataset Path" :span="3">
            <span class="mono-path">{{ overviewDatasetPath }}</span>
          </n-descriptions-item>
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
          <n-card id="toc-summary" title="Summary" :bordered="false" class="section toc-anchor">
            <template #header-extra>
              <n-button size="small" quaternary type="info" @click="exportSummary">Download CSV</n-button>
            </template>
            <n-collapse v-model:expanded-names="summaryExpanded">
              <n-collapse-item id="toc-summary-table" name="summary_table" title="Table" class="toc-anchor">
                <data-grid :exportable="false" ref="summaryTable" name="summary" :columns="summaryColumns" :rows="summaryRows" />
              </n-collapse-item>
              <n-collapse-item v-if="detail.num_runs > 1" id="toc-summary-charts" name="summary_charts" title="Charts" class="toc-anchor">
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
          <n-card id="toc-run-selector" :bordered="false" class="section toc-anchor">
            <n-flex justify="space-between" align="center" :size="[24, 16]" :wrap="true"><n-select v-model:value="selected"
                :options="runs.map(r => ({ label: r.name, value: r.dir_name }))"
                style="min-width: 220px; max-width: 340px" /><n-flex v-if="run" align="center" :size="[40, 16]" :wrap="true"
                class="run-stats"><n-statistic label="Parallel">{{ run.parallel === -1 ? 'INF' : run.parallel
                }}</n-statistic><n-statistic label="Number of requests" :value="run.total_requests" /><n-statistic
                label="Request rate">{{ run.rate === null || run.rate === -1 ? 'Closed loop' : `${run.rate} req/s`
                }}</n-statistic><n-statistic v-for="item in runThroughputStats" :key="item.key" :label="item.label">{{
                item.value }}</n-statistic></n-flex></n-flex>
          </n-card>
          <template v-if="run">
            <n-card
              v-if="runTimelineSpec || runTurnProfileCharts.length || percentileRows.length"
              id="toc-run-metrics"
              title="Run Metrics"
              :bordered="false"
              class="section toc-anchor"
            >
              <n-collapse v-model:expanded-names="runMetricsExpanded">
                <n-collapse-item v-if="runTimelineSpec" id="toc-rm-timeline" name="run_timeline" title="Timeline" class="toc-anchor">
                  <chart-card
                    :title="runTimelineTitle"
                    :spec="runTimelineSpec"
                    :uid="`${selected}-run-timeline`"
                    :loading="loadingMetrics"
                    :error="metricsError"
                    :columns="requestColumns"
                    :rows="requestRows"
                    :help-markdown="WALL_CLOCK_TIMELINE_GUIDE_MD"
                    @retry="metricsQuery.refresh()"
                  />
                </n-collapse-item>
                <n-collapse-item v-if="runTurnProfileCharts.length" id="toc-rm-turn-profile" name="turn_profile" title="Turn Profile" class="toc-anchor">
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
                      @retry="metricsQuery.refresh()"
                    />
                  </div>
                </n-collapse-item>
                <n-collapse-item v-if="percentileRows.length" id="toc-rm-pct-charts" name="percentile_charts" title="Percentiles · Charts" class="toc-anchor">
                  <div class="charts-grid"><chart-card v-for="chart in percentileCharts" :key="chart.id" :title="chart.title"
                      :spec="chart.spec" :columns="percentileColumns" :rows="percentileRows" /></div>
                </n-collapse-item>
                <n-collapse-item v-if="percentileRows.length" id="toc-rm-pct-table" name="percentile_table" title="Percentiles · Table" class="toc-anchor">
                  <data-grid name="percentiles" :columns="percentileColumns" :rows="percentileRows" />
                </n-collapse-item>
              </n-collapse>
            </n-card>
            <traces-overview-card
              v-if="hasMultipleTraces"
              ref="tracesCardRef"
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
              ref="inlineAccuracyCardRef"
              class="section"
              :root="root"
              :path="path"
              :run="selected"
              :report="inlineAccuracy"
              :loading="loadingInlineAccuracy"
              :error="inlineAccuracyError"
              :traces="traces"
              :selected-trace-id="selectedTraceId"
              @retry="inlineAccuracyQuery.refresh()"
              @update:selected-trace-id="selectedTraceId = $event"
            />
            <n-card id="toc-requests" title="Requests" :bordered="false" class="toc-anchor">
              <template v-if="hasMultipleTraces" #header-extra>
                <n-select
                  :value="traceSelectValue"
                  :options="traceOptions"
                  size="small"
                  filterable
                  style="min-width: 240px; max-width: 380px"
                  @update:value="changeTrace"
                />
              </template>
              <template v-if="run.has_requests">
                <n-collapse v-model:expanded-names="requestsExpanded">
                  <n-collapse-item v-if="requestCharts.length || tracePercentileCharts.length" id="toc-req-charts" name="request_charts" title="Charts" class="toc-anchor">
                    <div class="charts-grid"><chart-card v-for="chart in requestCharts" :key="`${selectedTraceId ?? 'all'}-${chart.id}`" :title="chart.title"
                        :class="{ 'wide-chart': chart.wide }" :spec="chart.spec" :note="chart.note" :height="chart.height" :uid="`${selectedTraceId ?? 'all'}-${chart.id}`"
                        :loading="loadingMetrics" :error="metricsError" :columns="requestColumns" :rows="requestRows"
                        :help-markdown="chart.helpMarkdown"
                        @retry="metricsQuery.refresh()"><template v-if="chart.id === 'ttft_scaling' || chart.id === 'tpot_scaling'" #header-actions><n-select
                            v-if="chart.id === 'ttft_scaling'"
                            v-model:value="ttftColorBy"
                            :options="ttftColorOptions"
                            size="tiny"
                            :consistent-menu-width="false"
                            style="width: 142px"
                            aria-label="Color TTFT points by"
                          /><n-select
                            v-else
                            v-model:value="tpotColorBy"
                            :options="tpotColorOptions"
                            size="tiny"
                            :consistent-menu-width="false"
                            style="width: 142px"
                            aria-label="Color TPOT points by"
                          /></template></chart-card><chart-card v-for="chart in tracePercentileCharts" :key="`${selectedTraceId}-pct-${chart.id}`"
                        :title="chart.title" :spec="chart.spec" :note="chart.note" :uid="`${selected}-${selectedTraceId}-${chart.id}`"
                        :loading="loadingTracePercentiles" :error="tracePercentilesError" :columns="tracePercentileColumns"
                        :rows="tracePercentileRows" @retry="tracePercentilesQuery.refresh()" /></div>
                  </n-collapse-item>
                  <n-collapse-item id="toc-req-table" name="requests_table" title="Table" class="toc-anchor">
                    <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="section"><n-select :value="status" @update:value="changeStatus" style="width:180px"
                        :options="[{ label: 'All requests', value: 'all' }, { label: 'Success', value: 'success' }, { label: 'Failed', value: 'failed' }]" /><span
                        class="muted">{{ requests?.total || 0 }} matching requests · {{ selectedTraceId ? 'Filtered to selected trace' : 'Charts show the complete run' }}</span><n-button size="small"
                        quaternary type="info" @click="exportRequests">Download CSV</n-button>
                    </n-flex>
                    <n-alert v-if="requestError" type="error" class="section">{{ requestError }} <n-button
                        @click="requestsQuery.refresh()">Retry</n-button></n-alert>
                    <data-grid :exportable="false" :paged="false" row-key="Index" :expand="expandRequest" name="requests" :columns="requestColumns"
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
      <floating-toc :sections="tocSections" />
    </div>
    <div v-else class="loading-placeholder" />
  </n-spin>
</template>
<style scoped>
.toc-anchor {
  scroll-margin-top: 16px;
}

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

.mono-path {
  overflow-wrap: anywhere;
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
