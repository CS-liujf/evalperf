<script lang="ts" setup>
import { NAlert, NButton, NCard, NSpin, NSwitch } from 'naive-ui'
import { type CSSProperties, computed, ref } from 'vue'
import DataGrid from '../components/DataGrid.vue'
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
  }>(),
  { columns: () => [], rows: () => [] },
)
const emit = defineEmits<{ retry: [] }>()
const table = ref(false)
// A chart of stacked panels needs more room than a single one.
const height = computed(() => props.height ?? ((props.spec?.panels.length ?? 1) > 1 ? 560 : 335))
// The switch stays colored in both states so the unchecked (chart) rail never reads as disabled.
function railStyle({ checked }: { checked: boolean }): CSSProperties {
  return checked ? { background: '#70c4e8' } : { background: 'rgba(32,133,100,0.55)' }
}
</script>
<template>
  <n-card size="small" :title="title" :bordered="true" class="chart-card">
    <template #header-extra><n-switch v-model:value="table" size="medium" :rail-style="railStyle"><template #checked>Table</template><template #unchecked>Chart</template></n-switch></template>
    <n-alert v-if="error" type="error"><span v-text="error" /> <n-button size="tiny" @click="emit('retry')">Retry</n-button></n-alert>
    <n-alert v-else-if="note" type="default"><span v-text="note" /></n-alert>
    <n-spin v-else :show="!!loading" class="chart-host" v-show="!table">
      <chart-view v-if="spec" :spec="spec" :uid="uid" :height="height" />
      <div v-else class="chart-placeholder" :style="{ height: height + 'px' }" />
    </n-spin>
    <data-grid v-if="table" :name="title" :columns="columns" :rows="rows" />
  </n-card>
</template>
<style scoped>
.chart-card { min-width: 0; overflow: visible; }
.chart-card :deep(.n-card__content) { padding: 0 10px 12px; }
.chart-placeholder { width: 100%; }
</style>
