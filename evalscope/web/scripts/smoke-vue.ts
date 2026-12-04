import { chromium } from '@playwright/test'

const browser = await chromium.launch({
  executablePath: '/snap/bin/chromium',
  headless: true,
  args: ['--no-sandbox', '--enable-webgl', '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } })
const errors: string[] = []
page.on('pageerror', (e) => errors.push(e.message))
await page.goto(
  'http://127.0.0.1:9001/performance?root_path=%2FLocalRun%2Fjiufei.liu%2Fworkspace%2Fevalscope_bench%2Foutputs',
)
await page.getByRole('button', { name: '查看', exact: true }).first().waitFor()
await page.screenshot({ path: '/tmp/evalscope-vue-performance.png', fullPage: true })
await page.goto(
  'http://127.0.0.1:9001/perf-report?path=20261119_140626%2Fdeepseek-v2-lite-chat&root_path=%2FLocalRun%2Fjiufei.liu%2Fworkspace%2Fevalscope_bench%2Foutputs',
)
await page.locator('.js-plotly-plot').first().waitFor({ timeout: 60000 })
await page.waitForFunction(() => document.querySelectorAll('.js-plotly-plot').length >= 6, { timeout: 60000 })
await page.screenshot({ path: '/tmp/evalscope-vue-detail.png', fullPage: true })
console.log(
  'plots',
  await page.locator('.js-plotly-plot').count(),
  'iframes',
  await page.locator('iframe').count(),
  'errors',
  errors,
)
console.log('alerts', await page.locator('.n-alert').allTextContents())
await browser.close()
if (errors.length) process.exitCode = 1
