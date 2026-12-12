<script lang="ts" setup>
import { NAlert, NButton, NCard, NSkeleton } from 'naive-ui'
import { computed, onMounted, ref, watch } from 'vue'
import { api } from '../api/client'
import type { PerfInlineAccuracyTurnDetailResponse } from '../api/generated/contracts'
import { buildQueryKey, useCachedQuery } from '../api/useCachedQuery'
import { renderMarkdown } from '../domain/markdown/vditorWarmup'
import { formatAssistantMessageMarkdown } from '../domain/perf/messageMarkdown'
import { dark } from '../state'

const props = defineProps<{ root: string; path: string; run: string; index: number }>()

const {
  data: detail,
  error,
  loading,
  refresh,
} = useCachedQuery<PerfInlineAccuracyTurnDetailResponse>(
  () =>
    buildQueryKey('/api/v1/perf/inline-accuracy-turn', {
      root_path: props.root,
      path: props.path,
      run: props.run,
      index: props.index,
    }),
  (signal) =>
    api<PerfInlineAccuracyTurnDetailResponse>(
      '/api/v1/perf/inline-accuracy-turn',
      { root_path: props.root, path: props.path, run: props.run, index: props.index },
      signal,
    ),
)
const expectedEl = ref<HTMLElement>()
const modelEl = ref<HTMLElement>()

const expectedMd = computed(() =>
  formatAssistantMessageMarkdown(detail.value?.expected, 'Reference output unavailable.'),
)
const modelMd = computed(() =>
  detail.value?.missing
    ? '*No model output recorded (request failed or timed out).*'
    : formatAssistantMessageMarkdown(detail.value?.model, 'Model output unavailable.'),
)

async function render(): Promise<void> {
  if (loading.value || !detail.value) return
  const opts = { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' } as const
  try {
    await Promise.all([
      expectedEl.value ? renderMarkdown(expectedEl.value, expectedMd.value, opts) : Promise.resolve(),
      modelEl.value ? renderMarkdown(modelEl.value, modelMd.value, opts) : Promise.resolve(),
    ])
  } catch (e) {
    console.warn('[vditor] inline turn detail failed:', e)
  }
}

onMounted(() => {
  void render()
})

watch(
  [detail, loading, dark],
  () => {
    void render()
  },
  { flush: 'post' },
)
</script>

<template>
  <n-alert v-if="error" type="error">
    {{ error }}
    <n-button size="tiny" quaternary @click="refresh()">Retry</n-button>
  </n-alert>
  <div v-else class="turn-detail-grid">
    <n-card size="small" title="Expected (Reference)" :bordered="true" :segmented="{ content: true }" class="turn-card">
      <div v-if="loading" class="skeleton-body">
        <n-skeleton text :repeat="3" />
        <n-skeleton text style="width: 60%" />
      </div>
      <div v-show="!loading && !!detail" class="pane-body"><div ref="expectedEl" /></div>
    </n-card>
    <n-card size="small" title="Model Output" :bordered="true" :segmented="{ content: true }" class="turn-card">
      <div v-if="loading" class="skeleton-body">
        <n-skeleton text :repeat="3" />
        <n-skeleton text style="width: 60%" />
      </div>
      <div v-show="!loading && !!detail" class="pane-body"><div ref="modelEl" /></div>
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
