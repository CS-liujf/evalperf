<script lang="ts" setup>
import { HelpCircleOutline } from '@vicons/ionicons-v5'
import {
  NCollapse,
  NCollapseItem,
  NFlex,
  NForm,
  NFormItem,
  NGi,
  NGrid,
  NIcon,
  NInput,
  NInputNumber,
  NModal,
  NSelect,
  NSwitch,
} from 'naive-ui'
import { computed, nextTick, ref, useTemplateRef, watch } from 'vue'
import type { PerfDatasetEntry } from '../../api/generated/contracts'
import { renderMarkdown } from '../../domain/markdown/vditorWarmup'
import { dark } from '../../state'
import { PERF_DATASET_GUIDE_MD } from './perfDatasetGuide'
import {
  datasetFields,
  deriveConversationCounts,
  type EvalDraft,
  needsTokenizer,
  type PerfDraft,
  type TaskKind,
} from './taskConfig'

const props = withDefaults(
  defineProps<{
    kind: TaskKind
    modelValue: EvalDraft | PerfDraft
    /** Datasets the server can run, loaded from its plugin registry. */
    perfDatasets?: PerfDatasetEntry[]
    disabled?: boolean
  }>(),
  { perfDatasets: () => [] },
)
const emit = defineEmits<{ 'update:modelValue': [value: EvalDraft | PerfDraft] }>()

const evaluation = computed(() => (props.kind === 'eval' ? (props.modelValue as EvalDraft) : undefined))
const performance = computed(() => (props.kind === 'perf' ? (props.modelValue as PerfDraft) : undefined))
const datasetOptions = computed(() => props.perfDatasets.map((entry) => ({ label: entry.name, value: entry.name })))
const tokenizerRequired = computed(
  () => !!performance.value && needsTokenizer(performance.value.dataset, props.perfDatasets),
)
const hasConversationIndices = computed(() =>
  Boolean(performance.value?.multiTurn && performance.value.conversationIndices.trim()),
)
const derivedConversationCount = computed(() =>
  performance.value ? (deriveConversationCounts(performance.value.conversationIndices) ?? '') : '',
)
// What the selected dataset can use inside the "Dataset path and options" section.
const datasetSection = computed(() =>
  performance.value
    ? datasetFields(performance.value.dataset, props.perfDatasets)
    : { path: 'optional' as const, args: true },
)

function updateEval(patch: Partial<EvalDraft>): void {
  if (!props.disabled && evaluation.value) emit('update:modelValue', { ...evaluation.value, ...patch })
}

function updatePerf(patch: Partial<PerfDraft>): void {
  if (!props.disabled && performance.value) emit('update:modelValue', { ...performance.value, ...patch })
}

function readNumber(value: string): number | null {
  return value.trim() && Number.isFinite(Number(value)) ? Number(value) : null
}

function asText(value: number | null): string {
  return value === null ? '' : String(value)
}

const evalSampling = [
  { key: 'temperature', label: 'Temperature', step: 0.1 },
  { key: 'topP', label: 'Top P', step: 0.05 },
  { key: 'topK', label: 'Top K', step: 1 },
  { key: 'maxTokens', label: 'Max tokens', step: 1 },
  { key: 'reasoningTokens', label: 'Reasoning tokens', step: 1 },
] as const

// Two rows of two: the prompt limits, then the output limits.
const perfLimits = [
  { key: 'maxPromptLen', label: 'Max prompt tokens', placeholder: '131072' },
  { key: 'minPromptLen', label: 'Min prompt tokens', placeholder: 'Backend default' },
  { key: 'maxTokens', label: 'Max output tokens', placeholder: '2048' },
  { key: 'minTokens', label: 'Min output tokens', placeholder: 'Backend default' },
] as const

const perfTimeouts = [
  { key: 'readTimeout', label: 'Read timeout (s)', placeholder: '300 (0 disables)' },
  { key: 'maxConsecutiveTimeouts', label: 'Max consecutive timeouts', placeholder: '3 (0 disables)' },
] as const

