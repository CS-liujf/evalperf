import type { PerfDatasetEntry } from '../../api/generated/contracts'

export type TaskKind = 'eval' | 'perf'

/** Numeric controls use strings; an empty string means use the backend default. */
export interface EvalDraft {
  alias: string
  datasets: string
  limit: string
  batchSize: string
  repeats: string
  timeout: string
  stream: boolean
  temperature: string
  topP: string
  maxTokens: string
  topK: string
  reasoningEffort: string
  reasoningTokens: string
  enableThinking: boolean
  datasetArgs: string
  extraConfig: string
  sandboxEnabled: boolean
  sandboxEngine: 'docker' | 'volcengine'
  sandboxUrl: string
  sandboxImage: string
  sandboxPool: string
}

export interface PerfDraft {
  alias: string
  description: string
  parallel: string
  number: string
  rate: string
  maxTokens: string
  minTokens: string
  dataset: string
  datasetPath: string
  datasetArgs: string
  maxPromptLen: string
  minPromptLen: string
  readTimeout: string
  maxConsecutiveTimeouts: string
  tokenizerPath: string
  stream: boolean
  multiTurn: boolean
  minTurns: string
  maxTurns: string
  /** Optional 1-based trace indices ([1, 3, 5] or [[1, 3], [2, 4]]), overriding number when set. */
  conversationIndices: string
  /** Request body fields merged into every request, as JSON text. */
  extraArgs: string
}

/** Return a fresh evaluation form without connection or runtime state. */
export function createEvalDraft(): EvalDraft {
  return {
    alias: '',
    datasets: '',
    limit: '5',
    batchSize: '8',
    repeats: '1',
    timeout: '60',
    stream: false,
    temperature: '',
    topP: '',
    maxTokens: '',
    topK: '',
    reasoningEffort: '',
    reasoningTokens: '',
    enableThinking: false,
    datasetArgs: '',
    extraConfig: '',
    sandboxEnabled: false,
    sandboxEngine: 'docker',
    sandboxUrl: '',
    sandboxImage: '',
    sandboxPool: '',
  }
}

/** Return a fresh performance form; sweeps are paired, not a Cartesian product. */
export function createPerfDraft(): PerfDraft {
  return {
    alias: '',
    description: '',
    parallel: '1',
    number: '10',
    rate: '',
    maxTokens: '512',
    minTokens: '',
    dataset: '',
    datasetPath: '',
    datasetArgs: '',
    maxPromptLen: '',
    minPromptLen: '',
    readTimeout: '300',
    maxConsecutiveTimeouts: '3',
    tokenizerPath: '',
    stream: true,
    multiTurn: false,
    minTurns: '1',
    maxTurns: '',
    conversationIndices: '',
    extraArgs: '',
  }
}

type JsonObject = Record<string, unknown>
const EXTRA_KEYS = ['agent_config', 'judge', 'sandbox', 'generation_config', 'model_args', 'eval_config'] as const

function objectJson(text: string, label: string): JsonObject {
  let value: unknown
  try {
    value = JSON.parse(text)
  } catch {
    throw new Error(`${label} must be valid JSON.`)
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(`${label} must be a JSON object.`)
  return value as JsonObject
}

function extraConfig(text: string): JsonObject {
  if (!text.trim()) return {}
  const parsed = objectJson(text, 'Extra config')
  const result: JsonObject = {}
  for (const key of EXTRA_KEYS) {
    if (!(key in parsed)) continue
    const value = parsed[key]
    const nullable = key === 'agent_config' || key === 'sandbox' || key === 'eval_config'
    if (value === null ? !nullable : typeof value !== 'object' || Array.isArray(value)) {
      throw new Error(`Extra config: ${key} must be an object${nullable ? ' or null' : ''}.`)
    }
    result[key] = value
  }
  return result
}

function numeric(text: string, label: string, min = -Infinity, max = Infinity, integer = false): number | undefined {
  if (!text.trim()) return undefined
  const value = Number(text)
  if (!Number.isFinite(value) || (integer && !Number.isSafeInteger(value)) || value < min || value > max) {
    throw new Error(
      `${label} must be ${integer ? 'an integer' : 'a finite number'}${min !== -Infinity ? ` ≥ ${min}` : ''}${max !== Infinity ? ` and ≤ ${max}` : ''}.`,
    )
  }
  return value
}

function positiveList(text: string, label: string): number[] {
  const parts = text.split(',').map((part) => part.trim())
  if (parts.some((part) => !/^\d+$/.test(part) || !Number.isSafeInteger(Number(part)) || Number(part) < 1)) {
    throw new Error(`${label} must be a comma-separated list of positive integers, without empty entries.`)
  }
  return parts.map(Number)
}

type ConversationSelection = number[] | number[][]

function isPositiveInt(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 1
}

function splitTopLevel(text: string, label: string): string[] {
  const parts: string[] = []
  let depth = 0
  let start = 0
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (ch === '[') {
      depth++
    } else if (ch === ']') {
      depth--
      if (depth < 0) throw new Error(`${label} has an unmatched closing bracket "]".`)
    } else if (ch === ',' && depth === 0) {
      parts.push(text.slice(start, i).trim())
      start = i + 1
    }
  }
  if (depth !== 0) throw new Error(`${label} has an unclosed opening bracket "[".`)
  parts.push(text.slice(start).trim())
  return parts
}

