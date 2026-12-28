<script lang="ts" setup>
import { HelpCircleOutline } from '@vicons/ionicons-v5'
import { NButton, NEmpty, NFlex, NIcon, NModal, NRadioButton, NRadioGroup, NSwitch } from 'naive-ui'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef, watch } from 'vue'
import { format } from '../../api/client'
import type { PerfAiJudgeResponse, PerfInlineAccuracyResponse, PerfRequestMetrics } from '../../api/generated/contracts'
import { renderMarkdown } from '../../domain/markdown/vditorWarmup'
import type { MatchedTraceRow } from '../../domain/perf/compareModel'
import {
  buildTraceTurnHeatmap,
  evaluateCellMetric,
  HEATMAP_FAIL_SENTINEL,
  HEATMAP_NA_SENTINEL,
  type HeatmapAnomaly,
  type HeatmapCell,
  type HeatmapMetricKey,
} from '../../domain/perf/traceHeatmap'
import { dark } from '../../state'
import TurnCompareDetailPanel from './TurnCompareDetailPanel.vue'

const props = defineProps<{
  matchedRows: MatchedTraceRow[]
  selectedTraceKey?: string | null
  baselineRequests: PerfRequestMetrics[]
  candidateRequests: PerfRequestMetrics[]
  baselineInline?: PerfInlineAccuracyResponse | null
  candidateInline?: PerfInlineAccuracyResponse | null
  baselineAi?: PerfAiJudgeResponse | null
  candidateAi?: PerfAiJudgeResponse | null
  root: string
  baselinePath: string
  candidatePath: string
  baselineRun: string
  candidateRun: string
  inputOnly: boolean
  hasCachedTokens: boolean
}>()

const activeRowsInput = computed(() =>
  props.selectedTraceKey ? props.matchedRows.filter((r) => r.key === props.selectedTraceKey) : props.matchedRows,
)

const heatmap = computed(() =>
  buildTraceTurnHeatmap(
    activeRowsInput.value,
    props.baselineRequests,
    props.candidateRequests,
    props.baselineInline,
    props.candidateInline,
    props.baselineAi,
    props.candidateAi,
    { inputOnly: props.inputOnly, hasCachedTokens: props.hasCachedTokens },
  ),
)

const metric = ref<HeatmapMetricKey>('ttft')
const anomaliesOnly = ref(false)
const selectedCellKey = ref<string | null>(null)
const helpOpen = ref(false)
const helpEl = useTemplateRef('helpEl')
const chartEl = useTemplateRef('chartEl')
const detailHostEl = useTemplateRef('detailHostEl')

const HEATMAP_HELP_MD = `### 指标视图（Candidate 相对 Baseline）

- **\`ΔTTFT\`**：单轮首 Token 延迟（Time To First Token）相对变化百分比 \`(Candidate - Baseline) / Baseline\`。绿色（\`< -5%\`）表示更快，红色（\`> +5%\`）表示变慢，灰色（\`±5%\`）为中性波动。
- **\`ΔTPOT\`**：单轮平均每输出 Token 耗时（Time Per Output Token）相对变化百分比。仅对输出超过 1 token 的轮次有效，单 token 响应记为 \`N/A\`。
- **\`ΔLatency\`**：单轮端到端总延迟相对变化百分比。
- **\`ΔCache Hit\`**：单轮 KV Prefix Cache 命中率差值（单位：百分点 \`pp\`，即 \`Candidate% - Baseline%\`）。绿色（\`> +2pp\`）表示缓存复用提升，红色（\`< -2pp\`）表示命中下滑（常见于缓存驱逐或上下文分叉）。
- **\`ΔSemantic\` / \`ΔRaw IoU\`**：单轮 Inline Accuracy 得分差值（单位：\`pp\`）。绿色表示得分提高，红色表示准确率退化。
- **\`ΔAI Judge\`**：单轮 AI 裁判打分（\`0/3 ~ 3/3\` 换算百分比）差值（单位：\`pp\`）；仅当对比报告包含 AI Judge 结果时显示。
- **\`Errors & Integrity\`**：按单轮请求成败与流式输出完整性着色，不比较性能快慢：
  - **OK（灰）**：Baseline 与 Candidate 均成功，且无流式完整性错误；
  - **Candidate Failed（红）**：Baseline 成功，但 Candidate 请求失败（非 200 / 超时 / 异常）或该轮缺失（如 trace 提前中断）；
  - **Both Failed（橙）**：两侧该轮均失败；
  - **Integrity Warning（黄）**：请求 HTTP 200 成功，但流式接收阶段检测到非法 UTF-8 解码错误（\`decode_errors > 0\`）或 SSE JSON 解析失败（\`sse_parse_errors > 0\`）；
  - **Fixed in Candidate（绿）**：Baseline 失败但 Candidate 成功跑通。

### 筛选与异常标记

- **\`Anomalies only\`**：仅保留至少包含一轮异常（失败、完整性告警、打分明显下降、延迟尖刺 \`>= +25%\` 或 Cache Hit 下降 \`>= 15pp\`）的 trace 行。
- **叠加角标（非状态视图）**：\`◇ Fail\` 表示 Candidate 该轮失败或缺失；\`▲ Integrity / Score drop\` 表示该轮存在流式完整性告警、AI Judge 降级（\`>= 1\` 档）、Inline 得分显著下降（\`>= 15pp\`）或 Baseline 失败。
- **交互**：点击任意格子或顶部 \`Top anomalies\` 胶囊，可在热力图正下方展开该轮的 Baseline vs Candidate 指标表与模型输出 / 上下文对比。`

