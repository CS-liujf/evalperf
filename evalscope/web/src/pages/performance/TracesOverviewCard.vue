<script lang="ts" setup>
import type { DataTableColumns } from 'naive-ui'
import { NButton, NCard, NCollapse, NCollapseItem, NDataTable, NFlex, NTag, NTooltip } from 'naive-ui'
import { computed, h } from 'vue'
import { format } from '../../api/client'
import type {
  PerfInlineAccuracyResponse,
  PerfTraceItem,
  PerfTraceSummaryRow,
  PerfWorkloadThroughputRow,
} from '../../api/generated/contracts'

const props = defineProps<{
  traces: PerfTraceItem[]
  parallel?: number | null
  selectedTraceId: string | null
  traceSummary?: PerfTraceSummaryRow[] | null
  workloadThroughput?: PerfWorkloadThroughputRow[] | null
  inlineAccuracy?: PerfInlineAccuracyResponse
}>()

const emit = defineEmits<{ 'update:selectedTraceId': [value: string | null] }>()

const isConcurrent = computed(() => (props.parallel ?? 1) > 1)
const hasCacheHit = computed(() => props.traces.some((t) => t.cache_hit_rate != null))
const hasWorkerId = computed(() => props.traces.some((t) => t.worker_id != null))

/** Map conversation_id -> average inline accuracy score (semantic when present, else raw IoU). */
const inlineScoreByConv = computed(() => {
  const perTurn = props.inlineAccuracy?.per_turn ?? []
  if (!perTurn.length) return new Map<string, number>()
  const useSemantic = props.inlineAccuracy?.semantic_score != null
  const acc = new Map<string, { sum: number; count: number }>()
  for (const t of perTurn) {
    const val = useSemantic && t.semantic_score != null ? t.semantic_score : t.score
    const prev = acc.get(t.conversation_id)
    if (prev) {
      prev.sum += val
      prev.count += 1
    } else {
      acc.set(t.conversation_id, { sum: val, count: 1 })
    }
  }
  const out = new Map<string, number>()
  for (const [k, v] of acc) out.set(k, (v.sum / v.count) * 100)
  return out
})

const hasInlineScores = computed(() =>
  props.traces.some((t) => t.conversation_id != null && inlineScoreByConv.value.has(t.conversation_id)),
)

const activeTrace = computed(() => props.traces.find((t) => t.trace_id === props.selectedTraceId))

function displayName(trace: PerfTraceItem): string {
  return trace.conversation_id || trace.trace_id
}

function toggleTrace(traceId: string): void {
  emit('update:selectedTraceId', props.selectedTraceId === traceId ? null : traceId)
}

// ---------------------------------------------------------------------------
// Swimlane Execution Timeline (Gantt)
// ---------------------------------------------------------------------------

interface TimelineLane {
  label: string
  items: PerfTraceItem[]
}

const totalWallTime = computed(() => {
  const maxEnd = Math.max(0, ...props.traces.map((t) => t.completed_offset_s))
  return maxEnd > 0 ? maxEnd : 1
})

const timeTicks = computed(() => {
  const max = totalWallTime.value
  return [0, 0.25, 0.5, 0.75, 1].map((frac) => ({
    pct: frac * 100,
    label: `${max >= 100 ? Math.round(max * frac) : (max * frac).toFixed(1)}s`,
  }))
})

const timelineLanes = computed<TimelineLane[]>(() => {
  if (!props.traces.length) return []
  // Concurrent runs: group into worker swimlanes (or greedy interval-packed lanes for legacy DBs).
  if (isConcurrent.value) {
    if (hasWorkerId.value) {
      const byWorker = new Map<number, PerfTraceItem[]>()
      for (const t of props.traces) {
        const w = t.worker_id ?? 0
        const list = byWorker.get(w)
        if (list) list.push(t)
        else byWorker.set(w, [t])
      }
      return [...byWorker.entries()]
        .sort((a, b) => a[0] - b[0])
        .map(([w, items]) => ({
          label: `Worker ${w}`,
          items: [...items].sort((a, b) => a.start_offset_s - b.start_offset_s),
        }))
    }
    const sorted = [...props.traces].sort((a, b) => a.start_offset_s - b.start_offset_s)
    const lanes: Array<{ end: number; items: PerfTraceItem[] }> = []
    for (const t of sorted) {
      const target = lanes.find((l) => l.end <= t.start_offset_s + 1e-3)
      if (target) {
        target.items.push(t)
        target.end = Math.max(target.end, t.completed_offset_s)
      } else {
        lanes.push({ end: t.completed_offset_s, items: [t] })
      }
    }
    return lanes.map((l, idx) => ({ label: `Lane ${idx + 1}`, items: l.items }))
  }
  // Sequential runs (parallel <= 1): one row per trace so labels and handoffs are directly legible.
  return props.traces.map((t, idx) => ({
    label: `#${idx + 1} ${displayName(t)}`,
    items: [t],
  }))
})

