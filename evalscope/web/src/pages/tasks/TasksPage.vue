<script lang="ts" setup>
import { computed, h, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowUndo, Refresh } from '@vicons/ionicons-v5'
import { useRoute } from 'vue-router'
import { NAlert, NButton, NCard, NCheckbox, NEmpty, NFlex, NForm, NFormItem, NGrid, NGi, NIcon, NInput, NModal, NSelect, NSwitch, NTag, useDialog, useMessage } from 'naive-ui'
import type { ActiveTaskInfo, EvalInvokeResponse } from '../../api/generated/contracts'
import TaskConfigForm from './TaskConfigForm.vue'
import TaskMonitor from './TaskMonitor.vue'
import { createEvalDraft, createPerfDraft, buildEvalPayload, buildPerfPayload, validateDraft, type TaskKind, type EvalDraft, type PerfDraft } from './taskConfig'
import { activeTasks, submitTask, TaskHttpError } from './taskApi'

interface Connection { model: string; url: string; apiKey: string; alias: string; api: 'openai' | 'local' }
interface SavedConnection { id: string; name: string; value: Connection; rememberKey: boolean }
interface ConfigEntry<T> { id: string; name: string; value: T }
/** One saved task form. Entries live under exactly one kind in ConfigLibrary. */
type EvalConfig = ConfigEntry<EvalDraft>
type PerfConfig = ConfigEntry<PerfDraft>
interface ConfigLibrary { version: 1; eval: EvalConfig[]; perf: PerfConfig[] }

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
const message = useMessage()
const dialog = useDialog()
const defaults = (): Connection => ({ model: '', url: '', apiKey: '', alias: '', api: 'openai' })
const connection = ref<Connection>(defaults())
const evaluation = ref<EvalDraft>(createEvalDraft())
const performance = ref<PerfDraft>(createPerfDraft())
const rememberKey = ref(false)
const storageError = ref('')
const validationError = ref<Record<TaskKind, string>>({ eval: '', perf: '' })
const active = ref<ActiveTaskInfo[]>([])
const activeError = ref('')
const tasks = ref<Record<TaskKind, string>>({ eval: '', perf: '' })
const submitting = ref<Record<TaskKind, boolean>>({ eval: false, perf: false })
const results = ref<Partial<Record<TaskKind, EvalInvokeResponse>>>({})
const fileInput = ref<HTMLInputElement>()
const evalFileInput = ref<HTMLInputElement>()
const connectionFileInput = ref<HTMLInputElement>()
const preview = ref(false)
const payloadText = ref('')

// Connection library state (stored inside the Model connection card).
const savedConnections = ref<SavedConnection[]>([])
const selectedConnection = ref<string | null>(null)
// Task-config library state: one independent list per task kind (Evaluation / Performance card).
const configs = ref<ConfigLibrary>({ version: 1, eval: [], perf: [] })
const selectedConfig = ref<Record<TaskKind, string | null>>({ eval: null, perf: null })

let timer: ReturnType<typeof setTimeout> | undefined
let activeController: AbortController | undefined
const submissions = new Set<AbortController>()
let disposed = false
let suppressCredentialClear = false
const busy = computed(() => submitting.value.eval || submitting.value.perf)
// Each card has an edit switch. A form is read-only when its switch is off;
// the library controls (load / import / delete) follow the same switch because
// they rewrite the form. Starting a task stays available either way, and a
// form is always locked while its own task is being submitted.
const editing = ref<{ connection: boolean; eval: boolean; perf: boolean }>({ connection: true, eval: true, perf: true })
const connectionLocked = computed(() => !editing.value.connection || busy.value)
const evalLocked = computed(() => !editing.value.eval || submitting.value.eval)
const perfLocked = computed(() => !editing.value.perf || submitting.value.perf)