function renderHelp(): void {
  void nextTick()
    .then(
      () =>
        helpEl.value &&
        renderMarkdown(helpEl.value, HEATMAP_HELP_MD, { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' }),
    )
    .catch((e) => console.warn('[vditor] heatmap help modal failed:', e))
}

watch(helpOpen, (open) => {
  if (open) renderHelp()
})

watch(dark, () => {
  if (helpOpen.value) renderHelp()
})

watch(
  () => heatmap.value.availableMetrics,
  (opts) => {
    if (!opts.some((o) => o.key === metric.value)) {
      metric.value = heatmap.value.defaultMetric
    }
  },
  { immediate: true },
)

watch(
  () => heatmap.value.cellByKey,
  (map) => {
    if (selectedCellKey.value && !map.has(selectedCellKey.value)) {
      selectedCellKey.value = null
    }
  },
)

const visibleRows = computed(() =>
  anomaliesOnly.value ? heatmap.value.rows.filter((r) => r.hasAnomaly) : heatmap.value.rows,
)

const selectedCell = computed<HeatmapCell | null>(() =>
  selectedCellKey.value ? (heatmap.value.cellByKey.get(selectedCellKey.value) ?? null) : null,
)

const selectedRowCells = computed<HeatmapCell[]>(() => {
  const cell = selectedCell.value
  if (!cell) return []
  const row = heatmap.value.rows.find((r) => r.traceKey === cell.traceKey)
  if (!row) return []
  return row.cells.filter((c): c is HeatmapCell => c !== null)
})

const selectedPosInRow = computed(() => {
  const cell = selectedCell.value
  if (!cell) return -1
  return selectedRowCells.value.findIndex((c) => c.key === cell.key)
})

const canPrev = computed(() => selectedPosInRow.value > 0)
const canNext = computed(
  () => selectedPosInRow.value >= 0 && selectedPosInRow.value < selectedRowCells.value.length - 1,
)

function stepSelected(delta: -1 | 1): void {
  const next = selectedRowCells.value[selectedPosInRow.value + delta]
  if (next) selectedCellKey.value = next.key
}

function selectCellByKey(key: string): void {
  if (selectedCellKey.value === key) {
    selectedCellKey.value = null
    return
  }
  selectedCellKey.value = key
  void nextTick().then(() => {
    detailHostEl.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  })
}

function selectAnomaly(item: HeatmapAnomaly): void {
  if (heatmap.value.availableMetrics.some((m) => m.key === item.suggestedMetric)) {
    metric.value = item.suggestedMetric
  }
  selectedCellKey.value = item.cellKey
  void nextTick().then(() => {
    detailHostEl.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  })
}

const needXZoom = computed(() => heatmap.value.turns.length > 40)
const needYZoom = computed(() => visibleRows.value.length > 14)

const chartHeight = computed(() => {
  const rowCount = Math.max(1, visibleRows.value.length)
  const visibleCount = Math.min(rowCount, 14)
  const base = 118 + visibleCount * 30 + (needXZoom.value ? 34 : 0)
  return Math.max(200, Math.min(560, base))
})

const activeMetricLabel = computed(
  () => heatmap.value.availableMetrics.find((m) => m.key === metric.value)?.label ?? metric.value,
)

function escapeHtml(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')
}

function fmtPair(
  bVal: number | null | undefined,
  cVal: number | null | undefined,
  digits: number,
  suffix: string,
): string {
  const bTxt = typeof bVal === 'number' && Number.isFinite(bVal) ? `${format(bVal, digits)}${suffix}` : '—'
  const cTxt = typeof cVal === 'number' && Number.isFinite(cVal) ? `${format(cVal, digits)}${suffix}` : '—'
  return `${bTxt} → ${cTxt}`
}

function buildVisualMapPieces(m: HeatmapMetricKey, isDark: boolean, hasFailSentinel: boolean, hasNaSentinel: boolean) {
  const neutral = isDark ? 'rgba(148, 163, 184, 0.22)' : 'rgba(148, 163, 184, 0.26)'
  const naColor = isDark ? 'rgba(148, 163, 184, 0.08)' : 'rgba(148, 163, 184, 0.11)'
  if (m === 'status') {
    return [
      { value: 3, label: 'Candidate Failed', color: isDark ? '#ef4444' : '#dc2626' },
      { value: 2, label: 'Both Failed', color: isDark ? '#f97316' : '#ea580c' },
      { value: 1, label: 'Integrity Warning', color: isDark ? '#f59e0b' : '#d97706' },
      { value: 0, label: 'OK', color: neutral },
      { value: -1, label: 'Fixed in Candidate', color: isDark ? '#22c55e' : '#16a34a' },
    ]
  }
  const pieces: Array<Record<string, unknown>> =
    m === 'ttft' || m === 'tpot' || m === 'latency'
      ? [
          { gt: 50, label: '> +50%', color: isDark ? 'rgba(239, 68, 68, 0.90)' : 'rgba(220, 38, 38, 0.88)' },
          {
            gt: 20,
            lte: 50,
            label: '+20% ~ +50%',
            color: isDark ? 'rgba(239, 68, 68, 0.62)' : 'rgba(239, 68, 68, 0.58)',
          },
          {
            gt: 5,
            lte: 20,
            label: '+5% ~ +20%',
            color: isDark ? 'rgba(248, 113, 113, 0.36)' : 'rgba(248, 113, 113, 0.34)',
          },
          { gte: -5, lte: 5, label: '±5% (Neutral)', color: neutral },
          {
            gte: -20,
            lt: -5,
            label: '-5% ~ -20%',
            color: isDark ? 'rgba(74, 222, 128, 0.36)' : 'rgba(74, 222, 128, 0.36)',
          },
          {
            gt: -9000,
            lt: -20,
            label: '< -20% (Faster)',
            color: isDark ? 'rgba(34, 197, 94, 0.78)' : 'rgba(22, 163, 74, 0.76)',
          },
        ]
      : [
          { gt: 20, label: '> +20pp', color: isDark ? 'rgba(34, 197, 94, 0.82)' : 'rgba(22, 163, 74, 0.78)' },
          {
            gt: 2,
            lte: 20,
            label: '+2 ~ +20pp',
            color: isDark ? 'rgba(74, 222, 128, 0.40)' : 'rgba(74, 222, 128, 0.38)',
          },
          { gte: -2, lte: 2, label: '±2pp (Neutral)', color: neutral },
          {
            gte: -20,
            lt: -2,
            label: '-2 ~ -20pp',
            color: isDark ? 'rgba(248, 113, 113, 0.44)' : 'rgba(248, 113, 113, 0.42)',
          },
          {
            gt: -9000,
            lt: -20,
            label: '< -20pp',
            color: isDark ? 'rgba(239, 68, 68, 0.88)' : 'rgba(220, 38, 38, 0.86)',
          },
        ]
  if (hasFailSentinel) {
    pieces.push({ value: HEATMAP_FAIL_SENTINEL, label: 'Failed / Missing', color: '#991b1b' })
  }
  if (hasNaSentinel) {
    pieces.push({ value: HEATMAP_NA_SENTINEL, label: 'N/A', color: naColor })
  }
  return pieces
}

const echartsOption = computed(() => {
  const rows = visibleRows.value
  const turns = heatmap.value.turns
  const m = metric.value
  const isDark = dark.value
  const tileBorder = isDark ? '#18181c' : '#ffffff'
  const selectBorder = isDark ? '#38bdf8' : '#0284c7'

  const heatData: Array<Record<string, unknown>> = []
  const errMarkers: Array<[number, number]> = []
  const warnMarkers: Array<[number, number]> = []
  let hasFailSentinel = false
  let hasNaSentinel = false

  rows.forEach((row, yIdx) => {
    row.cells.forEach((cell, xIdx) => {
      if (!cell) return
      const res = evaluateCellMetric(cell, m)
      if (res.value === null) return
      if (res.value === HEATMAP_FAIL_SENTINEL) hasFailSentinel = true
      if (res.value === HEATMAP_NA_SENTINEL) hasNaSentinel = true
      const isSelected = selectedCellKey.value === cell.key
      heatData.push({
        value: [xIdx, yIdx, res.value],
        cellKey: cell.key,
        summary: res.summary,
        itemStyle: isSelected
          ? { borderColor: selectBorder, borderWidth: 2.5, shadowBlur: 6, shadowColor: 'rgba(2, 132, 199, 0.45)' }
          : undefined,
      })
      if (m !== 'status') {
        if (res.badge === 'error') errMarkers.push([xIdx, yIdx])
        else if (res.badge === 'warn') warnMarkers.push([xIdx, yIdx])
      }
    })
  })

  const xLabels = turns.map((t) => `T${t}`)
  const yLabels = rows.map((r) => r.displayName)

  const dataZoom: Record<string, unknown>[] = []
  if (needXZoom.value) {
    dataZoom.push(
      {
        type: 'slider',
        xAxisIndex: 0,
        start: 0,
        end: 100,
        height: 18,
        bottom: 6,
      },
      { type: 'inside', xAxisIndex: 0 },
    )
  }
  if (needYZoom.value) {
    dataZoom.push(
      {
        type: 'slider',
        yAxisIndex: 0,
        startValue: 0,
        endValue: Math.min(rows.length - 1, 13),
        width: 14,
        right: 8,
      },
      { type: 'inside', yAxisIndex: 0, zoomOnMouseWheel: false, moveOnMouseWheel: true },
    )
  }

  const tileBorderWidth = turns.length > 80 ? 0.5 : turns.length > 40 ? 1 : 2
  const tileBorderRadius = turns.length > 80 ? 1 : turns.length > 40 ? 2 : 3

  const series: Record<string, unknown>[] = [
    {
      name: activeMetricLabel.value,
      type: 'heatmap',
      data: heatData,
      itemStyle: {
        borderColor: tileBorder,
        borderWidth: tileBorderWidth,
        borderRadius: tileBorderRadius,
      },
      emphasis: {
        itemStyle: {
          borderColor: selectBorder,
          borderWidth: 2,
        },
      },
    },
  ]

  if (errMarkers.length) {
    series.push({
      name: 'Fail',
      type: 'scatter',
      symbol: 'diamond',
      symbolSize: 7,
      silent: true,
      z: 5,
      itemStyle: { color: '#ffffff', borderColor: '#dc2626', borderWidth: 1.5 },
      data: errMarkers,
    })
  }
  if (warnMarkers.length) {
    series.push({
      name: 'Integrity / Score drop',
      type: 'scatter',
      symbol: 'triangle',
      symbolSize: 7,
      silent: true,
      z: 5,
      itemStyle: { color: '#fef08a', borderColor: '#b45309', borderWidth: 1.2 },
      data: warnMarkers,
    })
  }

  return {
    backgroundColor: 'transparent',
    animation: false,
    toolbox: {
      right: needYZoom.value ? 30 : 8,
      top: 0,
      feature: {
        saveAsImage: {
          title: 'Save as PNG',
          backgroundColor: isDark ? '#100c2a' : '#ffffff',
          pixelRatio: 2,
        },
      },
    },
    tooltip: {
      trigger: 'item',
      confine: true,
      ...(isDark
        ? {}
        : {
            backgroundColor: '#ffffff',
            borderColor: '#e5e7eb',
            textStyle: { color: '#333333' },
          }),
      formatter: (params: unknown) => {
        const p = params as { data?: { cellKey?: string; summary?: string } }
        const key = p?.data?.cellKey
        const cell = key ? heatmap.value.cellByKey.get(key) : undefined
        if (!cell) return ''
        const lines: string[] = [
          `<div style="font-weight:600;margin-bottom:4px">${escapeHtml(cell.traceDisplayName)} · Turn #${cell.turn}</div>`,
          `<div style="margin-bottom:4px"><strong>${escapeHtml(activeMetricLabel.value)}: ${escapeHtml(p.data?.summary ?? '—')}</strong></div>`,
        ]
        if (!props.inputOnly) {
          lines.push(
            `<div>TTFT: ${escapeHtml(fmtPair(cell.baselineReq?.ttft_ms, cell.candidateReq?.ttft_ms, 0, ' ms'))}</div>`,
          )
          lines.push(
            `<div>TPOT: ${escapeHtml(fmtPair(cell.baselineReq?.tpot_ms, cell.candidateReq?.tpot_ms, 1, ' ms'))}</div>`,
          )
        }
        lines.push(
          `<div>Latency: ${escapeHtml(fmtPair(cell.baselineReq?.latency_s, cell.candidateReq?.latency_s, 2, ' s'))}</div>`,
        )
        if (cell.baselineCachePct != null || cell.candidateCachePct != null) {
          lines.push(
            `<div>Cache Hit: ${escapeHtml(fmtPair(cell.baselineCachePct, cell.candidateCachePct, 1, '%'))}</div>`,
          )
        }
        if (cell.baselineInlinePct != null || cell.candidateInlinePct != null) {
          lines.push(
            `<div>${escapeHtml(heatmap.value.inlineScoreLabel)}: ${escapeHtml(fmtPair(cell.baselineInlinePct, cell.candidateInlinePct, 1, '%'))}</div>`,
          )
        }
        if (cell.baselineAi || cell.candidateAi) {
          const bG = cell.baselineAi?.grade != null ? `${cell.baselineAi.grade}/3` : '—'
          const cG = cell.candidateAi?.grade != null ? `${cell.candidateAi.grade}/3` : '—'
          lines.push(`<div>AI Judge: ${escapeHtml(bG)} → ${escapeHtml(cG)}</div>`)
        }
        if (cell.hasFailure) {
          lines.push(
            `<div style="color:#ef4444;font-weight:600">Status: ${cell.baselineFailed ? 'Baseline FAIL' : 'Baseline OK'} → ${cell.candidateFailed ? 'Candidate FAIL' : 'Candidate OK'}</div>`,
          )
        }
        if (cell.hasIntegrityWarning) {
          lines.push('<div style="color:#f59e0b;font-weight:600">Output integrity warning detected</div>')
        }
        lines.push('<div style="margin-top:4px;opacity:0.7;font-size:11px">Click cell to compare outputs below</div>')
        return lines.join('')
      },
    },
    grid: {
      top: 52,
      left: 196,
      right: needYZoom.value ? 34 : 16,
      bottom: needXZoom.value ? 56 : 28,
    },
    xAxis: {
      type: 'category',
      data: xLabels,
      splitArea: { show: false },
      axisTick: { alignWithLabel: true },
      axisLabel: { fontSize: 11 },
    },
    yAxis: {
      type: 'category',
      inverse: true,
      data: yLabels,
      splitArea: { show: false },
      axisLabel: {
        fontSize: 11.5,
        width: 180,
        overflow: 'truncate',
        ellipsis: '…',
      },
    },
    visualMap: {
      type: 'piecewise',
      seriesIndex: 0,
      orient: 'horizontal',
      left: 'left',
      top: 4,
      itemWidth: 12,
      itemHeight: 10,
      itemGap: 10,
      textStyle: { fontSize: 11 },
      pieces: buildVisualMapPieces(m, isDark, hasFailSentinel, hasNaSentinel),
    },
    dataZoom,
    series,
  }
})

// Lazy ECharts lifecycle (mirrors EChartsView.vue).
let echartsLib: typeof import('echarts') | undefined
let chart: ReturnType<typeof import('echarts')['init']> | undefined
let chartTheme: string | undefined
let lastDimsKey = ''
let observer: ResizeObserver | undefined
let disposed = false
let latest = 0
const theme = computed(() => (dark.value ? 'dark' : 'infographic'))

async function loadECharts(): Promise<typeof import('echarts')> {
  if (echartsLib) return echartsLib
  await import('echarts/theme/infographic')
  echartsLib = await import('echarts')
  return echartsLib
}

async function draw(): Promise<void> {
  if (!visibleRows.value.length || !heatmap.value.turns.length) {
    chart?.dispose()
    chart = undefined
    lastDimsKey = ''
    return
  }
  const seq = ++latest
  const loaded = await loadECharts()
  await nextTick()
  if (disposed || seq !== latest || !chartEl.value) return
  const dimsKey = `${visibleRows.value.length}x${heatmap.value.turns.length}`
  let preservedZoom: Array<{ start?: number; end?: number; xAxisIndex?: unknown; yAxisIndex?: unknown }> | null = null
  if (chart && chartTheme === theme.value && lastDimsKey === dimsKey) {
    const prev = chart.getOption() as {
      dataZoom?: Array<{ start?: number; end?: number; xAxisIndex?: unknown; yAxisIndex?: unknown }>
    }
    if (Array.isArray(prev?.dataZoom) && prev.dataZoom.length) {
      preservedZoom = prev.dataZoom
    }
  }
  if (chart && chartTheme !== theme.value) {
    chart.dispose()
    chart = undefined
  }
  if (!chart) {
    chart = loaded.init(chartEl.value, theme.value, { renderer: 'canvas' })
    chart.on('click', (params: unknown) => {
      const p = params as { data?: { cellKey?: string } }
      const key = p?.data?.cellKey
      if (key) selectCellByKey(key)
    })
  }
  chartTheme = theme.value
  lastDimsKey = dimsKey
  const nextOpt = { ...echartsOption.value }
  if (preservedZoom && Array.isArray(nextOpt.dataZoom)) {
    nextOpt.dataZoom = (nextOpt.dataZoom as Array<Record<string, unknown>>).map((dz, idx) => {
      const prev = preservedZoom![idx]
      if (prev && typeof prev.start === 'number' && typeof prev.end === 'number') {
        const { startValue: _sv, endValue: _ev, ...rest } = dz
        return { ...rest, start: prev.start, end: prev.end }
      }
      return dz
    })
  }
  chart.setOption(nextOpt, true)
  chart.resize()
}

watch([echartsOption, theme, chartHeight], () => {
  void draw()
})

watch(chartEl, (el, prev) => {
  if (prev) observer?.unobserve(prev)
  if (el) observer?.observe(el)
})

onMounted(() => {
  observer = new ResizeObserver(() => {
    chart?.resize()
  })
  if (chartEl.value) observer.observe(chartEl.value)
  void draw()
})

onBeforeUnmount(() => {
  disposed = true
  observer?.disconnect()
  chart?.dispose()
  chart = undefined
})
</script>

<template>
  <div class="heatmap-wrap">
    <!-- Metric Controls & Anomalies Filter -->
    <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="hm-toolbar">
      <n-flex align="center" :size="12" :wrap="true">
        <n-flex align="center" :size="4" :wrap="false">
          <n-radio-group v-model:value="metric" size="small">
            <n-radio-button v-for="opt in heatmap.availableMetrics" :key="opt.key" :value="opt.key">
              {{ opt.label }}
            </n-radio-button>
          </n-radio-group>
          <n-button
            quaternary
            circle
            size="small"
            aria-label="Heatmap options explanation"
            @click="helpOpen = true"
          >
            <template #icon><n-icon :component="HelpCircleOutline" :size="18" /></template>
          </n-button>
        </n-flex>
        <n-flex v-if="heatmap.rows.length > 1" align="center" :size="6">
          <n-switch v-model:value="anomaliesOnly" size="small" />
          <span class="muted hm-switch-label">Anomalies only</span>
        </n-flex>
      </n-flex>

      <n-flex v-if="metric !== 'status'" align="center" :size="10" class="hm-markers muted">
        <span class="marker-item"><span class="m-diamond" />Fail</span>
        <span class="marker-item"><span class="m-triangle" />Integrity / Score drop</span>
      </n-flex>
    </n-flex>

    <n-modal
      v-model:show="helpOpen"
      preset="card"
      title="Trace × Turn Matrix — 视图与选项说明"
      class="hm-help-modal"
      :style="{ width: '760px', maxWidth: '92vw' }"
    >
      <div class="hm-help-md"><div ref="helpEl" /></div>
    </n-modal>

    <!-- Top Anomalies Quick Triage Strip -->
    <div v-if="heatmap.topAnomalies.length" class="anomaly-strip">
      <span class="anomaly-heading">Top anomalies:</span>
      <div class="anomaly-pills">
        <button
          v-for="item in heatmap.topAnomalies"
          :key="`${item.cellKey}-${item.tag}`"
          type="button"
          class="anomaly-btn"
          :class="{
            'anomaly-err': item.severity === 'error',
            'anomaly-warn': item.severity === 'warning',
            'anomaly-active': selectedCellKey === item.cellKey,
          }"
          :title="`${item.traceDisplayName} · Turn #${item.turn} · ${item.detail}`"
          @click="selectAnomaly(item)"
        >
          <span class="anomaly-trace">{{ item.traceDisplayName }}</span>
          <span class="anomaly-turn">T{{ item.turn }}</span>
          <span class="anomaly-tag">{{ item.tag }}</span>
        </button>
      </div>
    </div>

    <p class="muted hm-hint">
      Click any cell to inspect Baseline vs Candidate side-by-side directly below the heatmap.
    </p>

    <!-- ECharts Heatmap Canvas -->
    <div
      v-if="visibleRows.length && heatmap.turns.length"
      ref="chartEl"
      class="hm-echarts"
      :style="{ height: `${chartHeight}px` }"
    />
    <n-empty
      v-else
      :description="anomaliesOnly ? 'No anomalous traces found' : 'No per-turn data available for matched traces'"
      class="hm-empty"
    />

    <!-- Inline Side-by-Side Turn Comparison Directly Below the Heatmap -->
    <div ref="detailHostEl">
      <turn-compare-detail-panel
        v-if="selectedCell"
        :cell="selectedCell"
        :root="root"
        :baseline-path="baselinePath"
        :candidate-path="candidatePath"
        :baseline-run="baselineRun"
        :candidate-run="candidateRun"
        :inline-score-label="heatmap.inlineScoreLabel"
        :input-only="inputOnly"
        :can-prev="canPrev"
        :can-next="canNext"
        @prev="stepSelected(-1)"
        @next="stepSelected(1)"
        @close="selectedCellKey = null"
      />
    </div>
  </div>
</template>

<style scoped>
.heatmap-wrap {
  min-width: 0;
}
.hm-toolbar {
  margin-bottom: 10px;
}
.hm-switch-label {
  font-size: 12px;
}
.hm-markers {
  font-size: 11.5px;
}
.marker-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.m-diamond {
  display: inline-block;
  width: 7px;
  height: 7px;
  transform: rotate(45deg);
  background: #ffffff;
  border: 1.5px solid #dc2626;
}
.m-triangle {
  display: inline-block;
  width: 0;
  height: 0;
  border-left: 4px solid transparent;
  border-right: 4px solid transparent;
  border-bottom: 7px solid #d97706;
}
.anomaly-strip {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 10px;
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(128, 128, 128, 0.06);
  border: 1px solid rgba(128, 128, 128, 0.14);
}
.anomaly-heading {
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  padding-top: 3px;
}
.anomaly-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.anomaly-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  line-height: 1.5;
  cursor: pointer;
  border: 1px solid transparent;
  background: transparent;
  color: inherit;
  transition: border-color 0.15s ease;
}
.anomaly-err {
  background: rgba(239, 68, 68, 0.12);
  border-color: rgba(239, 68, 68, 0.32);
}
.anomaly-warn {
  background: rgba(245, 158, 11, 0.12);
  border-color: rgba(245, 158, 11, 0.34);
}
.anomaly-active {
  border-color: #0284c7;
  box-shadow: 0 0 0 1px #0284c7;
}
.anomaly-trace {
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.anomaly-turn {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.anomaly-tag {
  font-weight: 600;
}
.hm-hint {
  margin: 0 0 6px;
  font-size: 12px;
}
.hm-echarts {
  width: 100%;
}
.hm-empty {
  padding: 24px 0;
}
</style>

<style>
.hm-help-modal .hm-help-md {
  max-height: 70vh;
  overflow-y: auto;
}
.hm-help-modal .vditor-reset {
  font-size: 13.5px;
  line-height: 1.7;
  padding: 0;
}
.hm-help-modal .vditor-reset > :first-child {
  margin-top: 0;
}
.hm-help-modal .vditor-reset > :last-child {
  margin-bottom: 0;
}
</style>