/**
 * Best-effort preview of per-run conversation counts derived from the
 * ``Conversation indices`` field while editing. Returns ``null`` when empty,
 * ``"Auto"`` while an expression is incomplete, or comma-separated counts.
 */
export function deriveConversationCounts(text: string): string | null {
  if (!text.trim()) return null
  try {
    const tokens = splitTopLevel(text, 'Conversation indices')
    if (tokens.some((token) => !token)) return 'Auto'
    const counts = tokens.map((token) => {
      if (token.startsWith('[')) {
        const parsed: unknown = JSON.parse(token)
        if (!Array.isArray(parsed) || parsed.length === 0) return null
        if (parsed.every(isPositiveInt)) return parsed.length
        if (parsed.every((item) => Array.isArray(item) && item.length > 0 && item.every(isPositiveInt))) {
          return (parsed as number[][]).reduce((sum, list) => sum + list.length, 0)
        }
        return null
      }
      if (/^\d+$/.test(token) && Number.isSafeInteger(Number(token)) && Number(token) >= 1) {
        return Number(token)
      }
      return null
    })
    if (counts.some((c) => c === null)) return 'Auto'
    return counts.join(', ')
  } catch {
    return 'Auto'
  }
}

function parseConversationIndices(
  text: string,
  parallel: number[],
): { number: number[]; conversationIndices?: Array<ConversationSelection | null> } {
  const label = 'Conversation indices'
  const tokens = splitTopLevel(text, label)
  if (tokens.some((token) => !token)) {
    throw new Error(`${label} must not contain empty entries.`)
  }
  if (tokens.length !== parallel.length) {
    throw new Error(`Parallelism and ${label.toLowerCase()} lists must have the same length.`)
  }

  const counts: number[] = []
  const selections: Array<ConversationSelection | null> = []
  let hasExplicitSelection = false

  tokens.forEach((token, idx) => {
    const runLabel = `Run #${idx + 1}`
    const p = parallel[idx]
    if (token.startsWith('[')) {
      let parsed: unknown
      try {
        parsed = JSON.parse(token)
      } catch {
        throw new Error(
          `${label} (${runLabel}): invalid bracket syntax "${token}". Use e.g. [1, 3, 5] or [[1, 3], [2, 4]].`,
        )
      }
      if (!Array.isArray(parsed) || parsed.length === 0) {
        throw new Error(`${label} (${runLabel}): trace index array must be non-empty.`)
      }
      if (parsed.every(isPositiveInt)) {
        counts.push(parsed.length)
        selections.push(parsed)
        hasExplicitSelection = true
      } else if (parsed.every((item) => Array.isArray(item))) {
        if (parsed.length !== p) {
          throw new Error(
            `${label} (${runLabel}): nested trace list has ${parsed.length} worker slot(s), which must match Parallel = ${p}.`,
          )
        }
        const workerLists: number[][] = []
        let total = 0
        for (let w = 0; w < parsed.length; w++) {
          const inner = parsed[w] as unknown[]
          if (inner.length === 0 || !inner.every(isPositiveInt)) {
            throw new Error(
              `${label} (${runLabel}, worker ${w}): each nested list must contain 1-based positive integers.`,
            )
          }
          workerLists.push(inner)
          total += inner.length
        }
        counts.push(total)
        selections.push(workerLists)
        hasExplicitSelection = true
      } else {
        throw new Error(
          `${label} (${runLabel}): trace list must contain 1-based positive integers ([1, 3, 5]) or one level of nested worker lists ([[1, 3], [2, 4]]).`,
        )
      }
      return
    }

    if (!/^\d+$/.test(token) || !Number.isSafeInteger(Number(token)) || Number(token) < 1) {
      throw new Error(
        `${label} (${runLabel}) must be a 1-based trace index array ([1, 3, 5] or [[1, 3], [2, 4]]) or a positive integer count.`,
      )
    }
    counts.push(Number(token))
    selections.push(null)
  })

  return hasExplicitSelection ? { number: counts, conversationIndices: selections } : { number: counts }
}