function barStyle(trace: PerfTraceItem): Record<string, string> {
  const span = totalWallTime.value
  const left = Math.max(0, Math.min(100, (trace.start_offset_s / span) * 100))
  const rawWidth = ((trace.completed_offset_s - trace.start_offset_s) / span) * 100
  const width = Math.max(0.8, Math.min(100 - left, rawWidth))
  return { left: `${left}%`, width: `${width}%` }
}

function barStatusClass(trace: PerfTraceItem): string {
  if (trace.failed_count === 0) return 'bar-ok'
  if (trace.success_count > 0) return 'bar-partial'
  return 'bar-fail'
}

// ---------------------------------------------------------------------------
// Summary & Per-Trace Tables
// ---------------------------------------------------------------------------

const traceSummaryColumns: DataTableColumns<PerfTraceSummaryRow> = [
  { title: 'Metric', key: 'metric', minWidth: 165 },
  { title: 'Mean', key: 'mean', align: 'right', render: (r) => format(r.mean, 2) },
  { title: 'P50', key: 'p50', align: 'right', render: (r) => format(r.p50, 2) },
  { title: 'P90', key: 'p90', align: 'right', render: (r) => format(r.p90, 2) },
  { title: 'P99', key: 'p99', align: 'right', render: (r) => format(r.p99, 2) },
  { title: 'Max', key: 'max', align: 'right', render: (r) => format(r.max, 2) },
]

const workloadColumns: DataTableColumns<PerfWorkloadThroughputRow> = [
  { title: 'Throughput Metric', key: 'metric', minWidth: 165 },
  { title: 'Overall', key: 'overall', align: 'right', render: (r) => format(r.overall, 2) },
  { title: 'Steady State', key: 'steady_state', align: 'right', render: (r) => format(r.steady_state, 2) },
  { title: 'Last Window', key: 'last_window', align: 'right', render: (r) => format(r.last_window, 2) },
]

const traceTableColumns = computed<DataTableColumns<PerfTraceItem>>(() => {
  const cols: DataTableColumns<PerfTraceItem> = [
    {
      title: 'Trace / Conversation',
      key: 'trace_id',
      minWidth: 200,
      ellipsis: { tooltip: true },
      render: (row) =>
        h(NFlex, { align: 'center', size: 6, wrap: false }, () => [
          h(
            'span',
            { class: row.trace_id === props.selectedTraceId ? 'trace-name-active' : 'trace-name' },
            displayName(row),
          ),
          ...(isConcurrent.value && row.worker_id != null
            ? [h(NTag, { size: 'tiny', bordered: false }, () => `W${row.worker_id}`)]
            : []),
        ]),
    },
    {
      title: 'Turns',
      key: 'turn_count',
      width: 72,
      align: 'right',
      sorter: (a, b) => a.turn_count - b.turn_count,
    },
    {
      title: 'Status',
      key: 'failed_count',
      width: 90,
      align: 'center',
      render: (row) =>
        h(
          NTag,
          {
            size: 'small',
            bordered: false,
            type: row.failed_count === 0 ? 'success' : row.success_count > 0 ? 'warning' : 'error',
          },
          () => (row.failed_count === 0 ? 'OK' : `${row.success_count}/${row.turn_count}`),
        ),
    },
    {
      title: 'Trace Latency (s)',
      key: 'trace_latency_s',
      width: 135,
      align: 'right',
      sorter: (a, b) => a.trace_latency_s - b.trace_latency_s,
      render: (row) => format(row.trace_latency_s, 1),
    },
    {
      title: 'First TTFT (ms)',
      key: 'first_turn_ttft_ms',
      width: 125,
      align: 'right',
      sorter: (a, b) => (a.first_turn_ttft_ms ?? -1) - (b.first_turn_ttft_ms ?? -1),
      render: (row) => (row.first_turn_ttft_ms != null ? format(row.first_turn_ttft_ms, 0) : '—'),
    },
    {
      title: 'Avg TTFT (ms)',
      key: 'avg_ttft_ms',
      width: 120,
      align: 'right',
      sorter: (a, b) => (a.avg_ttft_ms ?? -1) - (b.avg_ttft_ms ?? -1),
      render: (row) => (row.avg_ttft_ms != null ? format(row.avg_ttft_ms, 0) : '—'),
    },
    {
      title: 'Avg TPOT (ms)',
      key: 'avg_tpot_ms',
      width: 120,
      align: 'right',
      sorter: (a, b) => (a.avg_tpot_ms ?? -1) - (b.avg_tpot_ms ?? -1),
      render: (row) => (row.avg_tpot_ms != null ? format(row.avg_tpot_ms, 1) : '—'),
    },
    {
      title: 'Tokens (P / C)',
      key: 'total_prompt_tokens',
      width: 145,
      align: 'right',
      sorter: (a, b) => a.total_prompt_tokens - b.total_prompt_tokens,
      render: (row) => `${format(row.total_prompt_tokens, 0)} / ${format(row.total_completion_tokens, 0)}`,
    },
  ]
  if (hasCacheHit.value) {
    cols.push({
      title: 'Cache Hit',
      key: 'cache_hit_rate',
      width: 100,
      align: 'right',
      sorter: (a, b) => (a.cache_hit_rate ?? -1) - (b.cache_hit_rate ?? -1),
      render: (row) => (row.cache_hit_rate != null ? `${format(row.cache_hit_rate, 1)}%` : '—'),
    })
  }
  if (hasInlineScores.value) {
    cols.push({
      title: 'Inline Score',
      key: 'inline_score',
      width: 110,
      align: 'right',
      sorter: (a, b) =>
        (inlineScoreByConv.value.get(a.conversation_id ?? '') ?? -1) -
        (inlineScoreByConv.value.get(b.conversation_id ?? '') ?? -1),
      render: (row) => {
        const s = row.conversation_id != null ? inlineScoreByConv.value.get(row.conversation_id) : undefined
        return s != null ? `${format(s, 1)}%` : '—'
      },
    })
  }
  cols.push({
    title: '',
    key: 'action',
    width: 88,
    align: 'center',
    render: (row) =>
      h(
        NButton,
        {
          size: 'tiny',
          quaternary: row.trace_id !== props.selectedTraceId,
          secondary: row.trace_id === props.selectedTraceId,
          type: 'info',
          onClick: (e: MouseEvent) => {
            e.stopPropagation()
            toggleTrace(row.trace_id)
          },
        },
        () => (row.trace_id === props.selectedTraceId ? 'Selected' : 'Inspect'),
      ),
  })
  return cols
})

