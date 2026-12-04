<script lang="ts" setup>
import { NAlert, NSpin } from 'naive-ui'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../api/client'
import type { PerfRequestConversationResponse } from '../api/generated/contracts'
// Also imported for its warm-up: the markdown engine starts loading with the report page,
// so an expanded row shows highlighted content without a stall.
import { renderMarkdown } from '../domain/markdown/vditorWarmup'
import { dark } from '../state'

// The conversation of one request: the last two turns, as a JSON array of user / assistant
// messages. It is shown under the request's row once that row is expanded.
const props = defineProps<{ root: string; path: string; run: string; rowId: number }>()
const messages = ref<PerfRequestConversationResponse['messages']>([])
const error = ref('')
const loading = ref(true)
const el = ref<HTMLElement>()
// A fenced block, so the content is highlighted as JSON by the same renderer the payload preview uses.
const markdown = computed(() => `\`\`\`json\n${JSON.stringify(messages.value, null, 2)}\n\`\`\``)
function render(): void {
  void nextTick()
    .then(
      () =>
        el.value && renderMarkdown(el.value, markdown.value, { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' }),
    )
    .catch((e) => console.warn('[vditor] request conversation failed:', e))
}
let controller: AbortController | undefined
async function load() {
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  error.value = ''
  try {
    const response = await api<PerfRequestConversationResponse>(
      '/api/v1/perf/request-conversation',
      { root_path: props.root, path: props.path, run: props.run, row_id: props.rowId },
      current.signal,
    )
    if (!current.signal.aborted) {
      messages.value = response.messages
      render()
    }
  } catch (e) {
    if (!current.signal.aborted) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}
watch(
  () => [props.root, props.path, props.run, props.rowId],
  () => {
    void load()
  },
  { immediate: true },
)
watch(dark, render)
onBeforeUnmount(() => controller?.abort())
</script>
<template>
  <n-spin :show="loading">
    <n-alert v-if="error" type="error">{{ error }}</n-alert>
    <div v-else ref="el" class="conversation" />
  </n-spin>
</template>
<style scoped>
/* The code block is the only thing that scrolls: the panel around it just grows to its limit. */
.conversation :deep(pre) { max-height: 420px; overflow: auto; }
.conversation :deep(.vditor-reset) { font-size: 14px; padding: 12px 16px; }
.conversation :deep(.vditor-reset > :first-child) { margin-top: 0; }
.conversation :deep(.vditor-reset pre > code) { font-size: 12px; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; overflow: visible; }
</style>
