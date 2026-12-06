<script lang="ts" setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { dark } from '../../state'
import type { ChartSpec } from '../spec'
import { toECharts } from './adapter'

// Draws one chart description with Apache ECharts. It is the only component that loads ECharts.
const props = withDefaults(defineProps<{ spec: ChartSpec; uid?: string; height?: number }>(), { height: 335 })
const el = ref<HTMLElement>()
let echarts: typeof import('echarts') | undefined
let chart: ReturnType<typeof import('echarts')['init']> | undefined
// The theme the chart was initialized with; it is fixed for the life of the chart.
let chartTheme: string | undefined
let observer: ResizeObserver | undefined
let disposed = false
// Draws are asynchronous (ECharts is loaded on first use), so only the latest one may write.
let latest = 0
// How the chart looks comes from ECharts' own themes: a light one by day, its dark one by night.
const theme = computed(() => (dark.value ? 'dark' : 'infographic'))
const option = computed(() => toECharts(props.spec, props.height, theme.value))

async function library(): Promise<typeof import('echarts')> {
  if (echarts) return echarts
  // The file of a theme registers the theme under its name when it is loaded.
  await import('echarts/theme/infographic')
  echarts = await import('echarts')
  return echarts
}

function enableBoxZoom() {
  chart?.dispatchAction({
    type: 'takeGlobalCursor',
    key: 'dataZoomSelect',
    dataZoomSelectActive: true,
  })
}

async function draw() {
  const sequence = ++latest
  const loaded = await library()
  await nextTick()
  if (disposed || sequence !== latest || !el.value) return
  // A theme cannot be changed on a chart that exists; the chart is made anew.
  if (chart && chartTheme !== theme.value) {
    chart.dispose()
    chart = undefined
  }
  if (!chart) {
    chart = loaded.init(el.value, theme.value, { renderer: 'canvas' })
    // Clicking the toolbox "Reset view" button recreates internal components and clears
    // the active cursor mode; re-arm box zoom so drag-to-zoom remains the default.
    chart.on('restore', () => {
      queueMicrotask(enableBoxZoom)
    })
  }
  chartTheme = theme.value
  chart.setOption(option.value, true)
  enableBoxZoom()
}
watch([option, theme], () => {
  void draw()
})
onMounted(() => {
  void draw()
  observer = new ResizeObserver(() => {
    chart?.resize()
  })
  if (el.value) observer.observe(el.value)
})
onBeforeUnmount(() => {
  disposed = true
  observer?.disconnect()
  chart?.dispose()
  chart = undefined
})
</script>
<template>
  <div ref="el" class="echarts-view" :style="{ height: height + 'px' }" />
</template>
<style scoped>
.echarts-view { width: 100%; }
</style>