const sandboxEngines = [
  { label: 'Docker', value: 'docker' },
  { label: 'Volcengine', value: 'volcengine' },
]

const datasetGuideOpen = ref(false)
const datasetGuideEl = useTemplateRef('datasetGuideEl')
const perfCollapseExpanded = ref<string[]>(['trace'])
watch(
  () => [performance.value?.dataset, performance.value?.datasetPath],
  ([dataset, datasetPath]) => {
    if (
      (dataset === 'line_by_line' || Boolean(datasetPath?.trim())) &&
      !perfCollapseExpanded.value.includes('perf-dataset')
    ) {
      perfCollapseExpanded.value = [...perfCollapseExpanded.value, 'perf-dataset']
    }
  },
  { immediate: true },
)
function renderDatasetGuide(): void {
  void nextTick()
    .then(
      () =>
        datasetGuideEl.value &&
        renderMarkdown(datasetGuideEl.value, PERF_DATASET_GUIDE_MD, {
          cdn: '/vditor',
          theme: dark.value ? 'dark' : 'light',
        }),
    )
    .catch((error) => console.warn('[vditor] dataset guide failed:', error))
}
function openDatasetGuide(): void {
  datasetGuideOpen.value = true
  renderDatasetGuide()
}
watch(dark, () => {
  if (datasetGuideOpen.value) renderDatasetGuide()
})
</script>

