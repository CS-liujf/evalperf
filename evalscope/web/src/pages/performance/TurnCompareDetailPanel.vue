<script lang="ts" setup>
import type { DataTableColumns } from 'naive-ui'
import {
  NAlert,
  NButton,
  NCard,
  NDataTable,
  NFlex,
  NRadioButton,
  NRadioGroup,
  NSkeleton,
  NTag,
  useMessage,
} from 'naive-ui'
import { computed, h, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, format } from '../../api/client'
import type {
  PerfAiJudgeTurn,
  PerfRequestConversationResponse,
  PerfRequestReproResponse,
} from '../../api/generated/contracts'
import { buildQueryKey, useCachedQuery } from '../../api/useCachedQuery'
import ReproLevelHelpButton from '../../components/ReproLevelHelpButton.vue'
import { renderMarkdown } from '../../domain/markdown/vditorWarmup'
import {
  fenced,
  formatAssistantMessageMarkdown,
  formatContextMessagesMarkdown,
} from '../../domain/perf/messageMarkdown'
import {
  formatReproSummary,
  MAX_VDITOR_REPRO_CHARS,
  materializeRequestRepro,
  previewReproText,
  type ReproLevel,
  storePendingRepro,
} from '../../domain/perf/reproHandoff'
import type { HeatmapCell } from '../../domain/perf/traceHeatmap'
import { dark } from '../../state'

const props = defineProps<{
  cell: HeatmapCell
  root: string
  baselinePath: string
  candidatePath: string
  baselineRun: string
  candidateRun: string
  inlineScoreLabel: string
  inputOnly: boolean
  canPrev: boolean
  canNext: boolean
}>()

const emit = defineEmits<{
  prev: []
  next: []
  close: []
}>()

const router = useRouter()
const message = useMessage()
const view = ref<'output' | 'context' | 'repro'>('output')
const reproLevel = ref<ReproLevel>('l0')
const materializingSide = ref<'baseline' | 'candidate' | null>(null)
watch(
  () => props.cell.key,
  () => {
    if (view.value === 'repro') view.value = 'output'
    reproLevel.value = 'l0'
  },
)

const bRowId = computed(() => props.cell.baselineReq?.row_id ?? null)
const cRowId = computed(() => props.cell.candidateReq?.row_id ?? null)

const bConvQuery = useCachedQuery<PerfRequestConversationResponse>(
  () =>
    bRowId.value != null
      ? buildQueryKey('/api/v1/perf/request-conversation', {
          root_path: props.root,
          path: props.baselinePath,
          run: props.baselineRun,
          row_id: bRowId.value,
        })
      : null,
  (signal) =>
    api<PerfRequestConversationResponse>(
      '/api/v1/perf/request-conversation',
      { root_path: props.root, path: props.baselinePath, run: props.baselineRun, row_id: bRowId.value! },
      signal,
    ),
)

const cConvQuery = useCachedQuery<PerfRequestConversationResponse>(
  () =>
    cRowId.value != null
      ? buildQueryKey('/api/v1/perf/request-conversation', {
          root_path: props.root,
          path: props.candidatePath,
          run: props.candidateRun,
          row_id: cRowId.value,
        })
      : null,
  (signal) =>
    api<PerfRequestConversationResponse>(
      '/api/v1/perf/request-conversation',
      { root_path: props.root, path: props.candidatePath, run: props.candidateRun, row_id: cRowId.value! },
      signal,
    ),
)

const bReproQuery = useCachedQuery<PerfRequestReproResponse>(
  () =>
    view.value === 'repro' && bRowId.value != null
      ? buildQueryKey('/api/v1/perf/request-repro', {
          root_path: props.root,
          path: props.baselinePath,
          run: props.baselineRun,
          row_id: bRowId.value,
          level: reproLevel.value,
        })
      : null,
  (signal) =>
    api<PerfRequestReproResponse>(
      '/api/v1/perf/request-repro',
      {
        root_path: props.root,
        path: props.baselinePath,
        run: props.baselineRun,
        row_id: bRowId.value!,
        level: reproLevel.value,
      },
      signal,
    ),
)

