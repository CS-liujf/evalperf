<script lang="ts" setup>
import { computed, nextTick, onBeforeUnmount, onMounted, useTemplateRef, watch } from 'vue'
import { dark } from '../../state'
import type { ChartSpec } from '../spec'
import { toECharts } from './adapter'

// Draws one chart description with Apache ECharts. It is the only component that loads ECharts.
const props = withDefaults(
  defineProps<{ spec: ChartSpec; uid?: string; height?: number; selectedIndex?: number | null }>(),
  { height: 335, selectedIndex: null },
)
const emit = defineEmits<{ pointClick: [payload: { dataIndex: number; xValue: number | string }] }>()
const el = useTemplateRef('el')
let echarts: typeof import('echarts') | undefined
let chart: ReturnType<typeof import('echarts')['init']> | undefined
// The theme the chart was initialized with; it is fixed for the life of the chart.
let chartTheme: string | undefined
let observer: ResizeObserver | undefined
let disposed = false
let pointerDownPos: [number, number] | null = null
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

function applySelection() {
  if (!chart) return
  const continuous = !props.spec.x.ticks || props.spec.x.ticks.every((tick) => typeof tick === 'number')
  const dimmedStyle = theme.value === 'dark' ? { color: '#64748b', opacity: 0.35 } : { color: '#94a3b8', opacity: 0.35 }
  const hasSpecMarkLines = Boolean(props.spec.x.markLines?.length)
  const patched: Record<string, unknown>[] = []
  let hasBar = false

  for (const panel of props.spec.panels) {
    for (const description of panel.series) {
      if (description.tooltipOnly || description.kind !== 'bar') {
        patched.push({})
        continue
      }
      hasBar = true
      const selected =
        props.selectedIndex != null && props.selectedIndex >= 0 && props.selectedIndex < description.points.length
          ? props.selectedIndex
          : null
      const activeColor = description.themeColors?.[theme.value === 'dark' ? 'dark' : 'light']
      const data = description.points.map((point, idx) => {
        const value = continuous ? [point[0], point[1]] : point[1]
        if (selected === null) return value
        if (idx === selected) {
          return {
            value,
            itemStyle: { ...(activeColor ? { color: activeColor } : {}), opacity: 1 },
          }
        }
        return { value, itemStyle: dimmedStyle }
      })

      const entry: Record<string, unknown> = { data }
      if (!hasSpecMarkLines) {
        const selectedPoint = selected !== null ? description.points[selected] : undefined
        const showZeroMarker = selected !== null && selectedPoint && (selectedPoint[1] ?? 0) === 0
        entry.markLine = showZeroMarker
          ? {
              silent: true,
              symbol: ['none', 'none'],
              animation: false,
              lineStyle: { type: 'dashed', width: 2, color: activeColor ?? '#0ea5e9' },
              label: { show: false },
              data: [{ xAxis: continuous ? selectedPoint[0] : selected }],
            }
          : { data: [] }
      }
      patched.push(entry)
    }
  }
  if (!hasBar) return
  chart.setOption({ series: patched }, false)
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
    // Capture clean clicks inside the plot grid (including 0-height bars) without
    // interfering with drag-to-zoom brushes.
    chart.getZr().on('mousedown', (event) => {
      pointerDownPos = [event.offsetX, event.offsetY]
    })
    chart.getZr().on('click', (event) => {
      const down = pointerDownPos
      pointerDownPos = null
      if (down && Math.hypot(event.offsetX - down[0], event.offsetY - down[1]) >= 5) return
      if (!chart) return
      const px: [number, number] = [event.offsetX, event.offsetY]
      if (!chart.containPixel('grid', px)) return
      const coord = chart.convertFromPixel({ seriesIndex: 0 }, px)
      if (!Array.isArray(coord) || typeof coord[0] !== 'number' || !Number.isFinite(coord[0])) return
      const xCoord = coord[0]
      const primary = props.spec.panels[0]?.series[0]
      if (!primary?.points.length) return
      const continuous = !props.spec.x.ticks || props.spec.x.ticks.every((tick) => typeof tick === 'number')
      if (continuous) {
        let bestIdx = -1
        let bestDist = Infinity
        for (let i = 0; i < primary.points.length; i++) {
          const xVal = primary.points[i][0]
          if (typeof xVal !== 'number') continue
          const dist = Math.abs(xVal - xCoord)
          if (dist < bestDist) {
            bestDist = dist
            bestIdx = i
          }
        }
        if (bestIdx >= 0) {
          emit('pointClick', { dataIndex: bestIdx, xValue: primary.points[bestIdx][0] })
        }
      } else {
        const idx = Math.round(xCoord)
        if (idx >= 0 && idx < primary.points.length) {
          emit('pointClick', { dataIndex: idx, xValue: props.spec.x.ticks?.[idx] ?? primary.points[idx][0] })
        }
      }
    })
  }
  chartTheme = theme.value
  chart.setOption(option.value, true)
  if (props.selectedIndex != null) applySelection()
  enableBoxZoom()
}
watch([option, theme], () => {
  void draw()
})
watch(
  () => props.selectedIndex,
  () => {
    applySelection()
  },
)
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
