<script lang="ts" setup>
import { ArrowUndo, ChevronDown, ChevronUp, Refresh } from '@vicons/ionicons-v5'
import {
  NAlert,
  NButton,
  NCard,
  NCheckbox,
  NEmpty,
  NFlex,
  NForm,
  NFormItem,
  NIcon,
  NInput,
  NModal,
  type NotificationReactive,
  NPopconfirm,
  NSelect,
  NSwitch,
  NTabPane,
  NTabs,
  NTag,
  useDialog,
  useMessage,
  useNotification,
} from 'naive-ui'
import { computed, h, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api/client'
import type {
  ActiveTaskInfo,
  ListActiveTasksResponse,
  ListPerfDatasetsResponse,
  LogResponse,
  PerfDatasetEntry,
} from '../../api/generated/contracts'
import { buildQueryKey, useCachedQuery } from '../../api/useCachedQuery'
// Imported for its warm-up: the markdown engine starts loading as soon as the Tasks page does,
// so a payload preview opens already highlighted. It is the pipeline the benchmark pages use.
import { renderMarkdown } from '../../domain/markdown/vditorWarmup'
import { consumePendingRepro, type PendingReproHandoff, uploadReproJsonl } from '../../domain/perf/reproHandoff'
import { dark, rootPath } from '../../state'
import TaskConfigForm from './TaskConfigForm.vue'
import { activeTasks, submitTask, TaskHttpError } from './taskApi'
import {
  buildEvalPayload,
  buildPerfPayload,
  createEvalDraft,
  createPerfDraft,
  type EvalDraft,
  type PerfDraft,
  type TaskKind,
  validateDraft,
} from './taskConfig'

interface Connection {
  model: string
  url: string
  apiKey: string
}
interface SavedConnection {
  id: string
  name: string
  value: Connection
  rememberKey: boolean
}
interface ConfigEntry<T> {
  id: string
  name: string
  value: T
}
/** One saved task form. Entries live under exactly one kind in ConfigLibrary. */
type EvalConfig = ConfigEntry<EvalDraft>
type PerfConfig = ConfigEntry<PerfDraft>
interface ConfigLibrary {
  version: 1
  eval: EvalConfig[]
  perf: PerfConfig[]
}

/*
 * Browser storage layout (all JSON, all local to this browser):
 *
 *   veval-task-workspace-v1   live form state, auto-saved on every change so a
 *                             reload restores the connection + both task forms
 *                             + the task ids being monitored
 *   veval-connections-v1      saved model connections (array)
 *   veval-task-configs-v2     saved task configurations, split per task kind:
 *                             { version: 1, eval: [...], perf: [...] }
 *
 * Task configurations are intentionally NOT shared between the Evaluation and
 * Performance forms: saving in one card must never capture or overwrite the
 * other form. Each entry therefore belongs to exactly one kind.
 *
 * v2 of the config key replaced an earlier combined-snapshot library; see
 * loadConfigLibrary() for the one-time migration.
 */
const WORKSPACE_KEY = 'veval-task-workspace-v1'
const CONNECTIONS_KEY = 'veval-connections-v1'
const CONFIGS_KEY = 'veval-task-configs-v2'
const LEGACY_PRESETS_KEY = 'veval-task-presets-v1'

const route = useRoute()
const router = useRouter()
const message = useMessage()
// What comes of starting a task is said with a notification: it stays long enough to
// be read, unlike a message.
const notification = useNotification()
const dialog = useDialog()
const defaults = (): Connection => ({ model: '', url: '', apiKey: '' })
const connection = ref<Connection>(defaults())
const evaluation = ref<EvalDraft>(createEvalDraft())
const performance = ref<PerfDraft>(createPerfDraft())
const rememberKey = ref(false)
const storageError = ref('')
const validationError = ref<Record<TaskKind, string>>({ eval: '', perf: '' })
// Dataset choices for the performance form, read from the server's plugin registry.
const perfDatasets = ref<PerfDatasetEntry[]>([])
// Logs are shown inline in the Active tasks card: one expanded task at a time.
const expandedTask = ref<string | null>(null)
const activeQuery = useCachedQuery<ListActiveTasksResponse>(
  () => '/api/v1/tasks/active',
  (signal) => activeTasks(signal),
  { cache: false, keepPreviousData: true, pollingInterval: 5000 },
)
const active = computed(() => activeQuery.data.value?.tasks ?? [])
const activeError = activeQuery.error
const expandedTaskInfo = computed(() => {
  if (!expandedTask.value) return null
  const found = active.value.find((t) => t.task_id === expandedTask.value)
  return found && (found.kind === 'eval' || found.kind === 'perf') ? found : null
})
const taskLogQuery = useCachedQuery<string>(
  () =>
    expandedTaskInfo.value
      ? buildQueryKey(`/api/v1/${expandedTaskInfo.value.kind}/log`, {
          task_id: expandedTaskInfo.value.task_id,
          page: 500,
        })
      : null,
  async (signal) => {
    const task = expandedTaskInfo.value!
    const log = await api<LogResponse>(`/api/v1/${task.kind}/log`, { task_id: task.task_id, page: 500 }, signal)
    // biome-ignore lint/suspicious/noControlCharactersInRegex: the escape character is exactly what is matched here.
    return log.text.replace(/\u001b\[[0-9;]*m/g, '')
  },
  { cache: false, keepPreviousData: true, pollingInterval: 5000 },
)
const { data: expandedLogText, error: expandedLogError } = taskLogQuery
const submitting = ref<Record<TaskKind, boolean>>({ eval: false, perf: false })
const fileInput = useTemplateRef('fileInput')
const reproFileInput = useTemplateRef('reproFileInput')
const evalFileInput = useTemplateRef('evalFileInput')
const connectionFileInput = useTemplateRef('connectionFileInput')
const uploadingRepro = ref(false)
const reproBanner = ref<PendingReproHandoff | null>(null)
const preview = ref(false)
const payloadText = ref('')
const payloadEl = useTemplateRef('payloadEl')

// Connection library state (stored inside the Model connection card).
const savedConnections = ref<SavedConnection[]>([])
const selectedConnection = ref<string | null>(null)
// Task-config library state: one independent list per task kind (Evaluation / Performance card).
const configs = ref<ConfigLibrary>({ version: 1, eval: [], perf: [] })
const selectedConfig = ref<Record<TaskKind, string | null>>({ eval: null, perf: null })

const submissions = new Set<AbortController>()
let disposed = false
let suppressCredentialClear = false
const busy = computed(() => submitting.value.eval || submitting.value.perf)
// Each card has an edit switch. A form is read-only when its switch is off;
// the library controls (load / import / delete) follow the same switch because
// they rewrite the form. Starting a task stays available either way, and a
// form is always locked while its own task is being submitted.
const editing = ref<{ connection: boolean; eval: boolean; perf: boolean }>({ connection: true, eval: true, perf: true })
// Which configuration (Performance / Evaluation) the Configuration card shows.
const configTab = ref<TaskKind>('perf')
const connectionLocked = computed(() => !editing.value.connection || busy.value)
const evalLocked = computed(() => !editing.value.eval || submitting.value.eval)
const perfLocked = computed(() => !editing.value.perf || submitting.value.perf)

function readLibrary<T>(key: string): T[] {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? (parsed as T[]) : []
  } catch {
    return []
  }
}
function writeLibrary(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value))
    storageError.value = ''
  } catch {
    storageError.value = 'Browser storage is unavailable. Saved entries will not survive a reload.'
  }
}
function readObject(raw: unknown): Record<string, unknown> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('Expected a JSON object')
  return raw as Record<string, unknown>
}
function normalizeConnection(raw: unknown): Connection {
  const obj = readObject(raw)
  const value = defaults()
  for (const key of ['model', 'url', 'apiKey'] as const) if (typeof obj[key] === 'string') value[key] = obj[key]
  return value
}
function normalizeDraft<T extends object>(defaults: T, raw: unknown): T {
  const obj = readObject(raw)
  const merged = { ...defaults } as Record<string, unknown>
  for (const [key, value] of Object.entries(defaults))
    if (typeof obj[key] === typeof value || (value === null && (obj[key] === null || typeof obj[key] === 'number')))
      merged[key] = obj[key]
  return merged as T
}
function normalizeConfig(kind: TaskKind, raw: unknown): EvalConfig | PerfConfig {
  const obj = readObject(raw)
  if (typeof obj.id !== 'string' || typeof obj.name !== 'string') throw new Error('Invalid configuration entry')
  return kind === 'eval'
    ? { id: obj.id, name: obj.name, value: normalizeDraft(createEvalDraft(), obj.value) }
    : { id: obj.id, name: obj.name, value: normalizeDraft(createPerfDraft(), obj.value) }
}
function loadConfigLibrary(): ConfigLibrary {
  const empty: ConfigLibrary = { version: 1, eval: [], perf: [] }
  const raw = localStorage.getItem(CONFIGS_KEY)
  if (raw) {
    try {
      const data = readObject(JSON.parse(raw))
      return {
        version: 1,
        eval: Array.isArray(data.eval) ? data.eval.map((e) => normalizeConfig('eval', e) as EvalConfig) : [],
        perf: Array.isArray(data.perf) ? data.perf.map((e) => normalizeConfig('perf', e) as PerfConfig) : [],
      }
    } catch {
      return empty
    }
  }
  // Legacy migration (v1 -> v2): the old key held entries that bundled BOTH
  // forms as one snapshot { id, name, evaluation, performance }. Split each
  // snapshot into an eval entry and a perf entry (ids prefixed by kind so the
  // two halves never collide), persist under the v2 key, then drop the old key.
  // A malformed legacy entry is skipped rather than aborting the whole library.
  try {
    const legacy = JSON.parse(localStorage.getItem(LEGACY_PRESETS_KEY) || '[]')
    if (!Array.isArray(legacy)) return empty
    const lib: ConfigLibrary = { version: 1, eval: [], perf: [] }
    for (const snap of legacy) {
      const obj = readObject(snap)
      if (typeof obj.id !== 'string' || typeof obj.name !== 'string') continue
      lib.eval.push({ id: `eval-${obj.id}`, name: obj.name, value: normalizeDraft(createEvalDraft(), obj.evaluation) })
      lib.perf.push({ id: `perf-${obj.id}`, name: obj.name, value: normalizeDraft(createPerfDraft(), obj.performance) })
    }
    writeLibrary(CONFIGS_KEY, lib)
    localStorage.removeItem(LEGACY_PRESETS_KEY)
    return lib
  } catch {
    return empty
  }
}
function normalizeSavedConnection(raw: unknown): SavedConnection {
  const obj = readObject(raw)
  if (typeof obj.id !== 'string' || typeof obj.name !== 'string') throw new Error('Invalid connection entry')
  return { id: obj.id, name: obj.name, value: normalizeConnection(obj.value), rememberKey: obj.rememberKey === true }
}
function persistWorkspace() {
  try {
    localStorage.setItem(
      WORKSPACE_KEY,
      JSON.stringify({
        version: 1,
        connection: { ...connection.value, apiKey: rememberKey.value ? connection.value.apiKey : '' },
        rememberKey: rememberKey.value,
        evaluation: evaluation.value,
        performance: performance.value,
      }),
    )
    storageError.value = ''
  } catch {
    storageError.value = 'Browser storage is unavailable. Configurations will not survive a reload.'
  }
}
function assignConnection(value: Connection) {
  // Credential rules, kept in one place:
  //   - Typing a different endpoint origin (or switching the API type) clears
  //     the API key, so a key is never silently sent to another service.
  //   - Loading a saved connection or preset is a programmatic assignment and
  //     must NOT trigger that rule (suppressCredentialClear).
  //   - The API key is only persisted at all when "remember key" is on.
  //   - JSON export/import never carries a key, in either direction.
  // Programmatic assignment must not trigger the change-service-clear-key rule.
  suppressCredentialClear = true
  connection.value = { ...value }
  suppressCredentialClear = false
}
function origin(url: string) {
  try {
    return new URL(url).origin
  } catch {
    return url.trim()
  }
}
// Changing to another service must not carry the previous service's key along.
watch(
  () => connection.value.url,
  (next, previous) => {
    if (!suppressCredentialClear && origin(next) !== origin(previous)) connection.value.apiKey = ''
  },
  { flush: 'sync' },
)

