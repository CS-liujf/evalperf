import type { PerfReproMaterializeResponse, PerfRequestReproResponse } from '../../api/generated/contracts'

export type ReproLevel = 'l0' | 'l1' | 'l2'

export interface PendingReproHandoff extends PerfReproMaterializeResponse {
  /** Human-readable origin label shown in the Tasks page banner. */
  sourceLabel?: string
  /** Originating report path / run dir for provenance in the task description. */
  reportPath?: string
  reportRun?: string
}

const PENDING_REPRO_KEY = 'veval-pending-repro-v1'
export const MAX_VDITOR_REPRO_CHARS = 250_000
export const MAX_RAW_REPRO_PREVIEW_CHARS = 220_000

export function storePendingRepro(payload: PendingReproHandoff): void {
  try {
    sessionStorage.setItem(PENDING_REPRO_KEY, JSON.stringify(payload))
  } catch {
    // Ignore storage errors if sessionStorage is unavailable.
  }
}

export function consumePendingRepro(): PendingReproHandoff | null {
  try {
    const raw = sessionStorage.getItem(PENDING_REPRO_KEY)
    if (!raw) return null
    sessionStorage.removeItem(PENDING_REPRO_KEY)
    const parsed = JSON.parse(raw) as unknown
    if (!parsed || typeof parsed !== 'object') return null
    const obj = parsed as Partial<PendingReproHandoff>
    if (typeof obj.file_path !== 'string' || typeof obj.line_count !== 'number') return null
    return obj as PendingReproHandoff
  } catch {
    return null
  }
}

export async function materializeRequestRepro(params: {
  rootPath: string
  path: string
  run: string
  rowId: number
  level: ReproLevel
  stripModel?: boolean
}): Promise<PerfReproMaterializeResponse> {
  const response = await fetch('/api/v1/perf/request-repro/materialize', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      root_path: params.rootPath,
      path: params.path,
      run: params.run,
      row_id: params.rowId,
      level: params.level,
      strip_model: params.stripModel ?? true,
    }),
  })
  const body = await response.json().catch(() => ({ error: `HTTP ${response.status}` }))
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`)
  return body as PerfReproMaterializeResponse
}

export async function uploadReproJsonl(params: {
  file: File
  rootPath: string
  stripModel?: boolean
}): Promise<PerfReproMaterializeResponse> {
  const form = new FormData()
  form.append('file', params.file)
  form.append('root_path', params.rootPath)
  form.append('strip_model', (params.stripModel ?? true) ? 'true' : 'false')
  const response = await fetch('/api/v1/perf/repro/upload', {
    method: 'POST',
    body: form,
  })
  const body = await response.json().catch(() => ({ error: `HTTP ${response.status}` }))
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`)
  return body as PerfReproMaterializeResponse
}

export function formatReproSummary(repro: PerfRequestReproResponse | undefined | null): string {
  if (!repro) return ''
  const lineCount = repro.line_count ?? (repro.jsonl ? repro.jsonl.split('\n').length : 1)
  const warmupCount = repro.warmup_count ?? (repro.has_warmup ? Math.max(0, lineCount - 1) : 0)
  const level = repro.level ?? 'l0'
  if (level === 'l2') {
    if (warmupCount > 0) {
      const seeded = repro.seeded_reply_count ?? 0
      return `L2 · ${lineCount} lines (${warmupCount} prior turns + ${seeded} recorded M_i max_tokens=1 + 1 target, ${repro.target_message_count ?? 0} msgs)`
    }
    return `L2 · 1 line (Turn 1 target, ${repro.target_message_count ?? 0} msgs)`
  }
  if (level === 'l1') {
    if (warmupCount > 0) {
      return `L1 · ${lineCount} lines (${warmupCount} prior turns max_tokens=1 + 1 target, ${repro.target_message_count ?? 0} msgs)`
    }
    return `L1 · 1 line (Turn 1 target, ${repro.target_message_count ?? 0} msgs)`
  }
  if (repro.has_warmup) {
    return `L0 · 2 lines (Line 1 warmup max_tokens=1, ${repro.warmup_message_count ?? 0} msgs · Line 2 target, ${repro.target_message_count ?? 0} msgs)`
  }
  return `L0 · 1 line (Target, ${repro.target_message_count ?? 0} msgs, no prior prefix)`
}

export function previewReproText(jsonl: string): { text: string; truncated: boolean } {
  if (jsonl.length <= MAX_RAW_REPRO_PREVIEW_CHARS) {
    return { text: jsonl, truncated: false }
  }
  const head = jsonl.slice(0, MAX_RAW_REPRO_PREVIEW_CHARS)
  const totalMb = (jsonl.length / (1024 * 1024)).toFixed(2)
  return {
    text: `${head}\n\n… [Preview truncated: ${totalMb} MB total — use "Download JSONL" or "Reproduce in Tasks" for the full file]`,
    truncated: true,
  }
}
