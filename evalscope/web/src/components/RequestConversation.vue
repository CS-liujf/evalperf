<script lang="ts" setup>
import { NAlert, NButton, NCard, NFlex, NRadioButton, NRadioGroup, NSkeleton, NTag, useMessage } from 'naive-ui'
import { computed, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, format } from '../api/client'
import type { PerfRequestConversationResponse, PerfRequestReproResponse } from '../api/generated/contracts'
import { buildQueryKey, useCachedQuery } from '../api/useCachedQuery'
// Also imported for its warm-up: the markdown engine starts loading with the report page,
// so an expanded row shows highlighted content without a stall.
import { renderMarkdown } from '../domain/markdown/vditorWarmup'
import { fenced, formatAssistantMessageMarkdown, formatContextMessagesMarkdown } from '../domain/perf/messageMarkdown'
import {
  formatReproSummary,
  MAX_VDITOR_REPRO_CHARS,
  materializeRequestRepro,
  previewReproText,
  type ReproLevel,
  storePendingRepro,
} from '../domain/perf/reproHandoff'
import { dark } from '../state'
import ReproLevelHelpButton from './ReproLevelHelpButton.vue'

const props = defineProps<{ root: string; path: string; run: string; rowId: number }>()
const router = useRouter()
const message = useMessage()

const view = ref<'formatted' | 'repro'>('formatted')
const reproLevel = ref<ReproLevel>('l0')
const materializing = ref(false)
watch(
  () => [props.root, props.path, props.run, props.rowId],
  () => {
    view.value = 'formatted'
    reproLevel.value = 'l0'
  },
)

const convQuery = useCachedQuery<PerfRequestConversationResponse>(
  () =>
    buildQueryKey('/api/v1/perf/request-conversation', {
      root_path: props.root,
      path: props.path,
      run: props.run,
      row_id: props.rowId,
    }),
  (signal) =>
    api<PerfRequestConversationResponse>(
      '/api/v1/perf/request-conversation',
      { root_path: props.root, path: props.path, run: props.run, row_id: props.rowId },
      signal,
    ),
)
const { data, error, loading } = convQuery

const reproQuery = useCachedQuery<PerfRequestReproResponse>(
  () =>
    view.value === 'repro'
      ? buildQueryKey('/api/v1/perf/request-repro', {
          root_path: props.root,
          path: props.path,
          run: props.run,
          row_id: props.rowId,
          level: reproLevel.value,
        })
      : null,
  (signal) =>
    api<PerfRequestReproResponse>(
      '/api/v1/perf/request-repro',
      { root_path: props.root, path: props.path, run: props.run, row_id: props.rowId, level: reproLevel.value },
      signal,
    ),
)
const { data: repro, error: reproError, loading: reproLoading } = reproQuery

const chatEl = useTemplateRef('chatEl')
const prevEl = useTemplateRef('prevEl')
const outputEl = useTemplateRef('outputEl')
const reproEl = useTemplateRef('reproEl')

const isAgentic = computed(() => data.value?.mode === 'agentic')
const hasKvRepro = computed(() => Boolean(data.value?.has_kv_repro))
const showL2 = computed(() => Boolean(repro.value?.has_trace_l2))

watch([showL2, reproLoading], ([allowed, isLoading]) => {
  if (!isLoading && repro.value && !allowed && reproLevel.value === 'l2') {
    reproLevel.value = 'l0'
  }
})

const cacheHitText = computed(() => {
  const pt = data.value?.prompt_tokens
  const ct = data.value?.cached_tokens
  if (pt == null || pt <= 0 || ct == null) return ''
  const pct = (ct / pt) * 100
  return `Cached ${format(ct, 0)} (${pct.toFixed(1)}%)`
})

const integrityWarnings = computed(() => {
  const parts: string[] = []
  if ((data.value?.decode_errors ?? 0) > 0) {
    parts.push(`${data.value!.decode_errors} invalid UTF-8 byte decode error(s) (replaced with U+FFFD)`)
  }
  if ((data.value?.sse_parse_errors ?? 0) > 0) {
    parts.push(`${data.value!.sse_parse_errors} malformed SSE JSON chunk(s)`)
  }
  return parts
})

const failureTitle = computed(() => {
  const code = data.value?.status_code
  const lat = data.value?.latency_s
  const head = code != null ? `Request failed (HTTP ${code})` : 'Request failed'
  return lat != null && lat > 0 ? `${head} after ${format(lat, 3)}s` : head
})

const previousCardTitle = computed(() => {
  const step = data.value?.previous_step ?? []
  if (data.value?.step_index === 1 && step.every((m) => m.role === 'user' || m.role === 'system')) {
    return 'User Input'
  }
  return 'Previous Step (Delta)'
})