const cReproQuery = useCachedQuery<PerfRequestReproResponse>(
  () =>
    view.value === 'repro' && cRowId.value != null
      ? buildQueryKey('/api/v1/perf/request-repro', {
          root_path: props.root,
          path: props.candidatePath,
          run: props.candidateRun,
          row_id: cRowId.value,
          level: reproLevel.value,
        })
      : null,
  (signal) =>
    api<PerfRequestReproResponse>(
      '/api/v1/perf/request-repro',
      {
        root_path: props.root,
        path: props.candidatePath,
        run: props.candidateRun,
        row_id: cRowId.value!,
        level: reproLevel.value,
      },
      signal,
    ),
)

const bConv = bConvQuery.data
const cConv = cConvQuery.data
const bRepro = bReproQuery.data
const cRepro = cReproQuery.data

const bOutEl = useTemplateRef('bOutEl')
const cOutEl = useTemplateRef('cOutEl')
const bCtxEl = useTemplateRef('bCtxEl')
const cCtxEl = useTemplateRef('cCtxEl')
const bReproEl = useTemplateRef('bReproEl')
const cReproEl = useTemplateRef('cReproEl')

const hasAnyRepro = computed(() => Boolean(bConv.value?.has_kv_repro || cConv.value?.has_kv_repro))
const showL2 = computed(() => Boolean(bRepro.value?.has_trace_l2 || cRepro.value?.has_trace_l2))

watch([showL2, bReproQuery.loading, cReproQuery.loading], ([allowed, bLoading, cLoading]) => {
  if (!bLoading && !cLoading && (bRepro.value || cRepro.value) && !allowed && reproLevel.value === 'l2') {
    reproLevel.value = 'l0'
  }
})

interface MetricPairItem {
  key: string
  title: string
  minWidth: number
  baseline: string
  candidate: string
  deltaText: string
  tone: 'good' | 'bad' | 'neutral'
}

interface TurnMetricRow {
  key: string
  turnLabel: string
  reqSub: string
  items: Record<string, MetricPairItem>
}

function fmtSigned(val: number, digits: number, suffix: string): string {
  const sign = val > 0 ? '+' : ''
  return `${sign}${val.toFixed(digits)}${suffix}`
}

const metricItems = computed<MetricPairItem[]>(() => {
  const b = props.cell.baselineReq
  const c = props.cell.candidateReq
  const out: MetricPairItem[] = []

  const pushRatio = (
    key: string,
    title: string,
    bVal: number | null | undefined,
    cVal: number | null | undefined,
    digits: number,
    higherIsBetter: boolean,
    minWidth = 136,
  ) => {
    const bv = typeof bVal === 'number' && Number.isFinite(bVal) ? bVal : null
    const cv = typeof cVal === 'number' && Number.isFinite(cVal) ? cVal : null
    if (bv == null && cv == null) return
    let deltaText = '—'
    let tone: 'good' | 'bad' | 'neutral' = 'neutral'
    if (bv != null && cv != null && Math.abs(bv) > 1e-12) {
      const pct = ((cv - bv) / Math.abs(bv)) * 100
      deltaText = fmtSigned(pct, 1, '%')
      if (Math.abs(pct) >= 5) tone = (higherIsBetter ? pct > 0 : pct < 0) ? 'good' : 'bad'
    }
    out.push({
      key,
      title,
      minWidth,
      baseline: bv != null ? format(bv, digits) : '—',
      candidate: cv != null ? format(cv, digits) : '—',
      deltaText,
      tone,
    })
  }

  const pushPp = (
    key: string,
    title: string,
    bv: number | null,
    cv: number | null,
    digits: number,
    deadband = 2,
    minWidth = 138,
  ) => {
    if (bv == null && cv == null) return
    let deltaText = '—'
    let tone: 'good' | 'bad' | 'neutral' = 'neutral'
    if (bv != null && cv != null) {
      const diff = cv - bv
      deltaText = fmtSigned(diff, 1, 'pp')
      if (Math.abs(diff) >= deadband) tone = diff > 0 ? 'good' : 'bad'
    }
    out.push({
      key,
      title,
      minWidth,
      baseline: bv != null ? `${bv.toFixed(digits)}%` : '—',
      candidate: cv != null ? `${cv.toFixed(digits)}%` : '—',
      deltaText,
      tone,
    })
  }

  if (!props.inputOnly) {
    pushRatio('ttft', 'TTFT (ms)', b?.ttft_ms, c?.ttft_ms, 0, false)
    pushRatio('tpot', 'TPOT (ms)', b?.tpot_ms, c?.tpot_ms, 1, false)
  }
  pushRatio('latency', 'Latency (s)', b?.latency_s, c?.latency_s, 2, false)
  pushPp('cache', 'Cache Hit (%)', props.cell.baselineCachePct, props.cell.candidateCachePct, 1)

  if (b || c) {
    const bTok = b ? `${format(b.prompt_tokens, 0)} / ${format(b.completion_tokens, 0)}` : '—'
    const cTok = c ? `${format(c.prompt_tokens, 0)} / ${format(c.completion_tokens, 0)}` : '—'
    const compDiff =
      b && c && b.completion_tokens > 0
        ? ((c.completion_tokens - b.completion_tokens) / b.completion_tokens) * 100
        : null
    out.push({
      key: 'tokens',
      title: 'Tokens (P / C)',
      minWidth: 176,
      baseline: bTok,
      candidate: cTok,
      deltaText: compDiff != null ? `C ${fmtSigned(compDiff, 0, '%')}` : '—',
      tone: 'neutral',
    })
  }

  pushPp(
    'inline',
    `${props.inlineScoreLabel} (%)`,
    props.cell.baselineInlinePct,
    props.cell.candidateInlinePct,
    1,
    2,
    144,
  )
  if (props.cell.baselineAi || props.cell.candidateAi) {
    const bGrade = props.cell.baselineAi?.grade
    const cGrade = props.cell.candidateAi?.grade
    let deltaText = '—'
    let tone: 'good' | 'bad' | 'neutral' = 'neutral'
    if (bGrade != null && cGrade != null) {
      const diff = cGrade - bGrade
      deltaText = diff === 0 ? '0' : diff > 0 ? `+${diff}` : `${diff}`
      if (diff !== 0) tone = diff > 0 ? 'good' : 'bad'
    }
    out.push({
      key: 'ai',
      title: 'AI Judge',
      minWidth: 120,
      baseline: bGrade != null ? `${bGrade}/3` : '—',
      candidate: cGrade != null ? `${cGrade}/3` : '—',
      deltaText,
      tone,
    })
  }

  return out
})

