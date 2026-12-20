<script lang="ts" setup>
import type { DataTableColumns } from 'naive-ui'
import { NCard, NCollapse, NCollapseItem, NDataTable, NFlex, NSelect, NTag } from 'naive-ui'
import { computed, h, ref, watch } from 'vue'
import type { PerfAiJudgeResponse, PerfInlineAccuracyResponse, PerfRequestMetrics } from '../../api/generated/contracts'
import ChartCard from '../../charts/ChartCard.vue'
import type { ChartSpec } from '../../charts/spec'
import { buildTurnProfileCompareCharts } from '../../domain/perf/compareCharts'
import type { MatchedTraceRow, MatchedTracesResult, TraceMetricDelta } from '../../domain/perf/compareModel'
import TraceTurnHeatmap from './TraceTurnHeatmap.vue'

const props = defineProps<{
  matched: MatchedTracesResult
  baselineRequests: PerfRequestMetrics[]
  candidateRequests: PerfRequestMetrics[]
  baselineInline?: PerfInlineAccuracyResponse | null
  candidateInline?: PerfInlineAccuracyResponse | null
  baselineAiJudge?: PerfAiJudgeResponse | null
  candidateAiJudge?: PerfAiJudgeResponse | null
  root: string
  baselinePath: string
  candidatePath: string
  baselineRun: string
  candidateRun: string
  inputOnly: boolean
  hasCachedTokens: boolean
  uidPrefix: string
}>()

const expanded = ref<string[]>(['per_trace_delta', 'trace_heatmap', 'turn_profile'])
const selectedTraceKey = ref<string | null>(null)

watch(
  () => props.matched.rows,
  (rows) => {
    if (selectedTraceKey.value && !rows.some((r) => r.key === selectedTraceKey.value)) {
      selectedTraceKey.value = null
    }
  },
)

function expandSection(name: string): void {
  if (!expanded.value.includes(name)) {
    expanded.value = [...expanded.value, name]
  }
}

defineExpose({ expandSection })

const selectedTrace = computed<MatchedTraceRow | null>(() =>
  selectedTraceKey.value ? (props.matched.rows.find((r) => r.key === selectedTraceKey.value) ?? null) : null,
)

const traceOptions = computed(() => [
  { label: `All matched traces (${props.matched.rows.length})`, value: '__all__' },
  ...props.matched.rows.map((row, idx) => ({
    label: `#${idx + 1} ${row.displayName} · ${row.turnsText}`,
    value: row.key,
  })),
])

const traceSelectValue = computed(() => selectedTraceKey.value ?? '__all__')

function changeTrace(value: string): void {
  selectedTraceKey.value = value === '__all__' ? null : value
}

function toggleTraceRow(key: string): void {
  selectedTraceKey.value = selectedTraceKey.value === key ? null : key
  if (selectedTraceKey.value) expandSection('turn_profile')
}

function renderDeltaCell(metric: TraceMetricDelta) {
  const deltaClass =
    metric.verdict === 'improvement' ? 'delta-good' : metric.verdict === 'regression' ? 'delta-bad' : 'delta-neutral'
  return h('div', { class: 'mt-cell tabular' }, [
    h('span', { class: 'mt-vals' }, `${metric.baselineText} → ${metric.candidateText}`),
    h('span', { class: ['mt-pct', deltaClass] }, metric.pctDeltaText),
  ])
}

function pctSorter(pick: (row: MatchedTraceRow) => TraceMetricDelta) {
  return (a: MatchedTraceRow, b: MatchedTraceRow) => (pick(a).pctDelta ?? -Infinity) - (pick(b).pctDelta ?? -Infinity)
}

