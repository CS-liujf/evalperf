<script lang="ts" setup>
import { ColorWandOutline, HelpCircleOutline } from '@vicons/ionicons-v5'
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
  NIcon,
  NInput,
  NPopconfirm,
  NPopover,
  NProgress,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NSkeleton,
  NStatistic,
  NTag,
  useMessage,
} from 'naive-ui'
import { computed, h, nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from 'vue'
import { api, format } from '../../api/client'
import type {
  PerfAiJudgeResponse,
  PerfAiJudgeTurn,
  PerfInlineAccuracyDomain,
  PerfInlineAccuracyResponse,
  PerfInlineAccuracyTurn,
  PerfTraceItem,
} from '../../api/generated/contracts'
import ChartCard from '../../charts/ChartCard.vue'
import AiJudgeModal, {
  type AiJudgeSingleTurnTarget,
  type AiJudgeStartPayload,
  type AiJudgeTraceOption,
} from '../../components/AiJudgeModal.vue'
import DataGrid from '../../components/DataGrid.vue'
import InlineTurnDetail from '../../components/InlineTurnDetail.vue'
import { renderMarkdown } from '../../domain/markdown/vditorWarmup'
import { type InlineScoreMode, inlineAccuracyChartSpec } from '../../domain/perf/inlineAccuracyChart'
import { SEMANTIC_PATH_GUIDE_MD } from '../../domain/perf/semanticGuide'
import { buildTraceIdentityMap, traceIdentityKey } from '../../domain/perf/traceMatch'
import { dark } from '../../state'

const props = defineProps<{
  root: string
  path: string
  run: string
  report?: PerfInlineAccuracyResponse
  loading?: boolean
  error?: string
  traces?: PerfTraceItem[]
  selectedTraceId?: string | null
}>()

const emit = defineEmits<{ retry: []; 'update:selectedTraceId': [value: string | null] }>()

type OutcomeFilter = 'all' | 'perfect' | 'partial' | 'zero' | 'unjudged' | 'missing'

interface TurnRow extends PerfInlineAccuracyTurn {
  index: number
  rawExpectedList: string[]
  rawModelList: string[]
  semExpectedList: string[]
  semModelList: string[]
  gtTargetsList: string[]
  modelTargetsList: string[]
  aiJudge: PerfAiJudgeTurn | null
  ai_grade: number | null
  ai_score: number | null
  ai_reason: string | null
  ai_error: string | null
}

function aiTurnKey(conversationId: string, repeat: number | null | undefined, turn: number): string {
  return `${conversationId}::${repeat ?? 1}::${turn}`
}

const message = useMessage()
const hasSemantic = computed(() => props.report?.semantic_score != null)
const totalCodingCount = computed(() => (props.report?.per_turn ?? []).filter((t) => t.domain === 'coding').length)
const hasOslColumn = computed(() =>
  (props.report?.per_turn ?? []).some(
    (t) => t.completion_tokens != null || (t.model_chars != null && t.gt_chars != null),
  ),
)
const scoreMode = ref<InlineScoreMode>('semantic')
const outcomeFilter = ref<OutcomeFilter>('all')
const domainFilter = ref<string>('all')
const searchQuery = ref('')
const inlineExpanded = ref<string[]>(['inline_chart', 'inline_turns'])
const selectedTurnKey = ref<string | null>(null)
const TURN_PAGE_SIZE = 20
const turnsTableEl = useTemplateRef('turnsTableEl')

const aiJudgeState = ref<PerfAiJudgeResponse | null>(null)
const aiModalOpen = ref(false)
const aiTargetTurn = ref<AiJudgeSingleTurnTarget | null>(null)
const aiSubmitting = ref(false)
const aiSubmitError = ref('')
const aiCancelling = ref(false)
let aiPollTimer: number | null = null
let aiAbort: AbortController | null = null
let lastAiStatus: string | null = null

function openFullAiJudgeModal(): void {
  aiTargetTurn.value = null
  aiSubmitError.value = ''
  aiModalOpen.value = true
}

function openSingleTurnRejudge(row: TurnRow): void {
  const rep = row.repeat ?? 1
  aiTargetTurn.value = {
    conversationId: row.conversation_id,
    repeat: rep,
    turn: row.turn,
    traceLabel: rep > 1 ? `${row.conversation_id} (rep ${rep})` : row.conversation_id,
  }
  aiSubmitError.value = ''
  aiModalOpen.value = true
}

watch(aiModalOpen, (open) => {
  if (!open) aiTargetTurn.value = null
})

const aiJudgeRunning = computed(() => aiJudgeState.value?.status === 'running')
const aiTurnMap = computed(() => {
  const map = new Map<string, PerfAiJudgeTurn>()
  for (const item of aiJudgeState.value?.per_turn ?? []) {
    map.set(aiTurnKey(item.conversation_id, item.repeat, item.turn), item)
  }
  return map
})
const hasAiJudgeResults = computed(
  () => (aiJudgeState.value?.judged_count ?? 0) > 0 || (aiJudgeState.value?.error_count ?? 0) > 0,
)

function stopAiPolling(): void {
  if (aiPollTimer !== null) {
    window.clearInterval(aiPollTimer)
    aiPollTimer = null
  }
}

function ensureAiPolling(): void {
  if (aiPollTimer !== null) return
  aiPollTimer = window.setInterval(() => {
    void fetchAiJudge()
  }, 1500)
}

async function fetchAiJudge(): Promise<void> {
  if (!props.path || !props.run) return
  aiAbort?.abort()
  const controller = new AbortController()
  aiAbort = controller
  try {
    const res = await api<PerfAiJudgeResponse>(
      '/api/v1/perf/ai-judge',
      { root_path: props.root, path: props.path, run: props.run },
      controller.signal,
    )
    if (controller.signal.aborted) return
    const prev = lastAiStatus
    lastAiStatus = res.status
    aiJudgeState.value = res
    if (res.status === 'running') {
      ensureAiPolling()
    } else {
      stopAiPolling()
      const judged = res.judged_count ?? 0
      if (prev === 'running' && res.status === 'completed' && judged > 0) {
        scoreMode.value = 'ai'
        message.success(`AI Judge completed (${judged} turn${judged > 1 ? 's' : ''} saved)`)
      } else if (prev === 'running' && res.status === 'cancelled') {
        message.info('AI Judge cancelled; completed turns were saved.')
      }
    }
  } catch (err) {
    if (controller.signal.aborted) return
    stopAiPolling()
    console.warn('[ai-judge] status fetch failed:', err)
  }
}

async function handleStartAiJudge(payload: AiJudgeStartPayload): Promise<void> {
  aiSubmitting.value = true
  aiSubmitError.value = ''
  try {
    const body: Record<string, unknown> = {
      root_path: props.root,
      path: props.path,
      run: props.run,
      base_url: payload.baseUrl,
      api_format: payload.apiFormat,
      model: payload.model,
      api_key: payload.apiKey || undefined,
      concurrency: payload.concurrency,
      include_reasoning: payload.includeReasoning,
    }
    if (payload.conversationId) {
      body.conversation_id = payload.conversationId
      body.repeat = payload.repeat
    }
    if (payload.turn != null) {
      body.turn = payload.turn
    }
    const response = await fetch('/api/v1/perf/ai-judge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    const data = await response.json().catch(() => ({ error: `HTTP ${response.status}` }))
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
    const next = data as PerfAiJudgeResponse
    lastAiStatus = next.status
    aiJudgeState.value = next
    aiModalOpen.value = false
    aiTargetTurn.value = null
    if (next.status === 'running') {
      ensureAiPolling()
    } else {
      stopAiPolling()
      if ((next.judged_count ?? 0) > 0) scoreMode.value = 'ai'
    }
  } catch (err) {
    aiSubmitError.value = err instanceof Error ? err.message : String(err)
  } finally {
    aiSubmitting.value = false
  }
}

async function handleCancelAiJudge(): Promise<void> {
  aiCancelling.value = true
  try {
    const response = await fetch('/api/v1/perf/ai-judge/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root_path: props.root, path: props.path, run: props.run }),
    })
    const data = await response.json().catch(() => ({ error: `HTTP ${response.status}` }))
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
    const next = data as PerfAiJudgeResponse
    lastAiStatus = next.status
    aiJudgeState.value = next
    stopAiPolling()
    message.info('AI Judge cancelled; completed turns were saved.')
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err))
  } finally {
    aiCancelling.value = false
  }
}

