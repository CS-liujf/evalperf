<script lang="ts" setup>
import { HelpCircleOutline } from '@vicons/ionicons-v5'
import { NAlert, NButton, NCard, NFlex, NIcon, NModal, NSkeleton, NSwitch } from 'naive-ui'
import { type CSSProperties, computed, nextTick, ref, useTemplateRef, watch } from 'vue'
import DataGrid from '../components/DataGrid.vue'
import { renderMarkdown } from '../domain/markdown/vditorWarmup'
import { dark } from '../state'
import type { ChartDef } from './spec'
import { ChartView } from './view'

// A card with a chart and, behind a switch, the same content as a table. The page only
// says what to show: a chart description, or a note when there is nothing to draw.
const props = withDefaults(
  defineProps<{
    title: string
    spec?: ChartDef['spec']
    note?: string
    loading?: boolean
    error?: string
    uid?: string
    height?: number
    columns?: string[]
    rows?: Record<string, unknown>[]
    helpMarkdown?: string
    helpTitle?: string
    /** Optional selected data index; dims unselected bars in the chart while preserving zoom. */
    selectedIndex?: number | null
  }>(),
  { columns: () => [], rows: () => [] },
)
const emit = defineEmits<{ retry: []; pointClick: [payload: { dataIndex: number; xValue: number | string }] }>()
const table = ref(false)
const helpOpen = ref(false)
const helpEl = useTemplateRef('helpEl')
// A chart of stacked panels needs more room than a single one.
const height = computed(() => props.height ?? ((props.spec?.panels.length ?? 1) > 1 ? 560 : 335))
// The switch stays colored in both states so the unchecked (chart) rail never reads as disabled.
function railStyle({ checked }: { checked: boolean }): CSSProperties {
  return checked ? { background: '#70c4e8' } : { background: 'rgba(32,133,100,0.55)' }
}

function renderHelp(): void {
  if (!props.helpMarkdown) return
  const md = props.helpMarkdown
  void nextTick()
    .then(
      () => helpEl.value && renderMarkdown(helpEl.value, md, { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' }),
    )
    .catch((e) => console.warn('[vditor] chart help modal failed:', e))
}

watch(helpOpen, (open) => {
  if (open) renderHelp()
})

watch(dark, () => {
  if (helpOpen.value) renderHelp()
})
</script>
<template>
  <n-card size="small" :title="title" :bordered="true" class="chart-card">
    <template #header-extra>
      <n-flex align="center" :size="8" :wrap="false">
        <slot v-if="!table" name="header-actions" />
        <n-button
          v-if="helpMarkdown"
          quaternary
          circle
          size="small"
          aria-label="Chart explanation"
          @click="helpOpen = true"
        >
          <template #icon>
            <n-icon :component="HelpCircleOutline" :size="18" />
          </template>
        </n-button>
        <n-switch v-model:value="table" size="medium" :rail-style="railStyle">
          <template #checked>Table</template>
          <template #unchecked>Chart</template>
        </n-switch>
      </n-flex>
    </template>
    <n-alert v-if="error" type="error"><span v-text="error" /> <n-button size="tiny" @click="emit('retry')">Retry</n-button></n-alert>
    <n-alert v-else-if="note" type="default"><span v-text="note" /></n-alert>
    <template v-else>
      <div v-if="loading && !table" class="chart-skeleton" :style="{ height: height + 'px' }">
        <n-skeleton text style="width: 36%; height: 14px" />
        <n-skeleton :sharp="false" style="flex: 1; width: 100%" />
      </div>
      <div v-show="!table && !loading" class="chart-host">
        <chart-view
          v-if="spec"
          :spec="spec"
          :uid="uid"
          :height="height"
          :selected-index="selectedIndex"
          @point-click="emit('pointClick', $event)"
        />
        <div v-else class="chart-placeholder" :style="{ height: height + 'px' }" />
      </div>
    </template>
    <data-grid v-if="table" :name="title" :columns="columns" :rows="rows" />
    <n-modal
      v-if="helpMarkdown"
      v-model:show="helpOpen"
      preset="card"
      :title="helpTitle || title"
      class="chart-help-modal"
      :style="{ width: '960px', maxWidth: '92vw' }"
    >
      <div class="chart-help-md"><div ref="helpEl" /></div>
    </n-modal>
  </n-card>
</template>
<style scoped>
.chart-card { min-width: 0; overflow: visible; }
.chart-card :deep(.n-card__content) { padding: 0 10px 12px; }
.chart-placeholder { width: 100%; }
.chart-skeleton {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px 6px 4px;
  box-sizing: border-box;
}
</style>
<style>
.chart-help-modal .chart-help-md {
  max-height: 70vh;
  overflow-y: auto;
}
.chart-help-modal .vditor-reset {
  font-size: 13.5px;
  line-height: 1.7;
  padding: 0;
}
.chart-help-modal .vditor-reset > :first-child {
  margin-top: 0;
}
.chart-help-modal .vditor-reset > :last-child {
  margin-bottom: 0;
}
</style>