// Restore workspace + libraries.
savedConnections.value = readLibrary<SavedConnection>(CONNECTIONS_KEY).map(normalizeSavedConnection)
configs.value = loadConfigLibrary()
try {
  const saved = localStorage.getItem(WORKSPACE_KEY)
  if (saved) {
    const data = readObject(JSON.parse(saved))
    rememberKey.value = data.rememberKey === true
    // The alias used to live in the connection form, shared by both kinds. Keep what was typed there.
    const formerAlias = readObject(data.connection).alias
    const restored = normalizeConnection(data.connection)
    if (!rememberKey.value) restored.apiKey = ''
    assignConnection(restored)
    evaluation.value = normalizeDraft(createEvalDraft(), data.evaluation)
    performance.value = normalizeDraft(createPerfDraft(), data.performance)
    if (typeof formerAlias === 'string' && formerAlias.trim()) {
      evaluation.value.alias = formerAlias
      performance.value.alias = formerAlias
    }
  }
} catch {
  storageError.value =
    'Saved task settings could not be read. Defaults are in use; the saved entry has not been deleted.'
}
if (typeof route.query.model === 'string') connection.value.model = route.query.model
if (typeof route.query.dataset === 'string') {
  evaluation.value.datasets = route.query.dataset
}

function applyReproHandoff(repro: PendingReproHandoff): void {
  const warmupCount = repro.warmup_count ?? 0
  const levelLabel = repro.level === 'upload' ? 'Uploaded JSONL' : repro.level.toUpperCase()
  const countDesc =
    warmupCount > 0
      ? `${repro.line_count} requests (${warmupCount} warmup max_tokens=1 + 1 target)`
      : `${repro.line_count} request`
  const originSuffix = repro.reportPath
    ? ` · from ${repro.reportPath}${repro.reportRun ? `/${repro.reportRun}` : ''}`
    : ''
  configTab.value = 'perf'
  editing.value.perf = true
  selectedConfig.value.perf = null
  validationError.value.perf = ''
  performance.value = {
    ...createPerfDraft(),
    alias: repro.suggested_alias,
    description: `KV Repro (${levelLabel}): ${repro.sourceLabel || repro.file_name} · ${countDesc}${originSuffix}`,
    dataset: 'line_by_line',
    datasetPath: repro.file_path,
    parallel: '1',
    number: String(repro.line_count),
    rate: '',
    maxTokens: '',
    minTokens: '',
    maxPromptLen: '',
    minPromptLen: '',
    stream: repro.stream ?? true,
    multiTurn: false,
  }
  if (!connection.value.model.trim() && repro.source_model) {
    connection.value.model = repro.source_model
  }
  reproBanner.value = repro
}