watch(
  () => [props.root, props.path, props.run] as const,
  () => {
    stopAiPolling()
    aiAbort?.abort()
    aiJudgeState.value = null
    lastAiStatus = null
    aiSubmitError.value = ''
    void fetchAiJudge()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  stopAiPolling()
  aiAbort?.abort()
})

function turnRowKey(row: TurnRow): string {
  return `${row.index}-${row.conversation_id}-${row.turn}`
}

const semanticGuideOpen = ref(false)
const semanticGuideEl = ref<HTMLElement | null>(null)

function renderSemanticGuide(): void {
  void nextTick()
    .then(
      () =>
        semanticGuideEl.value &&
        renderMarkdown(semanticGuideEl.value, SEMANTIC_PATH_GUIDE_MD, {
          cdn: '/vditor',
          theme: dark.value ? 'dark' : 'light',
        }),
    )
    .catch((err) => console.warn('[vditor] semantic guide failed:', err))
}

function handleSemanticGuideShow(show: boolean): void {
  semanticGuideOpen.value = show
  if (show) renderSemanticGuide()
}

watch(dark, () => {
  if (semanticGuideOpen.value) renderSemanticGuide()
})

watch(
  () => [props.report?.run, hasSemantic.value] as const,
  ([, semanticAvailable]) => {
    scoreMode.value = semanticAvailable ? 'semantic' : 'iou'
    outcomeFilter.value = 'all'
    domainFilter.value = 'all'
    searchQuery.value = ''
    selectedTurnKey.value = null
    semanticGuideOpen.value = false
  },
  { immediate: true },
)

watch(
  () => props.selectedTraceId,
  () => {
    selectedTurnKey.value = null
  },
)

const activeMode = computed<InlineScoreMode>(() => {
  if (scoreMode.value === 'ai' && hasAiJudgeResults.value) return 'ai'
  if (scoreMode.value === 'iou') return 'iou'
  return hasSemantic.value ? 'semantic' : 'iou'
})

function activeScoreOf(turn: TurnRow): number | null {
  if (activeMode.value === 'ai') return turn.ai_score ?? null
  return activeMode.value === 'semantic' && turn.semantic_score != null ? turn.semantic_score : turn.score
}

function rawExpectedOf(turn: PerfInlineAccuracyTurn): string[] {
  return turn.domain === 'workflow' ? (turn.gt_intents ?? []) : (turn.gt_actions ?? [])
}

function rawModelOf(turn: PerfInlineAccuracyTurn): string[] {
  if (turn.domain === 'workflow') return turn.model_intent ? [turn.model_intent] : []
  return turn.model_actions ?? []
}

const traceList = computed(() => props.traces ?? [])
const hasMultipleTraces = computed(() => traceList.value.length > 1)
const traceIdentityMap = computed(() => buildTraceIdentityMap(traceList.value))
const activeTraceIdentity = computed(() =>
  props.selectedTraceId ? (traceIdentityMap.value.get(props.selectedTraceId) ?? null) : null,
)
const traceOptions = computed(() => [
  { label: `All traces (${traceList.value.length})`, value: '__all__' },
  ...traceList.value.map((t, idx) => {
    const id = traceIdentityMap.value.get(t.trace_id)
    const rep = id && id.repeat > 1 ? ` #${id.repeat}` : ''
    return {
      label: `#${idx + 1} ${t.conversation_id || t.trace_id}${rep} · ${t.turn_count} turns · ${format(t.trace_latency_s, 1)}s`,
      value: t.trace_id,
    }
  }),
])
const traceSelectValue = computed(() => props.selectedTraceId ?? '__all__')
function changeTrace(value: string) {
  emit('update:selectedTraceId', value === '__all__' ? null : value)
}

const fullRows = computed<TurnRow[]>(() =>
  (props.report?.per_turn ?? []).map((turn, idx) => {
    const ai = aiTurnMap.value.get(aiTurnKey(turn.conversation_id, turn.repeat, turn.turn)) ?? null
    return {
      ...turn,
      index: idx + 1,
      rawExpectedList: rawExpectedOf(turn),
      rawModelList: rawModelOf(turn),
      semExpectedList: turn.domain === 'workflow' ? (turn.gt_intents ?? []) : (turn.gt_semantic_actions ?? []),
      semModelList:
        turn.domain === 'workflow'
          ? turn.model_intent
            ? [turn.model_intent]
            : []
          : (turn.model_semantic_actions ?? []),
      gtTargetsList: turn.gt_targets ?? [],
      modelTargetsList: turn.model_targets ?? [],
      aiJudge: ai,
      ai_grade: ai?.grade ?? null,
      ai_score: ai?.score ?? null,
      ai_reason: ai?.reason ?? null,
      ai_error: ai?.error ?? null,
    }
  }),
)

function matchRowsForTrace<T extends { trace_id?: string | null; conversation_id: string; repeat?: number | null }>(
  items: T[],
  traceId: string | null | undefined,
  conversationId: string,
  repeat: number,
): T[] {
  if (traceId) {
    const byTrace = items.filter((item) => item.trace_id === traceId)
    if (byTrace.length > 0) return byTrace
  }
  const exact = items.filter((item) => item.conversation_id === conversationId && (item.repeat ?? 1) === repeat)
  if (exact.length > 0) return exact
  return items.filter((item) => item.conversation_id === conversationId)
}

const allRows = computed<TurnRow[]>(() => {
  const target = activeTraceIdentity.value
  if (!target) return fullRows.value
  return matchRowsForTrace(fullRows.value, props.selectedTraceId, target.conversationId, target.repeat)
})

const scopedExcluded = computed(() => {
  const items = props.report?.excluded_turns ?? []
  const target = activeTraceIdentity.value
  if (!target) return items
  return matchRowsForTrace(items, props.selectedTraceId, target.conversationId, target.repeat)
})

const counts = computed(() => {
  let perfect = 0
  let partial = 0
  let zero = 0
  let unjudged = 0
  let missing = 0
  for (const row of allRows.value) {
    if (row.missing) {
      missing += 1
      continue
    }
    const s = activeScoreOf(row)
    if (s == null) unjudged += 1
    else if (s >= 1) perfect += 1
    else if (s > 0) partial += 1
    else zero += 1
  }
  return { perfect, partial, zero, unjudged, missing }
})

const scopedAiStats = computed(() => {
  const coding = allRows.value.filter((r) => r.domain === 'coding')
  const scores = coding.map((r) => r.ai_score).filter((v): v is number => v != null)
  return {
    mean: meanOf(scores),
    judged: scores.length,
    eligible: coding.length,
  }
})