function evalPayload(draft: EvalDraft): JsonObject {
  const datasets = draft.datasets
    .split(',')
    .map((name) => name.trim())
    .filter(Boolean)
  if (!datasets.length) throw new Error('Enter at least one evaluation dataset.')
  const payload: JsonObject = { datasets }
  if (draft.alias.trim()) payload.alias = draft.alias.trim()
  const limit = numeric(draft.limit, 'Dataset limit', Number.MIN_VALUE)
  if (limit !== undefined && limit >= 1 && !Number.isSafeInteger(limit)) {
    throw new Error('Dataset limit must be a positive integer count or a fraction between 0 and 1.')
  }
  if (limit !== undefined) payload.limit = limit
  const batchSize = numeric(draft.batchSize, 'Batch size', 1, Infinity, true)
  const repeats = numeric(draft.repeats, 'Repeats', 1, Infinity, true)
  if (batchSize !== undefined) payload.eval_batch_size = batchSize
  if (repeats !== undefined) payload.repeats = repeats
  const extra = extraConfig(draft.extraConfig)
  if (!('generation_config' in extra)) {
    const generation: JsonObject = { stream: draft.stream }
    for (const [field, key, label, min, max, integer] of [
      ['timeout', 'timeout', 'Timeout', Number.MIN_VALUE, Infinity, false],
      ['temperature', 'temperature', 'Temperature', 0, 2, false],
      ['topP', 'top_p', 'Top P', 0, 1, false],
      ['maxTokens', 'max_tokens', 'Max tokens', 1, Infinity, true],
      ['topK', 'top_k', 'Top K', -Infinity, Infinity, true],
      ['reasoningTokens', 'reasoning_tokens', 'Reasoning tokens', 1, Infinity, true],
    ] as const) {
      const value = numeric(draft[field], label, min, max, integer)
      if (value !== undefined) generation[key] = value
    }
    if (draft.reasoningEffort.trim()) generation.reasoning_effort = draft.reasoningEffort.trim()
    if (draft.enableThinking) generation.extra_body = { enable_thinking: true }
    payload.generation_config = generation
  }
  if (draft.datasetArgs.trim()) {
    const args = objectJson(draft.datasetArgs, 'Dataset arguments')
    for (const [name, value] of Object.entries(args)) {
      if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error(`Dataset arguments for ${name} must be an object.`)
      }
    }
    payload.dataset_args = args
  }
  if (draft.sandboxEnabled && !('sandbox' in extra)) {
    if (!['docker', 'volcengine'].includes(draft.sandboxEngine)) throw new Error('Select a supported sandbox engine.')
    const sandbox: JsonObject = { enabled: true, engine: draft.sandboxEngine }
    const pool = numeric(draft.sandboxPool, 'Sandbox pool size', 1, Infinity, true)
    if (pool !== undefined) sandbox.pool_size = pool
    if (draft.sandboxEngine === 'docker') {
      if (draft.sandboxUrl.trim()) {
        let url: URL
        try {
          url = new URL(draft.sandboxUrl.trim())
        } catch {
          throw new Error('Sandbox URL must be an absolute HTTP(S) URL.')
        }
        if (!['http:', 'https:'].includes(url.protocol)) throw new Error('Sandbox URL must use HTTP or HTTPS.')
        sandbox.manager_config = { base_url: draft.sandboxUrl.trim() }
      }
      if (draft.sandboxImage.trim()) sandbox.default_config = { image: draft.sandboxImage.trim() }
    }
    payload.sandbox = sandbox
  }
  return Object.assign(payload, extra)
}

/** Whether a dataset cannot build its requests without a tokenizer path. */
export function needsTokenizer(dataset: string, datasets: PerfDatasetEntry[]): boolean {
  const name = dataset.trim()
  // The server states this per dataset. A saved form can still be submitted without the
  // catalogue, so fall back to the dataset families that have always needed a tokenizer.
  return datasets.find((entry) => entry.name === name)?.requires_tokenizer ?? /^(random|trie)/.test(name)
}

/** Which fields of the "Dataset path and options" section the selected dataset can use. */
export function datasetFields(
  dataset: string,
  datasets: PerfDatasetEntry[],
): { path: 'required' | 'optional' | 'unused'; args: boolean } {
  // The server states this per dataset. Without its catalogue nothing is hidden, so whatever
  // the form holds is still sent.
  const listed = datasets.find((entry) => entry.name === dataset.trim())
  return { path: listed?.dataset_path_usage ?? 'optional', args: listed?.accepts_dataset_args ?? true }
}