const reproBannerTitle = computed(() => {
  if (!reproBanner.value) return ''
  return `KV Repro loaded · ${reproBanner.value.sourceLabel || reproBanner.value.file_name}`
})

const reproBannerDetail = computed(() => {
  const item = reproBanner.value
  if (!item) return ''
  const warmup = item.warmup_count ?? 0
  const seq =
    warmup > 0
      ? `${item.line_count} sequential requests (${warmup} warmup max_tokens=1 + 1 target)`
      : `${item.line_count} request`
  const modelNote = item.model_stripped
    ? item.source_model
      ? `Original "model" (${item.source_model}) was stripped so your active Model connection is used.`
      : 'Top-level "model" field is stripped so your active Model connection is used.'
    : ''
  return `${seq} via line_by_line (Parallel = 1, Multi-turn = Off, Max output tokens = empty). ${modelNote} Verify Model connection on the left and click Start task.`
})

function consumeReproFromStorage(): void {
  const pending = consumePendingRepro()
  if (!pending) return
  applyReproHandoff(pending)
  if ('repro' in route.query) {
    const nextQuery = { ...route.query }
    delete nextQuery.repro
    void router.replace({ path: route.path, query: nextQuery })
  }
}

consumeReproFromStorage()
watch(
  () => route.query.repro,
  (flag) => {
    if (flag) consumeReproFromStorage()
  },
)
watch([connection, evaluation, performance, rememberKey], persistWorkspace, { deep: true })