const aiJudgeTraceOptions = computed<AiJudgeTraceOption[]>(() => {
  if (traceList.value.length > 0) {
    return traceList.value.map((trace, idx) => {
      const id = traceIdentityMap.value.get(trace.trace_id)
      const convId = id?.conversationId ?? trace.conversation_id ?? trace.trace_id
      const repeat = id?.repeat ?? 1
      const rep = repeat > 1 ? ` #${repeat}` : ''
      const rows = matchRowsForTrace(fullRows.value, trace.trace_id, convId, repeat)
      return {
        id: trace.trace_id,
        label: `#${idx + 1} ${convId}${rep}`,
        conversationId: convId,
        repeat,
        codingCount: rows.filter((r) => r.domain === 'coding').length,
      }
    })
  }
  const byKey = new Map<string, { conversationId: string; repeat: number; codingCount: number }>()
  for (const row of fullRows.value) {
    const convId = row.conversation_id
    const repeat = row.repeat ?? 1
    const key = traceIdentityKey(convId, repeat)
    let entry = byKey.get(key)
    if (!entry) {
      entry = { conversationId: convId, repeat, codingCount: 0 }
      byKey.set(key, entry)
    }
    if (row.domain === 'coding') entry.codingCount += 1
  }
  return [...byKey.entries()].map(([key, entry], idx) => {
    const rep = entry.repeat > 1 ? ` #${entry.repeat}` : ''
    return {
      id: key,
      label: `#${idx + 1} ${entry.conversationId}${rep}`,
      conversationId: entry.conversationId,
      repeat: entry.repeat,
      codingCount: entry.codingCount,
    }
  })
})

const aiStatLabel = computed(() => {
  const s = scopedAiStats.value
  if (s.eligible > 0 && s.judged < s.eligible) return `AI Judge (${s.judged}/${s.eligible})`
  return 'AI Judge'
})

const aiProgressPct = computed(() => {
  const st = aiJudgeState.value
  if (!st?.total) return 0
  return Math.min(100, Math.round(((st.done ?? 0) / st.total) * 100))
})

const summaryStats = computed(() => {
  if (!activeTraceIdentity.value && props.report) {
    return {
      semanticScore: props.report.semantic_score ?? null,
      rawScore: props.report.score ?? null,
      toolCallValidityRate: props.report.tool_call_validity_rate ?? null,
      scored: props.report.turns.scored,
      issued: props.report.turns.issued,
      missing: props.report.turns.missing,
      excluded: props.report.turns.excluded,
      meanCompletionTokens: props.report.osl?.mean_completion_tokens ?? null,
      meanExpectedCompletionTokens: props.report.osl?.mean_expected_completion_tokens ?? null,
      oslRatioLabel:
        props.report.osl?.token_length_ratio != null ? 'Output / Trace (Tokens)' : 'Output / Trace (Chars)',
      oslRatioValue: props.report.osl?.token_length_ratio ?? props.report.osl?.char_length_ratio ?? null,
      domains: Object.entries(props.report.domains ?? {}) as Array<[string, PerfInlineAccuracyDomain]>,
    }
  }
  const rows = allRows.value
  const mean = (vals: number[]) => (vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null)
  const rawScore = mean(rows.map((r) => r.score))
  const semVals = rows.map((r) => r.semantic_score).filter((v): v is number => v != null)
  const semanticScore = mean(semVals)
  const validFlags = rows.map((r) => r.tool_call_valid).filter((v): v is boolean => v != null)
  const toolCallValidityRate = validFlags.length ? validFlags.filter(Boolean).length / validFlags.length : null
  const compToks = rows.map((r) => r.completion_tokens).filter((v): v is number => v != null)
  const expToks = rows.map((r) => r.expected_completion_tokens).filter((v): v is number => v != null)
  const meanComp = mean(compToks)
  const meanExp = mean(expToks)
  const tokRatio = meanComp != null && meanExp != null && meanExp > 0 ? meanComp / meanExp : null
  const modelChars = rows.map((r) => r.model_chars).filter((v): v is number => v != null)
  const gtChars = rows.map((r) => r.gt_chars).filter((v): v is number => v != null)
  const meanModelChars = mean(modelChars)
  const meanGtChars = mean(gtChars)
  const charRatio =
    meanModelChars != null && meanGtChars != null && meanGtChars > 0 ? meanModelChars / meanGtChars : null

  const byDomain = new Map<string, { raw: number[]; sem: number[]; count: number }>()
  for (const r of rows) {
    const entry = byDomain.get(r.domain) ?? { raw: [], sem: [], count: 0 }
    entry.raw.push(r.score)
    if (r.semantic_score != null) entry.sem.push(r.semantic_score)
    entry.count += 1
    byDomain.set(r.domain, entry)
  }
  const domains: Array<[string, PerfInlineAccuracyDomain]> = [...byDomain.entries()].map(([name, info]) => [
    name,
    { score: mean(info.raw), semantic_score: mean(info.sem), scored: info.count },
  ])

  return {
    semanticScore,
    rawScore,
    toolCallValidityRate,
    scored: rows.length,
    issued: rows.length + scopedExcluded.value.length,
    missing: counts.value.missing,
    excluded: scopedExcluded.value.length,
    meanCompletionTokens: meanComp,
    meanExpectedCompletionTokens: meanExp,
    oslRatioLabel: tokRatio != null ? 'Output / Trace (Tokens)' : 'Output / Trace (Chars)',
    oslRatioValue: tokRatio ?? charRatio,
    domains,
  }
})

interface TraceAccuracyRow {
  traceId: string
  label: string
  conversationId: string
  repeat: number
  semanticScore: number | null
  rawScore: number | null
  aiScore: number | null
  aiJudged: number
  aiEligible: number
  toolCallValidityRate: number | null
  scored: number
  issued: number
  missing: number
  meanCompletionTokens: number | null
  meanExpectedCompletionTokens: number | null
  oslRatio: number | null
  oslRatioKind: 'tokens' | 'chars'
}

const showPerTraceView = computed(() => hasMultipleTraces.value && !activeTraceIdentity.value)

function meanOf(vals: number[]): number | null {
  return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null
}

const perTraceAccuracyRows = computed<TraceAccuracyRow[]>(() => {
  if (!showPerTraceView.value) return []
  const excludedAll = props.report?.excluded_turns ?? []
  return traceList.value.map((trace) => {
    const id = traceIdentityMap.value.get(trace.trace_id)
    const convId = id?.conversationId ?? trace.conversation_id ?? trace.trace_id
    const repeat = id?.repeat ?? 1
    const rows = matchRowsForTrace(fullRows.value, trace.trace_id, convId, repeat)
    const excludedCount = matchRowsForTrace(excludedAll, trace.trace_id, convId, repeat).length

    const rawScore = meanOf(rows.map((r) => r.score))
    const semanticScore = meanOf(rows.map((r) => r.semantic_score).filter((v): v is number => v != null))
    const codingRows = rows.filter((r) => r.domain === 'coding')
    const aiScores = codingRows.map((r) => r.ai_score).filter((v): v is number => v != null)
    const aiScore = meanOf(aiScores)
    const validFlags = rows.map((r) => r.tool_call_valid).filter((v): v is boolean => v != null)
    const toolCallValidityRate = validFlags.length ? validFlags.filter(Boolean).length / validFlags.length : null
    const meanComp = meanOf(rows.map((r) => r.completion_tokens).filter((v): v is number => v != null))
    const meanExp = meanOf(rows.map((r) => r.expected_completion_tokens).filter((v): v is number => v != null))
    const tokRatio = meanComp != null && meanExp != null && meanExp > 0 ? meanComp / meanExp : null
    const meanModelChars = meanOf(rows.map((r) => r.model_chars).filter((v): v is number => v != null))
    const meanGtChars = meanOf(rows.map((r) => r.gt_chars).filter((v): v is number => v != null))
    const charRatio =
      meanModelChars != null && meanGtChars != null && meanGtChars > 0 ? meanModelChars / meanGtChars : null

    return {
      traceId: trace.trace_id,
      label: repeat > 1 ? `${convId} #${repeat}` : convId,
      conversationId: convId,
      repeat,
      semanticScore,
      rawScore,
      aiScore,
      aiJudged: aiScores.length,
      aiEligible: codingRows.length,
      toolCallValidityRate,
      scored: rows.length,
      issued: rows.length + excludedCount,
      missing: rows.filter((r) => r.missing).length,
      meanCompletionTokens: meanComp,
      meanExpectedCompletionTokens: meanExp,
      oslRatio: tokRatio ?? charRatio,
      oslRatioKind: tokRatio != null ? 'tokens' : 'chars',
    }
  })
})

