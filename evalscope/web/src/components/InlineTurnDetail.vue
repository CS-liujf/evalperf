<script lang="ts" setup>
import { NAlert, NButton, NCard, NFlex, NSkeleton, NTag } from 'naive-ui'
import { computed, onMounted, useTemplateRef, watch } from 'vue'
import { api } from '../api/client'
import type { PerfAiJudgeTurn, PerfInlineAccuracyTurnDetailResponse } from '../api/generated/contracts'
import { buildQueryKey, useCachedQuery } from '../api/useCachedQuery'
import { renderMarkdown } from '../domain/markdown/vditorWarmup'
import { formatAssistantMessageMarkdown } from '../domain/perf/messageMarkdown'
import { dark } from '../state'

const props = defineProps<{
  root: string
  path: string
  run: string
  index: number
  aiJudge?: PerfAiJudgeTurn | null
}>()

const aiGradeMeta = computed(() => {
  const item = props.aiJudge
  if (!item) return null
  if (item.source === 'error' || item.grade == null) {
    return { label: 'Error', type: 'error' as const }
  }
  const labels: Record<number, { label: string; type: 'success' | 'warning' | 'error' }> = {
    3: { label: '3/3 · 合理直接', type: 'success' },
    2: { label: '2/3 · 小瑕疵', type: 'warning' },
    1: { label: '1/3 · 偏离/停滞', type: 'warning' },
    0: { label: '0/3 · 错误/无效', type: 'error' },
  }
  return labels[item.grade] ?? { label: `${item.grade}/3`, type: 'warning' as const }
})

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
const expectedEl = useTemplateRef('expectedEl')
const modelEl = useTemplateRef('modelEl')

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
  <div v-else class="turn-detail-wrap">
    <n-card
      v-if="aiJudge"
      size="small"
      title="AI Judge"
      :bordered="true"
      :segmented="{ content: true }"
      class="turn-card"
    >
      <template #header-extra>
        <n-flex align="center" :size="6" :wrap="true">
          <n-tag v-if="aiGradeMeta" size="small" :type="aiGradeMeta.type">{{ aiGradeMeta.label }}</n-tag>
          <n-tag v-if="aiJudge.source === 'rule'" size="small" :bordered="false">Rule</n-tag>
          <n-tag v-else-if="aiJudge.judge_model" size="small" :bordered="false">{{ aiJudge.judge_model }}</n-tag>
        </n-flex>
      </template>
      <n-flex
        v-if="
          aiJudge.intent_aligned != null ||
          aiJudge.executable != null ||
          aiJudge.hallucinated_or_redundant != null
        "
        align="center"
        :size="6"
        :wrap="true"
        class="ai-tags-row"
      >
        <n-tag
          v-if="aiJudge.intent_aligned != null"
          size="small"
          round
          :type="aiJudge.intent_aligned ? 'success' : 'error'"
          :bordered="false"
        >
          {{ aiJudge.intent_aligned ? 'Intent aligned' : 'Intent off-track' }}
        </n-tag>
        <n-tag
          v-if="aiJudge.executable != null"
          size="small"
          round
          :type="aiJudge.executable ? 'success' : 'error'"
          :bordered="false"
        >
          {{ aiJudge.executable ? 'Executable' : 'Not executable' }}
        </n-tag>
        <n-tag
          v-if="aiJudge.hallucinated_or_redundant != null"
          size="small"
          round
          :type="aiJudge.hallucinated_or_redundant ? 'warning' : 'success'"
          :bordered="false"
        >
          {{ aiJudge.hallucinated_or_redundant ? 'Hallucinated / redundant' : 'No hallucination' }}
        </n-tag>
      </n-flex>
      <p v-if="aiJudge.reason" class="ai-judge-reason">{{ aiJudge.reason }}</p>
      <p v-else-if="aiJudge.error" class="ai-judge-error">{{ aiJudge.error }}</p>
    </n-card>
    <div class="turn-detail-grid">
      <n-card size="small" title="Trace" :bordered="true" :segmented="{ content: true }" class="turn-card">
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
  </div>
</template>

<style scoped>
.turn-detail-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 6px 4px;
}
.ai-tags-row {
  margin-bottom: 6px;
}
.ai-judge-reason {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.5;
  white-space: pre-wrap;
}
.ai-judge-error {
  margin: 0;
  font-size: 12px;
  color: #dc2626;
  white-space: pre-wrap;
}
.turn-detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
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