const chatMarkdown = computed(() => fenced('json', JSON.stringify(data.value?.messages ?? [], null, 2)))
const prevMarkdown = computed(() =>
  formatContextMessagesMarkdown(data.value?.previous_step, 'No prior context recorded for this request.'),
)
const outputMarkdown = computed(() => {
  if (!data.value?.model_output) {
    return data.value?.success === false
      ? '*No model output recorded (request failed or timed out).*'
      : '*No model output recorded.*'
  }
  return formatAssistantMessageMarkdown(data.value.model_output, 'No model output recorded.')
})

const reproTooLargeForVditor = computed(() => (repro.value?.jsonl.length ?? 0) > MAX_VDITOR_REPRO_CHARS)
const reproSummary = computed(() => formatReproSummary(repro.value))
const reproPreview = computed(() =>
  repro.value ? previewReproText(repro.value.jsonl) : { text: '', truncated: false },
)

async function renderActivePanes(): Promise<void> {
  if (loading.value || !data.value) return
  const opts = { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' } as const
  try {
    if (view.value === 'repro') {
      if (!reproLoading.value && repro.value && !reproTooLargeForVditor.value && reproEl.value) {
        await renderMarkdown(reproEl.value, fenced('json', repro.value.jsonl), opts)
      }
      return
    }
    if (isAgentic.value) {
      await Promise.all([
        prevEl.value ? renderMarkdown(prevEl.value, prevMarkdown.value, opts) : Promise.resolve(),
        outputEl.value ? renderMarkdown(outputEl.value, outputMarkdown.value, opts) : Promise.resolve(),
      ])
      return
    }
    if (chatEl.value) {
      await renderMarkdown(chatEl.value, chatMarkdown.value, opts)
    }
  } catch (e) {
    console.warn('[vditor] request conversation failed:', e)
  }
}

function handleDownloadRepro() {
  const payload = repro.value
  if (!payload) return
  const level = payload.level ?? reproLevel.value
  const blob = new Blob([`${payload.jsonl}\n`], { type: 'application/x-ndjson;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `repro_req_${payload.index || props.rowId}_${level}.jsonl`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

async function handleReproduceInTasks() {
  if (materializing.value) return
  materializing.value = true
  try {
    const res = await materializeRequestRepro({
      rootPath: props.root,
      path: props.path,
      run: props.run,
      rowId: props.rowId,
      level: reproLevel.value,
      stripModel: true,
    })
    const tracePart = res.conversation_id || res.trace_id || `Request #${repro.value?.index || props.rowId}`
    const turnPart = res.turn_index != null ? ` · Turn #${res.turn_index}` : ''
    storePendingRepro({
      ...res,
      sourceLabel: `${tracePart}${turnPart} (${res.level.toUpperCase()})`,
      reportPath: props.path,
      reportRun: props.run,
    })
    await router.push({ path: '/tasks', query: { repro: '1' } })
  } catch (e) {
    message.error(e instanceof Error ? e.message : String(e))
  } finally {
    materializing.value = false
  }
}

onMounted(() => {
  void renderActivePanes()
})

watch(
  [data, loading, repro, reproLoading, view, dark],
  () => {
    void renderActivePanes()
  },
  { flush: 'post' },
)
</script>

<template>
  <n-alert v-if="error" type="error">
    {{ error }}
    <n-button size="tiny" quaternary @click="convQuery.refresh()">Retry</n-button>
  </n-alert>
  <div v-else class="conv-wrap">
    <div v-if="loading" class="turn-detail-grid">
      <n-card size="small" :bordered="true" class="conv-card">
        <div class="skeleton-body">
          <n-skeleton text :repeat="3" />
          <n-skeleton text style="width: 60%" />
        </div>
      </n-card>
      <n-card size="small" :bordered="true" class="conv-card">
        <div class="skeleton-body">
          <n-skeleton text :repeat="3" />
          <n-skeleton text style="width: 60%" />
        </div>
      </n-card>
    </div>

    <template v-else-if="data">
      <div class="conv-toolbar">
        <n-flex align="center" :size="8" :wrap="true" class="conv-meta">
          <template v-if="isAgentic">
            <n-tag v-if="data.step_index != null" size="small" type="info" :bordered="false">
              Step {{ data.step_index }}
            </n-tag>
            <span v-if="data.total_messages != null" class="muted">
              {{ data.total_messages }} msgs in context<template v-if="data.omitted_messages">
                ({{ data.omitted_messages }} earlier omitted)</template>
            </span>
            <span v-if="data.prompt_tokens != null" class="muted">
              · Prompt {{ format(data.prompt_tokens, 0) }}<template v-if="cacheHitText"> · {{ cacheHitText }}</template>
            </span>
            <span v-if="data.tools?.length" class="muted">· Tools: {{ data.tools.join(', ') }}</span>
          </template>
          <template v-else>
            <span class="muted">Last 2 turns ({{ data.messages.length }} msgs)</span>
            <span v-if="data.prompt_tokens != null" class="muted">
              · Prompt {{ format(data.prompt_tokens, 0) }}<template v-if="cacheHitText"> · {{ cacheHitText }}</template>
            </span>
          </template>
        </n-flex>

        <n-radio-group v-if="hasKvRepro" v-model:value="view" size="small">
          <n-radio-button value="formatted">{{ isAgentic ? 'Formatted' : 'Last 2 Turns' }}</n-radio-button>
          <n-radio-button value="repro">KV Repro JSONL</n-radio-button>
        </n-radio-group>
      </div>

      <n-alert v-if="data.success === false" type="error" :title="failureTitle" class="status-alert">
        <pre v-if="data.error" class="error-pre">{{ data.error }}</pre>
        <span v-else>No error detail recorded.</span>
      </n-alert>

      <n-alert v-if="integrityWarnings.length" type="warning" title="Output integrity warning" class="status-alert">
        Detected {{ integrityWarnings.join(' and ') }} while streaming this response.
      </n-alert>

      <template v-if="view === 'repro'">
        <n-card
          size="small"
          title="KV Cache Repro (OpenAI JSONL)"
          :bordered="true"
          :segmented="{ content: true }"
          class="conv-card"
        >
          <template #header-extra>
            <n-flex align="center" :size="8" :wrap="true">
              <n-radio-group v-model:value="reproLevel" size="small">
                <n-radio-button value="l0">L0 · 2-step</n-radio-button>
                <n-radio-button value="l1">L1 · Turns 1..k</n-radio-button>
                <n-radio-button v-if="showL2" value="l2">L2 · Turns 1..k + M</n-radio-button>
              </n-radio-group>
              <ReproLevelHelpButton />
              <n-button size="small" quaternary type="info" :disabled="!repro" @click="handleDownloadRepro">
                Download JSONL
              </n-button>
              <n-button
                size="small"
                secondary
                type="info"
                :loading="materializing"
                :disabled="!repro || reproLoading"
                @click="handleReproduceInTasks"
              >
                Reproduce in Tasks
              </n-button>
            </n-flex>
          </template>
          <div v-if="reproLoading" class="skeleton-body">
            <n-skeleton text :repeat="4" />
            <n-skeleton text style="width: 70%" />
          </div>
          <n-alert v-else-if="reproError" type="error">
            {{ reproError }}
            <n-button size="tiny" quaternary @click="reproQuery.refresh()">Retry</n-button>
          </n-alert>
          <template v-else-if="repro">
            <div v-if="reproSummary" class="repro-summary muted">{{ reproSummary }}</div>
            <pre v-if="reproTooLargeForVditor" class="raw-repro"><code>{{ reproPreview.text }}</code></pre>
            <div v-else class="pane-body"><div ref="reproEl" /></div>
          </template>
        </n-card>
      </template>

      <div v-else-if="isAgentic" class="turn-detail-grid">
        <n-card
          size="small"
          :title="previousCardTitle"
          :bordered="true"
          :segmented="{ content: true }"
          class="conv-card"
        >
          <div class="pane-body"><div ref="prevEl" /></div>
        </n-card>
        <n-card
          size="small"
          title="Model Output"
          :bordered="true"
          :segmented="{ content: true }"
          class="conv-card"
        >
          <div class="pane-body"><div ref="outputEl" /></div>
        </n-card>
      </div>

      <n-card v-else size="small" :bordered="true" class="conv-card">
        <div class="pane-body"><div ref="chatEl" /></div>
      </n-card>
    </template>
  </div>
</template>

<style scoped>
.conv-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 6px 4px;
}
.conv-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.conv-meta {
  font-size: 12px;
}
.turn-detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}
.conv-card {
  min-width: 0;
}
.conv-card :deep(.n-card-header) {
  padding: 8px 12px;
}
.conv-card :deep(.n-card-header__main) {
  font-size: 13px;
}
.conv-card :deep(.n-card__content) {
  padding: 10px 12px;
}
.skeleton-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 2px 0;
}
.pane-body :deep(.vditor-reset) {
  font-size: 13px;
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
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  overflow: visible;
}
.raw-repro {
  margin: 0;
  max-height: 420px;
  overflow: auto;
  padding: 10px 12px;
  border-radius: 6px;
  background: rgba(128, 128, 128, 0.08);
  font-family: var(--n-font-family-mono, ui-monospace, Consolas, monospace);
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.repro-summary {
  font-size: 12px;
  margin-bottom: 8px;
}
.status-alert {
  margin-bottom: 2px;
}
.error-pre {
  margin: 4px 0 0;
  max-height: 220px;
  overflow: auto;
  font-family: var(--n-font-family-mono, ui-monospace, Consolas, monospace);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
@media (max-width: 900px) {
  .turn-detail-grid {
    grid-template-columns: 1fr;
  }
}
</style>
