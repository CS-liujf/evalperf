/**
 * Turns a chart description into what Apache ECharts draws: one option object.
 *
 * Everything ECharts-specific about the app's charts lives here: how panels are
 * stacked, which axis scales which series, how the tooltip reads. Nothing outside
 * this folder needs to know them.
 *
 * The colors are not decided here either. The chart looks the way the theme it is
 * initialized with says (see `EChartsView.vue`): text, grid lines, the guide line,
 * and the colors of the series, which the theme gives one after another. The one
 * exception is the look of the tooltip by day, see `TOOLTIP`.
 */
import type {
  BarSeriesOption,
  EChartsOption,
  GridComponentOption,
  LineSeriesOption,
  ScatterSeriesOption,
  TooltipComponentOption,
  XAXisComponentOption,
  YAXisComponentOption,
} from 'echarts'
import type { ChartSpec, Panel, Series, TooltipDetail } from '../spec'

/** The ECharts themes the charts are drawn with: a light one by day, the built-in dark one by night. */
export type ChartTheme = 'infographic' | 'dark'

/**
 * What the theme leaves open about the tooltip. By day the tooltip is white with
 * dark text, as ECharts shows for that theme on its site: the theme file gives the
 * tooltip a translucent dark background and no text color, so the text would be
 * dark too and could not be read on it.
 */
const TOOLTIP: Record<ChartTheme, TooltipComponentOption> = {
  infographic: { backgroundColor: '#ffffff', textStyle: { color: '#333333' } },
  dark: {},
}

/** Room above the top panel, for the legend. */
const TOP = 46
/** Room below the bottom panel: the only labelled x axis is there. */
const BOTTOM = 46
/** Space to the left of the axis line: the tick labels, then the axis name. */
const LEFT = 70
/** The same on the right when a panel has a second axis; less when none does. */
const RIGHT = 70
const RIGHT_WITHOUT_AXIS = 24
/** Distance from an axis line to its name, which sits beyond the tick labels. */
const NAME_GAP = 48
/** Space between two stacked panels. */
const PANEL_GAP = 16

/** How one value of a series is written in the tooltip. */
function formatValue(series: Series, value: number): string {
  const digits = series.decimals ?? 2
  const number = value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  // A percent sign follows the number directly; any other unit follows after a space.
  const unit = series.unit === '%' ? '%' : series.unit ? ` ${series.unit}` : ''
  return number + unit
}

/** What ECharts reports to the tooltip about one series at the pointed position. */
interface TooltipItem {
  seriesIndex?: number
  dataIndex: number
  /** A colored dot before the line; HTML, or nothing. */
  marker?: unknown
  value?: unknown
}

/** The value of a series at the pointed position; undefined where the series has none. */
function valueAt(item: TooltipItem): number | undefined {
  const value: unknown = item.value
  // A series on a continuous x axis gets its points as [position, value] pairs.
  const raw = Array.isArray(value) ? value[1] : value
  return typeof raw === 'number' ? raw : undefined
}

/** How one x value is written in an item tooltip (e.g. scatter plots). */
function formatX(x: ChartSpec['x'], value: unknown): string {
  if (typeof value !== 'number') return String(value ?? '')
  const digits = x.decimals ?? 0
  const number = value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  const unit = x.unit === '%' ? '%' : x.unit ? ` ${x.unit}` : ''
  return number + unit
}

/**
 * The tooltip lists every series at the pointed position, under a heading that
 * names the position: "Request Index: 20". A series without a value there is left
 * out of the list.
 */
function tooltipOf(spec: ChartSpec, series: Series[]): (items: TooltipItem | TooltipItem[]) => string {
  const continuous = !spec.x.ticks || spec.x.ticks.every((tick) => typeof tick === 'number')
  return (items) => {
    const list = Array.isArray(items) ? items : [items]
    const first: unknown = list[0]?.value
    // On a named x axis the pointed position is the one at the index of the point;
    // on a continuous one it is the first number of the point.
    const position = continuous
      ? Array.isArray(first)
        ? first[0]
        : ''
      : String(spec.x.ticks?.[list[0]?.dataIndex] ?? '')
    // In the order of the series. ECharts lists the panel under the pointer first,
    // so the order would change from one panel to the next.
    const ordered = [...list].sort((one, other) => (one.seriesIndex ?? 0) - (other.seriesIndex ?? 0))
    const lines = ordered.flatMap((item) => {
      const description = item.seriesIndex === undefined ? undefined : series[item.seriesIndex]
      const value = valueAt(item)
      // A series that is only in the tooltip gets no dot: it has nothing on the chart the dot could stand for.
      const marker = !description?.tooltipOnly && typeof item.marker === 'string' ? item.marker : ''
      return description && value !== undefined
        ? [`${marker}${description.name}: ${formatValue(description, value)}`]
        : []
    })
    // Each line is a block of its own, so that one series is shown per line, and
    // the lines are set apart: with the dots before them they would run together.
    const extra =
      typeof position === 'number' && spec.x.pointDetailsByX
        ? (spec.x.pointDetailsByX[position] ?? [])
        : list[0]
          ? (spec.x.pointDetails?.[list[0].dataIndex] ?? [])
          : []
    const heading =
      continuous && typeof position === 'number' && spec.x.unit
        ? `${spec.x.label}: ${formatX(spec.x, position)}`
        : `${spec.x.label}: ${position}`
    return [
      `<div ${LINE_STYLE}>${heading}</div>`,
      ...lines.map((line) => `<div ${LINE_STYLE}>${line}</div>`),
      ...extra.map(formatDetail),
    ].join('')
  }
}

