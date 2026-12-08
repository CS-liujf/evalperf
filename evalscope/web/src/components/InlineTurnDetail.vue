<script lang="ts" setup>
import { NAlert, NCard, NSkeleton } from 'naive-ui'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../api/client'
import type { PerfInlineAccuracyMessage, PerfInlineAccuracyTurnDetailResponse } from '../api/generated/contracts'
import { renderMarkdown } from '../domain/markdown/vditorWarmup'
import { dark } from '../state'

const props = defineProps<{ root: string; path: string; run: string; index: number }>()

const detail = ref<PerfInlineAccuracyTurnDetailResponse>()
const error = ref('')
const loading = ref(true)
const expectedEl = ref<HTMLElement>()
const modelEl = ref<HTMLElement>()

function fenced(lang: string, body: string): string {
  const longest = Math.max(2, ...(body.match(/`+/g) ?? []).map((m) => m.length))
  const fence = '`'.repeat(longest + 1)
  return `${fence}${lang}\n${body}\n${fence}`
}

function formatMessageMarkdown(msg: PerfInlineAccuracyMessage | null | undefined, emptyText: string): string {
  if (!msg) return `*${emptyText}*`
  const sections: string[] = []

  if (msg.intent_codes?.length) {
    sections.push(`**Intent Codes:** ${msg.intent_codes.map((c) => `\`${c}\``).join(', ')}`)
  }
  if (msg.reasoning_content) {
    sections.push(`**Reasoning**\n\n${fenced('text', msg.reasoning_content)}`)
  }
  if (msg.content) {
    sections.push(`**Content**\n\n${fenced('text', msg.content)}`)
  }
  if (msg.tool_calls?.length) {
    msg.tool_calls.forEach((tc, idx) => {
      const fn = (tc.function as Record<string, unknown> | undefined) ?? {}
      const name = typeof fn.name === 'string' && fn.name ? fn.name : 'unknown'
      const label = msg.tool_calls!.length > 1 ? `Tool Call #${idx + 1}: \`${name}\`` : `Tool Call: \`${name}\``
      const rawArgs = fn.arguments
      let parsed: Record<string, unknown> | null = null
      if (typeof rawArgs === 'string') {
        try {
          const obj = JSON.parse(rawArgs)
          if (obj && typeof obj === 'object' && !Array.isArray(obj)) parsed = obj as Record<string, unknown>
        } catch {
          parsed = null
        }
      } else if (rawArgs && typeof rawArgs === 'object' && !Array.isArray(rawArgs)) {
        parsed = rawArgs as Record<string, unknown>
      }

      if (name.toLowerCase() === 'bash' && parsed) {
        const cmd =
          typeof parsed.command === 'string' ? parsed.command : typeof parsed.cmd === 'string' ? parsed.cmd : null
        if (cmd != null) {
          sections.push(`**${label}**\n\n${fenced('bash', cmd)}`)
          return
        }
      }
      const rendered = parsed ? JSON.stringify(parsed, null, 2) : String(rawArgs ?? '')
      sections.push(`**${label}**\n\n${fenced(parsed ? 'json' : 'text', rendered)}`)
    })
  }

  return sections.length ? sections.join('\n\n') : `*${emptyText}*`
}

const expectedMd = computed(() => formatMessageMarkdown(detail.value?.expected, 'Reference output unavailable.'))
const modelMd = computed(() =>
  detail.value?.missing
    ? '*No model output recorded (request failed or timed out).*'
    : formatMessageMarkdown(detail.value?.model, 'Model output unavailable.'),
)

function render(): void {
  const opts = { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' } as const
  void nextTick()
    .then(() =>
      Promise.all([
        expectedEl.value ? renderMarkdown(expectedEl.value, expectedMd.value, opts) : Promise.resolve(),
        modelEl.value ? renderMarkdown(modelEl.value, modelMd.value, opts) : Promise.resolve(),
      ]),
    )
    .catch((e) => console.warn('[vditor] inline turn detail failed:', e))
}

let controller: AbortController | undefined
async function load() {
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  error.value = ''
  try {
    const response = await api<PerfInlineAccuracyTurnDetailResponse>(
      '/api/v1/perf/inline-accuracy-turn',
      { root_path: props.root, path: props.path, run: props.run, index: props.index },
      current.signal,
    )
    if (!current.signal.aborted) {
      detail.value = response
      render()
    }
  } catch (e) {
    if (!current.signal.aborted) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}

watch(
  () => [props.root, props.path, props.run, props.index],
  () => {
    void load()
  },
  { immediate: true },
)
watch(dark, render)
onBeforeUnmount(() => controller?.abort())
</script>

<template>
  <n-alert v-if="error" type="error">{{ error }}</n-alert>
  <div v-else class="turn-detail-grid">
    <n-card size="small" title="Expected (Reference)" :bordered="true" :segmented="{ content: true }" class="turn-card">
      <div v-if="loading" class="skeleton-body">
        <n-skeleton text :repeat="3" />
        <n-skeleton text style="width: 60%" />
      </div>
      <div v-show="!loading" class="pane-body"><div ref="expectedEl" /></div>
    </n-card>
    <n-card size="small" title="Model Output" :bordered="true" :segmented="{ content: true }" class="turn-card">
      <div v-if="loading" class="skeleton-body">
        <n-skeleton text :repeat="3" />
        <n-skeleton text style="width: 60%" />
      </div>
      <div v-show="!loading" class="pane-body"><div ref="modelEl" /></div>
    </n-card>
  </div>
</template>

<style scoped>
.turn-detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  padding: 6px 4px;
}
.turn-card {
  min-width: 0;
}
.turn-card :deep(.n-card-header) {
  padding: 8px 12px;
}
.turn-card :deep(.n-card-header__main) {
  font-size: 13px;
}
.turn-card :deep(.n-card__content) {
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
@media (max-width: 900px) {
  .turn-detail-grid {
    grid-template-columns: 1fr;
  }
}
</style>
