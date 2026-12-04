<script lang="ts" setup>
import type { Config, Layout } from 'plotly.js'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { dark } from '../../state'
import type { ChartSpec } from '../spec'
import { toPlotly } from './adapter'

// Draws one chart description with plotly.js. It is the only component that loads plotly.
const props = withDefaults(defineProps<{ spec: ChartSpec; uid?: string; height?: number }>(), { height: 335 })
const el = ref<HTMLElement>()
let plotly: typeof import('plotly.js') | undefined
let observer: ResizeObserver | undefined
let disposed = false
// Draws are asynchronous (plotly is loaded on first use), so only the latest one may write.
let latest = 0
const figure = computed(() => toPlotly(props.spec, dark.value ? 'dark' : 'light'))
async function draw() {
  const sequence = ++latest
  const library = plotly ?? (await import('plotly.js-dist-min')).default
  plotly = library
  await nextTick()
  if (disposed || sequence !== latest || !el.value) return
  const surface = dark.value ? '#18181c' : '#ffffff'
  const ink = dark.value ? '#eeeeef' : '#202124'
  const layout: Partial<Layout> = {
    ...figure.value.layout,
    autosize: true,
    paper_bgcolor: surface,
    plot_bgcolor: surface,
    font: { size: 11, color: ink },
    hoverlabel: { bgcolor: surface, bordercolor: dark.value ? '#6b7280' : '#9ca3af', font: { color: ink } },
    legend: { orientation: 'h', y: 1.12 },
    // Keeps a zoom the user made when the data is redrawn for the same chart.
    uirevision: props.uid,
  }
  const config: Partial<Config> = { responsive: true, displaylogo: false, displayModeBar: false }
  await plotly.react(el.value, figure.value.data, layout, config)
}
watch(figure, () => {
  void draw()
})
onMounted(() => {
  void draw()
  observer = new ResizeObserver(() => {
    if (el.value && plotly) plotly.Plots.resize(el.value)
  })
  if (el.value) observer.observe(el.value)
})
onBeforeUnmount(() => {
  disposed = true
  observer?.disconnect()
  if (el.value && plotly) plotly.purge(el.value)
})
</script>
<template>
  <div ref="el" class="plotly-view" :style="{ height: height + 'px' }" />
</template>
<style scoped>
.plotly-view { width: 100%; position: relative; }
</style>
