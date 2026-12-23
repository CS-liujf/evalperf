/**
 * What a chart shows, said without mentioning any plotting library.
 *
 * Data is turned into these descriptions (`domain/perf`), a plotting library turns a
 * description into a drawing (`charts/echarts`), and `ChartCard.vue` shows it. Another
 * library only needs its own folder next to `charts/echarts` and to be selected in
 * `charts/view.ts`.
 */

/** Structured tooltip row: a left label with a stacked value column (optional inline code badge + follow-up lines). */
export interface StructuredTooltipDetail {
  label: string
  code?: string
  lines?: string[]
}

export type TooltipDetail = string | StructuredTooltipDetail

/** How the values of one series are drawn. */
export type SeriesKind = 'line' | 'bar' | 'area' | 'scatter'

/** The axis of a panel that scales a series. */
export type AxisSide = 'left' | 'right'

export interface Series {
  name: string
  /** Each point is its position on the x axis and its value; a null value leaves a gap. */
  points: Array<[number | string, number | null]>
  kind: SeriesKind
  color: string
  /** Optional per-mode color override; when set, replaces the chart library's default theme palette. */
  themeColors?: { light: string; dark: string }
  /** Markers at the points of a line or an area. */
  markers?: boolean
  /** Step-line interpolation mode (for line/area series such as concurrency over time). */
  step?: 'start' | 'middle' | 'end'
  /** Stack group name; series sharing a stack name accumulate on top of each other. */
  stack?: string
  /** Optional per-point labels (parallel to points), shown in item tooltips such as scatter plots. */
  labels?: string[]
  /** Optional per-point extra lines (parallel to points), shown below the value in item tooltips. */
  details?: string[][]
  /** Start hidden in the legend (clickable to show); ignored for tooltipOnly series. */
  hidden?: boolean
  /** Draw a line series with a dashed stroke. */
  dashed?: boolean
  /** Non-interactive reference/trend line (no markers, silent hover, keeps scatter item tooltips). */
  reference?: boolean
  /** The axis of the panel the series is scaled against; the left one when omitted. */
  side?: AxisSide
  /** What the values are measured in, e.g. 'ms'; shown next to a value in a tooltip. */
  unit?: string
  /** Digits after the decimal point when a value is shown to the user; 2 when omitted. */
  decimals?: number
  /**
   * The series is neither drawn nor listed in the legend: it only adds its value at the
   * pointed position to the tooltip. For a measure that belongs with the others there
   * but does not need a line of its own.
   */
  tooltipOnly?: boolean
}

export interface Panel {
  /** Title of the left axis. */
  left: string
  /** Title of a second axis, drawn at the right edge of the panel. */
  right?: string
  /** Both axes start at zero. */
  fromZero?: boolean
  /** Fixed range of the left axis. */
  range?: [number, number]
  /** Share of the chart's height, next to those of the other panels; 1 when omitted. */
  weight?: number
  series: Series[]
}

export interface ChartSpec {
  x: {
    label: string
    /**
     * The positions that get a tick. Numbers make a continuous axis; names make one
     * with a tick for each name. Omit for a continuous numeric axis with automatic ticks.
     */
    ticks?: Array<number | string>
    /** First and last position shown, on a continuous axis. */
    range?: [number, number]
    /** What the x values are measured in, e.g. 'tokens'; shown in item tooltips. */
    unit?: string
    /** Digits after the decimal point for numeric x values in item tooltips; 0 when omitted. */
    decimals?: number
    /** Optional per-index extra lines appended to axis tooltips (parallel to x positions). */
    pointDetails?: Array<TooltipDetail[] | undefined>
    /** Optional per-x-value extra lines appended to axis tooltips (safe when series insert null breaks). */
    pointDetailsByX?: Record<number, TooltipDetail[] | undefined>
    /** Optional vertical dashed boundary lines on a continuous x axis (e.g. trace boundaries). */
    markLines?: Array<{ x: number; label?: string }>
  }
  /**
   * One panel is a single chart. Several are stacked above each other over the same x
   * axis: one position on it stands for the same thing in every panel, so a guide line
   * and a tooltip cover all of them at once.
   */
  panels: Panel[]
}

/** One chart card on a page: its title, what it shows, or why it shows nothing. */
export interface ChartDef {
  id: string
  title: string
  /** Absent while the data is not there yet. */
  spec?: ChartSpec
  /** Shown in place of the chart when there is nothing to draw. */
  note?: string
  /** The card takes the whole row instead of sharing it with another card. */
  wide?: boolean
  /** Optional chart height override in pixels (defaults to ChartCard's 335 / 560 px). */
  height?: number
  /** Optional Markdown guide shown in a help modal on the chart card header. */
  helpMarkdown?: string
}

/** Colors follow the metric they belong to, so a metric keeps its color in every chart. */
export const CHART_COLORS = {
  latency: '#63b3ed',
  purple: '#a78bfa',
  green: '#34d399',
  yellow: '#fbbf24',
  red: '#f87171',
} as const