const perTraceHasToolValid = computed(() => perTraceAccuracyRows.value.some((r) => r.toolCallValidityRate != null))
const perTraceHasOsl = computed(() => perTraceAccuracyRows.value.some((r) => r.meanCompletionTokens != null))
const perTraceHasRatio = computed(() => perTraceAccuracyRows.value.some((r) => r.oslRatio != null))
const perTraceRatioTitle = computed(() =>
  perTraceAccuracyRows.value.some((r) => r.oslRatio != null && r.oslRatioKind === 'tokens')
    ? 'Output / Trace (Tokens)'
    : 'Output / Trace (Chars)',
)

const perTraceColumns = computed<DataTableColumns<TraceAccuracyRow>>(() => {
  const cols: DataTableColumns<TraceAccuracyRow> = [
    {
      key: 'label',
      title: 'Trace / Conversation',
      width: 260,
      ellipsis: { tooltip: true },
      render: (row) => h('span', { class: 'trace-link' }, row.label),
    },
  ]
  if (hasAiJudgeResults.value) {
    cols.push({
      key: 'aiScore',
      title: 'AI Judge',
      minWidth: 135,
      align: 'right',
      sorter: (a, b) => (a.aiScore ?? -1) - (b.aiScore ?? -1),
      render: (row) => {
        if (row.aiScore == null) return '—'
        if (row.aiEligible > 0 && row.aiJudged < row.aiEligible) {
          return `${formatPct(row.aiScore)} (${row.aiJudged}/${row.aiEligible})`
        }
        return formatPct(row.aiScore)
      },
    })
  }
  if (hasSemantic.value) {
    cols.push({
      key: 'semanticScore',
      title: 'Semantic Score',
      minWidth: 135,
      align: 'right',
      sorter: (a, b) => (a.semanticScore ?? -1) - (b.semanticScore ?? -1),
      render: (row) => formatPct(row.semanticScore),
    })
  }
  cols.push({
    key: 'rawScore',
    title: hasSemantic.value ? 'Raw IoU' : 'Inline Accuracy',
    minWidth: 120,
    align: 'right',
    sorter: (a, b) => (a.rawScore ?? -1) - (b.rawScore ?? -1),
    render: (row) => formatPct(row.rawScore),
  })
  if (perTraceHasToolValid.value) {
    cols.push({
      key: 'toolCallValidityRate',
      title: 'Tool-Call Valid',
      minWidth: 135,
      align: 'right',
      sorter: (a, b) => (a.toolCallValidityRate ?? -1) - (b.toolCallValidityRate ?? -1),
      render: (row) => formatPct(row.toolCallValidityRate, 1),
    })
  }
  cols.push({
    key: 'scored',
    title: 'Scored / Issued',
    minWidth: 130,
    align: 'right',
    sorter: (a, b) => a.scored - b.scored,
    render: (row) =>
      row.missing > 0
        ? h(NFlex, { justify: 'end', align: 'center', size: 6, wrap: false }, () => [
            h('span', `${row.scored} / ${row.issued}`),
            h(NTag, { size: 'tiny', type: 'error', bordered: false }, () => `${row.missing} miss`),
          ])
        : `${row.scored} / ${row.issued}`,
  })
  if (perTraceHasOsl.value) {
    cols.push({
      key: 'meanCompletionTokens',
      title: 'Mean OSL',
      minWidth: 155,
      align: 'right',
      sorter: (a, b) => (a.meanCompletionTokens ?? -1) - (b.meanCompletionTokens ?? -1),
      render: (row) => {
        if (row.meanCompletionTokens == null) return '—'
        if (row.meanExpectedCompletionTokens != null) {
          return `${row.meanCompletionTokens.toFixed(1)} / ${row.meanExpectedCompletionTokens.toFixed(1)} tok`
        }
        return `${row.meanCompletionTokens.toFixed(1)} tok`
      },
    })
  }
  if (perTraceHasRatio.value) {
    cols.push({
      key: 'oslRatio',
      title: perTraceRatioTitle.value,
      minWidth: 165,
      align: 'right',
      sorter: (a, b) => (a.oslRatio ?? -1) - (b.oslRatio ?? -1),
      render: (row) => (row.oslRatio != null ? `${row.oslRatio.toFixed(2)}×` : '—'),
    })
  }
  return cols
})

const perTraceRowProps = (row: TraceAccuracyRow) => ({
  style: 'cursor: pointer;',
  onClick: () => emit('update:selectedTraceId', row.traceId),
})

const domainEntries = computed(() => summaryStats.value.domains)

const outcomeOptions = computed(() => {
  const isAi = activeMode.value === 'ai'
  const opts: Array<{ label: string; value: OutcomeFilter }> = [
    { label: `All turns (${allRows.value.length})`, value: 'all' },
    { label: `${isAi ? 'Grade 3/3' : 'Exact 100%'} (${counts.value.perfect})`, value: 'perfect' },
    { label: `${isAi ? 'Grade 1–2/3' : 'Partial'} (${counts.value.partial})`, value: 'partial' },
    { label: `${isAi ? 'Grade 0/3' : 'Zero 0%'} (${counts.value.zero})`, value: 'zero' },
  ]
  if (isAi && counts.value.unjudged > 0) {
    opts.push({ label: `Unjudged (${counts.value.unjudged})`, value: 'unjudged' })
  }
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
    const s = activeScoreOf(row)
    if (outcomeFilter.value === 'unjudged' && (row.missing || s != null)) return false
    if (outcomeFilter.value === 'perfect' && (row.missing || s == null || s < 1)) return false
    if (outcomeFilter.value === 'partial' && (row.missing || s == null || !(s > 0 && s < 1))) return false
    if (outcomeFilter.value === 'zero' && (row.missing || s !== 0)) return false
    if (outcomeFilter.value === 'missing' && !row.missing) return false
    if (domainFilter.value !== 'all' && row.domain !== domainFilter.value) return false
    if (query) {
      const haystack = [
        row.conversation_id,
        row.domain,
        ...row.rawExpectedList,
        ...row.rawModelList,
        ...row.semExpectedList,
        ...row.semModelList,
        ...row.gtTargetsList,
        ...row.modelTargetsList,
      ]
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(query)) return false
    }
    return true
  })
})

const chartSpec = computed(() =>
  props.report && allRows.value.length ? inlineAccuracyChartSpec(allRows.value, activeMode.value) : undefined,
)

const chartTableColumns = computed(() => [
  '#',
  'Conversation',
  'Turn',
  'Domain',
  'Expected',
  'Model',
  ...(activeMode.value === 'ai' ? ['AI Grade'] : []),
  'Score (%)',
  ...(hasOslColumn.value ? ['OSL (tok)'] : []),
])

const chartTableRows = computed(() =>
  allRows.value.map((row) => {
    const useSem = activeMode.value === 'semantic' || (activeMode.value === 'ai' && hasSemantic.value)
    const expected = useSem ? row.semExpectedList : row.rawExpectedList
    const actual = useSem ? row.semModelList : row.rawModelList
    const s = activeScoreOf(row)
    return {
      '#': row.index,
      Conversation: row.conversation_id,
      Turn: row.turn,
      Domain: row.domain,
      Expected: expected.join(', ') || '—',
      Model: row.missing ? 'MISSING' : actual.join(', ') || '—',
      ...(activeMode.value === 'ai' ? { 'AI Grade': row.ai_grade != null ? `${row.ai_grade}/3` : '—' } : {}),
      'Score (%)': s != null ? Number((s * 100).toFixed(2)) : null,
      ...(hasOslColumn.value ? { 'OSL (tok)': row.completion_tokens ?? null } : {}),
    }
  }),
)

