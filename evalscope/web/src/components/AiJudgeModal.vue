<script lang="ts" setup>
import { ArrowUndo, HelpCircleOutline } from '@vicons/ionicons-v5'
import {
  NAlert,
  NButton,
  NCard,
  NCheckbox,
  NFlex,
  NForm,
  NFormItem,
  NIcon,
  NInput,
  NInputNumber,
  NModal,
  NPopover,
  NSelect,
  NSwitch,
  useDialog,
  useMessage,
} from 'naive-ui'
import { computed, h, onMounted, ref, useTemplateRef, watch } from 'vue'

export type AiJudgeApiFormat = 'openai' | 'anthropic'

export interface AiJudgeConfigValues {
  model: string
  apiFormat: AiJudgeApiFormat
  url: string
  apiKey: string
  concurrency: number
  includeReasoning: boolean
}

export interface AiJudgeTraceOption {
  id: string
  label: string
  conversationId: string
  repeat: number
  codingCount: number
}

export interface AiJudgeSingleTurnTarget {
  conversationId: string
  repeat: number
  turn: number
  traceLabel: string
}

export interface AiJudgeStartPayload {
  model: string
  apiFormat: AiJudgeApiFormat
  baseUrl: string
  apiKey: string
  concurrency: number
  includeReasoning: boolean
  conversationId?: string
  repeat?: number
  turn?: number
}

interface SavedAiJudgeConfig {
  id: string
  name: string
  value: AiJudgeConfigValues
  rememberKey: boolean
}

const WORKSPACE_KEY = 'veval-ai-judge-workspace-v1'
const CONFIGS_KEY = 'veval-ai-judge-configs-v1'
const ALL_SCOPE = '__all__'

const apiFormatOptions: Array<{ label: string; value: AiJudgeApiFormat }> = [
  { label: 'OpenAI (/chat/completions)', value: 'openai' },
  { label: 'Anthropic (/v1/messages)', value: 'anthropic' },
]

const props = defineProps<{
  show: boolean
  totalCodingCount: number
  traceOptions: AiJudgeTraceOption[]
  defaultTraceId?: string | null
  targetTurn?: AiJudgeSingleTurnTarget | null
  existingModel?: string | null
  existingApiFormat?: AiJudgeApiFormat | null
  existingEndpoint?: string | null
  existingIncludeReasoning?: boolean
  existingExists?: boolean
  submitting?: boolean
  submitError?: string
}>()

const emit = defineEmits<{
  'update:show': [value: boolean]
  start: [payload: AiJudgeStartPayload]
}>()

const message = useMessage()
const dialog = useDialog()

const defaultValues = (): AiJudgeConfigValues => ({
  model: '',
  apiFormat: 'openai',
  url: '',
  apiKey: '',
  concurrency: 4,
  includeReasoning: false,
})

const form = ref<AiJudgeConfigValues>(defaultValues())
const rememberKey = ref(true)
const savedConfigs = ref<SavedAiJudgeConfig[]>([])
const selectedConfigId = ref<string | null>(null)
const storageError = ref('')
const fileInput = useTemplateRef('fileInput')
const scope = ref<string>(ALL_SCOPE)
let hydrated = false

function clampConcurrency(raw: unknown): number {
  const n = typeof raw === 'number' && Number.isFinite(raw) ? Math.round(raw) : 4
  return Math.max(1, Math.min(32, n))
}

function readObject(raw: unknown): Record<string, unknown> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('Expected a JSON object')
  return raw as Record<string, unknown>
}

function normalizeValues(raw: unknown): AiJudgeConfigValues {
  const obj = readObject(raw)
  const base = defaultValues()
  if (typeof obj.model === 'string') base.model = obj.model
  if (obj.apiFormat === 'openai' || obj.apiFormat === 'anthropic') base.apiFormat = obj.apiFormat
  if (typeof obj.url === 'string') base.url = obj.url
  if (typeof obj.apiKey === 'string') base.apiKey = obj.apiKey
  if (typeof obj.concurrency === 'number') base.concurrency = clampConcurrency(obj.concurrency)
  if (typeof obj.includeReasoning === 'boolean') base.includeReasoning = obj.includeReasoning
  return base
}