const tableColumns = computed<DataTableColumns<MatchedTraceRow>>(() => {
  const cols: DataTableColumns<MatchedTraceRow> = [
    {
      key: 'displayName',
      title: 'Trace / Conversation',
      width: 240,
      ellipsis: { tooltip: true },
      render: (row) =>
        h('div', { class: 'mt-trace-label' }, [
          h('span', { class: row.key === selectedTraceKey.value ? 'mt-name-active' : 'mt-name' }, row.displayName),
          h('span', { class: 'muted mt-turns-sub' }, row.turnsText),
        ]),
    },
    {
      key: 'latency',
      title: 'Trace Latency (s)',
      minWidth: 144,
      align: 'right',
      sorter: pctSorter((r) => r.latency),
      render: (row) => renderDeltaCell(row.latency),
    },
  ]

  if (!props.inputOnly) {
    cols.push(
      {
        key: 'firstTtft',
        title: 'First TTFT (ms)',
        minWidth: 140,
        align: 'right',
        sorter: pctSorter((r) => r.firstTtft),
        render: (row) => renderDeltaCell(row.firstTtft),
      },
      {
        key: 'avgTtft',
        title: 'Avg TTFT (ms)',
        minWidth: 138,
        align: 'right',
        sorter: pctSorter((r) => r.avgTtft),
        render: (row) => renderDeltaCell(row.avgTtft),
      },
      {
        key: 'avgTpot',
        title: 'Avg TPOT (ms)',
        minWidth: 138,
        align: 'right',
        sorter: pctSorter((r) => r.avgTpot),
        render: (row) => renderDeltaCell(row.avgTpot),
      },
    )
  }

  if (props.matched.hasCacheHit) {
    cols.push({
      key: 'cacheHit',
      title: 'Cache Hit (%)',
      minWidth: 138,
      align: 'right',
      sorter: pctSorter((r) => r.cacheHit),
      render: (row) => renderDeltaCell(row.cacheHit),
    })
  }

  if (props.matched.hasSemanticScore) {
    cols.push({
      key: 'semanticScore',
      title: 'Semantic Score (%)',
      minWidth: 152,
      align: 'right',
      sorter: pctSorter((r) => r.semanticScore),
      render: (row) => renderDeltaCell(row.semanticScore),
    })
  }

  if (props.matched.hasRawIou) {
    cols.push({
      key: 'rawIou',
      title: props.matched.hasSemanticScore ? 'Raw IoU (%)' : 'Inline Accuracy (%)',
      minWidth: 144,
      align: 'right',
      sorter: pctSorter((r) => r.rawIou),
      render: (row) => renderDeltaCell(row.rawIou),
    })
  }

  return cols
})

const rowProps = (row: MatchedTraceRow) => ({
  style: 'cursor: pointer;',
  class: row.key === selectedTraceKey.value ? 'selected-trace-row' : undefined,
  onClick: () => toggleTraceRow(row.key),
})

const turnCharts = computed(() =>
  buildTurnProfileCompareCharts(
    props.matched.rows,
    selectedTraceKey.value,
    props.baselineRequests,
    props.candidateRequests,
    props.baselineInline,
    props.candidateInline,
    {
      inputOnly: props.inputOnly,
      hasCachedTokens: props.hasCachedTokens,
      baselineName: 'Baseline',
      candidateName: 'Candidate',
    },
  ),
)

