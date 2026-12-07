<script lang="ts" setup>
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
  NInput,
  NSelect,
  NSpin,
  NStatistic,
  NTag,
} from 'naive-ui'
import { computed, h, ref, watch } from 'vue'
import type { PerfInlineAccuracyResponse, PerfInlineAccuracyTurn } from '../../api/generated/contracts'
import ChartCard from '../../charts/ChartCard.vue'
import DataGrid from '../../components/DataGrid.vue'
import { inlineAccuracyChartSpec } from '../../domain/perf/inlineAccuracyChart'

const props = defineProps<{
  report?: PerfInlineAccuracyResponse
  loading?: boolean
  error?: string
}>()

const emit = defineEmits<{ retry: [] }>()

type OutcomeFilter = 'all' | 'perfect' | 'partial' | 'zero' | 'missing'

interface TurnRow extends PerfInlineAccuracyTurn {
  index: number
  expectedList: string[]
  modelList: string[]
}

const outcomeFilter = ref<OutcomeFilter>('all')
const domainFilter = ref<string>('all')
const searchQuery = ref('')

watch(
  () => props.report?.run,
  () => {
    outcomeFilter.value = 'all'
    domainFilter.value = 'all'
    searchQuery.value = ''
  },
)

function expectedOf(turn: PerfInlineAccuracyTurn): string[] {
  return turn.domain === 'workflow' ? (turn.gt_intents ?? []) : (turn.gt_actions ?? [])
}

function modelOf(turn: PerfInlineAccuracyTurn): string[] {
  if (turn.domain === 'workflow') return turn.model_intent ? [turn.model_intent] : []
  return turn.model_actions ?? []
}

const allRows = computed<TurnRow[]>(() =>
  (props.report?.per_turn ?? []).map((turn, idx) => ({
    ...turn,
    index: idx + 1,
    expectedList: expectedOf(turn),
    modelList: modelOf(turn),
  })),
)

const counts = computed(() => {
  let perfect = 0
  let partial = 0
  let zero = 0
  let missing = 0
  for (const row of allRows.value) {
    if (row.missing) missing += 1
    if (row.score >= 1) perfect += 1
    else if (row.score > 0) partial += 1
    else zero += 1
  }
  return { perfect, partial, zero, missing }
})

const domainEntries = computed(() => Object.entries(props.report?.domains ?? {}))

const outcomeOptions = computed(() => {
  const opts: Array<{ label: string; value: OutcomeFilter }> = [
    { label: `All turns (${allRows.value.length})`, value: 'all' },
    { label: `Exact 100% (${counts.value.perfect})`, value: 'perfect' },
    { label: `Partial (${counts.value.partial})`, value: 'partial' },
    { label: `Zero 0% (${counts.value.zero})`, value: 'zero' },
  ]
  if (counts.value.missing > 0) {
    opts.push({ label: `Missing (${counts.value.missing})`, value: 'missing' })
  }
  return opts
})

const domainOptions = computed(() => [
  { label: 'All domains', value: 'all' },
  ...domainEntries.value.map(([name, info]) => ({
    label: `${name} (${info.scored})`,
    value: name,
  })),
])

const filteredRows = computed(() => {
  const query = searchQuery.value.trim().toLowerCase()
  return allRows.value.filter((row) => {
    if (outcomeFilter.value === 'perfect' && row.score < 1) return false
    if (outcomeFilter.value === 'partial' && !(row.score > 0 && row.score < 1)) return false
    if (outcomeFilter.value === 'zero' && row.score !== 0) return false
    if (outcomeFilter.value === 'missing' && !row.missing) return false
    if (domainFilter.value !== 'all' && row.domain !== domainFilter.value) return false
    if (query) {
      const haystack = [row.conversation_id, row.domain, ...row.expectedList, ...row.modelList].join(' ').toLowerCase()
      if (!haystack.includes(query)) return false
    }
    return true
  })
})

const chartSpec = computed(() => (props.report ? inlineAccuracyChartSpec(props.report.per_turn) : undefined))

const chartTableColumns = ['#', 'Conversation', 'Turn', 'Domain', 'Expected', 'Model', 'Score (%)']
const chartTableRows = computed(() =>
  allRows.value.map((row) => ({
    '#': row.index,
    Conversation: row.conversation_id,
    Turn: row.turn,
    Domain: row.domain,
    Expected: row.expectedList.join(', ') || '—',
    Model: row.missing ? 'MISSING' : row.modelList.join(', ') || '—',
    'Score (%)': Number((row.score * 100).toFixed(2)),
  })),
)

const excludedColumns = ['Conversation', 'Repeat', 'Turn', 'Domain', 'Reason']
const excludedRows = computed(() =>
  (props.report?.excluded_turns ?? []).map((item) => ({
    Conversation: item.conversation_id,
    Repeat: item.repeat ?? 1,
    Turn: item.turn,
    Domain: item.domain,
    Reason: item.exclude_reason,
  })),
)

