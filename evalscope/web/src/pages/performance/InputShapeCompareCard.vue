<script lang="ts" setup>
import { HelpCircleOutline } from '@vicons/ionicons-v5'
import type { DataTableColumns } from 'naive-ui'
import {
  NButton,
  NCard,
  NCollapse,
  NCollapseItem,
  NDataTable,
  NFlex,
  NIcon,
  NModal,
  NRadioButton,
  NRadioGroup,
  NTag,
  NTooltip,
} from 'naive-ui'
import { computed, h, nextTick, ref, useTemplateRef, watch } from 'vue'
import type { PerfRequestMetrics } from '../../api/generated/contracts'
import { ChartView } from '../../charts/view'
import { renderMarkdown } from '../../domain/markdown/vditorWarmup'
import type { DeltaVerdict } from '../../domain/perf/compareModel'
import {
  type BucketStat,
  buildInputShapeComparison,
  type InputShapeBucketRow,
  type InputShapeSection,
} from '../../domain/perf/inputShapeCompare'
import { dark } from '../../state'

const props = defineProps<{
  baselineRequests: PerfRequestMetrics[]
  candidateRequests: PerfRequestMetrics[]
  inputOnly: boolean
  hasCachedTokens: boolean
  uidPrefix: string
}>()

const stat = ref<BucketStat>('p50')
const expanded = ref<string[]>(['context_tpot', 'uncached_ttft', 'prompt_latency'])
const helpOpen = ref(false)
const helpTitle = ref('')
const helpMarkdown = ref('')
const helpEl = useTemplateRef('helpEl')

function openHelp(sec: InputShapeSection): void {
  helpTitle.value = sec.title
  helpMarkdown.value = sec.helpMarkdown
  helpOpen.value = true
}