const traceRowProps = (row: PerfTraceItem) => ({
  style: 'cursor: pointer;',
  class: row.trace_id === props.selectedTraceId ? 'selected-trace-row' : undefined,
  onClick: () => toggleTrace(row.trace_id),
})

const hasSummaryTables = computed(() => Boolean(props.traceSummary?.length || props.workloadThroughput?.length))
const defaultExpanded = computed(() => ['trace_timeline', 'trace_table'])
</script>

<template>
  <n-card title="Traces" :bordered="false">
    <template #header-extra>
      <n-flex align="center" :size="8" :wrap="true">
        <n-tag size="small" :bordered="false">{{ traces.length }} traces</n-tag>
        <n-tag v-if="isConcurrent" size="small" type="info" :bordered="false">Parallel {{ parallel }}</n-tag>
        <n-tag
          v-if="activeTrace"
          size="small"
          type="info"
          closable
          @close="emit('update:selectedTraceId', null)"
        >
          Selected: {{ displayName(activeTrace) }}
        </n-tag>
      </n-flex>
    </template>

    <n-collapse :default-expanded-names="defaultExpanded">
      <n-collapse-item v-if="hasSummaryTables" name="trace_summary" title="Trace & Workload Summary">
        <div class="summary-grid">
          <n-card v-if="traceSummary?.length" size="small" title="Trace-Level Distribution" :bordered="true">
            <n-data-table
              size="small"
              :columns="traceSummaryColumns"
              :data="traceSummary"
              :row-key="(r: PerfTraceSummaryRow) => r.metric"
              :bordered="false"
            />
          </n-card>
          <n-card v-if="workloadThroughput?.length" size="small" title="Workload Throughput" :bordered="true">
            <n-data-table
              size="small"
              :columns="workloadColumns"
              :data="workloadThroughput"
              :row-key="(r: PerfWorkloadThroughputRow) => r.metric"
              :bordered="false"
            />
          </n-card>
        </div>
      </n-collapse-item>

      <n-collapse-item name="trace_timeline" :title="isConcurrent ? 'Worker Execution Timeline' : 'Trace Timeline'">
        <p class="muted timeline-hint">
          Click any trace bar to drill down into its per-turn charts and requests below.
        </p>
        <div class="timeline-scroll">
          <div v-for="lane in timelineLanes" :key="lane.label" class="timeline-row">
            <div class="lane-label" :title="lane.label">{{ lane.label }}</div>
            <div class="lane-track">
              <n-tooltip v-for="trace in lane.items" :key="trace.trace_id" trigger="hover" placement="top">
                <template #trigger>
                  <button
                    type="button"
                    class="trace-bar"
                    :class="[
                      barStatusClass(trace),
                      {
                        'is-selected': trace.trace_id === selectedTraceId,
                        'is-dimmed': selectedTraceId != null && trace.trace_id !== selectedTraceId,
                      },
                    ]"
                    :style="barStyle(trace)"
                    @click="toggleTrace(trace.trace_id)"
                  >
                    <span class="bar-text">{{ displayName(trace) }}</span>
                  </button>
                </template>
                <div class="bar-tooltip">
                  <div><strong>{{ displayName(trace) }}</strong></div>
                  <div>
                    Window: {{ format(trace.start_offset_s, 1) }}s – {{ format(trace.completed_offset_s, 1) }}s
                    ({{ format(trace.trace_latency_s, 1) }}s)
                  </div>
                  <div>
                    Turns: {{ trace.turn_count }} ({{ trace.success_count }} OK<template v-if="trace.failed_count">,
                      {{ trace.failed_count }} FAIL</template>)
                  </div>
                  <div v-if="trace.avg_ttft_ms != null || trace.avg_tpot_ms != null">
                    Avg TTFT: {{ trace.avg_ttft_ms != null ? `${format(trace.avg_ttft_ms, 0)} ms` : '—' }} ·
                    Avg TPOT: {{ trace.avg_tpot_ms != null ? `${format(trace.avg_tpot_ms, 1)} ms` : '—' }}
                  </div>
                  <div v-if="trace.cache_hit_rate != null">Cache Hit: {{ format(trace.cache_hit_rate, 1) }}%</div>
                </div>
              </n-tooltip>
            </div>
          </div>
        </div>
        <div class="timeline-axis">
          <div class="lane-label" />
          <div class="axis-track">
            <span
              v-for="tick in timeTicks"
              :key="tick.pct"
              class="axis-tick"
              :style="{ left: `${tick.pct}%` }"
            >
              {{ tick.label }}
            </span>
          </div>
        </div>
      </n-collapse-item>

      <n-collapse-item name="trace_table" title="Per-Trace Summary">
        <n-data-table
          size="small"
          :columns="traceTableColumns"
          :data="traces"
          :row-key="(r: PerfTraceItem) => r.trace_id"
          :row-props="traceRowProps"
          :bordered="false"
          :pagination="traces.length > 10 ? { pageSize: 10 } : false"
          :scroll-x="960"
        />
      </n-collapse-item>
    </n-collapse>
  </n-card>