function buildMultisetCounts(items: string[]): Map<string, number> {
  const map = new Map<string, number>()
  for (const item of items) map.set(item, (map.get(item) ?? 0) + 1)
  return map
}

function renderActionBadges(items: string[], counterpart: string[], role: 'expected' | 'model', row: TurnRow) {
  if (role === 'model' && row.missing) {
    return h(NTag, { size: 'small', type: 'error', bordered: false }, () => 'MISSING')
  }
  if (!items.length) {
    return h('span', { class: 'muted' }, role === 'model' ? '(no tool call)' : '—')
  }

  // Workflow matches a single model intent against the set of valid gt_intents;
  // coding compares multisets of bash executables.
  const isWorkflow = row.domain === 'workflow'
  const remaining = isWorkflow ? new Set(counterpart) : buildMultisetCounts(counterpart)

  return h(
    'div',
    { class: 'action-badges' },
    items.map((item) => {
      let matched = false
      if (isWorkflow) {
        matched = (remaining as Set<string>).has(item)
      } else {
        const countsMap = remaining as Map<string, number>
        const left = countsMap.get(item) ?? 0
        if (left > 0) {
          matched = true
          countsMap.set(item, left - 1)
        }
      }
      const cls = matched ? 'code-pill pill-match' : role === 'model' ? 'code-pill pill-extra' : 'code-pill pill-missed'
      return h('code', { class: cls }, item)
    }),
  )
}

function scoreTagType(score: number): 'success' | 'warning' | 'error' {
  if (score >= 1) return 'success'
  if (score > 0) return 'warning'
  return 'error'
}

const tableColumns = computed<DataTableColumns<TurnRow>>(() => [
  {
    key: 'index',
    title: '#',
    width: 56,
    sorter: (a, b) => a.index - b.index,
  },
  {
    key: 'conversation_id',
    title: 'Conversation',
    minWidth: 170,
    ellipsis: { tooltip: true },
  },
  {
    key: 'turn',
    title: 'Turn',
    width: 88,
    sorter: (a, b) => a.turn - b.turn,
    render: (row) => ((row.repeat ?? 1) > 1 ? `r${row.repeat} · #${row.turn}` : `#${row.turn}`),
  },
  {
    key: 'domain',
    title: 'Domain',
    width: 96,
    render: (row) => h(NTag, { size: 'small', bordered: false }, () => row.domain),
  },
  {
    key: 'expected',
    title: 'Expected Actions',
    minWidth: 180,
    render: (row) => renderActionBadges(row.expectedList, row.modelList, 'expected', row),
  },
  {
    key: 'model',
    title: 'Model Actions',
    minWidth: 180,
    render: (row) => renderActionBadges(row.modelList, row.expectedList, 'model', row),
  },
  {
    key: 'score',
    title: 'Score',
    width: 98,
    sorter: (a, b) => a.score - b.score,
    render: (row) =>
      h(
        NTag,
        { size: 'small', type: scoreTagType(row.score), bordered: false },
        () => `${(row.score * 100).toFixed(1)}%`,
      ),
  },
])

function formatPct(value: number | null | undefined): string {
  return value == null ? '—' : `${(value * 100).toFixed(2)}%`
}

function capitalize(text: string): string {
  return text ? text[0].toUpperCase() + text.slice(1) : text
}