const metricTableRows = computed<TurnMetricRow[]>(() => {
  if (!metricItems.value.length) return []
  const items: Record<string, MetricPairItem> = {}
  for (const item of metricItems.value) items[item.key] = item
  const bIdx = props.cell.baselineReq?.index
  const cIdx = props.cell.candidateReq?.index
  const reqSub = bIdx != null || cIdx != null ? `Req #${bIdx ?? '—'} → #${cIdx ?? '—'}` : ''
  return [
    {
      key: props.cell.key,
      turnLabel: `Turn #${props.cell.turn}`,
      reqSub,
      items,
    },
  ]
})

const metricTableColumns = computed<DataTableColumns<TurnMetricRow>>(() => [
  {
    key: 'turn',
    title: 'Turn',
    width: 112,
    render: (row) =>
      h('div', { class: 'td-turn-label' }, [
        h('span', { class: 'td-turn-main' }, row.turnLabel),
        ...(row.reqSub ? [h('span', { class: 'muted td-turn-sub tabular' }, row.reqSub)] : []),
      ]),
  },
  ...metricItems.value.map((col) => ({
    key: col.key,
    title: col.title,
    minWidth: col.minWidth,
    align: 'right' as const,
    render: (row: TurnMetricRow) => {
      const item = row.items[col.key]
      if (!item) return '—'
      const deltaClass = item.tone === 'good' ? 'delta-good' : item.tone === 'bad' ? 'delta-bad' : 'delta-neutral'
      return h('div', { class: 'td-cell tabular' }, [
        h('span', { class: 'td-vals' }, `${item.baseline} → ${item.candidate}`),
        h('span', { class: ['td-pct', deltaClass] }, item.deltaText),
      ])
    },
  })),
])

const metricTableScrollX = computed(() =>
  Math.max(720, 112 + metricItems.value.reduce((acc, item) => acc + item.minWidth, 0)),
)

function aiGradeTag(item?: PerfAiJudgeTurn): { label: string; type: 'success' | 'warning' | 'error' } | null {
  if (!item) return null
  if (item.source === 'error' || item.grade == null) return { label: 'Error', type: 'error' }
  const map: Record<number, { label: string; type: 'success' | 'warning' | 'error' }> = {
    3: { label: '3/3 · 合理直接', type: 'success' },
    2: { label: '2/3 · 小瑕疵', type: 'warning' },
    1: { label: '1/3 · 偏离/停滞', type: 'warning' },
    0: { label: '0/3 · 错误/无效', type: 'error' },
  }
  return map[item.grade] ?? { label: `${item.grade}/3`, type: 'warning' }
}