<template>
    <NForm tag="div" :disabled="disabled" label-placement="top" size="small">
      <NFlex v-if="evaluation" vertical :size="8">
        <NFormItem label="Name">
          <NInput
            :value="evaluation.alias" placeholder="Display name of this run in reports; defaults to the model name"
            @update:value="updateEval({ alias: $event })"
          />
        </NFormItem>
        <NGrid cols="3" :x-gap="12">
          <NGi :span="3">
            <NFormItem label="Datasets" required>
              <NInput
                :value="evaluation.datasets" placeholder="gsm8k, mmlu"
                @update:value="updateEval({ datasets: $event })"
              />
              <template #feedback>Enter comma-separated benchmark names.</template>
            </NFormItem>
          </NGi>
          <NGi>
            <NFormItem label="Dataset limit">
              <NInputNumber
                :value="readNumber(evaluation.limit)" :show-button="false" placeholder="Count or fraction"
                @update:value="updateEval({ limit: asText($event) })"
              />
            </NFormItem>
          </NGi>
          <NGi>
            <NFormItem label="Batch size">
              <NInputNumber :value="readNumber(evaluation.batchSize)" @update:value="updateEval({ batchSize: asText($event) })" />
            </NFormItem>
          </NGi>
          <NGi>
            <NFormItem label="Repeats">
              <NInputNumber :value="readNumber(evaluation.repeats)" @update:value="updateEval({ repeats: asText($event) })" />
            </NFormItem>
          </NGi>
        </NGrid>
        <NCollapse>
          <NCollapseItem title="Generation and reasoning" name="generation">
            <NGrid cols="3" :x-gap="12">
              <NGi>
                <NFormItem label="Timeout (seconds)">
                  <NInputNumber :value="readNumber(evaluation.timeout)" @update:value="updateEval({ timeout: asText($event) })" />
                </NFormItem>
              </NGi>
              <NGi v-for="field in evalSampling" :key="field.key">
                <NFormItem :label="field.label">
                  <NInputNumber
                    :value="readNumber(evaluation[field.key])" :step="field.step" placeholder="Backend default"
                    @update:value="updateEval({ [field.key]: asText($event) })"
                  />
                </NFormItem>
              </NGi>
              <NGi>
                <NFormItem label="Reasoning effort">
                  <NInput
                    :value="evaluation.reasoningEffort" placeholder="Provider value, e.g. medium"
                    @update:value="updateEval({ reasoningEffort: $event })"
                  />
                </NFormItem>
              </NGi>
              <NGi>
                <NFormItem label="Stream responses">
                  <NSwitch :value="evaluation.stream" @update:value="updateEval({ stream: $event })" />
                </NFormItem>
              </NGi>
              <NGi>
                <NFormItem label="Enable thinking">
                  <NSwitch :value="evaluation.enableThinking" @update:value="updateEval({ enableThinking: $event })" />
                </NFormItem>
              </NGi>
            </NGrid>
          </NCollapseItem>
          <NCollapseItem title="Sandbox" name="sandbox">
            <NFormItem label="Enable sandbox">
              <NSwitch :value="evaluation.sandboxEnabled" @update:value="updateEval({ sandboxEnabled: $event })" />
            </NFormItem>
            <NGrid v-if="evaluation.sandboxEnabled" cols="1 600:2" responsive="screen" :x-gap="12">
              <NGi>
                <NFormItem label="Engine">
                  <NSelect :value="evaluation.sandboxEngine" :options="sandboxEngines" @update:value="updateEval({ sandboxEngine: $event })" />
                </NFormItem>
              </NGi>
              <NGi>
                <NFormItem label="Sandbox pool size">
                  <NInputNumber
                    :value="readNumber(evaluation.sandboxPool)" placeholder="Backend default"
                    @update:value="updateEval({ sandboxPool: asText($event) })"
                  />
                </NFormItem>
              </NGi>
              <template v-if="evaluation.sandboxEngine === 'docker'">
                <NGi>
                  <NFormItem label="Sandbox manager URL">
                    <NInput :value="evaluation.sandboxUrl" placeholder="https://…" @update:value="updateEval({ sandboxUrl: $event })" />
                  </NFormItem>
                </NGi>
                <NGi>
                  <NFormItem label="Docker image">
                    <NInput :value="evaluation.sandboxImage" placeholder="Backend default" @update:value="updateEval({ sandboxImage: $event })" />
                  </NFormItem>
                </NGi>
              </template>
            </NGrid>
          </NCollapseItem>
          <NCollapseItem title="Dataset arguments and extra config" name="eval-json">
            <NFormItem label="Dataset arguments (JSON)">
              <NInput
                class="json-input" type="textarea" :value="evaluation?.datasetArgs" :rows="3"
                placeholder='{"gsm8k": {"few_shot_num": 0}}' @update:value="updateEval({ datasetArgs: $event })"
              />
            </NFormItem>
            <NFormItem label="Extra config (JSON)">
              <NInput
                class="json-input" type="textarea" :value="evaluation?.extraConfig ?? ''" :rows="3"
                placeholder='{"generation_config": {"max_tokens": 512}}' @update:value="updateEval({ extraConfig: $event })"
              />
              <template #feedback>
                Supported keys replace their entire section. Use agent_config, judge, sandbox, generation_config, model_args, or eval_config.
              </template>
            </NFormItem>
          </NCollapseItem>
        </NCollapse>
      </NFlex>
      <NFlex v-else-if="performance" vertical :size="8">
        <NFormItem label="Name">
          <NInput
            :value="performance.alias" placeholder="Display name of this run in reports; defaults to the model name"
            @update:value="updatePerf({ alias: $event })"
          />
        </NFormItem>
        <NFormItem label="Description">
          <NInput
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 5 }"
            :value="performance.description"
            placeholder="Optional notes about this run (e.g. server flags, quantization, experiment purpose)"
            @update:value="updatePerf({ description: $event })"
          />
        </NFormItem>
        <NGrid cols="3" :x-gap="12">
          <NGi>
            <NFormItem :label="performance.multiTurn ? 'Parallel conversations' : 'Parallelism'" required>
              <NInput :value="performance.parallel" placeholder="1, 4, 8" @update:value="updatePerf({ parallel: $event })" />
            </NFormItem>
          </NGi>
          <NGi>
            <NFormItem :label="performance.multiTurn ? 'Conversation count' : 'Request count'" required>
              <NInput
                :value="hasConversationIndices ? derivedConversationCount : performance.number"
                :disabled="disabled || hasConversationIndices"
                placeholder="10, 40, 80"
                @update:value="updatePerf({ number: $event })"
              />
            </NFormItem>
          </NGi>
          <NGi>
            <NFormItem :label="performance.multiTurn ? 'Conversation arrival rate' : 'Request rate (per second)'">
              <NInputNumber :value="readNumber(performance.rate)" :show-button="false" placeholder="Unlimited"
                @update:value="updatePerf({ rate: asText($event) })" />
            </NFormItem>
          </NGi>
        </NGrid>
        <div class="form-hint">For a sweep, enter two comma-separated lists of equal length. Values are paired in order.</div>
        <NGrid cols="1 600:2" responsive="screen" :x-gap="12">
          <NGi>
            <NFormItem label="Dataset">
              <div class="field-with-help">
                <NSelect
                  :value="performance.dataset || null" :options="datasetOptions" filterable clearable
                  placeholder="openqa (default)" @update:value="updatePerf({ dataset: $event ?? '' })"
                />
                <button
                  type="button"
                  class="field-help-btn"
                  title="View dataset descriptions"
                  aria-label="View dataset descriptions"
                  @click="openDatasetGuide"
                >
                  <NIcon :component="HelpCircleOutline" :size="18" />
                </button>
              </div>
            </NFormItem>
          </NGi>
          <NGi>
            <NFormItem label="Tokenizer path" :required="tokenizerRequired">
              <NInput
                :value="performance.tokenizerPath" placeholder="Model ID or server-side path"
                @update:value="updatePerf({ tokenizerPath: $event })"
              />
            </NFormItem>
          </NGi>
        </NGrid>
        <NFormItem label="Stream responses" :show-feedback="false">
          <NSwitch :value="performance.stream" @update:value="updatePerf({ stream: $event })" />
        </NFormItem>
        <NCollapse v-model:expanded-names="perfCollapseExpanded">
          <NCollapseItem title="Multi-turn conversations" name="trace">
            <NFormItem label="Enable multi-turn mode">
              <NSwitch :value="performance.multiTurn" @update:value="updatePerf({ multiTurn: $event })" />
              <template #feedback>Use a compatible dataset such as random_multi_turn, custom_multi_turn, or share_gpt_en_multi_turn.</template>
            </NFormItem>
            <NGrid v-if="performance.multiTurn" cols="2" :x-gap="12">
              <NGi>
                <NFormItem label="Min turns">
                  <NInputNumber :value="readNumber(performance.minTurns)" placeholder="1" @update:value="updatePerf({ minTurns: asText($event) })" />
                </NFormItem>
              </NGi>
              <NGi>
                <NFormItem label="Max turns" :required="performance.dataset.trim() === 'random_multi_turn'">
                  <NInputNumber :value="readNumber(performance.maxTurns)" placeholder="Dataset default" @update:value="updatePerf({ maxTurns: asText($event) })" />
                </NFormItem>
              </NGi>
            </NGrid>
            <NFormItem v-if="performance.multiTurn" label="Conversation indices (optional, 1-based)">
              <NInput
                class="json-input"
                type="textarea"
                :autosize="{ minRows: 1, maxRows: 4 }"
                :value="performance.conversationIndices"
                placeholder="e.g. [1, 3, 5, 8] or [[1, 3, 5], [2, 4, 6]] (leave empty to use Conversation count)"
                @update:value="updatePerf({ conversationIndices: $event })"
              />
              <template #feedback>
                Overrides Conversation count when set. Use <code>[1, 3, 5]</code> for a shared pool,
                <code>[[1, 3], [2, 4]]</code> to pin queues per worker (outer length = Parallel), or comma-separated runs
                for a sweep (e.g. <code>[1, 3, 5], [[1, 2], [3, 4]], 8</code>).
              </template>
            </NFormItem>
          </NCollapseItem>
          <NCollapseItem
            v-if="datasetSection.path !== 'unused' || datasetSection.args"
            :title="datasetSection.path === 'unused' ? 'Dataset arguments' : 'Dataset path and options'" name="perf-dataset"
          >
            <NFormItem v-if="datasetSection.path !== 'unused'" label="Dataset path" :required="datasetSection.path === 'required'">
              <NInput
                :value="performance.datasetPath"
                :placeholder="datasetSection.path === 'required' ? 'Required: dataset ID or server-side path' : 'Optional: the built-in dataset is used when empty'"
                @update:value="updatePerf({ datasetPath: $event })"
              />
            </NFormItem>
            <NFormItem v-if="datasetSection.args" label="Dataset arguments (JSON)">
              <NInput
                class="json-input" type="textarea" :value="performance.datasetArgs" :rows="3"
                placeholder="{}" @update:value="updatePerf({ datasetArgs: $event })"
              />
            </NFormItem>
          </NCollapseItem>
          <NCollapseItem title="Prompt and output limits" name="perf-limits">
            <NGrid cols="2" :x-gap="12">
              <NGi v-for="field in perfLimits" :key="field.key">
                <NFormItem :label="field.label">
                  <NInputNumber
                    :value="readNumber(performance[field.key])" :placeholder="field.placeholder"
                    @update:value="updatePerf({ [field.key]: asText($event) })"
                  />
                </NFormItem>
              </NGi>
            </NGrid>
          </NCollapseItem>
          <NCollapseItem title="Timeout limits" name="perf-timeouts">
            <NGrid cols="2" :x-gap="12">
              <NGi v-for="field in perfTimeouts" :key="field.key">
                <NFormItem :label="field.label">
                  <NInputNumber
                    :value="readNumber(performance[field.key])" :placeholder="field.placeholder"
                    @update:value="updatePerf({ [field.key]: asText($event) })"
                  />
                </NFormItem>
              </NGi>
            </NGrid>
          </NCollapseItem>
          <NCollapseItem title="Extra request arguments" name="perf-extra-args">
            <NFormItem label="Extra request arguments (JSON)">
              <NInput
                class="json-input" type="textarea" :value="performance.extraArgs" :rows="3"
                placeholder='{"ignore_eos": true}' @update:value="updatePerf({ extraArgs: $event })"
              />
              <template #feedback>Merged into every request body. The accepted fields depend on the inference server.</template>
            </NFormItem>
          </NCollapseItem>
        </NCollapse>
      </NFlex>
    </NForm>
    <NModal
      v-model:show="datasetGuideOpen"
      preset="card"
      title="Performance Datasets"
      :style="{ width: '80vw' }"
    >
      <div ref="datasetGuideEl" class="dataset-guide" />
    </NModal>