const excludedColumns = ['Conversation', 'Repeat', 'Turn', 'Dataset Msg', 'Domain', 'Reason']
const excludedRows = computed(() =>
  scopedExcluded.value.map((item) => ({
    Conversation: item.conversation_id,
    Repeat: item.repeat ?? 1,
    Turn: item.turn,
    'Dataset Msg': item.dataset_turn ?? '—',
    Domain: item.domain,
    Reason: item.exclude_reason,
  })),
)

function buildMultisetCounts(items: string[]): Map<string, number> {
  const map = new Map<string, number>()
  for (const item of items) map.set(item, (map.get(item) ?? 0) + 1)
  return map
}

function pathMatches(path: string, counterparts: string[]): 'exact' | 'prefix' | 'none' {
  if (counterparts.includes(path)) return 'exact'
  if (counterparts.some((other) => path.startsWith(`${other}/`) || other.startsWith(`${path}/`))) return 'prefix'
  return 'none'
}

function renderActionCell(role: 'expected' | 'model', row: TurnRow, mode: InlineScoreMode) {
  if (role === 'model' && row.missing) {
    return h(NTag, { size: 'small', type: 'error' }, () => 'MISSING')
  }
  if (role === 'model' && row.tool_call_valid === false) {
    return h(NTag, { size: 'small', type: 'error' }, () => 'INVALID TOOL CALL')
  }

  const useSemantic = (mode === 'semantic' || (mode === 'ai' && hasSemantic.value)) && row.domain !== 'workflow'
  const neutral = mode === 'ai'
  const items = useSemantic
    ? role === 'expected'
      ? row.semExpectedList
      : row.semModelList
    : role === 'expected'
      ? row.rawExpectedList
      : row.rawModelList
  const counterpart = useSemantic
    ? role === 'expected'
      ? row.semModelList
      : row.semExpectedList
    : role === 'expected'
      ? row.rawModelList
      : row.rawExpectedList

  const children = []

  if (!items.length) {
    children.push(h('span', { class: 'muted' }, role === 'model' ? '(no tool call)' : '—'))
  } else {
    const isSetMode = row.domain === 'workflow' || useSemantic
    const remaining = neutral ? null : isSetMode ? new Set(counterpart) : buildMultisetCounts(counterpart)
    children.push(
      h(
        'div',
        { class: 'action-badges' },
        items.map((item) => {
          if (neutral) {
            if (useSemantic) {
              return h(NTag, { size: 'small', round: true, class: 'semantic-kind-tag' }, () => item)
            }
            return h('code', { class: 'code-pill pill-neutral' }, item)
          }
          let matched = false
          if (isSetMode) {
            matched = (remaining as Set<string>).has(item)
          } else {
            const countsMap = remaining as Map<string, number>
            const left = countsMap.get(item) ?? 0
            if (left > 0) {
              matched = true
              countsMap.set(item, left - 1)
            }
          }
          if (useSemantic) {
            const tagType: 'success' | 'warning' | 'error' = matched
              ? 'success'
              : role === 'model'
                ? 'error'
                : 'warning'
            return h(NTag, { size: 'small', round: true, type: tagType, class: 'semantic-kind-tag' }, () => item)
          }
          const cls = matched
            ? 'code-pill pill-match'
            : role === 'model'
              ? 'code-pill pill-extra'
              : 'code-pill pill-missed'
          return h('code', { class: cls }, item)
        }),
      ),
    )
  }

  if (useSemantic) {
    const targets = role === 'expected' ? row.gtTargetsList : row.modelTargetsList
    const otherTargets = role === 'expected' ? row.modelTargetsList : row.gtTargetsList
    if (targets.length) {
      children.push(
        h(
          'div',
          { class: 'target-badges' },
          targets.map((target) => {
            if (neutral) {
              return h('code', { class: 'path-pill pill-neutral' }, target)
            }
            const m = pathMatches(target, otherTargets)
            const cls =
              m === 'exact'
                ? 'path-pill pill-match'
                : m === 'prefix'
                  ? 'path-pill pill-missed'
                  : role === 'model'
                    ? 'path-pill pill-extra'
                    : 'path-pill pill-missed'
            return h('code', { class: cls }, target)
          }),
        ),
      )
    }
  }

  return h('div', { class: 'cell-stack' }, children)
}

function renderOslCell(row: TurnRow) {
  const actualTok = row.completion_tokens
  const expectedTok = row.expected_completion_tokens
  if (actualTok != null && expectedTok != null) {
    const ratio = expectedTok > 0 ? `${(actualTok / expectedTok).toFixed(2)}×` : '—'
    return h('div', { class: 'osl-cell' }, [
      h('span', { class: 'osl-main' }, `${actualTok} / ${expectedTok} tok`),
      h('span', { class: 'osl-sub' }, ratio),
    ])
  }
  const hasChars = row.model_chars != null && row.gt_chars != null && row.gt_chars > 0
  const charLine = hasChars
    ? `${row.model_chars} / ${row.gt_chars} ch (${(row.model_chars! / row.gt_chars!).toFixed(2)}×)`
    : undefined
  if (actualTok != null) {
    return h('div', { class: 'osl-cell' }, [
      h('span', { class: 'osl-main' }, `${actualTok} tok`),
      ...(charLine ? [h('span', { class: 'osl-sub' }, charLine)] : []),
    ])
  }
  return charLine ? h('span', { class: 'osl-sub' }, charLine) : '—'
}

function renderSemanticExpectedHeader() {
  return h('span', { class: 'header-with-help' }, [
    h('span', 'Trace Actions'),
    h(
      NPopover,
      {
        trigger: 'hover',
        placement: 'bottom-start',
        delay: 100,
        duration: 200,
        keepAliveOnHover: true,
        'onUpdate:show': handleSemanticGuideShow,
        style: { maxWidth: '620px', width: '560px' },
      },
      {
        trigger: () =>
          h(
            'button',
            {
              type: 'button',
              class: 'header-help-btn',
              'aria-label': 'Semantic + Path scoring explanation',
              onClick: (event: MouseEvent) => event.stopPropagation(),
            },
            [h(NIcon, { size: 15 }, { default: () => h(HelpCircleOutline) })],
          ),
        default: () =>
          h('div', { class: 'veval-semantic-guide' }, [
            h('div', {
              ref: (el: unknown) => {
                const nextEl = el instanceof HTMLElement ? el : null
                const changed = nextEl !== semanticGuideEl.value
                semanticGuideEl.value = nextEl
                if (changed && nextEl && semanticGuideOpen.value) renderSemanticGuide()
              },
            }),
          ]),
      },
    ),
  ])
}

function scoreTagType(score: number): 'success' | 'warning' | 'error' {
  if (score >= 1) return 'success'
  if (score > 0) return 'warning'
  return 'error'
}

