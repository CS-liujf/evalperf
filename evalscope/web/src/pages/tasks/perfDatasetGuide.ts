/**
 * Markdown guide explaining the performance benchmark dataset categories,
 * rendered with vditor inside the Dataset help modal on the Tasks page.
 */
export const PERF_DATASET_GUIDE_MD = `
### 1. 合成 / 固定长度基准（单轮文本）

| 选项 | 需要 Tokenizer | \`Dataset path\` | 用途 |
| --- | :---: | :---: | --- |
| \`random\` | 是 | 不用 | 最常用的合成压测集：按设定的 token 长度范围随机生成 prompt，支持前缀共享（\`prefix_length\` / \`prefix_count\`）。 |
| \`speed_benchmark\` | 否 | 不用 | 内置固定长度梯度 \`[1, 6144, 14336, 30720]\`（各重复 2 次）的中文填充 prompt，快速测不同长度档位速度。 |
| \`speed_benchmark_long\` | 否 | 不用 | 同上，超长上下文档位 \`[63488, 129024]\`（64K / 128K）。 |

### 2. 公开单轮文本数据集（不填 path 时自动下载）

| 选项 | 需要 Tokenizer | \`Dataset path\` | 用途 |
| --- | :---: | :---: | --- |
| \`openqa\` | 否 | 可选 | HC3-Chinese 中文开放问答集（\`open_qa.jsonl\`），默认值。 |
| \`longalpaca\` | 否 | 可选 | LongAlpaca-12k 长文本指令数据集。 |
| \`share_gpt_en\` | 否 | 可选 | ShareGPT 英文单轮对话（约 70k 条）。 |
| \`share_gpt_zh\` | 否 | 可选 | ShareGPT 中文单轮对话（约 70k 条）。 |

### 3. 本地自定义 / 生产流量回放（单轮）

| 选项 | 需要 Tokenizer | \`Dataset path\` | 用途 |
| --- | :---: | :---: | --- |
| \`custom\` | 否 | 必填 | 按行读取本地纯文本文件，每行作为一条 prompt。 |
| \`line_by_line\` | 否 | 必填 | 增强版按行读取，每行支持纯文本、OpenAI \`messages\` JSON 数组，或完整请求体 JSON 对象（可自带每条独立的 \`temperature\` / \`max_tokens\`）。**KV Repro（L0 / L1）** 也基于此数据集串行回放（\`Parallel = 1\`、\`Request count = 行数\`、关闭 \`Multi-turn\`、留空 \`Max output tokens\`）。 |
| \`workload_trace\` | 否 | 必填 | 回放线上录制的生产流量 JSONL，按原始到达时间模式发压（支持 \`dataset_args\` 配倍速 \`speed\`、按录制长度复现输出 \`match_output_length\` 等）。 |

### 4. 多轮对话 & Agent 轨迹（配合 \`Multi-turn\` 使用）

| 选项 | 需要 Tokenizer | \`Dataset path\` | 用途 |
| --- | :---: | :---: | --- |
| \`random_multi_turn\` | 是 | 不用 | 随机合成多轮对话，可控制轮数与每轮长度。 |
| \`share_gpt_en_multi_turn\` / \`share_gpt_zh_multi_turn\` | 否 | 可选 | ShareGPT 英/中文多轮对话（依次发送用户各轮问题，模型回复由被测服务实时生成）。 |
| \`custom_multi_turn\` | 否 | 必填 | 读取本地多轮 JSONL，每行是一个 OpenAI \`messages\` 数组（丢弃原助手回复，由被测模型实时生成并拼接下一轮）。 |
| \`swe_smith\` | 实时构建时需 | 可选 | SWE-smith 代码 Agent 多轮轨迹；填 \`dataset_path\` 读预构建 JSON，不填则拉取 ModelScope 原始轨迹现场构建。 |
| \`trie_agentic_coding\` | 是 | 不用 | 内置 Coding Agent 前缀树轨迹（~8k 上下文，来自 \`applied-compute/trie\`），重点测多轮 KV Cache 复用。 |
| \`trie_code_qa\` | 是 | 不用 | 同上，内置代码问答轨迹（~8k 上下文）。 |
| \`trie_office_work\` | 是 | 不用 | 同上，内置办公 Agent 轨迹（~8k 上下文）。 |
| \`trie_custom\` | 是 | 必填 | 按同样 trie 格式回放本地自定义轨迹文件（如 \`swe_smith_xml_60k_trie.jsonl\`）。 |
| \`agentic_replay_verified\` | 否 | 必填 | 固定历史多轮 Agent 回放与内联校验：兼容 MLPerf Agentic JSONL（如 \`agentic_combined.jsonl\`、\`agentic_coding_2.5h.jsonl\`），透传 \`tools\` / \`X-Session-ID\`，跑完后按轨迹域对含可评分标签的轮次计算 Inline Accuracy 并落盘 \`inline_accuracy.json\`；\`dataset_args\` 支持 \`enable_salt\`（默认 \`false\`）、\`inject_tool_delay\`（默认 \`false\`）、\`shuffle\`（默认 \`true\`）、\`seed\`（默认 \`42\`）。 |

### 5. 多模态（视觉-语言）

| 选项 | 需要 Tokenizer | \`Dataset path\` | 用途 |
| --- | :---: | :---: | --- |
| \`random_vl\` | 是 | 不用 | 随机合成图文多模态压测请求。 |
| \`flickr8k\` | 否 | 不用 | Flickr8k 公开图文数据集。 |
| \`kontext_bench\` | 否 | 不用 | Black Forest Labs 的 Kontext-Bench 图像理解/编辑基准集。 |
| \`mmmu_multi_image\` | 否 | 不用 | 基于 MMMU 验证集构建的真实**多图**多模态压测请求。 |

### 6. Embedding / Rerank 专用

- \`embedding\`、\`embed\`（两者是同一插件的别名，path 必填）：从本地文件读取单条 Embedding 压测数据。
- \`embedding_batch\`（path 必填）：从本地文件读取批量 Embedding 压测数据。
- \`random_embedding\`、\`random_embedding_batch\`（需 Tokenizer）：随机生成单条 / 批量 Embedding 压测数据。
- \`rerank\`（path 必填）、\`random_rerank\`（需 Tokenizer）：从文件读取 / 随机生成 Rerank 重排压测数据。

### 7. 专用协议

- \`open_decisions\`：把 OpenDecisions 基准集作为 **System One** 决策接口请求回放。

> **说明**：当前页面的 Performance 表单固定使用 \`api: "openai"\` 对话/补全协议，因此第 6 类（Embedding / Rerank）和第 7 类（\`open_decisions\`）虽然由后端注册表一并列出，但并不适用于当前 OpenAI 对话表单。
`.trim()
