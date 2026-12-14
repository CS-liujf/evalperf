/// <reference types="vite/client" />
declare module 'plotly.js-dist-min' {
  import * as Plotly from 'plotly.js'
  export = Plotly
}
// The theme files of ECharts ship no type declarations; importing one only registers
// the theme, so there is nothing to import by name.
declare module 'echarts/theme/*'
// @vicons/ionicons-v5 ships no type declarations; the icons we import are Vue components.
declare module '@vicons/ionicons-v5' {
  import type { Component } from 'vue'
  export const Book: Component
  export const DocumentText: Component
  export const Flask: Component
  export const Speedometer: Component
  export const StatsChart: Component
  export const Sunny: Component
  export const Moon: Component
  export const Pricetags: Component
  export const ArrowUndo: Component
  export const ChevronDown: Component
  export const ChevronUp: Component
  export const HelpCircleOutline: Component
  export const Refresh: Component
  export const ArrowUpOutline: Component
  export const CloseOutline: Component
  export const ListOutline: Component
  export const GitCompareOutline: Component
  export const OpenOutline: Component
  export const SwapHorizontalOutline: Component
}