const tableColumns = computed<DataTableColumns<TurnRow>>(() => {
  const mode = activeMode.value
  const showSemCols = mode === 'semantic' || (mode === 'ai' && hasSemantic.value)
  const scoreFor = (row: TurnRow) => activeScoreOf(row)
  const cols: DataTableColumns<TurnRow> = [
    {
      type: 'expand',
      renderExpand: (row) =>
        h(InlineTurnDetail, {
          root: props.root,
          path: props.path,
          run: props.run,
          index: row.index - 1,
          aiJudge: row.aiJudge,
        }),
    },
    {
      key: 'turn',
      title: 'Turn',
      width: 92,
      sorter: (a, b) => a.turn - b.turn,
      render: (row) => {
        const primary = (row.repeat ?? 1) > 1 ? `r${row.repeat} · #${row.turn}` : `#${row.turn}`
        if (row.dataset_turn != null && row.dataset_turn !== row.turn) {
          return h('div', { class: 'osl-cell' }, [
            h('span', { class: 'osl-main' }, primary),
            h('span', { class: 'osl-sub' }, `msg #${row.dataset_turn}`),
          ])
        }
        return primary
      },
    },
    {
      key: 'conversation_id',
      title: 'Conversation',
      minWidth: 165,
      ellipsis: { tooltip: true },
    },
    {
      key: 'domain',
      title: 'Domain',
      width: 90,
      render: (row) => h(NTag, { size: 'small', bordered: false }, () => row.domain),
    },
  ]

  if (mode !== 'ai') {
    cols.push({
      key: `expected_${mode}`,
      title: showSemCols ? () => renderSemanticExpectedHeader() : 'Trace Actions',
      minWidth: 210,
      render: (row) => renderActionCell('expected', row, mode),
    })
  }

  cols.push({
    key: `model_${mode}`,
    title: 'Model Actions',
    minWidth: 205,
    render: (row) => renderActionCell('model', row, mode),
  })

  if (hasOslColumn.value) {
    cols.push({
      key: 'osl',
      title: 'OSL (Model / Trace)',
      width: 148,
      sorter: (a, b) => (a.completion_tokens ?? a.model_chars ?? -1) - (b.completion_tokens ?? b.model_chars ?? -1),
      render: renderOslCell,
    })
  }

  if (mode === 'ai') {
    cols.push({
      key: 'ai_reason',
      title: 'AI Reason',
      width: 240,
      render: (row) => {
        const text = row.ai_reason ?? (row.ai_error ? `Error: ${row.ai_error}` : null)
        if (!text) return h('span', { class: 'muted' }, '—')
        const isError = !row.ai_reason && Boolean(row.ai_error)
        return h(
          NPopover,
          {
            trigger: 'hover',
            placement: 'top-start',
            delay: 120,
            keepAliveOnHover: true,
            style: { maxWidth: '420px' },
          },
          {
            trigger: () => h('span', { class: isError ? 'ai-reason-cell ai-err-inline' : 'ai-reason-cell' }, text),
            default: () =>
              h(
                'div',
                {
                  style: {
                    fontSize: '13px',
                    lineHeight: '1.55',
                    whiteSpace: 'pre-wrap',
                    overflowWrap: 'anywhere',
                  },
                },
                text,
              ),
          },
        )
      },
    })
  }

  cols.push({
    key: `score_${mode}`,
    title: mode === 'ai' ? 'AI Score' : 'Score',
    width: mode === 'ai' ? 116 : 96,
    sorter: (a, b) => (scoreFor(a) ?? -1) - (scoreFor(b) ?? -1),
    render: (row) => {
      if (mode === 'ai') {
        const isErr = row.aiJudge?.source === 'error'
        const aiGrade = row.ai_grade
        const aiScore = row.ai_score
        if (!isErr && (aiGrade == null || aiScore == null)) {
          return h('span', { class: 'muted' }, '—')
        }
        const tagType = isErr ? 'error' : scoreTagType(aiScore ?? 0)
        const tagText = isErr ? 'ERR' : `${aiGrade}/3 · ${((aiScore ?? 0) * 100).toFixed(0)}%`
        const canRejudge = row.domain === 'coding' && !aiJudgeRunning.value
        if (!canRejudge) {
          return h(NTag, { size: 'small', type: tagType }, () => tagText)
        }
        return h(
          NPopconfirm,
          {
            onPositiveClick: () => openSingleTurnRejudge(row),
          },
          {
            trigger: () =>
              h(
                NTag,
                {
                  size: 'small',
                  type: tagType,
                  class: 'ai-score-rejudge-tag',
                },
                () => tagText,
              ),
            default: () => `是否对第 ${row.turn} 轮重新进行 AI 评分？`,
          },
        )
      }
      const s = scoreFor(row) ?? 0
      return h(NTag, { size: 'small', type: scoreTagType(s) }, () => `${(s * 100).toFixed(1)}%`)
    },
  })

  return cols
})

const selectedTurnIndex = computed<number | null>(() => {
  if (!selectedTurnKey.value) return null
  const idx = allRows.value.findIndex((r) => turnRowKey(r) === selectedTurnKey.value)
  return idx >= 0 ? idx : null
})

const selectedTurnRow = computed<TurnRow | null>(() =>
  selectedTurnIndex.value != null ? (allRows.value[selectedTurnIndex.value] ?? null) : null,
)

const displayedRows = computed<TurnRow[]>(() => (selectedTurnRow.value ? [selectedTurnRow.value] : filteredRows.value))

watch([outcomeFilter, domainFilter, searchQuery], () => {
  selectedTurnKey.value = null
})

const turnRowProps = (row: TurnRow) => ({
  class: turnRowKey(row) === selectedTurnKey.value ? 'selected-turn-row' : undefined,
})

function handleTurnBarClick({ dataIndex }: { dataIndex: number }): void {
  const target = allRows.value[dataIndex]
  if (!target) return
  const key = turnRowKey(target)
  if (selectedTurnKey.value === key) {
    selectedTurnKey.value = null
    return
  }
  selectedTurnKey.value = key
  if (!inlineExpanded.value.includes('inline_turns')) {
    inlineExpanded.value = [...inlineExpanded.value, 'inline_turns']
  }
  void nextTick().then(() => {
    turnsTableEl.value?.querySelector('.selected-turn-row')?.scrollIntoView({
      behavior: 'smooth',
      block: 'nearest',
    })
  })
}

function expandSection(name: string): void {
  if (!inlineExpanded.value.includes(name)) {
    inlineExpanded.value = [...inlineExpanded.value, name]
  }
}

defineExpose({ expandSection })

