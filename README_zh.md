<p align="center">
  <img src="evalscope/web/public/favicon.svg" width="84" height="84" alt="EvalPerf Logo" />
</p>

<h1 align="center">EvalPerf</h1>

<p align="center">
  <strong>一个可能更好用的大模型推理性能测试平台</strong>
</p>

<p align="center">
  <strong>中文</strong> &nbsp;|&nbsp; <a href="README.md">English</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-%E2%89%A53.11-0EA5E9?style=flat-square" alt="Python >= 3.11" />
  <img src="https://img.shields.io/badge/frontend-Vue%203%20%2B%20Naive%20UI%20%2B%20ECharts-42b883?style=flat-square" alt="Vue 3 + Naive UI + ECharts" />
  <img src="https://img.shields.io/badge/backend-Flask%20%2B%20Pydantic%20v2-0284C7?style=flat-square" alt="Flask + Pydantic v2" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat-square" alt="License Apache-2.0" />
</p>

---

## 项目由来与设计理念

**EvalPerf** 衍生并融合自两个开源项目——[EvalScope](https://github.com/modelscope/evalscope)（Apache-2.0）与 [MLCommons / MLPerf Inference `endpoints`](https://github.com/mlcommons/endpoints)（Apache-2.0）：将 EvalScope 灵活可扩展的模型推理压测框架，与 MLPerf 面向真实 Agent 场景的固定历史多轮轨迹回放及在线精度校验（Inline Accuracy）体系相结合。

但 EvalPerf **并非两者的简单拼装**。围绕长上下文、多轮对话、工具调用（Tool-calling）及推理引擎（vLLM / SGLang 等）深度调优场景，我们在架构、判分逻辑、可视化诊断与工程体验上做了大量重构与增强：

- **彻底的前后端解耦与前端重写**：移除原有的 React 前端、Plotly（前后端双端彻底剔除）以及离线静态 Jinja2 HTML 报告体系；基于 **Vue 3 + TypeScript + Naive UI + ECharts** 从零重写交互式 Web 控制台，全部图表均由纯 JSON 数据驱动、客户端原生渲染。
- **超越原始 IoU 的 Semantic + Path 在线判分**：在 MLPerf 原始可执行命令多重集 IoU（Raw IoU）的基础上，新增 **Semantic 动作语义族 + 仓库路径相似度（Path Similarity）** 联合判分，同时补齐工具调用语法合法率（Tool-Call Validity）、输出长度诊断（OSL / Output-to-GT Ratio）以及逐轮期望/实测响应对比。
- **Run → Trace → Turn 全链路细粒度诊断**：提供按物理阶段分桶的 Wall-Clock 时间线、可联动的 Worker 甘特图（Worker Execution Timeline）、按首输出类型拆分的 TPOT vs Context Length 分析，以及单请求一键导出 2-step KV-Cache 复现 JSONL。
- **结构化的双报告对比系统（Baseline vs. Candidate）**：支持配置差异对比（Configuration Diff）、跨并发扩展曲线与总览矩阵（Cross-Run Summary）、统一 `(Parallel, Rate)` 匹配的指标 Delta 与分位数分布、以及细化到单条轨迹和单轮次（Matched Traces / Turn Profile）的深度对比。
- **面向终端与 Coding Agent 的智能诊断体系（`evalperf analyze` + Skill）**：提供无 Flask 依赖的纯 Python 诊断分析内核（`evalscope/perf/analysis/`）、支持 TTY 自适应 Rich 彩色表格与零 ANSI Markdown/JSON 输出的命令行工具 `evalperf analyze`，以及配套的 Coding Agent Skill（[`skills/evalperf/`](skills/evalperf/SKILL.md)）。

> **当前功能范围**：**Performance 压测与 Agentic 回放分析**全链路（`Tasks` → `Performance` 报告详情 → `Compare` 对比）已重构并验证完成；原有的 `Evaluations` 评估看板及 `Tasks` 页的 `Evaluation` 标签页目前暂时禁用，将在后续阶段迁移至新架构。

---

## 核心特性

### 1. 彻底前后端解耦的现代 Web 架构

- **Vue 3 + TypeScript + Naive UI + ECharts 6**：所有图表在浏览器端通过 ECharts 原生渲染，支持亮/暗主题自动同步、数据表格导出与交互联动；彻底移除前后端 `plotly` 依赖，显著减小构建包体积。
- **强类型契约驱动（Contract-First）**：后端 Flask Blueprint 统一经由 Pydantic v2 响应模型（`evalscope/service/api_models/`）校验输出，并自动生成前端 JSON Schema 与 TypeScript 类型（`pnpm contracts:generate` / `pnpm contracts:check`），消除前后端字段漂移。
- **丝滑的多 Run / 长报告浏览体验**：基于 LRU 缓存的 `useCachedQuery` 消除切换并发点时的闪烁与重复请求；内置可拖动**悬浮目录（FloatingToc）**，支持滚屏高亮、一键跳转与折叠面板自动展开。
- **一步完成前后端打包**：在 [`setup.py`](setup.py) 中通过自定义 `setuptools` 构建钩子，在执行 `uv build` / `uv pip install .` 时自动触发 `pnpm run build` 打包前端，并由 [`MANIFEST.in`](MANIFEST.in) 裁剪开发文件，用户从 wheel/sdist 安装无需 Node.js 环境。

### 2. Agentic 多轮轨迹回放与 Semantic + Path 在线判分

在使用 `agentic_replay_verified` 数据集回放真实多轮编码/工作流 Agent 轨迹时（支持 1-based `conversation_indices` 精准选轨迹与按 Worker 槽位显式分配），EvalPerf 在性能压测的同时完成在线精度校验，无需额外再跑一轮评估：

- **兼容 MLPerf 原始指标**：
  - `workflow` 域（`sim_*` 对话）：提取模型输出意图码并与参考集合比对。
  - `coding` 域：对 bash 工具调用中的标准化命令名计算多重集 IoU（**Raw IoU**）。
- **新增 Semantic + Path 联合判分**（[`agentic_inline_scorer.py`](evalscope/perf/utils/agentic_inline_scorer.py)）：
  - **动作语义族归类**：剥离 `env`/`sudo`/`time` 等 shell 包装器并规范化命令别名，将命令映射至语义动作族（`inspect`、`edit`、`exec`、`vcs_read`、`vcs_write`、`env` 等），解决等价写法（如 `cat` vs `sed -n`、`rg` vs `grep`）在 Raw IoU 下被误判为 0 分的问题。
  - **仓库路径软相似度**：提取命令与工具参数中的仓库目标路径，计算对称软 Jaccard 相似度（路径完全一致记 `1.0`，父子目录包含记 `0.5`）。
  - **综合 Semantic 分数**：按 `0.6 × ActionSim + 0.4 × PathSim` 融合（无路径时回退为 `ActionSim`）。
- **完整诊断维度**：
  - **Tool-Call Valid**：统计结构化工具调用的语法合法率。
  - **OSL 长度诊断**：统计平均生成 Token 数与 `Output / GT Ratio`，快速发现开启 thinking 模式后的截断或输出膨胀问题。
  - **逐轮对比溯源**：点击 Per-Turn Score 柱状图即可联动筛选下方 Turn Verification Details 表格，展开直接对比该轮的参考标准答案与模型实际输出（含 Reasoning、Content、Tool Calls）。

### 3. 单报告多维深度分析（`/perf-report`）

- **Overview 视图**：跨并发扫频曲线（Latency、TTFT、TPOT、RPS、Throughput、Success Rate）与汇总指标表，配置区清晰展示 `Dataset` 与 `Dataset Path`。
- **Runs 视图（`Run → Trace → Turn` 三级下钻）**：
  - **Run Metrics**：按物理执行阶段分桶的 **Wall-Clock Timeline**、分位数曲线、逐请求耗时/Token 分布，以及 **TPOT vs Context Length**（含工具调用数据时自动按首输出类型拆分为 `Text / Reasoning first` 与 `Tool-call first` 两条序列，并附带内置解读弹窗）。
  - **Traces Overview**：交互式 **Worker Execution Timeline** 甘特图与 **Per-Trace Summary** 表格双向联动（点击甘特图条块自动定位并高亮对应轨迹）。
  - **Inline Accuracy**：Semantic Score 与 Raw IoU 双口径统计、分域汇总、逐轮柱状图联动验证明细，以及被排除轮次（Excluded Turns）审计。
  - **Requests 明细**：基于 SQLite 分页检索单条请求与对话上下文，支持一键导出 **2-step KV-Cache 复现 JSONL**，便于脱离大压测独立复现异常请求。

### 4. 双报告结构化对比（`/perf-compare`）

在 Performance 列表勾选任意 2 份报告即可在新标签页打开 Baseline vs. Candidate 对比页：

- **对比对象卡片与无刷新切换**：使用不同语义色区分 Baseline 与 Candidate，展示模型、数据集、Endpoint、路径与精确到秒的创建时间（`YYYY-MM-DD HH:MM:SS`），支持内存中一键 Swap 互换基准而不重新请求后端。
- **Configuration Diff**：常驻展示两份报告的配置差异（过滤掉 Alias、Total Test Time 等非配置项），支持“仅看差异”开关与无差异时的清晰空状态提示。
- **Overview 标签页（多 Run 报告）**：**Cross-Run Summary** 全并发点变化矩阵与 **Concurrency Scaling** 叠加对比曲线。
- **Runs 标签页**：按 `(Parallel, Request Rate)` 自动对齐匹配 Run，统一展示 **Key Metrics Delta**（Core Performance，含 `Prompt tok/s`、`Gen. tok/s` 及有上报时的 `KV Cache Hit(%)`，外加 Inline Accuracy 细分指标）、**Percentile Distributions**，以及 **Matched Traces**（Per-Trace Delta 同时对比 Semantic Score 与 Raw IoU；下钻单条 Trace 时展示 TTFT/TPOT/Cache Hit 轮次曲线以及 Semantic Score / Raw IoU 逐轮分组柱状图）。

### 5. 工程与日常使用体验

- **CLI 与 Web 目录命名统一**：无论命令行还是 Web Tasks 发起，均统一按时间可排序格式落盘：
  - 性能压测：`outputs/<YYYYMMDD_HHMMSS>_perf/<model_id>/`
  - 能力评估：`outputs/<YYYYMMDD_HHMMSS>_eval/`
- **任务备注（Description）**：Tasks 页面的 Performance 表单（及 CLI `--description`）支持填写多行备注信息；Performance 报告列表中含备注的行自动支持点击展开查看，并支持搜索框全文检索。
- **Tasks 任务台（`/tasks`）**：启动前自动执行连接探测（Preflight Probe），实时查看层级进度条与分页日志，支持浏览器本地保存/导入/导出模型连接与任务配置。

### 6. CLI 与 Coding Agent 性能诊断

- **无 Flask 诊断命令行（`evalperf analyze`）**：无需启动 Web 服务，即可直接分析 `outputs/` 下的单份或双份对比报告（`list`、`report`、`compare`、`trace`、`turn`、`request --repro`）；支持 `latest`、`latest~N`、时间戳目录、路径与唯一别名定位，并在交互式终端自动以 Rich 彩色表格渲染、在管道或 Agent 调用时自动切换零 ANSI 的 Markdown/JSON。
- **Coding Agent Skill（[`skills/evalperf/`](skills/evalperf/SKILL.md)）**：沉淀了 `evalperf perf` 压测用法、4 步渐进式性能诊断 SOP、领域排障手册（Prefill/KV Cache、TPOT 扩展性、特殊 token SSE 吞包识别、Tail Drain 与 Worker 均衡、Semantic vs Raw IoU、OSL/thinking 截断）以及压测执行原理与 SQLite/JSON 产物结构，方便 Agent 在需要时进一步编写定制化分析脚本。

---

## 目录结构

```text
evalscope/
├── cli/
│   └── analyze.py                 # `evalperf analyze` CLI（支持 Rich TTY / Markdown / JSON）
├── perf/                          # 推理性能压测与多轮 Agentic 回放核心引擎
│   ├── analysis/                  # 无 Flask 诊断分析内核（单报告诊断、双报告对比、下钻、Rich/MD 格式化）
│   ├── arguments.py               # Pydantic 参数定义（alias、description、conversation_indices 等）
│   ├── multi_turn_benchmark.py    # 多轮轨迹并发调度与 Worker 执行器
│   ├── plugin/datasets/           # 内置与 Agentic 回放数据集插件（agentic_replay_verified、trie_* 等）
│   └── utils/
│       ├── agentic_inline_scorer.py  # MLPerf Raw IoU + Semantic/Path 判分 + OSL/工具合法率诊断
│       └── report/                # SQLite 压测数据加载与汇总视图构建
├── service/                       # 解耦的 Flask REST API 与前端静态托管服务
│   ├── api_models/                # Pydantic v2 响应契约模型（前端 TS 类型单一真源）
│   ├── blueprints/                # /api/v1/perf、/api/v1/tasks、/api/v1/reports、/api/v1/eval
│   └── perf_archive.py            # 压测归档扫描、SQLite 分页查询、轨迹与在线精度加载
└── web/                           # Vue 3 + TypeScript + Naive UI + ECharts 单页应用
    ├── public/favicon.svg         # EvalPerf Logo
    ├── scripts/generateApiContracts.ts  # Pydantic -> JSON Schema -> TypeScript 自动代码生成
    └── src/
        ├── charts/                # 统一 ChartSpec + ECharts 适配器与 ChartCard
        ├── domain/perf/           # 报告对比模型、轨迹匹配与图表构建器
        └── pages/                 # PerformancePage、PerfReportPage、PerfComparePage、TasksPage
skills/
└── evalperf/                      # Coding Agent 技能包（SKILL.md + 压测/排障/架构参考手册）
```

---

## 安装

### 环境要求

- **Python** ≥ 3.11
- **Node.js** 与 **pnpm**（仅从源码构建打包时需要；从已构建好的 wheel/sdist 安装**不需要** Node.js）

### 从源码构建并安装

[`setup.py`](setup.py) 已集成前端自动打包钩子，一条命令即可同时编译前端并打出 wheel：

```bash
git clone https://github.com/CS-liujf/evalperf.git
cd evalperf

# 构建 wheel（自动执行前端 vue-tsc + vite build）并安装 service 依赖
uv build --wheel
uv pip install "dist/evalperf-*.whl[service]"
```

如果仅修改了后端 Python 代码、希望跳过前端构建，可设置环境变量：

```bash
EVALPERF_SKIP_WEB_BUILD=1 uv build --wheel
```

---

## 快速开始

### 1. 启动 Web 控制台

```bash
evalperf service --port 9000 --outputs ./outputs
```

浏览器访问 `http://127.0.0.1:9000`：

- **Tasks（`/tasks`）**：填写 OpenAI 兼容服务地址与模型名，可选填 **Name**（报告别名）与 **Description**（实验备注），选择数据集（如 `agentic_replay_verified`），预览 Payload 后一键启动。
- **Performance（`/performance`）**：浏览 CLI 与 Web 产生的所有报告；带备注的报告可直接展开查看；点击 `Report` 单元格在新标签页查看详情；勾选 2 份报告点击 **Compare (2)** 进入对比分析。

### 2. 命令行压测示例

```bash
evalperf perf \
  --model qwen3.8-27b-fp8 \
  --url http://127.0.0.1:8001/v1/chat/completions \
  --api openai \
  --dataset agentic_replay_verified \
  --dataset-path ./agentic_coding_2.5h.jsonl \
  --tokenizer-path /path/to/Qwen3.8-27B-FP8 \
  --multi-turn \
  --parallel 1 2 \
  --number 3 3 \
  --max-output-tokens 8192 \
  --max-turns 10 \
  --stream \
  --alias "qwen3.8-fp8-baseline" \
  --description "vLLM TP=8，开启 prefix caching"
```

结果将落盘至 `outputs/<YYYYMMDD_HHMMSS>_perf/qwen3.8-27b-fp8/`，可直接在 Web 界面刷新查看。

### 3. 命令行诊断与 Coding Agent 接入

```bash
# 查看报告列表（交互终端自动启用 Rich 彩色表格；管道或 Agent 场景自动输出纯 Markdown）
evalperf analyze list --outputs ./outputs

# 单报告自动化瓶颈体检与双报告对比
evalperf analyze report latest --outputs ./outputs
evalperf analyze compare latest~1 latest --outputs ./outputs

# 按异常锚点下钻单条轨迹、单轮精度对比，或导出 2-step KV 复现 JSONL
evalperf analyze trace latest --outputs ./outputs --trace "<trace_id>"
evalperf analyze turn latest --outputs ./outputs --index 0
evalperf analyze request latest --outputs ./outputs --row-id 1 --repro /tmp/repro.jsonl
```

如需让本地 Coding Agent（如 Antigravity、Claude Code、Codex 等）自动掌握 EvalPerf 的压测执行与瓶颈诊断方法，可将仓库中的 [`skills/evalperf/`](skills/evalperf/SKILL.md) 目录安装或链接到对应 Agent 的 skill 目录中。

> **兼容性说明**：命令行仍保留 `evalscope` 兼容别名，内部 Python 包命名空间保持为 `evalscope` 以便持续跟踪和对照上游修复。

---

## 本地开发

```bash
# 1. 启动后端服务（9000 端口）
evalperf service --port 9000 --outputs ./outputs

# 2. 启动前端 Vite 开发服务器（9001 端口，自动代理 /api -> 9000）
cd evalscope/web
pnpm install
pnpm dev

# 3. 格式化、代码检查、类型检查与 API 契约校验
pnpm format
pnpm lint
pnpm typecheck
pnpm contracts:check
```

---

## 致谢与开源协议

EvalPerf 采用 **Apache License 2.0** 协议开源（详见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)）。

- 衍生自 ModelScope 团队开源的 [EvalScope](https://github.com/modelscope/evalscope)（Apache-2.0）。
- Agentic 在线精度判分机制参考并扩展自 [MLCommons / MLPerf Inference `endpoints`](https://github.com/mlcommons/endpoints)（Apache-2.0）。