function outputMdOf(conv?: PerfRequestConversationResponse | null, missingReq = false): string {
  if (missingReq) return '*Turn was not executed in this run.*'
  if (!conv) return '*No stored response.*'
  if (conv.mode === 'agentic') {
    if (!conv.model_output) {
      return conv.success === false
        ? '*No model output recorded (request failed or timed out).*'
        : '*No model output recorded.*'
    }
    return formatAssistantMessageMarkdown(conv.model_output, 'No model output recorded.')
  }
  const lastAsst = [...conv.messages].reverse().find((m) => m.role === 'assistant')
  if (!lastAsst)
    return conv.success === false ? '*Request failed before producing output.*' : '*No assistant output recorded.*'
  return formatAssistantMessageMarkdown(lastAsst, 'No model output recorded.')
}

function contextMdOf(conv?: PerfRequestConversationResponse | null, missingReq = false): string {
  if (missingReq) return '*Turn was not executed in this run.*'
  if (!conv) return '*No stored context.*'
  if (conv.mode === 'agentic') {
    return formatContextMessagesMarkdown(conv.previous_step, 'No prior context recorded for this request.')
  }
  return fenced('json', JSON.stringify(conv.messages, null, 2))
}

function integrityText(conv?: PerfRequestConversationResponse | null): string {
  const parts: string[] = []
  if ((conv?.decode_errors ?? 0) > 0) parts.push(`${conv!.decode_errors} invalid UTF-8 decode error(s)`)
  if ((conv?.sse_parse_errors ?? 0) > 0) parts.push(`${conv!.sse_parse_errors} malformed SSE JSON chunk(s)`)
  return parts.join(' · ')
}

const bOutputMd = computed(() => outputMdOf(bConv.value, bRowId.value == null))
const cOutputMd = computed(() => outputMdOf(cConv.value, cRowId.value == null))
const bContextMd = computed(() => contextMdOf(bConv.value, bRowId.value == null))
const cContextMd = computed(() => contextMdOf(cConv.value, cRowId.value == null))

const bReproTooLarge = computed(() => (bRepro.value?.jsonl.length ?? 0) > MAX_VDITOR_REPRO_CHARS)
const cReproTooLarge = computed(() => (cRepro.value?.jsonl.length ?? 0) > MAX_VDITOR_REPRO_CHARS)
const bReproSummary = computed(() => formatReproSummary(bRepro.value))
const cReproSummary = computed(() => formatReproSummary(cRepro.value))
const bReproPreview = computed(() =>
  bRepro.value ? previewReproText(bRepro.value.jsonl) : { text: '', truncated: false },
)
const cReproPreview = computed(() =>
  cRepro.value ? previewReproText(cRepro.value.jsonl) : { text: '', truncated: false },
)

const promptTokenMismatch = computed(() => {
  const bp = props.cell.baselineReq?.prompt_tokens
  const cp = props.cell.candidateReq?.prompt_tokens
  return bp != null && cp != null && bp !== cp
})

