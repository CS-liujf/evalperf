import { onBeforeUnmount, type Ref, ref, watch } from 'vue'

/**
 * Shared bounded LRU cache for read-only report API queries.
 * JavaScript Map preserves insertion order; reads refresh recency by re-inserting.
 */
const DEFAULT_MAX_CACHE_ENTRIES = 160
const sharedCache = new Map<string, unknown>()

function cacheGet<T>(key: string): { hit: true; value: T } | { hit: false } {
  if (!sharedCache.has(key)) return { hit: false }
  const value = sharedCache.get(key) as T
  sharedCache.delete(key)
  sharedCache.set(key, value)
  return { hit: true, value }
}

function cacheSet(key: string, value: unknown): void {
  if (sharedCache.has(key)) sharedCache.delete(key)
  sharedCache.set(key, value)
  while (sharedCache.size > DEFAULT_MAX_CACHE_ENTRIES) {
    const oldest = sharedCache.keys().next().value
    if (oldest === undefined) break
    sharedCache.delete(oldest)
  }
}

/** Evict cached entries matching ``prefix`` (or clear the entire cache when omitted). */
export function invalidateQueryCache(prefix?: string): void {
  if (!prefix) {
    sharedCache.clear()
    return
  }
  for (const key of [...sharedCache.keys()]) {
    if (key.startsWith(prefix)) sharedCache.delete(key)
  }
}

/** Build a collision-free cache key from an endpoint path and its query params. */
export function buildQueryKey(endpoint: string, params: Record<string, unknown>): string {
  const parts = Object.entries(params)
    .filter(([, value]) => value !== undefined && value !== null && value !== '')
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([k, v]) => `${k}=${String(v)}`)
  return `${endpoint}?${parts.join('&')}`
}