function renderHelp(): void {
  if (!helpMarkdown.value) return
  const md = helpMarkdown.value
  void nextTick()
    .then(
      () => helpEl.value && renderMarkdown(helpEl.value, md, { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' }),
    )
    .catch((e) => console.warn('[vditor] input-shape help modal failed:', e))
}

watch([helpOpen, helpMarkdown, dark], ([open]) => {
  if (open) renderHelp()
})

function expandSection(name: string): void {
  if (!expanded.value.includes(name)) {
    expanded.value = [...expanded.value, name]
  }
}

defineExpose({ expandSection })

const result = computed(() =>
  buildInputShapeComparison(props.baselineRequests, props.candidateRequests, {
    inputOnly: props.inputOnly,
    hasCachedTokens: props.hasCachedTokens,
    stat: stat.value,
    baselineName: 'Baseline',
    candidateName: 'Candidate',
  }),
)

const excludedTotal = computed(() => result.value.excludedBaselineFailed + result.value.excludedCandidateFailed)

const VERDICT_META: Record<DeltaVerdict, { label: string; type: 'success' | 'error' | 'default' | 'warning' }> = {
  improvement: { label: 'Improvement', type: 'success' },
  regression: { label: 'Regression', type: 'error' },
  neutral: { label: 'Neutral', type: 'default' },
  incomputable: { label: 'N/A', type: 'warning' },
}

function columnsFor(section: InputShapeSection): DataTableColumns<InputShapeBucketRow> {
  return [
    {
      key: 'label',
      title: section.bucketHeader,
      minWidth: 160,
      render: (row) => {
        const labelEl = h('span', { class: ['bucket-name', row.lowSample && 'metric-muted'] }, row.label)
        if (!row.lowSample) return labelEl
        return h(
          NTooltip,
          { trigger: 'hover' },
          {
            trigger: () =>
              h(NFlex, { align: 'center', size: 6, inline: true }, () => [
                labelEl,
                h(NTag, { size: 'tiny', type: 'warning', bordered: false }, () => 'Low N'),
              ]),
            default: () =>
              `Low sample count in this bucket (Baseline N=${row.baselineCount}, Candidate N=${row.candidateCount}).`,
          },
        )
      },
    },
    {
      key: 'samples',
      title: 'N (Base / Cand)',
      minWidth: 126,
      align: 'right',
      render: (row) =>
        h(
          'span',
          { class: ['tabular', row.lowSample && 'metric-muted'] },
          `${row.baselineCount} / ${row.candidateCount}`,
        ),
    },
    {
      key: 'baselineText',
      title: 'Baseline',
      minWidth: 116,
      align: 'right',
      render: (row) => h('span', { class: ['tabular', row.lowSample && 'metric-muted'] }, row.baselineText),
    },
    {
      key: 'candidateText',
      title: 'Candidate',
      minWidth: 116,
      align: 'right',
      render: (row) => h('span', { class: ['tabular', row.lowSample && 'metric-muted'] }, row.candidateText),
    },
    {
      key: 'absDeltaText',
      title: 'Δ (Abs)',
      minWidth: 112,
      align: 'right',
      render: (row) => h('span', { class: ['tabular', row.lowSample && 'metric-muted'] }, row.absDeltaText),
    },
    {
      key: 'pctDeltaText',
      title: 'Δ (%)',
      minWidth: 100,
      align: 'right',
      render: (row) => {
        const cls =
          row.verdict === 'improvement' ? 'delta-good' : row.verdict === 'regression' ? 'delta-bad' : 'delta-neutral'
        return h('span', { class: ['tabular', cls, row.lowSample && 'metric-muted'] }, row.pctDeltaText)
      },
    },
    {
      key: 'verdict',
      title: 'Verdict',
      width: 120,
      align: 'right',
      render: (row) => {
        const meta = VERDICT_META[row.verdict]
        return h(
          NTag,
          { size: 'small', type: meta.type, bordered: false, class: row.lowSample ? 'tag-muted' : undefined },
          () => meta.label,
        )
      },
    },
  ]
}

function csvCell(value: unknown): string {
  const s = String(value ?? '')
  return /[",\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s
}

function exportSectionCsv(section: InputShapeSection): void {
  if (!section.rows.length) return
  const header = [
    section.bucketHeader,
    'Baseline N',
    'Candidate N',
    `Baseline (${section.metricLabel})`,
    `Candidate (${section.metricLabel})`,
    'Delta (Abs)',
    'Delta (%)',
    'Verdict',
  ]
  const lines = [
    header.map(csvCell).join(','),
    ...section.rows.map((row) =>
      [
        row.label,
        row.baselineCount,
        row.candidateCount,
        row.baselineText,
        row.candidateText,
        row.absDeltaText,
        row.pctDeltaText,
        row.verdict,
      ]
        .map(csvCell)
        .join(','),
    ),
  ]
  const blob = new Blob([`${lines.join('\n')}\n`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `input_shape_${section.id}_${stat.value}.csv`
  link.click()
  URL.revokeObjectURL(url)
}
</script>

<template>
  <n-card
    v-if="result.sections.length"
    id="toc-compare-input-shape"
    title="Input-Shape Scaling"
    :bordered="false"
    class="section toc-anchor"
  >
    <template #header-extra>
      <n-flex align="center" :size="10" :wrap="true">
        <n-tooltip v-if="excludedTotal > 0" trigger="hover">
          <template #trigger>
            <n-tag size="small" type="warning" :bordered="false">
              {{ excludedTotal }} failed excluded
            </n-tag>
          </template>
          Failed requests excluded from latency buckets (Baseline: {{ result.excludedBaselineFailed }}, Candidate:
          {{ result.excludedCandidateFailed }}).
        </n-tooltip>
        <n-radio-group v-model:value="stat" size="small">
          <n-radio-button value="p50">P50</n-radio-button>
          <n-radio-button value="mean">Mean</n-radio-button>
          <n-radio-button value="p90">P90</n-radio-button>
        </n-radio-group>
      </n-flex>
    </template>

    <n-collapse v-model:expanded-names="expanded">
      <n-collapse-item
        v-for="sec in result.sections"
        :key="`${sec.id}-${sec.totalBaseline}-${sec.totalCandidate}`"
        :id="sec.tocId"
        :name="sec.id"
        :title="sec.chartTitle"
        class="toc-anchor"
      >
        <div class="is-section-bar">
          <div class="is-hint-group">
            <p class="muted is-hint">{{ sec.subtitle }}</p>
            <n-button
              quaternary
              circle
              size="tiny"
              aria-label="Chart explanation"
              class="is-help-btn"
              @click="openHelp(sec)"
            >
              <template #icon>
                <n-icon :component="HelpCircleOutline" :size="16" />
              </template>
            </n-button>
          </div>
          <n-button size="small" quaternary type="info" class="is-csv-btn" @click="exportSectionCsv(sec)">
            Download CSV
          </n-button>
        </div>
        <n-data-table
          size="small"
          :columns="columnsFor(sec)"
          :data="sec.rows"
          :row-key="(r: InputShapeBucketRow) => r.key"
          :bordered="false"
          :scroll-x="840"
          class="bucket-table"
        />
        <div class="bucket-chart">
          <chart-view :spec="sec.chartSpec" :uid="`${uidPrefix}-${sec.id}-${stat}`" />
        </div>
      </n-collapse-item>
    </n-collapse>

    <n-modal
      v-model:show="helpOpen"
      preset="card"
      :title="helpTitle"
      class="is-help-modal"
      :style="{ width: '760px', maxWidth: '92vw' }"
    >
      <div class="is-help-md"><div ref="helpEl" /></div>
    </n-modal>
  </n-card>
</template>

<style scoped>
.toc-anchor {
  scroll-margin-top: 16px;
}

.section {
  margin-bottom: 20px;
}

.is-section-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.is-hint-group {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}

.is-hint {
  margin: 0;
  font-size: 12px;
}

.is-help-btn {
  flex-shrink: 0;
}

.is-csv-btn {
  flex-shrink: 0;
}

.bucket-table {
  margin-bottom: 12px;
}

.bucket-chart {
  width: 100%;
}

:deep(.bucket-name) {
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

:deep(.tabular) {
  font-variant-numeric: tabular-nums;
}

:deep(.metric-muted) {
  opacity: 0.65;
}

:deep(.tag-muted) {
  opacity: 0.65;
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
</style>

<style>
.is-help-modal .is-help-md {
  max-height: 70vh;
  overflow-y: auto;
}
.is-help-modal .vditor-reset {
  font-size: 13.5px;
  line-height: 1.7;
  padding: 0;
}
.is-help-modal .vditor-reset > :first-child {
  margin-top: 0;
}
.is-help-modal .vditor-reset > :last-child {
  margin-bottom: 0;
}
</style>