</template>

<style scoped>
.n-input-number { width: 100%; }
.json-input :deep(textarea) { font-family: ui-monospace, monospace; }
.form-hint { color: var(--text-3); font-size: 12px; }
.field-with-help {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}
.field-with-help > :first-child {
  flex: 1;
  min-width: 0;
}
.field-help-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  padding: 2px;
  border: none;
  background: transparent;
  color: var(--muted, #888);
  cursor: pointer;
  line-height: 1;
  transition: color 0.15s ease;
}
.field-help-btn:hover {
  color: #2080f0;
}
.dataset-guide {
  max-height: 70vh;
  overflow-y: auto;
  padding-right: 4px;
}
.dataset-guide :deep(.vditor-reset) {
  font-size: 14px;
  padding: 0;
}
.dataset-guide :deep(.vditor-reset > :first-child) {
  margin-top: 0;
}
/* Override vditor's `table { display: block; word-break: keep-all }` + `td { white-space: nowrap }`
   which forced browsers to break only at `<code>` boundaries (`white-space: pre-wrap`). */
.dataset-guide :deep(.vditor-reset table) {
  display: table;
  width: 100%;
  word-break: normal;
}
.dataset-guide :deep(.vditor-reset table th),
.dataset-guide :deep(.vditor-reset table td) {
  white-space: nowrap;
}
.dataset-guide :deep(.vditor-reset table th:not(:last-child)),
.dataset-guide :deep(.vditor-reset table td:not(:last-child)) {
  width: 1%;
}
.dataset-guide :deep(.vditor-reset table th:last-child),
.dataset-guide :deep(.vditor-reset table td:last-child) {
  white-space: normal;
  word-break: normal;
}
.dataset-guide :deep(.vditor-reset table code) {
  white-space: nowrap;
  word-break: normal;
}
</style>