function abortableSleep(ms: number, signal: AbortSignal): Promise<void> {
  if (ms <= 0 || signal.aborted) return Promise.resolve()
  return new Promise((resolve) => {
    const onAbort = () => {
      window.clearTimeout(timer)
      resolve()
    }
    const timer = window.setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

export interface UseCachedQueryOptions {
  /** Enable cross-component LRU caching (default: true). */
  cache?: boolean
  /** Keep the previous ``data`` while fetching an uncached key (default: false). */
  keepPreviousData?: boolean
  /** Delay (ms) before ``loading`` flips true, preventing skeleton flashes on fast calls (default: 120). */
  loadingDelay?: number
  /** Minimum duration (ms) ``loading`` stays true once shown (default: 260). */
  loadingKeep?: number
  /** Automatically execute whenever ``key`` changes (default: true). */
  immediate?: boolean
  /** Poll interval (ms) scheduled after each request settles; 0 or omitted disables polling. */
  pollingInterval?: number | (() => number)
  /** Continue polling while the browser tab is hidden (default: false). */
  pollingWhenHidden?: boolean
}

export interface UseCachedQueryResult<T> {
  data: Ref<T | undefined>
  error: Ref<string>
  /** Debounced & kept loading indicator for skeletons / spinners. */
  loading: Ref<boolean>
  /** Raw in-flight state (true immediately during any network fetch). */
  fetching: Ref<boolean>
  /** Execute (or re-execute) for the current key; pass ``force = true`` to bypass cache. */
  execute: (force?: boolean) => Promise<T | undefined>
  /** Bypass cache and re-fetch the current key. */
  refresh: () => Promise<T | undefined>
  /** Cancel any in-flight request, stop pending poll timers, and reset local state. */
  reset: () => void
  /** Temporarily pause scheduled polling until ``resumePolling()`` is called. */
  pausePolling: () => void
  /** Resume scheduled polling when ``pollingInterval`` is configured. */
  resumePolling: () => void
}

/**
 * Reactive cached query composable with AbortSignal cancellation, bounded LRU
 * cross-component cache, and anti-flicker ``loadingDelay`` / ``loadingKeep``.
 *
 * When ``key()`` returns ``null`` or ``undefined``, no request is issued and
 * state resets cleanly.
 */
export function useCachedQuery<T>(
  key: () => string | null | undefined,
  fetcher: (signal: AbortSignal) => Promise<T>,
  options: UseCachedQueryOptions = {},
): UseCachedQueryResult<T> {
  const useCache = options.cache ?? true
  const keepPreviousData = options.keepPreviousData ?? false
  const loadingDelay = options.loadingDelay ?? 120
  const loadingKeep = options.loadingKeep ?? 260
  const immediate = options.immediate ?? true
  const pollingWhenHidden = options.pollingWhenHidden ?? false

  const data = ref<T | undefined>(undefined) as Ref<T | undefined>
  const error = ref('')
  const loading = ref(false)
  const fetching = ref(false)

  let controller: AbortController | undefined
  let delayTimer: number | undefined
  let pollTimer: number | undefined
  let loadingShownAt = 0
  let unmounted = false
  let pollingPaused = false

  function resolvePollingInterval(): number {
    const raw =
      typeof options.pollingInterval === 'function' ? options.pollingInterval() : (options.pollingInterval ?? 0)
    return Number.isFinite(raw) && raw > 0 ? raw : 0
  }

  function clearDelayTimer(): void {
    if (delayTimer !== undefined) {
      window.clearTimeout(delayTimer)
      delayTimer = undefined
    }
  }

  function clearPollTimer(): void {
    if (pollTimer !== undefined) {
      window.clearTimeout(pollTimer)
      pollTimer = undefined
    }
  }

  function scheduleNextPoll(): void {
    clearPollTimer()
    if (unmounted || pollingPaused || !key()) return
    const interval = resolvePollingInterval()
    if (interval <= 0) return
    if (!pollingWhenHidden && typeof document !== 'undefined' && document.hidden) return
    pollTimer = window.setTimeout(() => {
      pollTimer = undefined
      if (!unmounted && !pollingPaused && key()) {
        void execute(true)
      }
    }, interval)
  }

  function pausePolling(): void {
    pollingPaused = true
    clearPollTimer()
  }

  function resumePolling(): void {
    pollingPaused = false
    scheduleNextPoll()
  }

  function reset(): void {
    controller?.abort()
    controller = undefined
    clearDelayTimer()
    clearPollTimer()
    loadingShownAt = 0
    data.value = undefined
    error.value = ''
    loading.value = false
    fetching.value = false
  }

  async function execute(force = false): Promise<T | undefined> {
    controller?.abort()
    clearDelayTimer()
    clearPollTimer()

    const cacheKey = key()
    if (!cacheKey) {
      data.value = undefined
      error.value = ''
      loading.value = false
      fetching.value = false
      loadingShownAt = 0
      return undefined
    }

    if (!force && useCache) {
      const hit = cacheGet<T>(cacheKey)
      if (hit.hit) {
        data.value = hit.value
        error.value = ''
        loading.value = false
        fetching.value = false
        loadingShownAt = 0
        scheduleNextPoll()
        return hit.value
      }
    }

    const current = new AbortController()
    controller = current
    error.value = ''
    fetching.value = true
    if (!keepPreviousData) {
      data.value = undefined
    }

    if (loadingDelay <= 0) {
      loading.value = true
      loadingShownAt = performance.now()
    } else {
      loading.value = false
      loadingShownAt = 0
      delayTimer = window.setTimeout(() => {
        delayTimer = undefined
        if (!current.signal.aborted) {
          loading.value = true
          loadingShownAt = performance.now()
        }
      }, loadingDelay)
    }

    try {
      const result = await fetcher(current.signal)
      if (current.signal.aborted) return undefined
      clearDelayTimer()
      if (useCache) cacheSet(cacheKey, result)
      if (loading.value && loadingKeep > 0) {
        const elapsed = performance.now() - loadingShownAt
        if (elapsed < loadingKeep) {
          await abortableSleep(loadingKeep - elapsed, current.signal)
          if (current.signal.aborted) return undefined
        }
      }
      data.value = result
      loading.value = false
      fetching.value = false
      loadingShownAt = 0
      scheduleNextPoll()
      return result
    } catch (e) {
      if (current.signal.aborted) return undefined
      clearDelayTimer()
      if (loading.value && loadingKeep > 0) {
        const elapsed = performance.now() - loadingShownAt
        if (elapsed < loadingKeep) {
          await abortableSleep(loadingKeep - elapsed, current.signal)
          if (current.signal.aborted) return undefined
        }
      }
      data.value = undefined
      error.value = e instanceof Error ? e.message : String(e)
      loading.value = false
      fetching.value = false
      loadingShownAt = 0
      scheduleNextPoll()
      return undefined
    }
  }

  const handleVisibilityChange = () => {
    if (unmounted || pollingPaused) return
    if (document.hidden) {
      clearPollTimer()
    } else if (key() && resolvePollingInterval() > 0 && !fetching.value) {
      void execute(true)
    }
  }

  if (options.pollingInterval !== undefined && !pollingWhenHidden && typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', handleVisibilityChange)
  }

  if (immediate) {
    watch(
      key,
      () => {
        void execute(false)
      },
      { immediate: true },
    )
  }

  onBeforeUnmount(() => {
    unmounted = true
    controller?.abort()
    clearDelayTimer()
    clearPollTimer()
    if (options.pollingInterval !== undefined && !pollingWhenHidden && typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
  })

  return {
    data,
    error,
    loading,
    fetching,
    execute,
    refresh: () => execute(true),
    reset,
    pausePolling,
    resumePolling,
  }
}