function formatPct(value: number | null | undefined, digits = 2): string {
  return value == null ? '—' : `${(value * 100).toFixed(digits)}%`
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
    'Dataset Msg',
    'Domain',
    'Expected Raw',
    'Model Raw',
    'Expected Semantic',
    'Model Semantic',
    'Expected Targets',
    'Model Targets',
    'Tool-Call Valid',
    'OSL (tokens)',
    'Expected OSL (tokens)',
    'Model Chars',
    'Trace Chars',
    'Raw IoU Score (%)',
    'Semantic Score (%)',
    ...(hasAiJudgeResults.value ? ['AI Grade (0-3)', 'AI Score (%)', 'AI Reason'] : []),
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
        row.dataset_turn ?? '',
        row.domain,
        row.rawExpectedList.join(' '),
        row.rawModelList.join(' '),
        row.semExpectedList.join(' '),
        row.semModelList.join(' '),
        row.gtTargetsList.join(' '),
        row.modelTargetsList.join(' '),
        row.tool_call_valid == null ? '' : String(row.tool_call_valid),
        row.completion_tokens ?? '',
        row.expected_completion_tokens ?? '',
        row.model_chars ?? '',
        row.gt_chars ?? '',
        (row.score * 100).toFixed(2),
        row.semantic_score != null ? (row.semantic_score * 100).toFixed(2) : '',
        ...(hasAiJudgeResults.value
          ? [row.ai_grade ?? '', row.ai_score != null ? (row.ai_score * 100).toFixed(2) : '', row.ai_reason ?? '']
          : []),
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
  <n-card id="toc-inline-accuracy" title="Inline Accuracy" :bordered="false" class="inline-accuracy-card toc-anchor">
    <template v-if="((hasSemantic || hasAiJudgeResults) && !showPerTraceView) || hasMultipleTraces || totalCodingCount > 0" #header-extra>
      <div class="header-controls">
        <n-select
          v-if="hasMultipleTraces"
          :value="traceSelectValue"
          :options="traceOptions"
          size="small"
          filterable
          class="trace-select"
          @update:value="changeTrace"
        />
        <n-radio-group
          v-if="(hasSemantic || hasAiJudgeResults) && !showPerTraceView"
          v-model:value="scoreMode"
          size="small"
          class="score-mode-group"
        >
          <n-radio-button v-if="hasSemantic" value="semantic">Semantic + Path</n-radio-button>
          <n-radio-button value="iou">Raw IoU</n-radio-button>
          <n-radio-button v-if="hasAiJudgeResults" value="ai">AI Judge</n-radio-button>
        </n-radio-group>
        <n-button
          v-if="totalCodingCount > 0"
          size="small"
          secondary
          type="info"
          :loading="aiJudgeRunning"
          :disabled="aiJudgeRunning"
          class="ai-judge-btn"
          @click="openFullAiJudgeModal"
        >
          <template #icon><n-icon :component="ColorWandOutline" /></template>
          {{ aiJudgeRunning && aiJudgeState ? `AI Judge (${aiJudgeState.done}/${aiJudgeState.total})` : 'AI Judge' }}
        </n-button>
      </div>
    </template>

    <n-alert v-if="error" type="error" class="block">
      {{ error }}
      <n-button size="tiny" @click="emit('retry')">Retry</n-button>
    </n-alert>
    <div v-else-if="loading" class="card-skeleton">
      <n-skeleton text style="width: 55%" />
      <n-skeleton text :repeat="4" />
    </div>
    <template v-else-if="report">
        <n-alert v-if="aiJudgeRunning && aiJudgeState" type="info" :show-icon="false" class="block">
          <n-flex vertical :size="6">
            <n-flex justify="space-between" align="center" :size="12" :wrap="true">
              <span>
                AI Judge running with <code>{{ aiJudgeState.judge_model }}</code>:
                {{ aiJudgeState.done }} / {{ aiJudgeState.total }}
                <template v-if="(aiJudgeState.error_count ?? 0) > 0"> · {{ aiJudgeState.error_count }} failed</template>
              </span>
              <n-button size="tiny" type="error" secondary :loading="aiCancelling" @click="handleCancelAiJudge">
                Cancel
              </n-button>
            </n-flex>
            <n-progress type="line" :percentage="aiProgressPct" indicator-placement="inside" processing />
          </n-flex>
        </n-alert>
        <n-alert v-else-if="aiJudgeState?.status === 'failed' && aiJudgeState.error" type="error" class="block">
          AI Judge failed: {{ aiJudgeState.error }}
        </n-alert>
        <n-alert v-else-if="(aiJudgeState?.error_count ?? 0) > 0" type="warning" class="block">
          AI Judge finished with {{ aiJudgeState?.error_count }} failed turn(s).
        </n-alert>
        <n-flex align="center" :size="32" :wrap="true" class="summary-bar">
          <n-statistic v-if="hasAiJudgeResults" :label="aiStatLabel" class="tabular">
            {{ formatPct(scopedAiStats.mean) }}
          </n-statistic>
          <n-statistic v-if="hasSemantic" label="Semantic Score" class="tabular">
            {{ formatPct(summaryStats.semanticScore) }}
          </n-statistic>
          <n-statistic :label="hasSemantic ? 'Raw IoU' : 'Inline Accuracy'" class="tabular">
            {{ formatPct(summaryStats.rawScore) }}
          </n-statistic>
          <n-statistic v-if="summaryStats.toolCallValidityRate != null" label="Tool-Call Valid" class="tabular">
            {{ formatPct(summaryStats.toolCallValidityRate, 1) }}
          </n-statistic>
          <n-statistic label="Scored / Issued" class="tabular">
            {{ summaryStats.scored }} / {{ summaryStats.issued }}
          </n-statistic>
          <n-statistic
            v-if="summaryStats.meanCompletionTokens != null"
            :label="summaryStats.meanExpectedCompletionTokens != null ? 'Mean OSL (Model / Trace)' : 'Mean OSL'"
            class="tabular"
          >
            <template v-if="summaryStats.meanExpectedCompletionTokens != null">
              {{ summaryStats.meanCompletionTokens.toFixed(1) }} / {{ summaryStats.meanExpectedCompletionTokens.toFixed(1) }} tok
            </template>
            <template v-else>
              {{ summaryStats.meanCompletionTokens.toFixed(1) }} tok
            </template>
          </n-statistic>
          <n-statistic v-if="summaryStats.oslRatioValue != null" :label="summaryStats.oslRatioLabel" class="tabular">
            {{ summaryStats.oslRatioValue.toFixed(2) }}×
          </n-statistic>
          <template v-if="domainEntries.length > 1">
            <n-statistic
              v-for="[domain, info] in domainEntries"
              :key="domain"
              :label="`${capitalize(domain)} (${info.scored})`"
              class="tabular"
            >
              {{ formatPct(activeMode === 'semantic' && info.semantic_score != null ? info.semantic_score : info.score) }}
            </n-statistic>
          </template>
          <n-flex align="center" :size="8" :wrap="true" class="outcome-pills">
            <n-tag v-if="hasAiJudgeResults && aiJudgeState?.judge_model" size="small" :bordered="false">
              Judge: {{ aiJudgeState.judge_model }}
            </n-tag>
            <n-tag size="small" type="success" :bordered="false">
              {{ activeMode === 'ai' ? '3/3' : 'Exact' }}: {{ counts.perfect }}
            </n-tag>
            <n-tag size="small" type="warning" :bordered="false">
              {{ activeMode === 'ai' ? '1–2/3' : 'Partial' }}: {{ counts.partial }}
            </n-tag>
            <n-tag size="small" type="error" :bordered="false">
              {{ activeMode === 'ai' ? '0/3' : 'Zero' }}: {{ counts.zero }}
            </n-tag>
            <n-tag v-if="activeMode === 'ai' && counts.unjudged > 0" size="small" :bordered="false">
              Unjudged: {{ counts.unjudged }}
            </n-tag>
            <n-tag v-if="summaryStats.missing > 0" size="small" type="error">
              Missing: {{ summaryStats.missing }}
            </n-tag>
            <n-tag v-if="summaryStats.excluded > 0" size="small" :bordered="false">
              Excluded: {{ summaryStats.excluded }}
            </n-tag>
          </n-flex>
        </n-flex>

        <template v-if="showPerTraceView">
          <p class="muted per-trace-hint">
            Showing per-trace inline accuracy summary. Click any trace row (or select one above) to inspect per-turn scores and verification details.
          </p>
          <n-data-table
            size="small"
            :columns="perTraceColumns"
            :data="perTraceAccuracyRows"
            :row-key="(row: TraceAccuracyRow) => row.traceId"
            :row-props="perTraceRowProps"
            :bordered="false"
            :scroll-x="960"
            :pagination="perTraceAccuracyRows.length > 10 ? { pageSize: 10 } : false"
          />
        </template>

        <n-collapse v-else v-model:expanded-names="inlineExpanded">
          <n-collapse-item v-if="chartSpec" id="toc-ia-chart" name="inline_chart" title="Per-turn Score" class="toc-anchor">
            <p class="muted chart-click-hint">
              Click any bar to filter Turn Verification Details to that turn; click again to show all.
            </p>
            <chart-card
              :title="
                activeMode === 'ai'
                  ? `Per-turn AI Judge Score${aiJudgeState?.judge_model ? ` · ${aiJudgeState.judge_model}` : ''}`
                  : activeMode === 'semantic'
                    ? 'Per-turn Semantic + Path Score'
                    : 'Per-turn Raw IoU Score'
              "
              :spec="chartSpec"
              :uid="`inline_accuracy_turns_${selectedTraceId ?? 'all'}_${activeMode}`"
              :height="280"
              :columns="chartTableColumns"
              :rows="chartTableRows"
              :selected-index="selectedTurnIndex"
              @point-click="handleTurnBarClick"
            />
          </n-collapse-item>

          <n-collapse-item id="toc-ia-turns" name="inline_turns" title="Turn Verification Details" class="toc-anchor">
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
                  placeholder="Filter conversation, action, or path..."
                  style="width: 260px"
                />
              </n-flex>
              <n-flex align="center" :size="12">
                <n-tag
                  v-if="selectedTurnRow"
                  size="small"
                  type="info"
                  closable
                  @close="selectedTurnKey = null"
                >
                  Turn #{{ selectedTurnRow.turn }} (row #{{ selectedTurnRow.index }})
                </n-tag>
                <span class="muted">
                  {{ displayedRows.length }} of {{ allRows.length }} scored turns
                </span>
                <n-button size="small" quaternary type="info" @click="exportCsv">Download CSV</n-button>
              </n-flex>
            </n-flex>

            <div ref="turnsTableEl">
              <n-data-table
                v-if="displayedRows.length"
                :key="activeMode"
                :columns="tableColumns"
                :data="displayedRows"
                :row-key="turnRowKey"
                :row-props="turnRowProps"
                :bordered="false"
                :single-line="false"
                :scroll-x="960"
                size="small"
                :pagination="displayedRows.length > TURN_PAGE_SIZE ? { pageSize: TURN_PAGE_SIZE } : false"
              />
              <n-empty v-else description="No turns match the current filter" />
            </div>
          </n-collapse-item>

          <n-collapse-item
            v-if="excludedRows.length"
            id="toc-ia-excluded"
            name="inline_excluded"
            :title="`Excluded Turns (${excludedRows.length})`"
            class="toc-anchor"
          >
            <data-grid name="inline_accuracy_excluded" :columns="excludedColumns" :rows="excludedRows" />
          </n-collapse-item>
        </n-collapse>
      </template>
    <div v-else class="loading-placeholder" />
    <ai-judge-modal
      v-model:show="aiModalOpen"
      :total-coding-count="totalCodingCount"
      :trace-options="aiJudgeTraceOptions"
      :default-trace-id="selectedTraceId"
      :target-turn="aiTargetTurn"
      :existing-model="aiJudgeState?.judge_model"
      :existing-api-format="aiJudgeState?.api_format"
      :existing-endpoint="aiJudgeState?.endpoint"
      :existing-include-reasoning="aiJudgeState?.include_reasoning"
      :existing-exists="aiJudgeState?.exists"
      :submitting="aiSubmitting"
      :submit-error="aiSubmitError"
      @start="handleStartAiJudge"
    />
  </n-card>
</template>

<style scoped>
.toc-anchor {
  scroll-margin-top: 16px;
}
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
.card-skeleton {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 6px 0;
}
.per-trace-hint,
.chart-click-hint {
  margin: 0 0 10px;
  font-size: 12px;
}
.header-controls {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: nowrap;
}
.trace-select {
  width: 300px;
}
.score-mode-group {
  flex-shrink: 0;
  white-space: nowrap;
}
.ai-judge-btn {
  flex-shrink: 0;
  white-space: nowrap;
}
:deep(.ai-reason-cell) {
  display: block;
  width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
:deep(.ai-err-inline) {
  color: #dc2626;
}
:deep(.ai-score-rejudge-tag) {
  cursor: pointer;
}
@media (max-width: 760px) {
  .header-controls {
    flex-wrap: wrap;
    justify-content: flex-end;
  }
  .trace-select {
    width: 240px;
  }
}
.inline-accuracy-card :deep(.selected-turn-row td) {
  background: rgba(14, 165, 233, 0.1) !important;
}
.inline-accuracy-card :deep(.trace-link) {
  font-weight: 500;
}
.inline-accuracy-card :deep(.header-with-help) {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.inline-accuracy-card :deep(.header-help-btn) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 1px;
  border: none;
  background: transparent;
  color: var(--muted, #888);
  cursor: pointer;
  line-height: 1;
  transition: color 0.15s ease;
}
.inline-accuracy-card :deep(.header-help-btn:hover) {
  color: #2080f0;
}
.inline-accuracy-card :deep(.cell-stack) {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.inline-accuracy-card :deep(.osl-cell) {
  display: flex;
  flex-direction: column;
  gap: 1px;
  font-variant-numeric: tabular-nums;
}
.inline-accuracy-card :deep(.osl-main) {
  font-size: 13px;
  line-height: 1.35;
}
.inline-accuracy-card :deep(.osl-sub) {
  font-size: 11px;
  line-height: 1.3;
  color: var(--muted, #888);
}
.inline-accuracy-card :deep(.action-badges),
.inline-accuracy-card :deep(.target-badges) {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.inline-accuracy-card :deep(.semantic-kind-tag) {
  font-family: v-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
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
.inline-accuracy-card :deep(.path-pill) {
  display: inline-block;
  font-family: v-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  line-height: 1.35;
  padding: 0 5px;
  border-radius: 3px;
  border: 1px dashed transparent;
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
.inline-accuracy-card :deep(.pill-neutral) {
  background: rgba(128, 128, 128, 0.12);
  border-color: rgba(128, 128, 128, 0.28);
  color: inherit;
}
</style>

<style>
/* Unscoped because NPopover teleports its content to document.body outside the card DOM. */
.veval-semantic-guide {
  max-height: 62vh;
  overflow-y: auto;
  padding-right: 4px;
  scrollbar-width: var(--n-scrollbar-size);
  scrollbar-color: var(--n-scrollbar-color) transparent;
}
.veval-semantic-guide::-webkit-scrollbar {
  width: var(--n-scrollbar-size);
  height: var(--n-scrollbar-size-y);
}
.veval-semantic-guide::-webkit-scrollbar-track,
.veval-semantic-guide::-webkit-scrollbar-corner {
  background: transparent;
}
.veval-semantic-guide::-webkit-scrollbar-thumb {
  background-color: var(--n-scrollbar-color);
  border-radius: var(--n-scrollbar-radius);
  border: 2px solid transparent;
  background-clip: padding-box;
  transition: background-color 0.2s cubic-bezier(0.4, 0, 0.2, 1);
}
.veval-semantic-guide::-webkit-scrollbar-thumb:hover {
  background-color: var(--n-scrollbar-color-hover);
}
.veval-semantic-guide::-webkit-scrollbar-button,
.veval-semantic-guide::-webkit-scrollbar-button:single-button {
  display: none;
  width: 0;
  height: 0;
}
.veval-semantic-guide .vditor-reset {
  font-size: 13px;
  padding: 0;
}
.veval-semantic-guide .vditor-reset > :first-child {
  margin-top: 0;
}
.veval-semantic-guide .vditor-reset > :last-child {
  margin-bottom: 0;
}
.veval-semantic-guide .vditor-reset table {
  display: table;
  width: 100%;
  word-break: normal;
}
.veval-semantic-guide .vditor-reset table th,
.veval-semantic-guide .vditor-reset table td {
  white-space: nowrap;
  padding: 5px 8px;
}
.veval-semantic-guide .vditor-reset table th:not(:last-child),
.veval-semantic-guide .vditor-reset table td:not(:last-child) {
  width: 1%;
}
.veval-semantic-guide .vditor-reset table th:last-child,
.veval-semantic-guide .vditor-reset table td:last-child {
  white-space: normal;
  word-break: normal;
}
.veval-semantic-guide .vditor-reset table code {
  white-space: nowrap;
  word-break: normal;
}
</style>