function readLibrary(): SavedAiJudgeConfig[] {
  try {
    const raw = localStorage.getItem(CONFIGS_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed
      .map((item): SavedAiJudgeConfig | null => {
        try {
          const obj = readObject(item)
          if (typeof obj.id !== 'string' || typeof obj.name !== 'string') return null
          return {
            id: obj.id,
            name: obj.name,
            value: normalizeValues(obj.value),
            rememberKey: Boolean(obj.rememberKey),
          }
        } catch {
          return null
        }
      })
      .filter((item): item is SavedAiJudgeConfig => item !== null)
  } catch {
    return []
  }
}

function writeStorage(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value))
    storageError.value = ''
  } catch {
    storageError.value = 'Browser storage is unavailable. Saved entries will not survive a reload.'
  }
}

function persistWorkspace(): void {
  if (!hydrated) return
  writeStorage(WORKSPACE_KEY, {
    version: 1,
    value: {
      ...form.value,
      concurrency: clampConcurrency(form.value.concurrency),
      apiKey: rememberKey.value ? form.value.apiKey : '',
    },
    rememberKey: rememberKey.value,
    selectedConfigId: selectedConfigId.value,
  })
}

function hydrateFromStorage(): void {
  savedConfigs.value = readLibrary()
  try {
    const raw = localStorage.getItem(WORKSPACE_KEY)
    if (raw) {
      const obj = readObject(JSON.parse(raw))
      const savedRemember = typeof obj.rememberKey === 'boolean' ? obj.rememberKey : true
      rememberKey.value = savedRemember
      const vals = normalizeValues(obj.value)
      form.value = { ...vals, apiKey: savedRemember ? vals.apiKey : '' }
      selectedConfigId.value =
        typeof obj.selectedConfigId === 'string' && savedConfigs.value.some((c) => c.id === obj.selectedConfigId)
          ? obj.selectedConfigId
          : null
    }
  } catch {
    // Ignore malformed workspace entries and keep defaults.
  }
  hydrated = true
}

onMounted(hydrateFromStorage)

watch([form, rememberKey, selectedConfigId], persistWorkspace, { deep: true })

function resolveDefaultScope(options: AiJudgeTraceOption[] = props.traceOptions): string {
  if (!props.defaultTraceId) return ALL_SCOPE
  const preferred = options.find((t) => t.id === props.defaultTraceId && t.codingCount > 0)
  return preferred ? preferred.id : ALL_SCOPE
}

watch(
  () => props.show,
  (open) => {
    if (!open) return
    if (!hydrated) hydrateFromStorage()
    if (!form.value.model.trim() && !form.value.url.trim() && (props.existingModel || props.existingEndpoint)) {
      form.value = {
        ...form.value,
        model: props.existingModel ?? '',
        apiFormat: props.existingApiFormat === 'anthropic' ? 'anthropic' : 'openai',
        url: props.existingEndpoint ?? '',
        includeReasoning: Boolean(props.existingIncludeReasoning),
      }
    }
    scope.value = resolveDefaultScope()
  },
)

watch(
  () => props.traceOptions,
  (options) => {
    if (!props.show || scope.value === ALL_SCOPE) return
    if (!options.some((t) => t.id === scope.value && t.codingCount > 0)) {
      scope.value = resolveDefaultScope(options)
    }
  },
)

function promptName(title: string, initial: string): Promise<string | null> {
  return new Promise((resolve) => {
    const name = ref(initial.trim())
    const handle = dialog.create({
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
              handle.destroy()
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
      onNegativeClick: () => resolve(null),
      onClose: () => resolve(null),
    })
  })
}

async function saveCurrentConfig(): Promise<void> {
  const current = savedConfigs.value.find((c) => c.id === selectedConfigId.value)
  const name = await promptName('Save AI Judge configuration', current?.name ?? form.value.model.trim())
  if (name === null) return
  const overwrite = Boolean(current && name === current.name)
  const id = overwrite && current ? current.id : crypto.randomUUID()
  const entry: SavedAiJudgeConfig = {
    id,
    name,
    value: {
      ...form.value,
      concurrency: clampConcurrency(form.value.concurrency),
      apiKey: rememberKey.value ? form.value.apiKey : '',
    },
    rememberKey: rememberKey.value,
  }
  savedConfigs.value = [...savedConfigs.value.filter((c) => c.id !== id), entry]
  writeStorage(CONFIGS_KEY, savedConfigs.value)
  selectedConfigId.value = id
  message.success(overwrite ? 'Configuration updated' : 'Configuration saved')
}