function perfPayload(draft: PerfDraft, datasets: PerfDatasetEntry[]): JsonObject {
  const parallel = positiveList(draft.parallel, 'Parallelism')
  let number: number[]
  let conversationIndices: Array<ConversationSelection | null> | undefined
  if (draft.multiTurn && draft.conversationIndices.trim()) {
    const parsed = parseConversationIndices(draft.conversationIndices, parallel)
    number = parsed.number
    conversationIndices = parsed.conversationIndices
  } else {
    const countLabel = draft.multiTurn ? 'Conversation count' : 'Request count'
    number = positiveList(draft.number, countLabel)
    if (parallel.length !== number.length) {
      throw new Error(`Parallelism and ${countLabel.toLowerCase()} lists must have the same length.`)
    }
  }
  const payload: JsonObject = { parallel, number, stream: draft.stream, multi_turn: draft.multiTurn }
  if (conversationIndices) payload.conversation_indices = conversationIndices
  if (draft.alias.trim()) payload.alias = draft.alias.trim()
  if (draft.description.trim()) payload.description = draft.description.trim()
  for (const [field, key, label, min, integer] of [
    ['rate', 'rate', 'Request rate', -1, false],
    ['maxTokens', 'max_output_tokens', 'Max output tokens', 1, true],
    ['minTokens', 'min_output_tokens', 'Min output tokens', 0, true],
    ['maxPromptLen', 'max_prompt_length', 'Max prompt length', 0, true],
    ['minPromptLen', 'min_prompt_length', 'Min prompt length', 0, true],
    ['readTimeout', 'read_timeout', 'Read timeout', 0, true],
    ['maxConsecutiveTimeouts', 'max_consecutive_timeouts', 'Max consecutive timeouts', 0, true],
  ] as const) {
    const value = numeric(draft[field], label, min, Infinity, integer)
    if (field === 'rate' && value !== undefined && value !== -1 && value <= 0) {
      throw new Error('Request rate must be positive, or -1 for unlimited.')
    }
    if (value !== undefined) payload[key] = value
  }
  if (Number(payload.min_output_tokens ?? 0) > Number(payload.max_output_tokens ?? 2048)) {
    throw new Error('Min output tokens cannot exceed max output tokens.')
  }
  if (Number(payload.min_prompt_length ?? 0) > Number(payload.max_prompt_length ?? 131072)) {
    throw new Error('Min prompt length cannot exceed max prompt length.')
  }
  for (const [field, key] of [
    ['dataset', 'dataset'],
    ['tokenizerPath', 'tokenizer_path'],
  ] as const) {
    if (draft[field].trim()) payload[key] = draft[field].trim()
  }
  if (draft.extraArgs.trim()) payload.extra_args = objectJson(draft.extraArgs, 'Extra request arguments')
  const dataset = draft.dataset.trim()
  // A dataset that cannot use a field must not be sent a value left in it by an earlier choice.
  const fields = datasetFields(dataset, datasets)
  if (fields.path !== 'unused' && draft.datasetPath.trim()) payload.dataset_path = draft.datasetPath.trim()
  if (fields.args && draft.datasetArgs.trim())
    payload.dataset_args = objectJson(draft.datasetArgs, 'Performance dataset arguments')
  if (needsTokenizer(dataset, datasets) && !draft.tokenizerPath.trim()) {
    throw new Error(`${dataset} requires a tokenizer path.`)
  }
  if (fields.path === 'required' && !draft.datasetPath.trim()) {
    throw new Error(`${dataset} requires a dataset path.`)
  }
  if ((dataset.endsWith('_multi_turn') || dataset === 'agentic_replay_verified') && !draft.multiTurn)
    throw new Error('Enable multi-turn mode for a multi-turn dataset.')
  if (draft.multiTurn) {
    const min = numeric(draft.minTurns, 'Min turns', 1, Infinity, true) ?? 1
    const max = numeric(draft.maxTurns, 'Max turns', 1, Infinity, true)
    if (max !== undefined && min > max) throw new Error('Min turns cannot exceed max turns.')
    if (dataset === 'random_multi_turn' && max === undefined)
      throw new Error('Random multi-turn datasets require max turns.')
    payload.min_turns = min
    if (max !== undefined) payload.max_turns = max
  }
  return payload
}

/** Validate all active fields, throwing the first descriptive error. */
export function validateDraft(
  kind: TaskKind,
  draft: EvalDraft | PerfDraft,
  perfDatasets: PerfDatasetEntry[] = [],
): void {
  if (kind === 'eval') evalPayload(draft as EvalDraft)
  else perfPayload(draft as PerfDraft, perfDatasets)
}

/** Validate and build task options; the caller adds model connection fields. */
export function buildEvalPayload(draft: EvalDraft): JsonObject {
  return evalPayload(draft)
}

/** Validate and build performance options; the caller adds model connection fields. */
export function buildPerfPayload(draft: PerfDraft, datasets: PerfDatasetEntry[] = []): JsonObject {
  return perfPayload(draft, datasets)
}
