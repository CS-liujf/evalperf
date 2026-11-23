<script lang="ts" setup>
import { computed } from 'vue'
import {
  NCollapse, NCollapseItem, NFlex, NForm, NFormItem, NGi, NGrid, NInput, NInputNumber, NSelect, NSwitch,
} from 'naive-ui'
import type { EvalDraft, PerfDraft, TaskKind } from './taskConfig'

const props = defineProps<{
  kind: TaskKind
  modelValue: EvalDraft | PerfDraft
  disabled?: boolean
}>()
const emit = defineEmits<{ 'update:modelValue': [value: EvalDraft | PerfDraft] }>()

const evaluation = computed(() => props.kind === 'eval' ? props.modelValue as EvalDraft : undefined)
const performance = computed(() => props.kind === 'perf' ? props.modelValue as PerfDraft : undefined)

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

const perfLengths = [
  { key: 'maxTokens', label: 'Max output tokens', placeholder: '2048' },
  { key: 'minTokens', label: 'Min output tokens', placeholder: 'Backend default' },
  { key: 'maxPromptLen', label: 'Max prompt tokens', placeholder: '131072' },
  { key: 'minPromptLen', label: 'Min prompt tokens', placeholder: 'Backend default' },
] as const

const sandboxEngines = [
  { label: 'Docker', value: 'docker' },
  { label: 'Volcengine', value: 'volcengine' },
]
</script>

<template>
    <NForm tag="div" :disabled="disabled" label-placement="top" size="small">
      <NFlex v-if="evaluation" vertical :size="8">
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
        <NGrid cols="3" :x-gap="12">
          <NGi>
            <NFormItem :label="performance.multiTurn ? 'Parallel conversations' : 'Parallelism'" required>
              <NInput :value="performance.parallel" placeholder="1, 4, 8" @update:value="updatePerf({ parallel: $event })" />
            </NFormItem>
          </NGi>
          <NGi>
            <NFormItem :label="performance.multiTurn ? 'Conversation count' : 'Request count'" required>
              <NInput :value="performance.number" placeholder="10, 40, 80" @update:value="updatePerf({ number: $event })" />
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
              <NInput
                :value="performance.dataset" :placeholder="performance.multiTurn ? 'e.g. random_multi_turn' : 'openqa (default)'"
                @update:value="updatePerf({ dataset: $event })"
              />
            </NFormItem>
          </NGi>
          <NGi>
            <NFormItem label="Tokenizer path">
              <NInput
                :value="performance.tokenizerPath" placeholder="Model ID or server-side path"
                @update:value="updatePerf({ tokenizerPath: $event })"
              />
            </NFormItem>
          </NGi>
        </NGrid>
        <NCollapse :default-expanded-names="['trace']">
          <NCollapseItem title="Multi-turn conversations" name="trace">
            <NFormItem label="Enable multi-turn mode">
              <NSwitch :value="performance.multiTurn" @update:value="updatePerf({ multiTurn: $event })" />
              <template #feedback>Use a compatible dataset such as random_multi_turn, custom_multi_turn, or share_gpt_en_multi_turn.</template>
            </NFormItem>
            <NGrid v-if="performance.multiTurn" cols="1 600:2" responsive="screen" :x-gap="12">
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
          </NCollapseItem>
          <NCollapseItem title="Dataset path and options" name="perf-dataset">
            <NFormItem label="Dataset path">
              <NInput
                :value="performance.datasetPath" placeholder="Dataset ID or server-side file path"
                @update:value="updatePerf({ datasetPath: $event })"
              />
            </NFormItem>
            <NFormItem label="Dataset arguments (JSON)">
              <NInput
                class="json-input" type="textarea" :value="performance.datasetArgs" :rows="3"
                placeholder="{}" @update:value="updatePerf({ datasetArgs: $event })"
              />
            </NFormItem>
          </NCollapseItem>
          <NCollapseItem title="Prompt and output limits" name="perf-limits">
            <NGrid cols="1 600:2" responsive="screen" :x-gap="12">
              <NGi v-for="field in perfLengths" :key="field.key">
                <NFormItem :label="field.label">
                  <NInputNumber
                    :value="readNumber(performance[field.key])" :placeholder="field.placeholder"
                    @update:value="updatePerf({ [field.key]: asText($event) })"
                  />
                </NFormItem>
              </NGi>
              <NGi>
                <NFormItem label="Stream responses">
                  <NSwitch :value="performance.stream" @update:value="updatePerf({ stream: $event })" />
                </NFormItem>
              </NGi>
            </NGrid>
          </NCollapseItem>
        </NCollapse>
      </NFlex>
    </NForm>
</template>

<style scoped>
.n-input-number { width: 100%; }
.json-input :deep(textarea) { font-family: ui-monospace, monospace; }
.form-hint { color: var(--text-3); font-size: 12px; }
</style>
