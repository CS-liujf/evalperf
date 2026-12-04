<script lang="ts" setup>
import { NAlert, NButton, NCard, NSpin, NSwitch } from 'naive-ui'
import type { Config, Data, Layout } from 'plotly.js'
import type { CSSProperties } from 'vue'
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api/client'
import type { PerfFigureResponse } from '../api/generated/contracts'
import { dark } from '../state'
import DataGrid from './DataGrid.vue'

const props = withDefaults(
  defineProps<{
    root: string
    path: string
    chart: string
    run?: string
    title: string
    columns?: string[]
    rows?: Record<string, unknown>[]
  }>(),
  { columns: () => [], rows: () => [] },
)
const el = ref<HTMLDivElement>()
const busy = ref(true)
const error = ref('')
const table = ref(false)
let controller: AbortController | undefined
let plotly: typeof import('plotly.js') | undefined
let observer: ResizeObserver | undefined
let disposed = false
// The switch stays colored in both states so the unchecked (chart) rail never
// reads as disabled.
function railStyle({ checked }: { checked: boolean }): CSSProperties {
  // Table (checked) uses a light-blue rail; chart (unchecked) keeps the teal.
  return checked ? { background: '#70c4e8' } : { background: 'rgba(32,133,100,0.55)' }
}
async function render() {
  controller?.abort()
  const current = new AbortController()
  controller = current
  busy.value = true
  error.value = ''
  try {
    const [figure, library] = await Promise.all([
      api<PerfFigureResponse>(
        '/api/v1/perf/figure',
        {
          root_path: props.root,
          path: props.path,
          chart_type: props.chart,
          run: props.run,
          theme: dark.value ? 'dark' : 'light',
        },
        current.signal,
      ),
      import('plotly.js-dist-min'),
    ])
    if (disposed || current.signal.aborted) return
    plotly = library.default
    await nextTick()
    if (!el.value) return
    const surface = dark.value ? '#18181c' : '#ffffff'
    const ink = dark.value ? '#eeeeef' : '#202124'
    const layout: Partial<Layout> = {
      ...figure.layout,
      autosize: true,
      paper_bgcolor: surface,
      plot_bgcolor: surface,
      font: { size: 11, color: ink },
      hoverlabel: { bgcolor: surface, bordercolor: dark.value ? '#6b7280' : '#9ca3af', font: { color: ink } },
      margin: { l: 55, r: 24, t: 32, b: 50 },
      legend: { orientation: 'h', y: 1.12 },
      uirevision: `${props.path}:${props.run}:${props.chart}`,
    }
    const data = figure.data as unknown as Data[]
    const config: Partial<Config> = {
      responsive: true,
      displaylogo: false,
      displayModeBar: true,
      modeBarButtonsToRemove: ['toImage'],
    }
    await plotly.react(el.value, data, layout, config)
  } catch (e) {
    if (!current.signal.aborted && !disposed) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!current.signal.aborted && !disposed) busy.value = false
  }
}
watch(
  () => [props.root, props.path, props.run, props.chart, dark.value],
  () => {
    void render()
  },
)
watch(table, async (value) => {
  if (!value) {
    await nextTick()
    if (el.value && plotly) plotly.Plots.resize(el.value)
  }
})
onMounted(() => {
  void render()
  observer = new ResizeObserver(() => {
    if (el.value && plotly && !table.value) plotly.Plots.resize(el.value)
  })
  if (el.value) observer.observe(el.value)
})
onBeforeUnmount(() => {
  disposed = true
  controller?.abort()
  observer?.disconnect()
  if (el.value && plotly) plotly.purge(el.value)
})
</script>
<template>
  <n-card size="small" :title="title" :bordered="true" class="chart-card"><template #header-extra><n-switch v-model:value="table" size="medium" :rail-style="railStyle"><template #checked>Table</template><template #unchecked>Chart</template></n-switch></template>
    <n-alert v-if="error" type="error">{{ error }} <n-button size="tiny" @click="render">重试</n-button></n-alert>
    <n-spin :show="busy"><div v-show="!table" ref="el" class="plotly-host" /></n-spin>
    <data-grid v-if="table" :name="title" :columns="columns" :rows="rows" />
  </n-card>
</template>
<style scoped>
.chart-card { min-width: 0; overflow: visible; }
.chart-card :deep(.n-card__content) { padding: 0 10px 12px; }
.plotly-host { width: 100%; height: 335px; position: relative; }
</style>
