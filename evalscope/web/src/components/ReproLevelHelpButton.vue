<script lang="ts" setup>
import { HelpCircleOutline } from '@vicons/ionicons-v5'
import { NButton, NIcon, NModal } from 'naive-ui'
import { nextTick, ref, useTemplateRef, watch } from 'vue'
import { renderMarkdown } from '../domain/markdown/vditorWarmup'
import { dark } from '../state'

const REPRO_LEVEL_GUIDE_MD = `
| 档位 | 导出的请求序列 | 适用场景 |
| --- | --- | --- |
| **L0** (\`l0\`) | 2 行：上一轮 assistant 之前的前缀预热（\`max_tokens=1\`）+ 目标轮 | 最快隔离验证单轮 TTFT、前缀缓存命中，或单步 shape 冷启动开销。 |
| **L1** (\`l1\`) | \`k\` 行：按轨迹顺序重放第 \`1..k\` 轮，其中第 \`1..k-1\` 轮设 \`max_tokens=1\`，第 \`k\` 轮保持原参数 | 复现多轮渐进式前缀增长与分页 KV Cache 布局，无需等待前序轮次的完整解码耗时。 |
| **L2** (\`l2\`) | \`k\` 行：按轨迹顺序重放第 \`1..k\` 轮，并在第 \`1..k-1\` 轮末尾拼接该轮实际录制的模型输出 \`M_i\`（\`max_tokens=1\`），第 \`k\` 轮保持原参数 | **仅适用于 \`agentic_replay_verified\`（固定历史回放）**：通过快速 prefill 同时预热共享前缀主干与各轮分叉出的 \`M_i\` KV Cache 旁支，更贴近真实 KV 显存占用与换出状态。*（\`trie_*\`、\`*_multi_turn\` 等实时拼接多轮数据集下一轮已自带 \`M_i\`，不存在分叉旁支，使用 L0 或 L1 即可。）* |

### 3 轮对话示例

假设固定历史回放轨迹共有 3 轮，轨迹中的输入为 \`U_i\`、参考回复为 \`A_i\`、模型实际输出为 \`M_i\`，现在要复现 **第 3 轮**：

\`\`\`text
原始 3 轮回放产生的前缀树：
U1 ── M1
   └── A1 ── U2 ── M2
                 └── A2 ── U3

L0（2 行）：
  第 1 行 (max_tokens=1): [U1, A1, U2]
  第 2 行 (原参数):       [U1, A1, U2, A2, U3]

L1（3 行 — 主干第 1..k 轮）：
  第 1 行 (max_tokens=1): [U1]
  第 2 行 (max_tokens=1): [U1, A1, U2]
  第 3 行 (原参数):       [U1, A1, U2, A2, U3]

L2（3 行 — 主干第 1..k 轮 + M_i 旁支）：
  第 1 行 (max_tokens=1): [U1, M1]
  第 2 行 (max_tokens=1): [U1, A1, U2, M2]
  第 3 行 (原参数):       [U1, A1, U2, A2, U3]
\`\`\`

> **缓存隔离提示**：如果推理服务仍保留着上一次压测的 Prefix KV Cache，直接重放相同 prompt 会立刻 100% 命中缓存。若需验证冷启动 prefill 或算子编译开销，请先重启服务 / 清空前缀缓存，或在导出的 JSONL 的 system prompt 开头加入唯一 salt。
`.trim()

const open = ref(false)
const guideEl = useTemplateRef('guideEl')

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
    title="KV Cache 复现档位说明（L0 / L1 / L2）"
    aria-label="KV Cache 复现档位说明"
    @click="openGuide"
  >
    <template #icon><n-icon :component="HelpCircleOutline" :size="18" /></template>
  </n-button>

  <n-modal
    v-model:show="open"
    preset="card"
    title="KV Cache 复现档位说明（L0 / L1 / L2）"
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