async function loadDatasets() {
  try {
    perfDatasets.value = (await api<ListPerfDatasetsResponse>('/api/v1/perf/datasets')).datasets
  } catch (e) {
    message.error(`Could not load the dataset list from the server: ${e instanceof Error ? e.message : String(e)}`)
  }
}
function makePayload(kind: TaskKind): Record<string, unknown> {
  if (!connection.value.model.trim()) throw new Error('Model name is required')
  {
    let url: URL
    try {
      url = new URL(connection.value.url.trim())
    } catch {
      throw new Error('Enter a valid HTTP(S) endpoint URL')
    }
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password)
      throw new Error('Use an HTTP(S) URL without embedded credentials')
  }
  validateDraft(kind, kind === 'eval' ? evaluation.value : performance.value, perfDatasets.value)
  const data =
    kind === 'eval' ? buildEvalPayload(evaluation.value) : buildPerfPayload(performance.value, perfDatasets.value)
  data.model = connection.value.model.trim()
  // The target is always an existing OpenAI-compatible service.
  if (kind === 'perf') data.api = 'openai'
  data[kind === 'eval' ? 'api_url' : 'url'] = connection.value.url.trim()
  if (connection.value.apiKey) data.api_key = connection.value.apiKey
  return data
}
function previewPayload(kind: TaskKind) {
  try {
    const data = makePayload(kind)
    if (data.api_key) data.api_key = '********'
    payloadText.value = JSON.stringify(data, null, 2)
    preview.value = true
    validationError.value[kind] = ''
    renderPayload()
  } catch (e) {
    validationError.value[kind] = e instanceof Error ? e.message : String(e)
  }
}
// The payload is shown as a highlighted JSON code block. The modal mounts its content when it
// opens, so the render waits one tick for the element to exist.
function renderPayload(): void {
  const markdown = `\`\`\`json\n${payloadText.value}\n\`\`\``
  void nextTick()
    .then(
      () =>
        payloadEl.value &&
        renderMarkdown(payloadEl.value, markdown, { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' }),
    )
    .catch((error) => console.warn('[vditor] payload preview failed:', error))
}
watch(dark, () => {
  if (preview.value) renderPayload()
})
// "Start task" checks the form first; the confirmation only opens for a form that passes.
const startRequest = ref<{ kind: TaskKind; data: Record<string, unknown> } | null>(null)
const confirmStart = ref<TaskKind | null>(null)
function start(kind: TaskKind) {
  try {
    const data = makePayload(kind)
    validationError.value[kind] = ''
    startRequest.value = { kind, data }
    confirmStart.value = kind
  } catch (e) {
    validationError.value[kind] = e instanceof Error ? e.message : String(e)
  }
}
function confirm(kind: TaskKind): void {
  const request = startRequest.value
  if (!request || request.kind !== kind) return
  startRequest.value = null
  confirmStart.value = null
  void launch(kind, request.data)
}
// How long a notification about a task stays before it closes on its own.
const NOTIFIED_FOR = 8000
// Wait briefly before showing the "testing connection" notice so immediate errors
// (such as 400 validation failures or an unreachable backend) go straight to an error notice.
const CHECKING_NOTICE_DELAY = 150
// The invoke endpoint is blocking: it only returns once the task has finished.
// The form is therefore unlocked shortly after the request is sent (the backend
// registers the task immediately, so it appears in Active tasks) instead of
// staying locked for the whole run. How the run itself ends is visible in
// Active tasks; it and how the starting went are reported here as notifications.
function makeTaskId(kind: TaskKind): string {
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
  return `${stamp}_${kind}`
}

async function launch(kind: TaskKind, data: Record<string, unknown>) {
  if (kind === 'perf') {
    await launchPerf(data)
    return
  }
  const id = makeTaskId(kind)
  submitting.value[kind] = true
  const controller = new AbortController()
  submissions.add(controller)
  // Set once the starting of the task has been reported, so that it is reported once.
  let reported = false
  // The request cannot say that the task was started: it only returns when the run is
  // over. The task counts as started once the server lists it among the active ones.
  void (async () => {
    for (let tries = 0; tries < 20 && !reported && !disposed; tries++) {
      await new Promise((resolve) => setTimeout(resolve, 500))
      if (reported || disposed) return
      try {
        const response = await activeTasks(controller.signal)
        if (reported) return
        if (!response.tasks.some((task) => task.task_id === id)) continue
        reported = true
        notification.success({
          title: `${kind} task started`,
          content: `Task ${id} is running. Follow it under Active tasks.`,
          duration: NOTIFIED_FOR,
        })
        return
      } catch {
        // The list could not be read this time; it is asked for again on the next try.
      }
    }
  })()
  void (async () => {
    try {
      const outcome = await submitTask(kind, id, data, controller.signal)
      if (disposed) return
      // The run is over; whether the task was started is no longer news.
      reported = true
      if (outcome.status === 'completed')
        notification.success({ title: `${kind} task ${id} completed`, duration: NOTIFIED_FOR })
      else if (outcome.status === 'stopped')
        notification.info({ title: `${kind} task ${id} was stopped`, duration: NOTIFIED_FOR })
      else
        notification.error({
          title: `${kind} task ${id} failed`,
          content: outcome.error || 'check its log',
        })
    } catch (e) {
      if (disposed) return
      reported = true
      const rejected = e instanceof TaskHttpError && [400, 409, 422].includes(e.status)
      notification.error({
        title: `Starting ${kind} task ${id} failed`,
        content: rejected
          ? e.message
          : 'The connection to the server was interrupted. The task may still be running; check Active tasks before retrying.',
      })
    } finally {
      submissions.delete(controller)
      if (!disposed) void refreshActive()
    }
  })()
  // Give the backend a moment to register the task before unlocking the form.
  setTimeout(() => {
    submitting.value[kind] = false
  }, 400)
  void refreshActive()
}
// Performance tasks run a preflight connection test on the backend before being
// registered in Active tasks. Show an info notice while checking, promote to
// success only once the task appears in Active tasks, and show an error notice
// if validation, connection testing, or execution fails.
async function launchPerf(data: Record<string, unknown>) {
  const id = makeTaskId('perf')
  submitting.value.perf = true
  const controller = new AbortController()
  submissions.add(controller)
  let started = false
  let settled = false
  let checkingNotice: NotificationReactive | null = null
  const checkingTimer = setTimeout(() => {
    if (started || settled || disposed) return
    checkingNotice = notification.info({
      title: 'Testing connection',
      content: `Checking ${String(data.url || 'endpoint')} before starting perf task ${id}…`,
    })
  }, CHECKING_NOTICE_DELAY)
  const clearChecking = () => {
    clearTimeout(checkingTimer)
    checkingNotice?.destroy()
    checkingNotice = null
  }
  controller.signal.addEventListener('abort', clearChecking, { once: true })
  void (async () => {
    while (!started && !settled && !disposed) {
      await new Promise((resolve) => setTimeout(resolve, 500))
      if (started || settled || disposed) return
      try {
        const response = await activeTasks(controller.signal)
        if (started || settled || disposed) return
        if (!response.tasks.some((task) => task.task_id === id)) continue
        started = true
        clearChecking()
        notification.success({
          title: 'perf task started',
          content: `Connection verified. Task ${id} is running. Follow it under Active tasks.`,
          duration: NOTIFIED_FOR,
        })
        void refreshActive()
        return
      } catch {
        // The list could not be read this time; it is asked for again on the next try.
      }
    }
  })()
  void (async () => {
    try {
      const outcome = await submitTask('perf', id, data, controller.signal)
      if (disposed) return
      settled = true
      clearChecking()
      if (outcome.status === 'completed')
        notification.success({ title: `perf task ${id} completed`, duration: NOTIFIED_FOR })
      else if (outcome.status === 'stopped')
        notification.info({ title: `perf task ${id} was stopped`, duration: NOTIFIED_FOR })
      else
        notification.error({
          title: `perf task ${id} failed`,
          content: outcome.error || 'check its log',
        })
    } catch (e) {
      if (disposed) return
      settled = true
      clearChecking()
      if (e instanceof TaskHttpError) {
        notification.error({
          title: started ? `perf task ${id} failed` : `Starting perf task ${id} failed`,
          content: e.message,
        })
      } else {
        notification.error({
          title: started ? `perf task ${id} status unknown` : `Starting perf task ${id} failed`,
          content: started
            ? 'The connection to the server was interrupted. The task may still be running; check Active tasks before retrying.'
            : 'Could not reach the server. Check that the backend service is running.',
        })
      }
    } finally {
      clearChecking()
      submissions.delete(controller)
      if (!disposed) void refreshActive()
    }
  })()
  // Give the backend a moment to accept the request before unlocking the form.
  setTimeout(() => {
    submitting.value.perf = false
  }, 400)
  void refreshActive()
}
function refreshActive() {
  void activeQuery.refresh()
  if (expandedTaskInfo.value) void taskLogQuery.refresh()
}
// "Show log" toggles the inline log panel for one task.
function inspect(task: ActiveTaskInfo) {
  if (task.kind !== 'eval' && task.kind !== 'perf') return
  if (expandedTask.value === task.task_id) {
    expandedTask.value = null
    return
  }
  taskLogQuery.reset()
  expandedTask.value = task.task_id
}
// Colour of a task's status tag: red when it failed, green when it is done, blue while work is
// going on, grey before it starts or when its state is unknown, amber when it was stopped.
function statusType(status: ActiveTaskInfo['status']): 'default' | 'info' | 'success' | 'warning' | 'error' {
  if (status === 'error') return 'error'
  if (status === 'completed') return 'success'
  if (status === 'running' || status === 'finalizing') return 'info'
  if (status === 'stopped') return 'warning'
  return 'default'
}

function promptName(title: string, initial: string): Promise<string | null> {
  return new Promise((resolve) => {
    const name = ref(initial.trim())
    dialog.create({
      title,
      content: () =>
        h(NInput, {
          value: name.value,
          placeholder: 'Configuration name',
          autofocus: true,
          'onUpdate:value': (v: string) => {
            name.value = v
          },
          onKeyup: (e: KeyboardEvent) => {
            if (e.key === 'Enter' && name.value.trim()) {
              dialog.destroyAll()
              resolve(name.value.trim())
            }
          },
        }),
      positiveText: 'Save',
      negativeText: 'Cancel',
      onPositiveClick: () => {
        if (!name.value.trim()) {
          message.warning('Enter a name')
          return false
        }
        resolve(name.value.trim())
      },
      onNegativeClick: () => {
        resolve(null)
      },
      onClose: () => {
        resolve(null)
      },
    })
  })
}
// --- Connection library (Model connection card) ------------------------------
async function saveConnection() {
  const current = savedConnections.value.find((c) => c.id === selectedConnection.value)
  const name = await promptName('Save model connection', current?.name ?? '')
  if (name === null) return
  // Same name as the selected entry overwrites it; a different name creates a new entry.
  const overwrite = current && name === current.name
  const id = overwrite ? current.id : crypto.randomUUID()
  const entry: SavedConnection = {
    id,
    name,
    value: { ...connection.value, apiKey: rememberKey.value ? connection.value.apiKey : '' },
    rememberKey: rememberKey.value,
  }
  savedConnections.value = [...savedConnections.value.filter((c) => c.id !== id), entry]
  writeLibrary(CONNECTIONS_KEY, savedConnections.value)
  selectedConnection.value = id
  message.success(overwrite ? 'Connection updated' : 'Connection saved')
}
function loadConnection(id: string) {
  const entry = savedConnections.value.find((c) => c.id === id)
  if (!entry) return
  assignConnection(entry.value)
  rememberKey.value = entry.rememberKey
  selectedConnection.value = id
}
function deleteConnection() {
  if (!selectedConnection.value) return
  dialog.warning({
    title: 'Delete connection?',
    content: 'Only the saved browser entry is deleted.',
    positiveText: 'Delete',
    negativeText: 'Cancel',
    onPositiveClick: () => {
      savedConnections.value = savedConnections.value.filter((c) => c.id !== selectedConnection.value)
      writeLibrary(CONNECTIONS_KEY, savedConnections.value)
      selectedConnection.value = null
    },
  })
}

// --- Task-config library (Configuration card) ---------------------------------
function draftOf(kind: TaskKind): EvalDraft | PerfDraft {
  return kind === 'eval' ? evaluation.value : performance.value
}
function setDraft(kind: TaskKind, value: EvalDraft | PerfDraft) {
  if (kind === 'eval') evaluation.value = value as EvalDraft
  else performance.value = value as PerfDraft
}
function entriesOf(kind: TaskKind) {
  return kind === 'eval' ? configs.value.eval : configs.value.perf
}
async function saveConfig(kind: TaskKind) {
  const current = entriesOf(kind).find((e) => e.id === selectedConfig.value[kind])
  const name = await promptName(
    `Save ${kind === 'eval' ? 'evaluation' : 'performance'} configuration`,
    current?.name ?? '',
  )
  if (name === null) return
  // Same name as the selected entry overwrites it; a different name creates a new entry.
  const overwrite = current && name === current.name
  const id = overwrite ? current.id : crypto.randomUUID()
  const entry = { id, name, value: JSON.parse(JSON.stringify(draftOf(kind))) }
  const next = [...entriesOf(kind).filter((e) => e.id !== id), entry]
  if (kind === 'eval') configs.value.eval = next as EvalConfig[]
  else configs.value.perf = next as PerfConfig[]
  writeLibrary(CONFIGS_KEY, configs.value)
  selectedConfig.value[kind] = id
  message.success(overwrite ? 'Configuration updated' : 'Configuration saved')
}
function loadConfig(kind: TaskKind, id: string) {
  const entry = entriesOf(kind).find((e) => e.id === id)
  if (!entry) return
  setDraft(kind, JSON.parse(JSON.stringify(entry.value)))
  selectedConfig.value[kind] = id
}
function deleteConfig(kind: TaskKind) {
  const id = selectedConfig.value[kind]
  if (!id) return
  dialog.warning({
    title: 'Delete configuration?',
    content: 'Only the saved browser configuration is deleted. Server-side reports are unaffected.',
    positiveText: 'Delete',
    negativeText: 'Cancel',
    onPositiveClick: () => {
      if (kind === 'eval') configs.value.eval = configs.value.eval.filter((e) => e.id !== id)
      else configs.value.perf = configs.value.perf.filter((e) => e.id !== id)
      writeLibrary(CONFIGS_KEY, configs.value)
      selectedConfig.value[kind] = null
    },
  })
}
function exportConfig(kind: TaskKind) {
  // One kind only: the exported file carries this form plus its own saved entries.
  const value = { version: 1, kind, current: draftOf(kind), saved: entriesOf(kind) }
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `veval-${kind}-configuration.json`
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
async function importConfig(kind: TaskKind, event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  try {
    if (file.size > 1024 * 1024) throw new Error('Configuration files must be smaller than 1 MB')
    const data = readObject(JSON.parse(await file.text()))
    if (data.version !== 1 || data.kind !== kind) throw new Error(`This file is not a ${kind} configuration`)
    const current = normalizeDraft(kind === 'eval' ? createEvalDraft() : createPerfDraft(), data.current)
    const saved = Array.isArray(data.saved) ? data.saved.map((e) => normalizeConfig(kind, e)) : []
    dialog.info({
      title: 'Import configuration?',
      content: `Replace this form and merge ${saved.length} saved ${kind} configurations?`,
      positiveText: 'Import',
      negativeText: 'Cancel',
      onPositiveClick: () => {
        setDraft(kind, current)
        const merged = new Map(entriesOf(kind).map((e) => [e.id, e]))
        saved.forEach((e) => {
          merged.set(e.id, e)
        })
        const next = [...merged.values()]
        if (kind === 'eval') configs.value.eval = next as EvalConfig[]
        else configs.value.perf = next as PerfConfig[]
        writeLibrary(CONFIGS_KEY, configs.value)
        selectedConfig.value[kind] = null
        message.success('Configuration imported')
      },
    })
  } catch (e) {
    message.error(e instanceof Error ? e.message : String(e))
  }
}
async function handleUploadReproJsonl(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (file.size > 50 * 1024 * 1024) {
    message.error('Repro JSONL file must be smaller than 50 MB')
    return
  }
  uploadingRepro.value = true
  try {
    const res = await uploadReproJsonl({ file, rootPath: rootPath.value, stripModel: true })
    applyReproHandoff({ ...res, sourceLabel: file.name })
    message.success(`Loaded ${res.line_count} request(s) from ${file.name}`)
  } catch (e) {
    message.error(e instanceof Error ? e.message : String(e))
  } finally {
    uploadingRepro.value = false
  }
}
function exportConnections() {
  // Connection exports never include API keys, even when remember-key is on.
  const strip = (c: SavedConnection): SavedConnection => ({
    ...c,
    value: { ...c.value, apiKey: '' },
    rememberKey: false,
  })
  const value = {
    version: 1,
    connection: { ...connection.value, apiKey: '' },
    rememberKey: false,
    savedConnections: savedConnections.value.map(strip),
  }
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }))
  const a = document.createElement('a')
  a.href = url
  a.download = 'veval-connections.json'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
async function importConnections(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  try {
    if (file.size > 1024 * 1024) throw new Error('Files must be smaller than 1 MB')
    const data = readObject(JSON.parse(await file.text()))
    if (data.version !== 1) throw new Error('Unsupported file version')
    const current = normalizeConnection(data.connection)
    const library: SavedConnection[] = Array.isArray(data.savedConnections)
      ? data.savedConnections
          .map(normalizeSavedConnection)
          .map((c) => ({ ...c, value: { ...c.value, apiKey: '' }, rememberKey: false }))
      : []
    dialog.info({
      title: 'Import connections?',
      content: `Apply the exported current connection and merge ${library.length} saved connections? API keys are never imported.`,
      positiveText: 'Import',
      negativeText: 'Cancel',
      onPositiveClick: () => {
        assignConnection({ ...current, apiKey: '' })
        rememberKey.value = false
        const merged = new Map(savedConnections.value.map((c) => [c.id, c]))
        library.forEach((c) => {
          merged.set(c.id, c)
        })
        savedConnections.value = [...merged.values()]
        writeLibrary(CONNECTIONS_KEY, savedConnections.value)
        message.success('Connections imported')
      },
    })
  } catch (e) {
    message.error(e instanceof Error ? e.message : String(e))
  }
}
function resetDraft(kind: TaskKind) {
  dialog.warning({
    title: `Reset ${kind} configuration?`,
    content: 'Clear this form back to its defaults. Saved configurations are kept.',
    positiveText: 'Reset',
    negativeText: 'Cancel',
    onPositiveClick: () => {
      setDraft(kind, kind === 'eval' ? createEvalDraft() : createPerfDraft())
      selectedConfig.value[kind] = null
      validationError.value[kind] = ''
    },
  })
}
function resetConnection() {
  dialog.warning({
    title: 'Reset model connection?',
    content: 'Clear the connection fields. Saved connection entries are kept.',
    positiveText: 'Reset',
    negativeText: 'Cancel',
    onPositiveClick: () => {
      assignConnection(defaults())
      rememberKey.value = false
      selectedConnection.value = null
    },
  })
}
onMounted(() => {
  void loadDatasets()
})
onBeforeUnmount(() => {
  disposed = true
  submissions.forEach((c) => {
    c.abort()
  })
})
</script>
<template>
  <n-flex vertical :size="20">
    <div>
      <h1>Tasks</h1>
      <p class="muted">Configure model connections, launch evaluations or performance tests, and monitor progress.</p>
    </div>
    <n-alert v-if="storageError" type="warning">{{ storageError }}</n-alert>
    <n-card title="Active tasks" :bordered="false">
      <template #header-extra><n-button dashed type="info" @click="refreshActive"><template #icon><n-icon
              :component="Refresh" /></template>Refresh</n-button></template>
      <n-alert v-if="activeError" type="warning">{{ activeError }}</n-alert>
      <n-empty v-else-if="!active.length" description="No active tasks" size="small" />
      <n-flex v-else vertical :size="12">
        <n-card v-for="task in active" :key="task.task_id" size="small">
          <n-flex align="center" justify="space-between">
            <n-flex align="center" :size="20" :wrap="true">
              <n-flex vertical :size="4" class="task-summary"><strong>{{ task.alias || task.model || task.task_id
                  }}</strong><span class="muted">{{ task.task_id }} · {{ task.endpoint || 'Local' }}</span></n-flex>
              <n-tag :bordered="false" round size="small" :type="statusType(task.status)">{{ task.kind }} · {{
                task.status
                }}</n-tag>
            </n-flex>
            <n-button size="small" quaternary type="info" @click="inspect(task)"><template #icon><n-icon
                  :component="expandedTask === task.task_id ? ChevronUp : ChevronDown" /></template>{{
                    expandedTask === task.task_id ? 'Hide log' : 'Show log' }}</n-button>
          </n-flex>
          <!-- Inline log panel, one task expanded at a time. -->
          <pre v-if="expandedTask === task.task_id"
            class="task-log">{{ expandedLogError ? `Log is not available yet: ${expandedLogError}` : expandedLogText || 'Loading log…' }}</pre>
        </n-card>
      </n-flex>
    </n-card>
    <n-flex :size="20" :wrap="true" align="flex-start" class="main-row">
      <n-card title="Model connection" :bordered="false" class="main-col">
        <template #header-extra>
          <n-flex align="center" :size="8"><span class="muted switch-label">Edit</span><n-switch
              v-model:value="editing.connection" size="small" /></n-flex>
        </template>
        <n-flex vertical :size="16">
          <n-flex align="center" :size="12" :wrap="true">
            <n-select :value="selectedConnection" :options="savedConnections.map(c => ({ label: c.name, value: c.id }))"
              placeholder="Load a saved connection" clearable :disabled="connectionLocked" class="library-select"
              @update:value="value => value && loadConnection(value)" />
            <n-button quaternary type="info" :disabled="connectionLocked" @click="connectionFileInput?.click()">Import
              JSON</n-button>
            <n-button type="error" secondary :disabled="!selectedConnection || connectionLocked"
              @click="deleteConnection">Delete</n-button>
            <input ref="connectionFileInput" type="file" accept=".json,application/json" hidden
              @change="importConnections" />
          </n-flex>
          <n-card size="small">
            <n-form label-placement="top" :disabled="connectionLocked">

              <!-- The target is always an existing OpenAI-compatible service, so the
                 form only asks where it is and how to authenticate. -->
              <!-- NGrid can only make equal columns (it wraps `cols` in `repeat(n, 1fr)`),
                 so the unequal row uses NFlex with proportional children. -->
              <div class="form-row">
                <n-form-item label="Model name"><n-input v-model:value="connection.model"
                    placeholder="Model ID or local model path" /></n-form-item>
              </div>
              <div class="form-row">
                <n-form-item label="Endpoint URL"><n-input v-model:value="connection.url"
                    placeholder="http://127.0.0.1:8000/v1/chat/completions" /></n-form-item>
              </div>
              <n-flex :size="20" :wrap="false" class="form-row">
                <div class="col-wide"><n-form-item label="API key"><n-input v-model:value="connection.apiKey"
                      type="password" show-password-on="click" autocomplete="off"
                      placeholder="Optional" /></n-form-item>
                </div>
                <div class="col-narrow"><n-form-item label="Credential storage"><n-checkbox
                      v-model:checked="rememberKey">Remember API key on this browser</n-checkbox></n-form-item></div>
              </n-flex>
              <n-alert v-if="rememberKey" type="warning" class="form-row">API keys saved here are stored unencrypted in
                this browser. JSON exports always omit keys.</n-alert>
            </n-form>
            <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="form-actions">
              <n-flex :size="12"><n-button @click="saveConnection">Save</n-button><n-button quaternary type="info"
                  @click="exportConnections">Export JSON</n-button></n-flex>
              <n-button dashed :disabled="connectionLocked" @click="resetConnection"><template #icon><n-icon
                    :component="ArrowUndo" /></template>Reset</n-button>
            </n-flex>
          </n-card>
        </n-flex>
      </n-card>
      <n-card title="Configuration" :bordered="false" class="main-col">
        <template #header-extra>
          <!-- One edit switch per tab; it acts on the configuration currently shown. -->
          <n-flex align="center" :size="8"><span class="muted switch-label">Edit</span><n-switch
              :value="editing[configTab]" size="small"
              @update:value="(value: boolean) => (editing[configTab] = value)" /></n-flex>
        </template>
        <n-tabs v-model:value="configTab" type="segment" animated>
          <n-tab-pane name="perf" tab="Performance">
            <n-flex vertical :size="16">
              <n-flex align="center" :size="12" :wrap="true">
                <n-select :value="selectedConfig.perf"
                  :options="configs.perf.map(e => ({ label: e.name, value: e.id }))"
                  placeholder="Load a saved performance configuration" clearable :disabled="perfLocked"
                  class="library-select" @update:value="value => value && loadConfig('perf', value)" />
                <n-button quaternary type="info" :disabled="perfLocked" @click="fileInput?.click()">Import
                  JSON</n-button>
                <n-button quaternary type="info" :loading="uploadingRepro" :disabled="perfLocked || uploadingRepro"
                  @click="reproFileInput?.click()">Load Repro JSONL</n-button>
                <n-button type="error" secondary :disabled="!selectedConfig.perf || perfLocked"
                  @click="deleteConfig('perf')">Delete</n-button>
                <input ref="fileInput" type="file" accept=".json,application/json" hidden
                  @change="importConfig('perf', $event)" />
                <input ref="reproFileInput" type="file" accept=".jsonl,.ndjson,application/x-ndjson,text/plain" hidden
                  @change="handleUploadReproJsonl" />
              </n-flex>
              <n-card size="small">
                <task-config-form kind="perf" v-model="performance" :perf-datasets="perfDatasets"
                  :disabled="perfLocked" />
                <n-alert v-if="validationError.perf" type="error" class="form-alert">{{ validationError.perf }}</n-alert>
                <n-alert v-if="reproBanner" type="info" closable :title="reproBannerTitle" class="form-alert"
                  @close="reproBanner = null">
                  {{ reproBannerDetail }}
                </n-alert>
                <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="form-actions">
                  <n-flex :size="12">
                    <n-popconfirm placement="bottom" :style="{ maxWidth: '360px', overflowWrap: 'anywhere' }"
                      :show="confirmStart === 'perf'" positive-text="Start" negative-text="Cancel"
                      @update:show="value => { if (!value) confirmStart = null }" @positive-click="confirm('perf')">
                      <template #trigger><n-button type="info" :loading="submitting.perf" :disabled="submitting.perf"
                          @click="start('perf')">Start task</n-button></template>
                      <span>Start performance task? This will send requests to <strong>{{ connection.url }}</strong>
                        using
                        <strong>{{ connection.model }}</strong>.</span>
                    </n-popconfirm>
                    <n-button @click="previewPayload('perf')">Preview payload</n-button><n-button
                      @click="saveConfig('perf')">Save</n-button><n-button quaternary type="info"
                      @click="exportConfig('perf')">Export JSON</n-button>
                  </n-flex>
                  <n-button dashed :disabled="perfLocked" @click="resetDraft('perf')"><template #icon><n-icon
                        :component="ArrowUndo" /></template>Reset</n-button>
                </n-flex>
              </n-card>
            </n-flex>
          </n-tab-pane>
          <n-tab-pane name="eval" tab="Evaluation" disabled>
            <n-flex vertical :size="16">
              <n-flex align="center" :size="12" :wrap="true">
                <n-select :value="selectedConfig.eval"
                  :options="configs.eval.map(e => ({ label: e.name, value: e.id }))"
                  placeholder="Load a saved evaluation configuration" clearable :disabled="evalLocked"
                  class="library-select" @update:value="value => value && loadConfig('eval', value)" />
                <n-button quaternary type="info" :disabled="evalLocked" @click="evalFileInput?.click()">Import
                  JSON</n-button>
                <n-button type="error" secondary :disabled="!selectedConfig.eval || evalLocked"
                  @click="deleteConfig('eval')">Delete</n-button>
                <input ref="evalFileInput" type="file" accept=".json,application/json" hidden
                  @change="importConfig('eval', $event)" />
              </n-flex>
              <n-card size="small">
                <task-config-form kind="eval" v-model="evaluation" :disabled="evalLocked" />
                <n-alert v-if="validationError.eval" type="error">{{ validationError.eval }}</n-alert>
                <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="form-actions">
                  <n-flex :size="12">
                    <n-popconfirm placement="bottom" :style="{ maxWidth: '360px', overflowWrap: 'anywhere' }"
                      :show="confirmStart === 'eval'" positive-text="Start" negative-text="Cancel"
                      @update:show="value => { if (!value) confirmStart = null }" @positive-click="confirm('eval')">
                      <template #trigger><n-button type="info" :loading="submitting.eval" :disabled="submitting.eval"
                          @click="start('eval')">Start task</n-button></template>
                      <span>Start evaluation task? This will send requests to <strong>{{ connection.url }}</strong>
                        using
                        <strong>{{ connection.model }}</strong>.</span>
                    </n-popconfirm>
                    <n-button @click="previewPayload('eval')">Preview payload</n-button><n-button
                      @click="saveConfig('eval')">Save</n-button><n-button quaternary type="info"
                      @click="exportConfig('eval')">Export JSON</n-button>
                  </n-flex>
                  <n-button dashed :disabled="evalLocked" @click="resetDraft('eval')"><template #icon><n-icon
                        :component="ArrowUndo" /></template>Reset</n-button>
                </n-flex>
              </n-card>
            </n-flex>
          </n-tab-pane>
        </n-tabs>
      </n-card>
    </n-flex>
  </n-flex>
  <n-modal v-model:show="preview" preset="card" title="Request payload (API key masked)"
    :style="{ width: '800px', maxWidth: '94vw' }">
    <div ref="payloadEl" class="payload-preview" />
  </n-modal>
</template>
<style scoped>
h1 {
  margin: 8px 0;
  font-size: 30px;
  letter-spacing: -.7px;
}

p {
  margin: 6px 0;
}

/* NFlex lays the two cards out; each card takes an equal share of the row. */
/* NFlex has no item wrapper, so the share is set on the cards themselves. */
.main-col {
  flex: 1 1 0;
  min-width: 0;
}

/* Connection form rows: spacing between rows, and the 2.5:1 split of the key row. */
.form-row+.form-row {
  margin-top: 4px;
}

.col-wide {
  flex: 5 1 0;
  min-width: 0;
}

.col-narrow {
  flex: 2 1 0;
  min-width: 0;
}

.library-select {
  flex: 1;
  min-width: 220px;
}

.form-alert {
  margin-top: 12px;
}

.form-actions {
  margin-top: 16px;
}

.switch-label {
  font-size: 12px;
}

.task-log {
  margin: 0;
  max-height: 360px;
  overflow: auto;
  padding: 12px;
  border-radius: 6px;
  background: rgba(128, 128, 128, 0.12);
  font: 12px/1.6 v-mono, ui-monospace, Consolas, monospace;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* A task's name and id line, set in the Active-task card. */
.task-summary :deep(strong) {
  font-size: 16px;
}

.task-summary :deep(.muted) {
  font-size: 14px;
}

.payload-preview :deep(.vditor-reset) {
  font-size: 14px;
  padding: 0;
}

.payload-preview :deep(.vditor-reset > :first-child) {
  margin-top: 0;
}

/* A payload is read line by line, so long values wrap instead of scrolling sideways. */
.payload-preview :deep(.vditor-reset pre > code) {
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* Below this width the columns stack instead of sharing the row. */
@media (max-width: 1000px) {
  .main-col {
    flex-basis: 100%;
  }
}
</style>