/** Tooltip for a single scatter point: optional point label, x value, and y value. */
function scatterTooltipOf(spec: ChartSpec, series: Series[]): (item: TooltipItem | TooltipItem[]) => string {
  return (raw) => {
    const item = Array.isArray(raw) ? raw[0] : raw
    if (!item) return ''
    const description = item.seriesIndex === undefined ? undefined : series[item.seriesIndex]
    const value = valueAt(item)
    if (!description || value === undefined) return ''
    const xValue = Array.isArray(item.value) ? item.value[0] : ''
    const label = description.labels?.[item.dataIndex]
    const extra = description.details?.[item.dataIndex] ?? []
    const marker = typeof item.marker === 'string' ? item.marker : ''
    const rows: string[] = []
    if (label) rows.push(`<div ${LINE_STYLE}><strong>${label}</strong></div>`)
    rows.push(`<div ${LINE_STYLE}>${spec.x.label}: ${formatX(spec.x, xValue)}</div>`)
    rows.push(`<div ${LINE_STYLE}>${marker}${description.name}: ${formatValue(description, value)}</div>`)
    for (const line of extra) rows.push(`<div ${LINE_STYLE}>${line}</div>`)
    return rows.join('')
  }
}

/** How far apart two lines of the tooltip are, as a multiple of the text height. */
const TOOLTIP_LINE_HEIGHT = 2
const LINE_STYLE = `style="line-height: ${TOOLTIP_LINE_HEIGHT}"`
const CODE_PILL_STYLE =
  'display:inline-block;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;line-height:1.4;padding:1px 6px;border-radius:4px;background:rgba(128,128,128,0.16);border:1px solid rgba(128,128,128,0.28)'

function formatDetail(detail: TooltipDetail): string {
  if (typeof detail === 'string') return `<div ${LINE_STYLE}>${detail}</div>`
  const valueRows: string[] = []
  if (detail.code) valueRows.push(`<code style="${CODE_PILL_STYLE}">${detail.code}</code>`)
  for (const line of detail.lines ?? []) valueRows.push(`<span style="line-height:1.6">${line}</span>`)
  return (
    `<div style="display:flex;align-items:flex-start;gap:6px;margin-top:4px">` +
    `<span style="line-height:1.5;white-space:nowrap">${detail.label}</span>` +
    `<div style="display:flex;flex-direction:column;align-items:flex-start;gap:2px">${valueRows.join('')}</div>` +
    `</div>`
  )
}

/** The panel a series is drawn in: its x axis and the y axis that scales it. */
interface Placement {
  xAxisIndex: number
  yAxisIndex: number
}

/**
 * The points of a series as ECharts takes them. A series on a continuous x axis
 * gives each point as [position, value]; on a named one the values alone, in the
 * order of the names.
 */
function pointsOf(series: Series, continuous: boolean): Pick<LineSeriesOption, 'data' | 'encode'> {
  return continuous
    ? { data: series.points.map((point) => [point[0], point[1]]), encode: { x: 0, y: 1 } }
    : { data: series.points.map((point) => point[1]) }
}

/** What every series of a chart says: its name, its points, and the axes it is scaled against. */
function commonOf(description: Series, continuous: boolean, placement: Placement) {
  return { name: description.name, ...pointsOf(description, continuous), ...placement }
}

