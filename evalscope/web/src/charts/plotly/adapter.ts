/**
 * Turns a chart description into what plotly.js draws: the traces and the layout.
 *
 * Everything plotly-specific about the app's charts lives here: axis names, panel
 * domains, grid colors, margins, tooltip text. Nothing outside this folder needs to
 * know them.
 */
import type { Data, Layout } from 'plotly.js'
import type { ChartSpec, Series } from '../spec'

/** The surface the chart is drawn on, decided by the app's color mode. */
export type ChartTheme = 'light' | 'dark'

const GRID = { light: 'rgba(0, 0, 0, 0.08)', dark: 'rgba(255, 255, 255, 0.12)' } as const
/** Space between two stacked panels, as a share of the chart's height. */
const PANEL_GAP = 0.08

/** The same color with an alpha, for filling an area under a line. */
function withAlpha(color: string, alpha: number): string {
  const value = Number.parseInt(color.slice(1), 16)
  return `rgba(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255}, ${alpha})`
}

/**
 * How one value of a series is written in a tooltip, as a plotly format: thousands
 * separated, the given number of decimals, then the unit.
 */
function valueFormat(series: Series): string {
  const digits = series.decimals ?? 2
  // A percent sign follows the number directly; any other unit follows after a space.
  // The sign is written once: plotly's format strings take "%%" as an escaped percent, but
  // the unified tooltip does not unescape it and shows both.
  const unit = series.unit === '%' ? '%' : series.unit ? ` ${series.unit}` : ''
  return `%{y:,.${digits}f}${unit}`
}

/** One line of a tooltip: the name of the series, then its value at the pointed position. */
function tooltip(series: Series): string {
  return `${valueFormat(series)}<extra>${series.name}</extra>`
}

function traceOf(series: Series, yaxis: string, theme: ChartTheme): Data {
  const color = series.themeColors?.[theme] ?? series.color
  const common = {
    x: series.points.map((point) => point[0]),
    y: series.points.map((point) => point[1]),
    name: series.name,
    xaxis: 'x',
    yaxis,
    hovertemplate: tooltip(series),
    ...(series.hidden ? { visible: 'legendonly' as const } : {}),
  }
  if (series.kind === 'bar') return { ...common, type: 'bar', marker: { color } } as Data
  if (series.kind === 'scatter')
    return { ...common, type: 'scatter', mode: 'markers', marker: { color, size: 6 } } as Data
  return {
    ...common,
    type: 'scatter',
    mode: series.markers === false ? 'lines' : 'lines+markers',
    line: { color, width: 1.5 },
    marker: { size: 4 },
    ...(series.kind === 'area' ? { fill: 'tozeroy', fillcolor: withAlpha(color, 0.12) } : {}),
  } as Data
}

/**
 * A series that is only in the tooltip: it is drawn with a line of no width, so nothing
 * of it reaches the chart, and it is kept out of the legend.
 */
function tooltipTraceOf(series: Series, yaxis: string): Data {
  return {
    type: 'scatter',
    mode: 'lines',
    x: series.points.map((point) => point[0]),
    y: series.points.map((point) => point[1]),
    name: series.name,
    xaxis: 'x',
    yaxis,
    hovertemplate: tooltip(series),
    line: { color: series.color, width: 0 },
    showlegend: false,
  } as Data
}

export interface PlotlyFigure {
  data: Data[]
  layout: Partial<Layout>
}