function readLibrary<T>(key: string): T[] {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed as T[] : []
  } catch { return [] }
}
function writeLibrary(key: string, value: unknown) {
  try { localStorage.setItem(key, JSON.stringify(value)); storageError.value = '' } catch { storageError.value = 'Browser storage is unavailable. Saved entries will not survive a reload.' }
}
function readObject(raw: unknown): Record<string, unknown> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('Expected a JSON object')
  return raw as Record<string, unknown>
}
function normalizeConnection(raw: unknown): Connection {
  const obj = readObject(raw)
  const value = defaults()
  for (const key of ['model', 'url', 'apiKey', 'alias'] as const) if (typeof obj[key] === 'string') value[key] = obj[key]
  value.api = obj.api === 'local' ? 'local' : 'openai'
  return value
}
function normalizeDraft<T extends object>(defaults: T, raw: unknown): T {
  const obj = readObject(raw)
  const merged = { ...defaults } as Record<string, unknown>
  for (const [key, value] of Object.entries(defaults)) if (typeof obj[key] === typeof value || (value === null && (obj[key] === null || typeof obj[key] === 'number'))) merged[key] = obj[key]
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
        eval: Array.isArray(data.eval) ? data.eval.map(e => normalizeConfig('eval', e) as EvalConfig) : [],
        perf: Array.isArray(data.perf) ? data.perf.map(e => normalizeConfig('perf', e) as PerfConfig) : [],
      }
    } catch { return empty }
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
  } catch { return empty }
}
function normalizeSavedConnection(raw: unknown): SavedConnection {
  const obj = readObject(raw)
  if (typeof obj.id !== 'string' || typeof obj.name !== 'string') throw new Error('Invalid connection entry')
  return { id: obj.id, name: obj.name, value: normalizeConnection(obj.value), rememberKey: obj.rememberKey === true }
}
function persistWorkspace() {
  try {
    localStorage.setItem(WORKSPACE_KEY, JSON.stringify({ version: 1, connection: { ...connection.value, apiKey: rememberKey.value ? connection.value.apiKey : '' }, rememberKey: rememberKey.value, evaluation: evaluation.value, performance: performance.value, tasks: { ...tasks.value } }))
    storageError.value = ''
  } catch { storageError.value = 'Browser storage is unavailable. Configurations will not survive a reload.' }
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
function origin(url: string) { try { return new URL(url).origin } catch { return url.trim() } }
watch(() => [connection.value.url, connection.value.api], (next, previous) => { if (!suppressCredentialClear && (origin(next[0]!) !== origin(previous[0]!) || next[1] !== previous[1])) connection.value.apiKey = '' }, { flush: 'sync' })

// Restore workspace + libraries.
savedConnections.value = readLibrary<SavedConnection>(CONNECTIONS_KEY).map(normalizeSavedConnection)
configs.value = loadConfigLibrary()
try {
  const saved = localStorage.getItem(WORKSPACE_KEY)
  if (saved) {
    const data = readObject(JSON.parse(saved))
    rememberKey.value = data.rememberKey === true
    const restored = normalizeConnection(data.connection)
    if (!rememberKey.value) restored.apiKey = ''
    assignConnection(restored)
    evaluation.value = normalizeDraft(createEvalDraft(), data.evaluation)
    performance.value = normalizeDraft(createPerfDraft(), data.performance)
    const ids = data.tasks && typeof data.tasks === 'object' ? data.tasks as Record<string, unknown> : {}
    if (typeof ids.eval === 'string') tasks.value.eval = ids.eval
    if (typeof ids.perf === 'string') tasks.value.perf = ids.perf
  }
} catch { storageError.value = 'Saved task settings could not be read. Defaults are in use; the saved entry has not been deleted.' }
if (typeof route.query.model === 'string') connection.value.model = route.query.model
if (typeof route.query.dataset === 'string') evaluation.value.datasets = route.query.dataset
watch([connection, evaluation, performance, rememberKey, tasks], persistWorkspace, { deep: true })

function makePayload(kind: TaskKind): Record<string, unknown> {
  if (!connection.value.model.trim()) throw new Error('Model name is required')
  if (connection.value.api === 'local' && kind === 'eval') throw new Error('Evaluation tasks require an OpenAI-compatible endpoint; use a model server for local weights.')
  if (connection.value.api === 'openai') {
    let url: URL
    try { url = new URL(connection.value.url.trim()) } catch { throw new Error('Enter a valid HTTP(S) endpoint URL') }
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error('Use an HTTP(S) URL without embedded credentials')
  }
  validateDraft(kind, kind === 'eval' ? evaluation.value : performance.value)
  const data = kind === 'eval' ? buildEvalPayload(evaluation.value) : buildPerfPayload(performance.value)
  data.model = connection.value.model.trim()
  if (kind === 'perf') data.api = connection.value.api
  if (connection.value.api === 'openai') { data[kind === 'eval' ? 'api_url' : 'url'] = connection.value.url.trim(); if (connection.value.apiKey) data.api_key = connection.value.apiKey }
  if (connection.value.alias.trim()) data.alias = connection.value.alias.trim()
  return data
}
function previewPayload(kind: TaskKind) {
  try { const data = makePayload(kind); if (data.api_key) data.api_key = '********'; payloadText.value = JSON.stringify(data, null, 2); preview.value = true; validationError.value[kind] = '' }
  catch (e) { validationError.value[kind] = e instanceof Error ? e.message : String(e) }
}
function start(kind: TaskKind) {
  let data: Record<string, unknown>
  try { data = makePayload(kind); validationError.value[kind] = '' } catch (e) { validationError.value[kind] = e instanceof Error ? e.message : String(e); return }
  dialog.info({ title: `Start ${kind === 'eval' ? 'evaluation' : 'performance'} task?`, content: `This will send requests to ${connection.value.api === 'local' ? 'a local model' : connection.value.url} using ${connection.value.model}.`, positiveText: 'Start task', negativeText: 'Cancel', onPositiveClick: () => { void launch(kind, data) } })
}
async function launch(kind: TaskKind, data: Record<string, unknown>) {
  const id = `${kind}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
  tasks.value[kind] = id; results.value[kind] = undefined; submitting.value[kind] = true
  const controller = new AbortController(); submissions.add(controller)
  try { results.value[kind] = await submitTask(kind, id, data, controller.signal) }
  catch (e) {
    if (disposed) return
    const rejected = e instanceof TaskHttpError && [400, 409, 422].includes(e.status)
    results.value[kind] = { task_id: id, status: 'error', error: rejected ? e.message : 'The submission connection was interrupted. The server may still be running this task; check its status before retrying.' }
  } finally { submitting.value[kind] = false; submissions.delete(controller); if (!disposed) void refreshActive() }
}
async function refreshActive() {
  clearTimeout(timer)
  activeController?.abort()
  const current = new AbortController(); activeController = current
  try { const response = await activeTasks(current.signal); if (!current.signal.aborted) { active.value = response.tasks; activeError.value = '' } }
  catch (e) { if (!current.signal.aborted) activeError.value = e instanceof Error ? e.message : String(e) }
  finally { if (!disposed && !current.signal.aborted) timer = setTimeout(() => { void refreshActive() }, 5000) }
}
function inspect(task: ActiveTaskInfo) { if (task.kind !== 'eval' && task.kind !== 'perf') return; tasks.value[task.kind] = task.task_id }

function promptName(title: string, initial: string): Promise<string | null> {
  return new Promise(resolve => {
    const name = ref(initial.trim())
    dialog.create({
      title,
      content: () => h(NInput, { value: name.value, placeholder: 'Configuration name', autofocus: true, 'onUpdate:value': (v: string) => { name.value = v }, onKeyup: (e: KeyboardEvent) => { if (e.key === 'Enter' && name.value.trim()) { dialog.destroyAll(); resolve(name.value.trim()) } } }),
      positiveText: 'Save', negativeText: 'Cancel',
      onPositiveClick: () => { if (!name.value.trim()) { message.warning('Enter a name'); return false } resolve(name.value.trim()) },
      onNegativeClick: () => { resolve(null) },
      onClose: () => { resolve(null) },
    })
  })
}
// --- Connection library (Model connection card) ------------------------------
async function saveConnection() {
  const current = savedConnections.value.find(c => c.id === selectedConnection.value)
  const name = await promptName('Save model connection', current?.name ?? '')
  if (name === null) return
  // Same name as the selected entry overwrites it; a different name creates a new entry.
  const overwrite = current && name === current.name
  const id = overwrite ? current.id : crypto.randomUUID()
  const entry: SavedConnection = { id, name, value: { ...connection.value, apiKey: rememberKey.value ? connection.value.apiKey : '' }, rememberKey: rememberKey.value }
  savedConnections.value = [...savedConnections.value.filter(c => c.id !== id), entry]
  writeLibrary(CONNECTIONS_KEY, savedConnections.value)
  selectedConnection.value = id
  message.success(overwrite ? 'Connection updated' : 'Connection saved')
}
function loadConnection(id: string) {
  const entry = savedConnections.value.find(c => c.id === id)
  if (!entry) return
  assignConnection(entry.value)
  rememberKey.value = entry.rememberKey
  selectedConnection.value = id
}
function deleteConnection() {
  if (!selectedConnection.value) return
  dialog.warning({ title: 'Delete connection?', content: 'Only the saved browser entry is deleted.', positiveText: 'Delete', negativeText: 'Cancel', onPositiveClick: () => { savedConnections.value = savedConnections.value.filter(c => c.id !== selectedConnection.value); writeLibrary(CONNECTIONS_KEY, savedConnections.value); selectedConnection.value = null } })
}

// --- Task-config library (Configuration card) ---------------------------------
function draftOf(kind: TaskKind): EvalDraft | PerfDraft { return kind === 'eval' ? evaluation.value : performance.value }
function setDraft(kind: TaskKind, value: EvalDraft | PerfDraft) { if (kind === 'eval') evaluation.value = value as EvalDraft; else performance.value = value as PerfDraft }
function entriesOf(kind: TaskKind) { return kind === 'eval' ? configs.value.eval : configs.value.perf }
async function saveConfig(kind: TaskKind) {
  const current = entriesOf(kind).find(e => e.id === selectedConfig.value[kind])
  const name = await promptName(`Save ${kind === 'eval' ? 'evaluation' : 'performance'} configuration`, current?.name ?? '')
  if (name === null) return
  // Same name as the selected entry overwrites it; a different name creates a new entry.
  const overwrite = current && name === current.name
  const id = overwrite ? current.id : crypto.randomUUID()
  const entry = { id, name, value: JSON.parse(JSON.stringify(draftOf(kind))) }
  const next = [...entriesOf(kind).filter(e => e.id !== id), entry]
  if (kind === 'eval') configs.value.eval = next as EvalConfig[]; else configs.value.perf = next as PerfConfig[]
  writeLibrary(CONFIGS_KEY, configs.value)
  selectedConfig.value[kind] = id
  message.success(overwrite ? 'Configuration updated' : 'Configuration saved')
}
function loadConfig(kind: TaskKind, id: string) {
  const entry = entriesOf(kind).find(e => e.id === id)
  if (!entry) return
  setDraft(kind, JSON.parse(JSON.stringify(entry.value)))
  selectedConfig.value[kind] = id
}
function deleteConfig(kind: TaskKind) {
  const id = selectedConfig.value[kind]
  if (!id) return
  dialog.warning({ title: 'Delete configuration?', content: 'Only the saved browser configuration is deleted. Server-side reports are unaffected.', positiveText: 'Delete', negativeText: 'Cancel', onPositiveClick: () => {
    if (kind === 'eval') configs.value.eval = configs.value.eval.filter(e => e.id !== id); else configs.value.perf = configs.value.perf.filter(e => e.id !== id)
    writeLibrary(CONFIGS_KEY, configs.value)
    selectedConfig.value[kind] = null
  } })
}
function exportConfig(kind: TaskKind) {
  // One kind only: the exported file carries this form plus its own saved entries.
  const value = { version: 1, kind, current: draftOf(kind), saved: entriesOf(kind) }
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }))
  const a = document.createElement('a'); a.href = url; a.download = `veval-${kind}-configuration.json`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
}
async function importConfig(kind: TaskKind, event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]; input.value = ''; if (!file) return
  try {
    if (file.size > 1024 * 1024) throw new Error('Configuration files must be smaller than 1 MB')
    const data = readObject(JSON.parse(await file.text()))
    if (data.version !== 1 || data.kind !== kind) throw new Error(`This file is not a ${kind} configuration`)
    const current = normalizeDraft(kind === 'eval' ? createEvalDraft() : createPerfDraft(), data.current)
    const saved = Array.isArray(data.saved) ? data.saved.map(e => normalizeConfig(kind, e)) : []
    dialog.info({ title: 'Import configuration?', content: `Replace this form and merge ${saved.length} saved ${kind} configurations?`, positiveText: 'Import', negativeText: 'Cancel', onPositiveClick: () => {
      setDraft(kind, current)
      const merged = new Map(entriesOf(kind).map(e => [e.id, e]))
      saved.forEach(e => merged.set(e.id, e))
      const next = [...merged.values()]
      if (kind === 'eval') configs.value.eval = next as EvalConfig[]; else configs.value.perf = next as PerfConfig[]
      writeLibrary(CONFIGS_KEY, configs.value)
      selectedConfig.value[kind] = null
      message.success('Configuration imported')
    } })
  } catch (e) { message.error(e instanceof Error ? e.message : String(e)) }
}
function exportConnections() {
  // Connection exports never include API keys, even when remember-key is on.
  const strip = (c: SavedConnection): SavedConnection => ({ ...c, value: { ...c.value, apiKey: '' }, rememberKey: false })
  const value = { version: 1, connection: { ...connection.value, apiKey: '' }, rememberKey: false, savedConnections: savedConnections.value.map(strip) }
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }))
  const a = document.createElement('a'); a.href = url; a.download = 'veval-connections.json'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
}
async function importConnections(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]; input.value = ''; if (!file) return
  try {
    if (file.size > 1024 * 1024) throw new Error('Files must be smaller than 1 MB')
    const data = readObject(JSON.parse(await file.text()))
    if (data.version !== 1) throw new Error('Unsupported file version')
    const current = normalizeConnection(data.connection)
    const library: SavedConnection[] = Array.isArray(data.savedConnections) ? data.savedConnections.map(normalizeSavedConnection).map(c => ({ ...c, value: { ...c.value, apiKey: '' }, rememberKey: false })) : []
    dialog.info({ title: 'Import connections?', content: `Apply the exported current connection and merge ${library.length} saved connections? API keys are never imported.`, positiveText: 'Import', negativeText: 'Cancel', onPositiveClick: () => { assignConnection({ ...current, apiKey: '' }); rememberKey.value = false; const merged = new Map(savedConnections.value.map(c => [c.id, c])); library.forEach(c => merged.set(c.id, c)); savedConnections.value = [...merged.values()]; writeLibrary(CONNECTIONS_KEY, savedConnections.value); message.success('Connections imported') } })
  } catch (e) { message.error(e instanceof Error ? e.message : String(e)) }
}
function resetDraft(kind: TaskKind) {
  dialog.warning({
    title: `Reset ${kind} configuration?`,
    content: 'Clear this form back to its defaults. Saved configurations are kept.',
    positiveText: 'Reset', negativeText: 'Cancel',
    onPositiveClick: () => {
      setDraft(kind, kind === 'eval' ? createEvalDraft() : createPerfDraft())
      selectedConfig.value[kind] = null
      validationError.value[kind] = ''
    },
  })
}
function resetConnection() {
  dialog.warning({ title: 'Reset model connection?', content: 'Clear the connection fields. Saved connection entries are kept.', positiveText: 'Reset', negativeText: 'Cancel', onPositiveClick: () => { assignConnection(defaults()); rememberKey.value = false; selectedConnection.value = null } })
}
onMounted(() => { void refreshActive() })
onBeforeUnmount(() => { disposed = true; clearTimeout(timer); activeController?.abort(); submissions.forEach(c => c.abort()) })
</script>
<template>
  <n-flex vertical :size="20">
    <div><h1>Tasks</h1><p class="muted">Configure model connections, launch evaluations or performance tests, and monitor progress.</p></div>
    <n-alert v-if="storageError" type="warning">{{ storageError }}</n-alert>
    <n-card title="Active tasks" :bordered="false">
      <template #header-extra><n-button dashed type="info" @click="refreshActive"><template #icon><n-icon :component="Refresh" /></template>Refresh</n-button></template>
      <n-alert v-if="activeError" type="warning">{{ activeError }}</n-alert>
      <n-empty v-else-if="!active.length" description="No active tasks" size="small" />
      <n-flex v-else vertical :size="12"><n-card v-for="task in active" :key="task.task_id" size="small"><n-flex align="center" justify="space-between"><n-flex vertical :size="4"><strong>{{ task.alias || task.model || task.task_id }}</strong><span class="muted">{{ task.task_id }} · {{ task.endpoint || 'Local' }}</span></n-flex><n-flex align="center"><n-tag :bordered="false" type="info">{{ task.kind }} · {{ task.status }}</n-tag><span>{{ task.percent === null ? '—' : `${Math.round(task.percent || 0)}%` }}</span><n-button size="small" @click="inspect(task)">Monitor</n-button></n-flex></n-flex></n-card></n-flex>
    </n-card>
    <n-card title="Model connection" :bordered="false">
      <template #header-extra>
        <n-flex align="center" :size="8"><span class="muted switch-label">Edit</span><n-switch v-model:value="editing.connection" size="small" /></n-flex>
      </template>
      <n-flex vertical :size="16">
        <n-flex align="center" :size="12" :wrap="true">
          <n-select :value="selectedConnection" :options="savedConnections.map(c => ({ label: c.name, value: c.id }))" placeholder="Load a saved connection" clearable :disabled="connectionLocked" class="library-select" @update:value="value => value && loadConnection(value)" />
          <n-button quaternary type="info" :disabled="connectionLocked" @click="connectionFileInput?.click()">Import JSON</n-button>
          <n-button type="error" secondary :disabled="!selectedConnection || connectionLocked" @click="deleteConnection">Delete</n-button>
          <input ref="connectionFileInput" type="file" accept=".json,application/json" hidden @change="importConnections" />
        </n-flex>
        <n-card size="small">
          <n-form label-placement="top" :disabled="connectionLocked">
            <n-grid cols="1 m:2" responsive="screen" :x-gap="20">
            <n-gi><n-form-item label="Model name"><n-input v-model:value="connection.model" placeholder="Model ID or local model path" /></n-form-item></n-gi>
            <n-gi><n-form-item label="Alias (optional)"><n-input v-model:value="connection.alias" placeholder="Display name for this run" /></n-form-item></n-gi>
            <n-gi><n-form-item label="API"><n-select v-model:value="connection.api" :options="[{label:'OpenAI-compatible',value:'openai'},{label:'Local model (performance only)',value:'local'}]" /></n-form-item></n-gi>
            <n-gi><n-form-item label="Endpoint URL"><n-input v-model:value="connection.url" :disabled="connection.api === 'local'" placeholder="http://127.0.0.1:8000/v1/chat/completions" /></n-form-item></n-gi>
            <n-gi><n-form-item label="API key"><n-input v-model:value="connection.apiKey" type="password" show-password-on="click" autocomplete="off" placeholder="Optional" :disabled="connection.api === 'local'" /></n-form-item></n-gi>
            <n-gi><n-form-item label="Credential storage"><n-checkbox v-model:checked="rememberKey">Remember API key on this browser</n-checkbox></n-form-item></n-gi>
          </n-grid>
          </n-form>
          <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="form-actions">
            <n-flex :size="12"><n-button @click="saveConnection">Save</n-button><n-button quaternary type="info" @click="exportConnections">Export JSON</n-button></n-flex>
            <n-button dashed :disabled="connectionLocked" @click="resetConnection"><template #icon><n-icon :component="ArrowUndo" /></template>Reset</n-button>
          </n-flex>
        </n-card>
        <n-alert v-if="rememberKey" type="warning">API keys saved here are stored unencrypted in this browser. JSON exports always omit keys.</n-alert>
      </n-flex>
    </n-card>
    <n-card title="Configuration" :bordered="false">
      <div class="config-columns">
          <n-flex vertical :size="20">
            <n-card title="Evaluation configuration" size="small">
              <template #header-extra>
                <n-flex align="center" :size="8"><span class="muted switch-label">Edit</span><n-switch v-model:value="editing.eval" size="small" /></n-flex>
              </template>
              <n-flex vertical :size="16">
            <n-flex align="center" :size="12" :wrap="true">
              <n-select :value="selectedConfig.eval" :options="configs.eval.map(e => ({ label: e.name, value: e.id }))" placeholder="Load a saved evaluation configuration" clearable :disabled="evalLocked" class="library-select" @update:value="value => value && loadConfig('eval', value)" />
              <n-button quaternary type="info" :disabled="evalLocked" @click="evalFileInput?.click()">Import JSON</n-button>
              <n-button type="error" secondary :disabled="!selectedConfig.eval || evalLocked" @click="deleteConfig('eval')">Delete</n-button>
              <input ref="evalFileInput" type="file" accept=".json,application/json" hidden @change="importConfig('eval', $event)" />
            </n-flex>
                <task-config-form kind="eval" v-model="evaluation" :disabled="evalLocked" />
                <n-alert v-if="validationError.eval" type="error">{{ validationError.eval }}</n-alert>
                <n-flex justify="space-between" align="center" :size="12" :wrap="true">
                  <n-flex :size="12"><n-button type="info" :loading="submitting.eval" :disabled="submitting.eval" @click="start('eval')">Start task</n-button><n-button @click="previewPayload('eval')">Preview payload</n-button><n-button @click="saveConfig('eval')">Save</n-button><n-button quaternary type="info" @click="exportConfig('eval')">Export JSON</n-button></n-flex>
                  <n-button dashed :disabled="evalLocked" @click="resetDraft('eval')"><template #icon><n-icon :component="ArrowUndo" /></template>Reset</n-button>
                </n-flex>
              </n-flex>
            </n-card>
            <task-monitor v-if="tasks.eval" :key="tasks.eval" :task-id="tasks.eval" kind="eval" :result="results.eval" :pending="submitting.eval" />
          </n-flex>
          <n-flex vertical :size="20">
            <n-card title="Performance configuration" size="small">
              <template #header-extra>
                <n-flex align="center" :size="8"><span class="muted switch-label">Edit</span><n-switch v-model:value="editing.perf" size="small" /></n-flex>
              </template>
              <n-flex vertical :size="16">
            <n-flex align="center" :size="12" :wrap="true">
              <n-select :value="selectedConfig.perf" :options="configs.perf.map(e => ({ label: e.name, value: e.id }))" placeholder="Load a saved performance configuration" clearable :disabled="perfLocked" class="library-select" @update:value="value => value && loadConfig('perf', value)" />
              <n-button quaternary type="info" :disabled="perfLocked" @click="fileInput?.click()">Import JSON</n-button>
              <n-button type="error" secondary :disabled="!selectedConfig.perf || perfLocked" @click="deleteConfig('perf')">Delete</n-button>
              <input ref="fileInput" type="file" accept=".json,application/json" hidden @change="importConfig('perf', $event)" />
            </n-flex>
                <task-config-form kind="perf" v-model="performance" :disabled="perfLocked" />
                <n-alert v-if="validationError.perf" type="error">{{ validationError.perf }}</n-alert>
                <n-flex justify="space-between" align="center" :size="12" :wrap="true">
                  <n-flex :size="12"><n-button type="info" :loading="submitting.perf" :disabled="submitting.perf" @click="start('perf')">Start task</n-button><n-button @click="previewPayload('perf')">Preview payload</n-button><n-button @click="saveConfig('perf')">Save</n-button><n-button quaternary type="info" @click="exportConfig('perf')">Export JSON</n-button></n-flex>
                  <n-button dashed :disabled="perfLocked" @click="resetDraft('perf')"><template #icon><n-icon :component="ArrowUndo" /></template>Reset</n-button>
                </n-flex>
              </n-flex>
            </n-card>
            <task-monitor v-if="tasks.perf" :key="tasks.perf" :task-id="tasks.perf" kind="perf" :result="results.perf" :pending="submitting.perf" />
          </n-flex>
        </div>
    </n-card>
  </n-flex>
  <n-modal v-model:show="preview" preset="card" title="Request payload (API key masked)" :style="{ width: '800px', maxWidth: '94vw' }"><pre class="payload-preview">{{ payloadText }}</pre></n-modal>
</template>
<style scoped>
h1 { margin: 8px 0; font-size: 30px; letter-spacing: -.7px; }
p { margin: 6px 0; }
.config-columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; align-items: start; }
.library-select { flex: 1; min-width: 220px; }
.library-name { flex: 1; min-width: 180px; }
.form-actions { margin-top: 16px; }
.switch-label { font-size: 12px; }
.payload-preview { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font: 12px/1.6 v-mono, monospace; }
@media (max-width: 1000px) { .config-columns { grid-template-columns: 1fr; } }
</style>
