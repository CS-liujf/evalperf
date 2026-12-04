import Vditor from 'vditor'
// Whoever renders markdown must also bring vditor's stylesheet, so it lives here
// rather than in a page: a route that renders without visiting that page first
// would otherwise get unstyled output.
import 'vditor/dist/index.css'
import { dark } from '../../state'

type PreviewFn = (element: HTMLElement, markdown: string, options?: Record<string, unknown>) => Promise<void> | void
const preview = (Vditor as unknown as { preview: PreviewFn }).preview

export interface RenderOptions {
  cdn?: string
  theme?: 'light' | 'dark'
}

/** Any further options are forwarded to vditor's `preview` unchanged. */
export type RenderExtras = Record<string, unknown>

/**
 * The options every render of this app passes to vditor's `preview`.
 *
 * vditor fetches a language pack for `lang` (and waits for it before highlighting), a
 * stylesheet for `theme.current` and another for `hljs.style`, so the warm-up must run with
 * exactly these options: with vditor's defaults it would load a different language pack and
 * stylesheets, and the first real render would still have to fetch its own.
 */
function renderOptions(options: RenderOptions & RenderExtras): Record<string, unknown> {
  const { theme, ...rest } = options
  return {
    lang: 'en_US',
    mode: 'light',
    hljs: { lineNumber: false, style: theme === 'dark' ? 'github-dark' : 'github' },
    theme: { current: theme === 'dark' ? 'dark' : 'light' },
    ...rest,
  }
}

/** vditor's runtime assets live under `${cdn}/dist/...` (it appends /dist itself). */
const assetUrl = (cdn: string, path: string) => `${cdn}/dist/${path}`

// Script ids are assigned by vditor's own loader, which skips a script whose id
// already exists in the document. Warm-up must use the very same ids.
const LUTE_SCRIPT_ID = 'vditorLuteScript'

let warmup: Promise<void> | undefined

/**
 * Load vditor's markdown engine ahead of the first render.
 *
 * vditor's JS bundle is imported statically, but the renderer itself (Lute, ~3.7 MB)
 * plus code highlighting and KaTeX are fetched lazily the first time `preview`
 * runs, which is what makes the first open of a markdown view stall. This
 * downloads and executes Lute up front, then drives one real `preview` over a
 * tiny document so vditor initialises highlighting / math through its own code
 * path (correct load order and globals) instead of us shimming it.
 *
 * Safe to call repeatedly and concurrently: the work happens once per page.
 */
export function warmUpVditor(options: RenderOptions = {}): Promise<void> {
  if (warmup) return warmup
  const cdn = options.cdn ?? '/vditor'
  warmup = (async () => {
    if (typeof document === 'undefined') return
    await new Promise<void>((resolve, reject) => {
      if (document.getElementById(LUTE_SCRIPT_ID)) {
        resolve()
        return
      }
      const script = document.createElement('script')
      script.src = assetUrl(cdn, 'js/lute/lute.min.js')
      script.async = true
      script.onload = () => {
        // Set the id only AFTER the script has executed, exactly like vditor's
        // own loader does. vditor treats "id exists" as "engine ready", so
        // marking it earlier would let a concurrent real render skip the wait
        // and call an engine that is not initialised yet.
        script.id = LUTE_SCRIPT_ID
        resolve()
      }
      script.onerror = () => {
        script.remove()
        reject(new Error('Failed to load the markdown engine'))
      }
      document.head.appendChild(script)
    })
    // `preview` returns a promise that settles once the whole chain is done, so
    // awaiting it here also drives highlight.js (core + third languages + style)
    // and KaTeX through vditor's own loader. The sample contains a fenced code
    // block and a formula on purpose: vditor only loads highlight.js when the
    // document has `pre > code`, and KaTeX only when it has math. The options are
    // those of a real render, in the theme the app currently shows.
    const host = document.createElement('div')
    host.style.display = 'none'
    document.body.appendChild(host)
    try {
      await preview(
        host,
        'warmup\n\n```js\nconst ready = true\n```\n\n$$\nx^2\n$$',
        renderOptions({ cdn, theme: dark.value ? 'dark' : 'light' }),
      )
    } finally {
      host.remove()
    }
  })().catch((error) => {
    // A failed warm-up must not break the page: the real render retries lazily.
    warmup = undefined
    console.warn('[vditor] warm-up skipped:', error)
  })
  return warmup
}

// Per-element sequence counters: renders are async (they may wait for the
// engine), so a newer render can settle before an older one. Only the latest
// render for a given element may write to it.
const renderSeq = new WeakMap<HTMLElement, number>()

/**
 * Render markdown into `element`, waiting for the engine if it is still loading.
 *
 * Resolves when the content is in the DOM. Calls for the same element are
 * last-call-wins: an older in-flight render that finishes late is discarded.
 */
export async function renderMarkdown(
  element: HTMLElement,
  markdown: string,
  options: RenderOptions & RenderExtras = {},
): Promise<void> {
  const seq = (renderSeq.get(element) ?? 0) + 1
  renderSeq.set(element, seq)
  await warmUpVditor(options)
  if (renderSeq.get(element) !== seq) return
  // Render into a detached element, and only move it into place once it has
  // finished and is still the latest request. vditor keeps appending to its
  // target while its promise is pending (highlighting, math), so rendering
  // straight into the live element would let an older, slower render overwrite
  // a newer one. A superseded render never touches the live element at all.
  const staged = document.createElement('div')
  await preview(staged, markdown, renderOptions(options))
  if (renderSeq.get(element) !== seq) return
  element.replaceChildren(staged)
}

// Start immediately when this module is evaluated. Pages import this module
// statically, so the engine begins loading as soon as the page's own code does,
// rather than waiting for a mounted hook. Using the module's default CDN keeps
// this independent of page code; pages may still call warmUpVditor() and will
// just join this same promise.
void warmUpVditor()