async function renderPanes(): Promise<void> {
  const opts = { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' } as const
  try {
    if (view.value === 'output') {
      await Promise.all([
        !bConvQuery.loading.value && bOutEl.value
          ? renderMarkdown(bOutEl.value, bOutputMd.value, opts)
          : Promise.resolve(),
        !cConvQuery.loading.value && cOutEl.value
          ? renderMarkdown(cOutEl.value, cOutputMd.value, opts)
          : Promise.resolve(),
      ])
    } else if (view.value === 'context') {
      await Promise.all([
        !bConvQuery.loading.value && bCtxEl.value
          ? renderMarkdown(bCtxEl.value, bContextMd.value, opts)
          : Promise.resolve(),
        !cConvQuery.loading.value && cCtxEl.value
          ? renderMarkdown(cCtxEl.value, cContextMd.value, opts)
          : Promise.resolve(),
      ])
    } else if (view.value === 'repro') {
      await Promise.all([
        !bReproQuery.loading.value && bRepro.value && !bReproTooLarge.value && bReproEl.value
          ? renderMarkdown(bReproEl.value, fenced('json', bRepro.value.jsonl), opts)
          : Promise.resolve(),
        !cReproQuery.loading.value && cRepro.value && !cReproTooLarge.value && cReproEl.value
          ? renderMarkdown(cReproEl.value, fenced('json', cRepro.value.jsonl), opts)
          : Promise.resolve(),
      ])
    }
  } catch (e) {
    console.warn('[vditor] turn compare panel render failed:', e)
  }
}

function downloadRepro(side: 'baseline' | 'candidate', payload: PerfRequestReproResponse | undefined): void {
  if (!payload) return
  const level = payload.level ?? reproLevel.value
  const blob = new Blob([`${payload.jsonl}\n`], { type: 'application/x-ndjson;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `repro_${side}_turn_${props.cell.turn}_req_${payload.index || payload.row_id}_${level}.jsonl`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

async function reproduceSideInTasks(side: 'baseline' | 'candidate'): Promise<void> {
  if (materializingSide.value) return
  const rowId = side === 'baseline' ? bRowId.value : cRowId.value
  if (rowId == null) return
  const reportPath = side === 'baseline' ? props.baselinePath : props.candidatePath
  const reportRun = side === 'baseline' ? props.baselineRun : props.candidateRun
  materializingSide.value = side
  try {
    const res = await materializeRequestRepro({
      rootPath: props.root,
      path: reportPath,
      run: reportRun,
      rowId,
      level: reproLevel.value,
      stripModel: true,
    })
    const sideLabel = side === 'baseline' ? 'Baseline' : 'Candidate'
    storePendingRepro({
      ...res,
      sourceLabel: `${sideLabel} · ${props.cell.traceDisplayName} · Turn #${props.cell.turn} (${res.level.toUpperCase()})`,
      reportPath,
      reportRun,
    })
    await router.push({ path: '/tasks', query: { repro: '1' } })
  } catch (e) {
    message.error(e instanceof Error ? e.message : String(e))
  } finally {
    materializingSide.value = null
  }
}

onMounted(() => {
  void renderPanes()
})

watch(
  [
    () => props.cell.key,
    view,
    bConv,
    cConv,
    bConvQuery.loading,
    cConvQuery.loading,
    bRepro,
    cRepro,
    bReproQuery.loading,
    cReproQuery.loading,
    dark,
  ],
  () => {
    void renderPanes()
  },
  { flush: 'post' },
)
</script>

<template>
  <n-card size="small" :bordered="true" class="turn-compare-panel">
    <template #header>
      <n-flex align="center" :size="8" :wrap="true">
        <span class="panel-title">{{ cell.traceDisplayName }}</span>
        <n-tag size="small" type="info" :bordered="false">Turn #{{ cell.turn }}</n-tag>
        <n-tag v-if="cell.candidateFailed" size="small" type="error" :bordered="false">
          Candidate {{ cell.candidateReq?.status_code ? `HTTP ${cell.candidateReq.status_code}` : cell.candidateReq ? 'FAIL' : 'MISSING' }}
        </n-tag>
        <n-tag v-if="cell.baselineFailed" size="small" type="warning" :bordered="false">
          Baseline {{ cell.baselineReq?.status_code ? `HTTP ${cell.baselineReq.status_code}` : cell.baselineReq ? 'FAIL' : 'MISSING' }}
        </n-tag>
        <n-tag v-if="cell.hasIntegrityWarning" size="small" type="warning" :bordered="false">
          Output Integrity Warning
        </n-tag>
      </n-flex>
    </template>

    <template #header-extra>
      <n-flex align="center" :size="8" :wrap="true">
        <n-radio-group v-model:value="view" size="small">
          <n-radio-button value="output">Model Output</n-radio-button>
          <n-radio-button value="context">Input Context</n-radio-button>
          <n-radio-button v-if="hasAnyRepro" value="repro">KV Repro</n-radio-button>
        </n-radio-group>
        <n-button size="small" quaternary :disabled="!canPrev" @click="emit('prev')">← Prev</n-button>
        <n-button size="small" quaternary :disabled="!canNext" @click="emit('next')">Next →</n-button>
        <n-button size="small" quaternary @click="emit('close')">Close</n-button>
      </n-flex>
    </template>

    <!-- Per-Turn Metrics Delta Table (matches Per-Trace Delta styling) -->
    <n-data-table
      v-if="metricTableRows.length"
      size="small"
      :columns="metricTableColumns"
      :data="metricTableRows"
      :row-key="(r: TurnMetricRow) => r.key"
      :bordered="false"
      :scroll-x="metricTableScrollX"
      class="metrics-table"
    />

    <!-- Optional Side-by-Side AI Judge Comparison -->
    <div v-if="cell.baselineAi || cell.candidateAi" class="side-grid ai-grid">
      <n-card
        v-for="side in [
          { key: 'baseline', title: 'Baseline AI Judge', ai: cell.baselineAi },
          { key: 'candidate', title: 'Candidate AI Judge', ai: cell.candidateAi },
        ]"
        :key="side.key"
        size="small"
        :title="side.title"
        :bordered="true"
        :segmented="{ content: true }"
        class="side-card"
      >
        <template #header-extra>
          <n-flex align="center" :size="6" :wrap="true">
            <n-tag v-if="aiGradeTag(side.ai)" size="small" :type="aiGradeTag(side.ai)!.type">
              {{ aiGradeTag(side.ai)!.label }}
            </n-tag>
            <n-tag v-if="side.ai?.source === 'rule'" size="small" :bordered="false">Rule</n-tag>
            <n-tag v-else-if="side.ai?.judge_model" size="small" :bordered="false">
              {{ side.ai.judge_model }}
            </n-tag>
          </n-flex>
        </template>
        <n-flex
          v-if="
            side.ai &&
            (side.ai.intent_aligned != null ||
              side.ai.executable != null ||
              side.ai.hallucinated_or_redundant != null)
          "
          align="center"
          :size="6"
          :wrap="true"
          class="ai-tags-row"
        >
          <n-tag
            v-if="side.ai.intent_aligned != null"
            size="small"
            round
            :type="side.ai.intent_aligned ? 'success' : 'error'"
            :bordered="false"
          >
            {{ side.ai.intent_aligned ? 'Intent aligned' : 'Intent off-track' }}
          </n-tag>
          <n-tag
            v-if="side.ai.executable != null"
            size="small"
            round
            :type="side.ai.executable ? 'success' : 'error'"
            :bordered="false"
          >
            {{ side.ai.executable ? 'Executable' : 'Not executable' }}
          </n-tag>
          <n-tag
            v-if="side.ai.hallucinated_or_redundant != null"
            size="small"
            round
            :type="side.ai.hallucinated_or_redundant ? 'warning' : 'success'"
            :bordered="false"
          >
            {{ side.ai.hallucinated_or_redundant ? 'Hallucinated / redundant' : 'No hallucination' }}
          </n-tag>
        </n-flex>
        <p v-if="side.ai?.reason" class="ai-reason">{{ side.ai.reason }}</p>
        <p v-else-if="side.ai?.error" class="ai-err">{{ side.ai.error }}</p>
        <p v-else class="muted ai-reason">Not evaluated.</p>
      </n-card>
    </div>

    <!-- Prompt Length Mismatch Notice -->
    <n-alert v-if="view === 'context' && promptTokenMismatch" type="info" :bordered="false" class="inline-alert">
      Prompt tokens differ on this turn (Baseline: {{ format(cell.baselineReq?.prompt_tokens, 0) }} vs Candidate:
      {{ format(cell.candidateReq?.prompt_tokens, 0) }}).
    </n-alert>

    <!-- Side-by-Side Output / Context / KV Repro -->
    <div v-if="view === 'output'" class="side-grid">
      <n-card size="small" title="Baseline Output" :bordered="true" :segmented="{ content: true }" class="side-card">
        <n-alert v-if="bConv?.success === false" type="error" :bordered="false" class="inline-alert">
          Failed<template v-if="bConv.status_code"> (HTTP {{ bConv.status_code }})</template>
          <template v-if="bConv.latency_s"> after {{ format(bConv.latency_s, 3) }}s</template>:
          <pre v-if="bConv.error" class="err-pre">{{ bConv.error }}</pre>
        </n-alert>
        <n-alert v-if="integrityText(bConv)" type="warning" :bordered="false" class="inline-alert">
          {{ integrityText(bConv) }}
        </n-alert>
        <div v-if="bConvQuery.loading.value" class="skeleton-body">
          <n-skeleton text :repeat="3" />
        </div>
        <n-alert v-else-if="bConvQuery.error.value" type="error">{{ bConvQuery.error.value }}</n-alert>
        <div v-else class="pane-body"><div ref="bOutEl" /></div>
      </n-card>

      <n-card size="small" title="Candidate Output" :bordered="true" :segmented="{ content: true }" class="side-card">
        <n-alert v-if="cConv?.success === false" type="error" :bordered="false" class="inline-alert">
          Failed<template v-if="cConv.status_code"> (HTTP {{ cConv.status_code }})</template>
          <template v-if="cConv.latency_s"> after {{ format(cConv.latency_s, 3) }}s</template>:
          <pre v-if="cConv.error" class="err-pre">{{ cConv.error }}</pre>
        </n-alert>
        <n-alert v-if="integrityText(cConv)" type="warning" :bordered="false" class="inline-alert">
          {{ integrityText(cConv) }}
        </n-alert>
        <div v-if="cConvQuery.loading.value" class="skeleton-body">
          <n-skeleton text :repeat="3" />
        </div>
        <n-alert v-else-if="cConvQuery.error.value" type="error">{{ cConvQuery.error.value }}</n-alert>
        <div v-else class="pane-body"><div ref="cOutEl" /></div>
      </n-card>
    </div>

    <div v-else-if="view === 'context'" class="side-grid">
      <n-card size="small" title="Baseline Input (Previous Step)" :bordered="true" :segmented="{ content: true }" class="side-card">
        <div v-if="bConvQuery.loading.value" class="skeleton-body"><n-skeleton text :repeat="3" /></div>
        <n-alert v-else-if="bConvQuery.error.value" type="error">{{ bConvQuery.error.value }}</n-alert>
        <div v-else class="pane-body"><div ref="bCtxEl" /></div>
      </n-card>

      <n-card size="small" title="Candidate Input (Previous Step)" :bordered="true" :segmented="{ content: true }" class="side-card">
        <div v-if="cConvQuery.loading.value" class="skeleton-body"><n-skeleton text :repeat="3" /></div>
        <n-alert v-else-if="cConvQuery.error.value" type="error">{{ cConvQuery.error.value }}</n-alert>
        <div v-else class="pane-body"><div ref="cCtxEl" /></div>
      </n-card>
    </div>

    <template v-else>
      <n-flex align="center" justify="space-between" :size="10" :wrap="true" class="repro-level-bar">
        <n-flex align="center" :size="6" :wrap="true">
          <n-radio-group v-model:value="reproLevel" size="small">
            <n-radio-button value="l0">L0 · 2-step warmup</n-radio-button>
            <n-radio-button value="l1">L1 · Full trace (Turns 1..{{ cell.turn }})</n-radio-button>
            <n-radio-button v-if="showL2" value="l2">L2 · Full trace + M (Turns 1..{{ cell.turn }})</n-radio-button>
          </n-radio-group>
          <ReproLevelHelpButton />
        </n-flex>
        <span class="muted repro-level-hint">
          Prior turns use <code>max_tokens=1</code>; target Turn #{{ cell.turn }} keeps original parameters.
        </span>
      </n-flex>
      <div class="side-grid">
        <n-card size="small" title="Baseline KV Repro (JSONL)" :bordered="true" :segmented="{ content: true }" class="side-card">
          <template #header-extra>
            <n-flex align="center" :size="6" :wrap="false">
              <n-button size="tiny" quaternary type="info" :disabled="!bRepro" @click="downloadRepro('baseline', bRepro)">
                Download JSONL
              </n-button>
              <n-button
                size="tiny"
                secondary
                type="info"
                :loading="materializingSide === 'baseline'"
                :disabled="!bRepro || bReproQuery.loading.value"
                @click="reproduceSideInTasks('baseline')"
              >
                Reproduce in Tasks
              </n-button>
            </n-flex>
          </template>
          <div v-if="bReproQuery.loading.value" class="skeleton-body"><n-skeleton text :repeat="3" /></div>
          <n-alert v-else-if="bReproQuery.error.value" type="error">{{ bReproQuery.error.value }}</n-alert>
          <template v-else-if="bRepro">
            <div v-if="bReproSummary" class="repro-summary muted">{{ bReproSummary }}</div>
            <pre v-if="bReproTooLarge" class="raw-repro"><code>{{ bReproPreview.text }}</code></pre>
            <div v-else class="pane-body"><div ref="bReproEl" /></div>
          </template>
          <span v-else class="muted">Unavailable.</span>
        </n-card>

        <n-card size="small" title="Candidate KV Repro (JSONL)" :bordered="true" :segmented="{ content: true }" class="side-card">
          <template #header-extra>
            <n-flex align="center" :size="6" :wrap="false">
              <n-button size="tiny" quaternary type="info" :disabled="!cRepro" @click="downloadRepro('candidate', cRepro)">
                Download JSONL
              </n-button>
              <n-button
                size="tiny"
                secondary
                type="info"
                :loading="materializingSide === 'candidate'"
                :disabled="!cRepro || cReproQuery.loading.value"
                @click="reproduceSideInTasks('candidate')"
              >
                Reproduce in Tasks
              </n-button>
            </n-flex>
          </template>
          <div v-if="cReproQuery.loading.value" class="skeleton-body"><n-skeleton text :repeat="3" /></div>
          <n-alert v-else-if="cReproQuery.error.value" type="error">{{ cReproQuery.error.value }}</n-alert>
          <template v-else-if="cRepro">
            <div v-if="cReproSummary" class="repro-summary muted">{{ cReproSummary }}</div>
            <pre v-if="cReproTooLarge" class="raw-repro"><code>{{ cReproPreview.text }}</code></pre>
            <div v-else class="pane-body"><div ref="cReproEl" /></div>
          </template>
          <span v-else class="muted">Unavailable.</span>
        </n-card>
      </div>
    </template>
  </n-card>
</template>

<style scoped>
.turn-compare-panel {
  margin-top: 14px;
}
.panel-title {
  font-size: 13.5px;
  font-weight: 600;
}
.metrics-table {
  margin-bottom: 12px;
}
:deep(.td-turn-label) {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
:deep(.td-turn-main) {
  font-weight: 500;
  white-space: nowrap;
}
:deep(.td-turn-sub) {
  font-size: 11px;
  line-height: 1.3;
  white-space: nowrap;
}
:deep(.td-cell) {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
  white-space: nowrap;
}
:deep(.td-vals) {
  font-size: 12.5px;
  line-height: 1.35;
}
:deep(.td-pct) {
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
  color: var(--muted, #888);
}
:global(.dark) :deep(.delta-good) {
  color: #4ade80;
}
:global(.dark) :deep(.delta-bad) {
  color: #f87171;
}
.side-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.ai-grid {
  margin-bottom: 12px;
}
.ai-tags-row {
  margin-bottom: 6px;
}
.ai-reason {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.5;
  white-space: pre-wrap;
}
.ai-err {
  margin: 0;
  font-size: 12px;
  color: #dc2626;
  white-space: pre-wrap;
}
.inline-alert {
  margin-bottom: 10px;
}
.err-pre {
  margin: 4px 0 0;
  max-height: 160px;
  overflow: auto;
  font-family: var(--n-font-family-mono, ui-monospace, Consolas, monospace);
  font-size: 11.5px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.side-card {
  min-width: 0;
}
.side-card :deep(.n-card-header) {
  padding: 8px 12px;
}
.side-card :deep(.n-card-header__main) {
  font-size: 13px;
}
.side-card :deep(.n-card__content) {
  padding: 10px 12px;
}
.skeleton-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pane-body :deep(.vditor-reset) {
  font-size: 12.5px;
  padding: 0;
}
.pane-body :deep(.vditor-reset > :first-child) {
  margin-top: 0;
}
.pane-body :deep(.vditor-reset > :last-child) {
  margin-bottom: 0;
}
.pane-body :deep(pre) {
  max-height: 360px;
  overflow: auto;
  margin: 6px 0 10px;
}
.pane-body :deep(.vditor-reset pre > code) {
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  overflow: visible;
}
.raw-repro {
  margin: 0;
  max-height: 360px;
  overflow: auto;
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(128, 128, 128, 0.08);
  font-family: var(--n-font-family-mono, ui-monospace, Consolas, monospace);
  font-size: 12px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.repro-level-bar {
  margin-bottom: 10px;
}
.repro-level-hint {
  font-size: 12px;
}
.repro-summary {
  font-size: 12px;
  margin-bottom: 8px;
}
@media (max-width: 960px) {
  .side-grid {
    grid-template-columns: 1fr;
  }
}
</style>