</template>

<style scoped>
.summary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(380px, 1fr));
  gap: 14px;
}
.timeline-hint {
  margin: 0 0 10px;
}
.timeline-scroll {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 280px;
  overflow-y: auto;
  padding-right: 4px;
}
.timeline-row {
  display: flex;
  align-items: center;
  gap: 10px;
}
.lane-label {
  width: 170px;
  flex-shrink: 0;
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.lane-track {
  position: relative;
  flex: 1;
  height: 24px;
  border-radius: 5px;
  background: rgba(128, 128, 128, 0.09);
  overflow: hidden;
}
.trace-bar {
  position: absolute;
  top: 2px;
  bottom: 2px;
  border: 1px solid transparent;
  border-radius: 4px;
  padding: 0 6px;
  display: flex;
  align-items: center;
  cursor: pointer;
  color: #ffffff;
  font-size: 11px;
  font-weight: 500;
  overflow: hidden;
  transition: opacity 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease;
}
.trace-bar:hover {
  filter: brightness(1.08);
  z-index: 2;
}
.trace-bar.bar-ok {
  background: #0ea5e9;
}
.trace-bar.bar-partial {
  background: #f59e0b;
}
.trace-bar.bar-fail {
  background: #ef4444;
}
.trace-bar.is-selected {
  border-color: #ffffff;
  box-shadow: 0 0 0 2px rgba(14, 165, 233, 0.55);
  z-index: 3;
}
.trace-bar.is-dimmed {
  opacity: 0.35;
}
.bar-text {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.bar-tooltip {
  font-size: 12px;
  line-height: 1.55;
}
.timeline-axis {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 6px;
}
.axis-track {
  position: relative;
  flex: 1;
  height: 18px;
  border-top: 1px solid rgba(128, 128, 128, 0.22);
}
.axis-tick {
  position: absolute;
  top: 3px;
  transform: translateX(-50%);
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
}
.axis-tick:first-child {
  transform: translateX(0);
}
.axis-tick:last-child {
  transform: translateX(-100%);
}
.trace-name {
  font-weight: 500;
}
.trace-name-active {
  font-weight: 700;
  color: #0ea5e9;
}
:deep(.selected-trace-row td) {
  background: rgba(14, 165, 233, 0.08) !important;
}
</style>
