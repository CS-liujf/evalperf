<script lang="ts" setup>
import { HelpCircleOutline } from '@vicons/ionicons-v5'
import { NButton, NIcon, NModal } from 'naive-ui'
import { nextTick, ref, watch } from 'vue'
import { renderMarkdown } from '../domain/markdown/vditorWarmup'
import { dark } from '../state'

const REPRO_LEVEL_GUIDE_MD = `
| Level | Sequence Exported | Best For |
| --- | --- | --- |
| **L0** (\`l0\`) | 2 lines: prefix warmup up to previous assistant (\`max_tokens=1\`) + target turn | Fastest isolated check for single-turn TTFT, prefix-cache hit, or shape cold-start. |
| **L1** (\`l1\`) | \`k\` lines: trace turns \`1..k\`, with turns \`1..k-1\` capped at \`max_tokens=1\` and turn \`k\` full | Reproducing multi-turn progressive prefix growth and paged KV-cache layout without paying full decode time for earlier turns. |
| **L2** (\`l2\`) | \`k\` lines: trace turns \`1..k\`, appending each preceding turn's recorded model reply \`M_i\` with \`max_tokens=1\`, and turn \`k\` full | **\`agentic_replay_verified\` (fixed-history replay) only**: seeds both the shared prefix trunk AND each turn's diverged \`M_i\` KV-cache side branch via fast prefill without waiting for full decode. *(Live-append multi-turn datasets like \`trie_*\` or \`*_multi_turn\` already carry \`M_i\` in the next turn's prompt, so use L0 or L1.)* |

### Concrete 3-turn example

Suppose a fixed-history trace has user/tool inputs \`U_i\`, reference assistant turns \`A_i\`, and actual model replies \`M_i\`, and we want to reproduce **Turn 3**:

\`\`\`text
Prefix tree produced during the original 3-turn replay:
U1 ── M1
   └── A1 ── U2 ── M2
                 └── A2 ── U3

L0 (2 lines):
  Line 1 (max_tokens=1):    [U1, A1, U2]
  Line 2 (original params): [U1, A1, U2, A2, U3]

L1 (3 lines — trunk turns 1..k):
  Line 1 (max_tokens=1):    [U1]
  Line 2 (max_tokens=1):    [U1, A1, U2]
  Line 3 (original params): [U1, A1, U2, A2, U3]

L2 (3 lines — trunk turns 1..k + M_i side branches):
  Line 1 (max_tokens=1):    [U1, M1]
  Line 2 (max_tokens=1):    [U1, A1, U2, M2]
  Line 3 (original params): [U1, A1, U2, A2, U3]
\`\`\`

> **Cache-isolation note**: If the inference server still holds the prefix KV cache from the original benchmark run, replaying the exact same prompt will immediately hit 100% cache. To test cold prefill or shape compilation, restart the server / clear prefix cache, or prepend a unique salt to the system prompt in the exported JSONL.
`.trim()

const open = ref(false)
const guideEl = ref<HTMLElement>()

function renderGuide(): void {
  void nextTick()
    .then(
      () =>
        guideEl.value &&
        renderMarkdown(guideEl.value, REPRO_LEVEL_GUIDE_MD, {
          cdn: '/vditor',
          theme: dark.value ? 'dark' : 'light',
        }),
    )
    .catch((error) => console.warn('[vditor] repro level guide failed:', error))
}

function openGuide(): void {
  open.value = true
  renderGuide()
}

watch(dark, () => {
  if (open.value) renderGuide()
})
</script>

<template>
  <n-button
    quaternary
    circle
    size="small"
    title="KV Cache Repro levels (L0 / L1 / L2)"
    aria-label="KV Cache Repro levels explanation"
    @click="openGuide"
  >
    <template #icon><n-icon :component="HelpCircleOutline" :size="18" /></template>
  </n-button>

  <n-modal
    v-model:show="open"
    preset="card"
    title="KV Cache Repro Levels (L0 / L1 / L2)"
    :style="{ width: '760px', maxWidth: '94vw' }"
    :bordered="false"
  >
    <div class="repro-guide"><div ref="guideEl" /></div>
  </n-modal>
</template>

<style scoped>
.repro-guide {
  max-height: 70vh;
  overflow-y: auto;
  padding-right: 4px;
}
.repro-guide :deep(.vditor-reset) {
  font-size: 14px;
  padding: 0;
}
.repro-guide :deep(.vditor-reset > :first-child) {
  margin-top: 0;
}
.repro-guide :deep(.vditor-reset table) {
  display: table;
  width: 100%;
  word-break: normal;
}
.repro-guide :deep(.vditor-reset table th),
.repro-guide :deep(.vditor-reset table td) {
  white-space: normal;
  word-break: normal;
}
.repro-guide :deep(.vditor-reset table th:first-child),
.repro-guide :deep(.vditor-reset table td:first-child) {
  white-space: nowrap;
  width: 1%;
}
</style>
