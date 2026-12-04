import { createReadStream, existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import path from 'node:path'
import type { Plugin } from 'vite'

/**
 * Localize vditor's runtime assets (lute engine, highlight.js, katex, icons,
 * content themes): served straight from node_modules in dev and emitted into
 * the build output at build time. A vditor upgrade stays in sync for free.
 * Heavy optional engines (mermaid, graphviz, echarts, mathjax, ...) are not
 * served — benchmark docs do not use them. The page opts in via cdn: '/vditor'.
 */
function localizeVditor(): Plugin {
  const dist = path.resolve(__dirname, '..', 'node_modules/vditor/dist')
  const allowed = /^\/(css|images|js\/(icons|i18n|lute|highlight\.js|katex))\/[\w./-]+$/
  function real(urlPath: string): string | null {
    // vditor builds runtime URLs as `${cdn}/dist/...` (its default CDN value has
    // no /dist suffix and appends it), so strip that segment before mapping.
    const normalized = urlPath.replace(/^\/dist(?=\/)/, '')
    if (!allowed.test(normalized)) return null
    const file = path.join(dist, normalized)
    if (!file.startsWith(dist) || !existsSync(file) || !statSync(file).isFile()) return null
    return file
  }
  function* walk(dir: string, base = ''): Generator<{ name: string; file: string }> {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const rel = base ? `${base}/${entry.name}` : entry.name
      if (entry.isDirectory()) yield* walk(path.join(dir, entry.name), rel)
      else yield { name: `vditor/dist/${rel}`, file: path.join(dir, entry.name) }
    }
  }
  return {
    name: 'localize-vditor',
    configureServer(server) {
      // Vite only auto-restarts on vite.config.ts changes, not on files the
      // config imports — watch ourselves and restart when this file changes.
      server.watcher.add(__filename)
      server.watcher.on('change', (file) => {
        if (file === __filename) {
          server.config.logger.info('  [localize-vditor] plugin source changed, restarting dev server...', {
            timestamp: true,
          })
          void server.restart()
        }
      })
      server.middlewares.use('/vditor', (req, res, next) => {
        const file = real((req.url ?? '').split('?')[0])
        if (!file) return next()
        createReadStream(file).pipe(res)
      })
    },
    generateBundle() {
      for (const dir of ['css', 'images', 'js/icons', 'js/i18n', 'js/lute', 'js/highlight.js', 'js/katex']) {
        const abs = path.join(dist, dir)
        if (!existsSync(abs)) continue
        for (const { name, file } of walk(abs, dir))
          this.emitFile({ type: 'asset', fileName: name, source: readFileSync(file) })
      }
    },
  }
}

export { localizeVditor }