function drawn(
  description: Series,
  continuous: boolean,
  placement: Placement,
  theme: ChartTheme,
): LineSeriesOption | BarSeriesOption | ScatterSeriesOption {
  const explicitColor = description.themeColors?.[theme === 'dark' ? 'dark' : 'light']
  const common = {
    ...commonOf(description, continuous, placement),
    ...(explicitColor ? { itemStyle: { color: explicitColor } } : {}),
  }
  if (description.kind === 'bar')
    return {
      type: 'bar',
      barMaxWidth: 28,
      ...(description.stack ? { stack: description.stack } : {}),
      ...common,
    }
  if (description.kind === 'scatter') return { type: 'scatter', symbolSize: 7, ...common }
  const lineStyle =
    description.dashed || description.reference
      ? {
          type: description.dashed ? ('dashed' as const) : ('solid' as const),
          width: description.reference ? 1.8 : 2,
          ...(explicitColor ? { color: explicitColor } : {}),
        }
      : undefined
  return {
    type: 'line',
    ...common,
    ...(description.stack ? { stack: description.stack } : {}),
    // Measured points are joined by straight lines: a smoothed one would leave the values.
    smooth: false,
    // A missing value leaves a gap in the line.
    connectNulls: false,
    ...(description.step ? { step: description.step } : {}),
    ...(description.reference ? { silent: true, symbol: 'none', z: 4 } : {}),
    ...(lineStyle ? { lineStyle } : {}),
    showSymbol: description.reference ? false : description.markers !== false,
    // The fill under an area is light, so that the grid lines stay visible through it.
    ...(description.kind === 'area' ? { areaStyle: { opacity: 0.15 } } : {}),
  }
}

/** A series that is only in the tooltip: a line of no width and no symbols, so nothing of it reaches the chart. */
function tooltipOnly(description: Series, continuous: boolean, placement: Placement): LineSeriesOption {
  return {
    type: 'line',
    ...commonOf(description, continuous, placement),
    showSymbol: false,
    // ECharts draws a symbol of its own on a line it highlights under the guide line,
    // symbols shown or not; with no symbol type at all there is nothing to draw.
    symbol: 'none',
    lineStyle: { width: 0, opacity: 0 },
  }
}

/** Where an axis starts and ends. An axis that says neither starts at zero. */
interface Scale {
  min?: number
  max?: number
  /** Start at the smallest value instead of zero. */
  scale?: boolean
}

/** How the left axis of a panel starts and ends. */
function leftScale(panel: Panel): Scale {
  if (panel.range) return { min: panel.range[0], max: panel.range[1] }
  return panel.fromZero ? { min: 0 } : { scale: true }
}