function loadSavedConfig(id: string): void {
  const entry = savedConfigs.value.find((c) => c.id === id)
  if (!entry) return
  form.value = { ...entry.value, concurrency: clampConcurrency(entry.value.concurrency) }
  rememberKey.value = entry.rememberKey
  selectedConfigId.value = id
}

function deleteSavedConfig(): void {
  if (!selectedConfigId.value) return
  dialog.warning({
    title: 'Delete configuration?',
    content: 'Only the saved browser entry is deleted. Server-side inline_ai_judge.json files are unaffected.',
    positiveText: 'Delete',
    negativeText: 'Cancel',
    onPositiveClick: () => {
      savedConfigs.value = savedConfigs.value.filter((c) => c.id !== selectedConfigId.value)
      writeStorage(CONFIGS_KEY, savedConfigs.value)
      selectedConfigId.value = null
    },
  })
}

function exportConfigs(): void {
  // Exports never include API keys, even when remember-key is on.
  const strip = (c: SavedAiJudgeConfig): SavedAiJudgeConfig => ({
    ...c,
    value: { ...c.value, apiKey: '' },
    rememberKey: false,
  })
  const payload = {
    version: 1,
    current: { ...form.value, concurrency: clampConcurrency(form.value.concurrency), apiKey: '' },
    rememberKey: false,
    saved: savedConfigs.value.map(strip),
  }
  const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' }))
  const a = document.createElement('a')
  a.href = url
  a.download = 'veval-ai-judge-configs.json'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function importConfigs(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  try {
    if (file.size > 1024 * 1024) throw new Error('Files must be smaller than 1 MB')
    const data = readObject(JSON.parse(await file.text()))
    if (data.version !== 1) throw new Error('Unsupported AI Judge configuration file version')
    const current = data.current ? normalizeValues(data.current) : null
    const rawSaved = Array.isArray(data.saved) ? data.saved : []
    const imported: SavedAiJudgeConfig[] = rawSaved.map((item) => {
      const obj = readObject(item)
      if (typeof obj.id !== 'string' || typeof obj.name !== 'string') throw new Error('Invalid configuration entry')
      return { id: obj.id, name: obj.name, value: normalizeValues(obj.value), rememberKey: Boolean(obj.rememberKey) }
    })
    dialog.info({
      title: 'Import AI Judge configurations?',
      content: `Replace current fields and merge ${imported.length} saved configuration(s)?`,
      positiveText: 'Import',
      negativeText: 'Cancel',
      onPositiveClick: () => {
        if (current) {
          form.value = current
          rememberKey.value = Boolean(data.rememberKey ?? current.apiKey)
        }
        const merged = new Map(savedConfigs.value.map((c) => [c.id, c]))
        for (const item of imported) merged.set(item.id, item)
        savedConfigs.value = [...merged.values()]
        writeStorage(CONFIGS_KEY, savedConfigs.value)
        selectedConfigId.value = null
        message.success('Configurations imported')
      },
    })
  } catch (e) {
    message.error(e instanceof Error ? e.message : String(e))
  }
}

function resetForm(): void {
  form.value = defaultValues()
  rememberKey.value = true
  selectedConfigId.value = null
}

const scopeOptions = computed(() => [
  {
    label:
      props.traceOptions.length > 0
        ? `All traces (${props.traceOptions.length}) · ${props.totalCodingCount} coding turns`
        : `All traces · ${props.totalCodingCount} coding turns`,
    value: ALL_SCOPE,
  },
  ...props.traceOptions.map((trace) => ({
    label: `${trace.label} · ${trace.codingCount} coding turns`,
    value: trace.id,
    disabled: trace.codingCount === 0,
  })),
])
const selectedTrace = computed(() =>
  scope.value === ALL_SCOPE ? null : (props.traceOptions.find((t) => t.id === scope.value) ?? null),
)
const isSingleTurnMode = computed(() => props.targetTurn != null)
const modalTitle = computed(() =>
  props.targetTurn ? `AI Judge · Re-judge Turn #${props.targetTurn.turn}` : 'AI Judge',
)
const willOverwrite = computed(() => {
  if (isSingleTurnMode.value) return false
  if (!props.existingExists || !props.existingModel) return false
  const nextModel = form.value.model.trim()
  if (!nextModel) return false
  return nextModel !== props.existingModel || form.value.includeReasoning !== Boolean(props.existingIncludeReasoning)
})
const endpointPlaceholder = computed(() =>
  form.value.apiFormat === 'anthropic'
    ? 'https://api.anthropic.com/v1/messages'
    : 'http://127.0.0.1:8000/v1/chat/completions',
)
const canStart = computed(
  () =>
    Boolean(form.value.model.trim() && form.value.url.trim()) &&
    (isSingleTurnMode.value ||
      (props.totalCodingCount > 0 && (scope.value === ALL_SCOPE || (selectedTrace.value?.codingCount ?? 0) > 0))) &&
    !props.submitting,
)

function handleStart(): void {
  if (!canStart.value) return
  persistWorkspace()
  if (props.targetTurn) {
    emit('start', {
      model: form.value.model.trim(),
      apiFormat: form.value.apiFormat,
      baseUrl: form.value.url.trim(),
      apiKey: form.value.apiKey,
      concurrency: 1,
      includeReasoning: form.value.includeReasoning,
      conversationId: props.targetTurn.conversationId,
      repeat: props.targetTurn.repeat,
      turn: props.targetTurn.turn,
    })
    return
  }
  const target = selectedTrace.value
  emit('start', {
    model: form.value.model.trim(),
    apiFormat: form.value.apiFormat,
    baseUrl: form.value.url.trim(),
    apiKey: form.value.apiKey,
    concurrency: clampConcurrency(form.value.concurrency),
    includeReasoning: form.value.includeReasoning,
    conversationId: target?.conversationId,
    repeat: target?.repeat,
  })
}
</script>

<template>
  <n-modal
    :show="show"
    preset="card"
    :title="modalTitle"
    :style="{ width: '660px', maxWidth: '94vw' }"
    :mask-closable="!submitting"
    @update:show="emit('update:show', $event)"
  >
    <n-flex vertical :size="16">
      <n-alert v-if="storageError" type="warning">{{ storageError }}</n-alert>

      <n-flex align="center" :size="12" :wrap="true">
        <n-select
          :value="selectedConfigId"
          :options="savedConfigs.map((c) => ({ label: c.name, value: c.id }))"
          placeholder="Load a saved AI Judge configuration"
          clearable
          class="library-select"
          @update:value="(value: string | null) => (value ? loadSavedConfig(value) : (selectedConfigId = null))"
        />
        <n-button quaternary type="info" @click="fileInput?.click()">Import JSON</n-button>
        <n-button type="error" secondary :disabled="!selectedConfigId" @click="deleteSavedConfig">Delete</n-button>
        <input ref="fileInput" type="file" accept=".json,application/json" hidden @change="importConfigs" />
      </n-flex>

      <n-card size="small">
        <n-form label-placement="top" :show-feedback="false">
          <n-flex :size="16" :wrap="false" class="form-row">
            <div class="col-wide">
              <n-form-item label="Model name" required>
                <n-input v-model:value="form.model" placeholder="Model ID or local model path" />
              </n-form-item>
            </div>
            <div class="col-format">
              <n-form-item label="API format">
                <n-select v-model:value="form.apiFormat" :options="apiFormatOptions" />
              </n-form-item>
            </div>
          </n-flex>
          <div class="form-row">
            <n-form-item label="Endpoint URL" required>
              <n-input v-model:value="form.url" :placeholder="endpointPlaceholder" />
            </n-form-item>
          </div>
          <n-flex :size="20" :wrap="false" class="form-row">
            <div class="col-wide">
              <n-form-item label="API key">
                <n-input
                  v-model:value="form.apiKey"
                  type="password"
                  show-password-on="click"
                  autocomplete="off"
                  placeholder="Optional"
                />
              </n-form-item>
            </div>
            <div class="col-narrow">
              <n-form-item label="Credential storage">
                <n-checkbox v-model:checked="rememberKey">Remember API key on this browser</n-checkbox>
              </n-form-item>
            </div>
          </n-flex>
          <n-alert v-if="rememberKey" type="warning" class="form-row">
            API keys saved here are stored unencrypted in this browser. JSON exports and server-side
            <code>inline_ai_judge.json</code> always omit keys.
          </n-alert>
          <n-flex :size="20" :wrap="false" class="form-row">
            <div class="col-narrow">
              <n-form-item label="Concurrency">
                <n-input-number v-model:value="form.concurrency" :min="1" :max="32" :precision="0" style="width: 100%" />
              </n-form-item>
            </div>
            <div class="col-wide">
              <n-form-item label="Include reasoning_content">
                <n-flex align="center" :size="10">
                  <n-switch v-model:value="form.includeReasoning" />
                  <span class="muted hint-text">Off by default to avoid verbosity bias</span>
                </n-flex>
              </n-form-item>
            </div>
          </n-flex>
        </n-form>

        <n-flex justify="space-between" align="center" :size="12" :wrap="true" class="form-actions">
          <n-flex :size="12">
            <n-button @click="saveCurrentConfig">Save</n-button>
            <n-button quaternary type="info" @click="exportConfigs">Export JSON</n-button>
          </n-flex>
          <n-button dashed @click="resetForm">
            <template #icon><n-icon :component="ArrowUndo" /></template>
            Reset
          </n-button>
        </n-flex>
      </n-card>

      <n-card size="small" title="Scope">
        <div v-if="targetTurn" class="single-turn-scope">
          <span>
            Re-judge single turn: <strong>{{ targetTurn.traceLabel }}</strong> · <strong>Turn #{{ targetTurn.turn }}</strong>
          </span>
          <span class="muted hint-text">Other judged turns in <code>inline_ai_judge.json</code> will be preserved.</span>
        </div>
        <n-select v-else v-model:value="scope" :options="scopeOptions" filterable />
      </n-card>

      <n-alert v-if="willOverwrite" type="warning">
        Existing results were scored with <code>{{ existingModel }}</code>
        (reasoning: {{ existingIncludeReasoning ? 'on' : 'off' }}). Starting with the current settings will overwrite
        <code>inline_ai_judge.json</code> once new scores arrive.
      </n-alert>

      <n-alert v-if="submitError" type="error">{{ submitError }}</n-alert>
    </n-flex>

    <template #footer>
      <n-flex justify="space-between" align="center" :size="10">
        <n-popover trigger="hover" placement="top-start" :style="{ maxWidth: '420px' }">
          <template #trigger>
            <n-button quaternary circle size="small" aria-label="AI Judge notes">
              <template #icon><n-icon :component="HelpCircleOutline" :size="18" /></template>
            </n-button>
          </template>
          <n-flex vertical :size="8" :style="{ fontSize: '12px', lineHeight: '1.5' }">
            <div>
              Every run re-judges all turns in the selected scope. Other traces are kept when using the same model and
              reasoning setting.
            </div>
            <div>
              Sends full, untruncated conversation history per turn. Results are persisted atomically to
              <code>inline_ai_judge.json</code> after each turn (<code>inline_accuracy.json</code> is untouched).
            </div>
            <div>Only scored coding turns are judged (workflow and excluded turns are skipped).</div>
          </n-flex>
        </n-popover>
        <n-flex :size="10">
          <n-button :disabled="submitting" @click="emit('update:show', false)">Cancel</n-button>
          <n-button type="primary" :loading="submitting" :disabled="!canStart" @click="handleStart">
            {{ isSingleTurnMode ? `Re-judge Turn #${targetTurn?.turn}` : 'Start AI Judge' }}
          </n-button>
        </n-flex>
      </n-flex>
    </template>
  </n-modal>
</template>

<style scoped>
.library-select {
  flex: 1;
  min-width: 220px;
}
.form-row + .form-row {
  margin-top: 14px;
}
.col-wide {
  flex: 5 1 0;
  min-width: 0;
}
.col-narrow {
  flex: 2 1 0;
  min-width: 0;
}
.col-format {
  flex: 0 1 250px;
  min-width: 220px;
}
.form-actions {
  margin-top: 16px;
}
.hint-text {
  font-size: 12px;
}
.single-turn-scope {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
}
</style>