function specToTable(spec?: ChartSpec): { columns: string[]; rows: Record<string, unknown>[] } {
  if (!spec?.panels.length) return { columns: [], rows: [] }
  const series = spec.panels.flatMap((p) => p.series.filter((s) => !s.tooltipOnly))
  if (!series.length) return { columns: [], rows: [] }
  const xHeader = spec.x.label || 'Turn'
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

const unmatchedTotal = computed(() => props.matched.unmatchedBaseline + props.matched.unmatchedCandidate)
</script>

<template>
  <n-card id="toc-compare-traces" title="Matched Traces" :bordered="false" class="section toc-anchor">
    <template #header-extra>
      <div class="header-controls">
        <n-tag size="small" :bordered="false" class="header-tag">
          {{ matched.rows.length }} matched trace{{ matched.rows.length > 1 ? 's' : '' }}
        </n-tag>
        <n-tag v-if="unmatchedTotal > 0" size="small" type="warning" :bordered="false" class="header-tag">
          {{ unmatchedTotal }} unmatched
        </n-tag>
        <n-select
          v-if="matched.rows.length > 1"
          :value="traceSelectValue"
          :options="traceOptions"
          size="small"
          filterable
          class="trace-select"
          @update:value="changeTrace"
        />
      </div>
    </template>

    <n-collapse v-model:expanded-names="expanded">
      <n-collapse-item id="toc-mt-table" name="per_trace_delta" title="Per-Trace Delta" class="toc-anchor">
        <p class="muted mt-hint">
          Baseline → Candidate per matched trace (sortable by Δ%). Click any row to filter Trace × Turn Matrix &amp; Turn Profile below; click again to show all.
        </p>
        <n-data-table
          size="small"
          :columns="tableColumns"
          :data="matched.rows"
          :row-key="(r: MatchedTraceRow) => r.key"
          :row-props="rowProps"
          :bordered="false"
          :pagination="matched.rows.length > 10 ? { pageSize: 10 } : false"
          :scroll-x="Math.max(820, 240 + (tableColumns.length - 1) * 144)"
        />
      </n-collapse-item>

      <n-collapse-item id="toc-mt-heatmap" name="trace_heatmap" title="Trace × Turn Matrix" class="toc-anchor">
        <trace-turn-heatmap
          :matched-rows="matched.rows"
          :selected-trace-key="selectedTraceKey"
          :baseline-requests="baselineRequests"
          :candidate-requests="candidateRequests"
          :baseline-inline="baselineInline"
          :candidate-inline="candidateInline"
          :baseline-ai="baselineAiJudge"
          :candidate-ai="candidateAiJudge"
          :root="root"
          :baseline-path="baselinePath"
          :candidate-path="candidatePath"
          :baseline-run="baselineRun"
          :candidate-run="candidateRun"
          :input-only="inputOnly"
          :has-cached-tokens="hasCachedTokens"
        />
      </n-collapse-item>

      <n-collapse-item
        v-if="turnCharts.length"
        id="toc-mt-turns"
        name="turn_profile"
        :title="selectedTrace ? `Turn Profile · ${selectedTrace.displayName}` : 'Turn Profile'"
        class="toc-anchor"
      >
        <n-flex v-if="selectedTrace" align="center" :size="8" class="mt-active-bar">
          <n-tag size="small" type="info" closable @close="selectedTraceKey = null">
            Trace: {{ selectedTrace.displayName }} ({{ selectedTrace.turnsText }})
          </n-tag>
          <span class="muted mt-hint-inline">Showing exact per-turn values for this trace.</span>
        </n-flex>

        <div class="charts-grid">
          <chart-card
            v-for="chart in turnCharts"
            :key="`${selectedTraceKey ?? 'all'}-${chart.id}`"
            :class="{ 'wide-chart': chart.wide }"
            :title="chart.title"
            :spec="chart.spec"
            :uid="`${uidPrefix}-${selectedTraceKey ?? 'all'}-${chart.id}`"
            :columns="specToTable(chart.spec).columns"
            :rows="specToTable(chart.spec).rows"
          />
        </div>
      </n-collapse-item>
    </n-collapse>
  </n-card>
</template>

<style scoped>
.toc-anchor {
  scroll-margin-top: 16px;
}

.header-controls {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: nowrap;
}

.header-tag {
  flex-shrink: 0;
  white-space: nowrap;
}

.trace-select {
  width: 280px;
}

@media (max-width: 760px) {
  .header-controls {
    flex-wrap: wrap;
    justify-content: flex-end;
  }

  .trace-select {
    width: 220px;
  }
}

.mt-hint {
  margin: 0 0 10px;
  font-size: 12px;
}

.mt-hint-inline {
  font-size: 12px;
}

.mt-active-bar {
  margin-bottom: 12px;
}

.charts-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
  align-items: start;
}

.charts-grid > .wide-chart {
  grid-column: 1 / -1;
}

:deep(.mt-trace-label) {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

:deep(.mt-name) {
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

:deep(.mt-name-active) {
  font-weight: 700;
  color: #0284c7;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

:global(.dark) :deep(.mt-name-active) {
  color: #38bdf8;
}

:deep(.mt-turns-sub) {
  font-size: 11px;
  line-height: 1.3;
}

:deep(.mt-cell) {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
  white-space: nowrap;
}

:deep(.mt-vals) {
  font-size: 12.5px;
  line-height: 1.35;
}

:deep(.mt-pct) {
  font-size: 11.5px;
  line-height: 1.25;
}

:deep(.tabular) {
  font-variant-numeric: tabular-nums;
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

:deep(.selected-trace-row td) {
  background: rgba(14, 165, 233, 0.09) !important;
}

@media (max-width: 1000px) {
  .charts-grid {
    grid-template-columns: 1fr;
  }
}
</style>