export function toPlotly(spec: ChartSpec, theme: ChartTheme): PlotlyFigure {
  const grid = { gridcolor: GRID[theme], zerolinecolor: GRID[theme] }
  const continuous = !spec.x.ticks || spec.x.ticks.every((tick) => typeof tick === 'number')
  const panels = spec.panels
  // plotly names the axis of the first panel "y" and numbers the others.
  const suffix = (panel: number) => (panel === 0 ? '' : String(panel + 1))
  const last = panels.length - 1

  const data: Data[] = []
  // One tooltip for everything at the pointed position, and a guide line through it.
  const stackedBars = panels.some((panel) => panel.series.some((s) => s.kind === 'bar' && s.stack))
  const layout: Record<string, unknown> = {
    hovermode: 'x unified',
    showlegend: true,
    bargap: 0.2,
    ...(stackedBars ? { barmode: 'stack' } : {}),
  }

  const weights = panels.map((panel) => panel.weight ?? 1)
  const totalWeight = weights.reduce((sum, weight) => sum + weight, 0)
  const usable = 1 - PANEL_GAP * last

  // Stacked panels are drawn over the one x axis; what separates them is the vertical
  // span each panel's y axis is limited to. Several x axes that merely follow each other
  // would not do: the guide line and the hover would stay in the panel under the mouse.
  // To plotly the panels are still separate subplots, so the hover has to be extended
  // to them on purpose. By default it takes in the panel under the mouse and the
  // subplots overlaid on it; with "axis" it also takes in the stacked ones that share
  // the x axis, and its one box lists the series of every panel.
  if (panels.length > 1) layout.hoversubplots = 'axis'
  // Every axis beyond those of the panels gets the next free number as it is needed.
  let nextAxis = panels.length + 1
  let top = 1
  panels.forEach((panel, index) => {
    const name = suffix(index)
    const height = (weights[index] / totalWeight) * usable
    // Rounded, so that 0.58 does not come out as 0.5800000000000001.
    const domain: [number, number] = [Number((top - height).toFixed(4)), Number(top.toFixed(4))]
    top -= height + PANEL_GAP
    // A second axis of a panel is drawn at its right edge. Traces refer to an axis by
    // "y2"; its settings live in the layout under "yaxis2".
    let rightAxis: string | undefined
    if (panel.right) {
      rightAxis = `y${nextAxis}`
      layout[`yaxis${nextAxis++}`] = {
        domain,
        anchor: 'x',
        overlaying: `y${name}`,
        side: 'right',
        title: panel.right,
        showgrid: false,
      }
    }
    // The series that are only in the tooltip share one axis of their own, which is not
    // shown: they neither stretch the panel's axis nor leave anything on it.
    let tooltipAxis: string | undefined

    for (const series of panel.series) {
      if (series.tooltipOnly) {
        if (!tooltipAxis) {
          tooltipAxis = `y${nextAxis}`
          layout[`yaxis${nextAxis++}`] = {
            domain,
            anchor: 'x',
            overlaying: `y${name}`,
            side: 'right',
            visible: false,
            showgrid: false,
          }
        }
        data.push(tooltipTraceOf(series, tooltipAxis))
        continue
      }
      // A series on the right goes to the panel's second axis when it has one.
      const side = (series.side ?? 'left') === 'right' ? rightAxis : undefined
      data.push(traceOf(series, side ?? `y${name}`, theme))
    }
    layout[`yaxis${name}`] = {
      domain,
      anchor: 'x',
      title: panel.left,
      ...(panel.fromZero ? { rangemode: 'tozero' } : {}),
      ...(panel.range ? { range: panel.range } : {}),
      ...grid,
    }
  })

  // The x axis sits under the bottom panel; that is where its ticks and its title go.
  // Its title also heads the tooltip, followed by the position: "Request Index: 20".
  layout.xaxis = {
    domain: [0, 1],
    anchor: `y${suffix(last)}`,
    title: spec.x.label,
    unifiedhovertitle: { text: `${spec.x.label}: %{x}` },
    ...(continuous
      ? { ...(spec.x.ticks ? { tickvals: spec.x.ticks } : {}), ...(spec.x.range ? { range: spec.x.range } : {}) }
      : { type: 'category', categoryorder: 'array', categoryarray: spec.x.ticks }),
    ...grid,
  }

  // Room for the axis titles and tick labels at the right edge, where a second axis is drawn.
  const rightmost = panels[0].right ? 64 : 24
  layout.margin = { l: 55, r: rightmost, t: 32, b: 50 }
  return { data, layout: layout as Partial<Layout> }
}