export function toECharts(spec: ChartSpec, height: number, theme: ChartTheme): EChartsOption {
  const panels = spec.panels
  const continuous = !spec.x.ticks || spec.x.ticks.every((tick) => typeof tick === 'number')
  const scatterOnly = panels.every((panel) =>
    panel.series.every(
      (description) => description.tooltipOnly || description.reference || description.kind === 'scatter',
    ),
  )
  const last = panels.length - 1

  const grid: GridComponentOption[] = []
  const xAxis: XAXisComponentOption[] = []
  const yAxis: YAXisComponentOption[] = []
  // Track visible y-axes so 2D box zoom excludes hidden tooltip-only axes.
  const visibleYAxes: number[] = []
  const series: Array<LineSeriesOption | BarSeriesOption | ScatterSeriesOption> = []
  // The series in the order ECharts numbers them; the tooltip looks them up by that number.
  const numbered: Series[] = []
  const legend: string[] = []
  const legendSelected: Record<string, boolean> = {}

  const weights = panels.map((panel) => panel.weight ?? 1)
  const totalWeight = weights.reduce((sum, weight) => sum + weight, 0)
  const usable = height - TOP - BOTTOM - PANEL_GAP * last
  // Every panel leaves the same room on both sides, so one position is at the same
  // height in all of them.
  const right = panels.some((panel) => panel.right) ? RIGHT : RIGHT_WITHOUT_AXIS
  let top = TOP

  panels.forEach((panel, index) => {
    const panelHeight = Math.round((weights[index] / totalWeight) * usable)
    const bottom = index === last
    grid.push({ left: LEFT, right, top, height: panelHeight })
    top += panelHeight + PANEL_GAP

    // Every panel has an x axis over the same positions; they are labelled on the
    // bottom one only, since they all say the same thing.
    const placement = {
      gridIndex: index,
      ...(scatterOnly ? {} : { axisPointer: { type: 'line' as const } }),
      // A panel with bars would have its x axis stretched by half a bar on each side
      // so that the bars at the ends are whole; stretched, the panel would no longer
      // line up with the others.
      containShape: false,
      ...(bottom
        ? { name: spec.x.label, nameLocation: 'middle' as const, nameGap: 26 }
        : { axisLabel: { show: false }, axisTick: { show: false } }),
    }
    if (continuous) {
      const ticks = spec.x.ticks as number[] | undefined
      xAxis.push({
        type: 'value',
        ...placement,
        ...(spec.x.range ? { min: spec.x.range[0], max: spec.x.range[1] } : {}),
        axisLabel: ticks ? { show: bottom, customValues: ticks } : { show: bottom },
        axisTick: ticks ? { show: bottom, customValues: ticks } : { show: bottom },
      })
    } else {
      const hasBars = panel.series.some((description) => description.kind === 'bar' && !description.tooltipOnly)
      xAxis.push({
        type: 'category',
        ...placement,
        data: (spec.x.ticks ?? []).map(String),
        // A bar needs room on both sides of its position; a line ends on its first and last one.
        boundaryGap: hasBars,
      })
    }

    const leftIndex = yAxis.length
    visibleYAxes.push(leftIndex)
    yAxis.push({
      type: 'value',
      gridIndex: index,
      name: panel.left,
      nameLocation: 'middle',
      nameGap: NAME_GAP,
      ...leftScale(panel),
    })
    // A second axis is drawn at the right edge of the panel. Like the left one, it
    // starts at zero when the panel says so.
    let rightIndex: number | undefined
    if (panel.right) {
      rightIndex = yAxis.length
      visibleYAxes.push(rightIndex)
      yAxis.push({
        type: 'value',
        gridIndex: index,
        name: panel.right,
        nameLocation: 'middle',
        nameGap: NAME_GAP,
        position: 'right',
        splitLine: { show: false },
        ...(panel.fromZero ? { min: 0 } : { scale: true }),
      })
    }
    // The series that are only in the tooltip share one axis of their own, which is
    // not shown: they neither stretch the panel's axes nor leave anything on them.
    let tooltipAxis: number | undefined

    let attachedMarkLines = false
    for (const description of panel.series) {
      numbered.push(description)
      if (description.tooltipOnly) {
        if (tooltipAxis === undefined) {
          tooltipAxis = yAxis.length
          yAxis.push({ type: 'value', gridIndex: index, show: false })
        }
        series.push(tooltipOnly(description, continuous, { xAxisIndex: index, yAxisIndex: tooltipAxis }))
        continue
      }
      legend.push(description.name)
      if (description.hidden) legendSelected[description.name] = false
      // A series on the right goes to the panel's second axis when it has one.
      const yAxisIndex = (description.side ?? 'left') === 'right' && rightIndex !== undefined ? rightIndex : leftIndex
      const item = drawn(description, continuous, { xAxisIndex: index, yAxisIndex }, theme)
      if (!attachedMarkLines && continuous && spec.x.markLines?.length) {
        attachedMarkLines = true
        const lineColor = theme === 'dark' ? 'rgba(255,255,255,0.22)' : 'rgba(15,23,42,0.22)'
        const labelColor = theme === 'dark' ? 'rgba(255,255,255,0.65)' : 'rgba(15,23,42,0.62)'
        item.markLine = {
          silent: true,
          symbol: ['none', 'none'],
          animation: false,
          lineStyle: { type: 'dashed', width: 1, color: lineColor },
          label: {
            show: index === 0,
            position: 'insideEndTop',
            fontSize: 10,
            color: labelColor,
            distance: 4,
          },
          data: spec.x.markLines.map((mark) => ({
            xAxis: mark.x,
            ...(mark.label ? { label: { formatter: mark.label } } : { label: { show: false } }),
          })),
        }
      }
      series.push(item)
    }
  })

  return {
    animation: false,
    legend: {
      data: legend,
      ...(Object.keys(legendSelected).length ? { selected: legendSelected } : {}),
      top: 8,
      left: LEFT,
      right: 125,
    },
    toolbox: {
      right: 12,
      top: 4,
      itemSize: 14,
      itemGap: 10,
      feature: {
        dataZoom: {
          xAxisIndex: 'all',
          yAxisIndex: visibleYAxes,
          filterMode: 'none',
          title: { zoom: 'Box zoom', back: 'Undo zoom' },
        },
        restore: { title: 'Reset view' },
        saveAsImage: {
          title: 'Save as PNG',
          backgroundColor: theme === 'dark' ? '#100c2a' : '#ffffff',
          pixelRatio: 2,
        },
      },
    },
    tooltip: scatterOnly
      ? {
          trigger: 'item',
          confine: true,
          extraCssText: 'max-width: 440px; white-space: normal; word-break: break-word;',
          formatter: scatterTooltipOf(spec, numbered),
          ...TOOLTIP[theme],
        }
      : {
          trigger: 'axis',
          confine: true,
          extraCssText: 'max-width: 440px; white-space: normal; word-break: break-word;',
          formatter: tooltipOf(spec, numbered),
          ...TOOLTIP[theme],
        },
    // One guide line and one tooltip over all the stacked panels.
    ...(panels.length > 1 ? { axisPointer: { link: [{ xAxisIndex: 'all' }] } } : {}),
    grid,
    xAxis,
    yAxis,
    series,
  }
}
