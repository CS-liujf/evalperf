/**
 * The one place that says which plotting library draws the app's charts.
 *
 * `ChartCard.vue` takes the drawing component from here and nowhere else. To draw
 * with another library, add a folder next to `echarts` that turns a chart description
 * into a drawing, and select it below.
 */
export { default as ChartView } from './echarts/EChartsView.vue'