function csvCell(value: unknown): string {
  const s = String(value ?? '')
  return /[",\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s
}

function exportCsv() {
  const header = [
    'Index',
    'Conversation',
    'Repeat',
    'Client Turn',
    'Turn',
    'Domain',
    'Expected',
    'Model',
    'Score (%)',
    'Missing',
  ]
  const lines = [
    header.join(','),
    ...filteredRows.value.map((row) =>
      [
        row.index,
        row.conversation_id,
        row.repeat ?? 1,
        row.client_turn ?? '',
        row.turn,
        row.domain,
        row.expectedList.join(' '),
        row.modelList.join(' '),
        (row.score * 100).toFixed(2),
        row.missing ? 'true' : 'false',
      ]
        .map(csvCell)
        .join(','),
    ),
  ]
  const blob = new Blob([`${lines.join('\n')}\n`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `inline_accuracy_${props.report?.run ?? 'run'}.csv`
  link.click()
  URL.revokeObjectURL(url)
}
</script>

<template>
  <n-card title="Inline Accuracy" :bordered="false" class="inline-accuracy-card">
    <n-alert v-if="error" type="error" class="block">
      {{ error }}
      <n-button size="tiny" @click="emit('retry')">Retry</n-button>
    </n-alert>
    <n-spin v-else :show="!!loading">
      <template v-if="report">
        <n-flex align="center" :size="36" :wrap="true" class="summary-bar">
          <n-statistic label="Inline Accuracy" class="tabular">
            {{ formatPct(report.score) }}
          </n-statistic>
          <n-statistic label="Scored / Issued" class="tabular">
            {{ report.turns.scored }} / {{ report.turns.issued }}
          </n-statistic>
          <n-statistic
            v-for="[domain, info] in domainEntries"
            :key="domain"
            :label="`${capitalize(domain)} (${info.scored})`"
            class="tabular"
          >
            {{ formatPct(info.score) }}
          </n-statistic>
          <n-flex align="center" :size="8" :wrap="true" class="outcome-pills">
            <n-tag size="small" type="success" :bordered="false">Exact: {{ counts.perfect }}</n-tag>
            <n-tag size="small" type="warning" :bordered="false">Partial: {{ counts.partial }}</n-tag>
            <n-tag size="small" type="error" :bordered="false">Zero: {{ counts.zero }}</n-tag>
            <n-tag v-if="report.turns.missing > 0" size="small" type="error">
              Missing: {{ report.turns.missing }}
            </n-tag>
            <n-tag v-if="report.turns.excluded > 0" size="small" :bordered="false">
              Excluded: {{ report.turns.excluded }}
            </n-tag>
          </n-flex>
        </n-flex>

        <n-collapse :default-expanded-names="['inline_chart', 'inline_turns']">
          <n-collapse-item v-if="chartSpec" name="inline_chart" title="Per-turn Score">
            <chart-card
              title="Per-turn Inline Accuracy"
              :spec="chartSpec"
              uid="inline_accuracy_turns"
              :height="280"
              :columns="chartTableColumns"
              :rows="chartTableRows"
            />
          </n-collapse-item>

          <n-collapse-item name="inline_turns" title="Turn Verification Details">
            <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="toolbar">
              <n-flex align="center" :size="10" :wrap="true">
                <n-select
                  v-model:value="outcomeFilter"
                  :options="outcomeOptions"
                  size="small"
                  style="width: 170px"
                />
                <n-select
                  v-if="domainEntries.length > 1"
                  v-model:value="domainFilter"
                  :options="domainOptions"
                  size="small"
                  style="width: 150px"
                />
                <n-input
                  v-model:value="searchQuery"
                  size="small"
                  clearable
                  placeholder="Filter conversation or action..."
                  style="width: 240px"
                />
              </n-flex>
              <n-flex align="center" :size="12">
                <span class="muted">
                  {{ filteredRows.length }} of {{ allRows.length }} scored turns
                </span>
                <n-button size="small" quaternary type="info" @click="exportCsv">Download CSV</n-button>
              </n-flex>
            </n-flex>

            <n-data-table
              v-if="filteredRows.length"
              :columns="tableColumns"
              :data="filteredRows"
              :row-key="(row: TurnRow) => `${row.index}-${row.conversation_id}-${row.turn}`"
              :bordered="false"
              :single-line="false"
              :scroll-x="860"
              size="small"
              :pagination="filteredRows.length > 20 ? { pageSize: 20 } : false"
            />
            <n-empty v-else description="No turns match the current filter" />
          </n-collapse-item>

          <n-collapse-item
            v-if="excludedRows.length"
            name="inline_excluded"
            :title="`Excluded Turns (${excludedRows.length})`"
          >
            <data-grid name="inline_accuracy_excluded" :columns="excludedColumns" :rows="excludedRows" />
          </n-collapse-item>
        </n-collapse>
      </template>
      <div v-else class="loading-placeholder" />
    </n-spin>
  </n-card>
</template>

<style scoped>
.block {
  margin-bottom: 12px;
}
.summary-bar {
  margin-bottom: 18px;
}
.tabular :deep(.n-statistic__value) {
  font-variant-numeric: tabular-nums;
}
.outcome-pills {
  margin-left: auto;
}
.toolbar {
  margin-bottom: 12px;
}
.loading-placeholder {
  min-height: 120px;
}
.inline-accuracy-card :deep(.action-badges) {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.inline-accuracy-card :deep(.code-pill) {
  display: inline-block;
  font-family: v-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.4;
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid transparent;
}
.inline-accuracy-card :deep(.pill-match) {
  background: rgba(24, 160, 88, 0.14);
  border-color: rgba(24, 160, 88, 0.32);
  color: #18a058;
}
.inline-accuracy-card :deep(.pill-missed) {
  background: rgba(240, 160, 32, 0.14);
  border-color: rgba(240, 160, 32, 0.34);
  color: #d97706;
}
.inline-accuracy-card :deep(.pill-extra) {
  background: rgba(208, 48, 80, 0.12);
  border-color: rgba(208, 48, 80, 0.3);
  color: #d03050;
}
</style>
