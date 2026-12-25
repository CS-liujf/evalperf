<p align="center">
  <img src="evalscope/web/public/favicon.svg" width="84" height="84" alt="EvalPerf Logo" />
</p>

<h1 align="center">EvalPerf</h1>

<p align="center">
  <strong>A Possibly Better LLM Inference Performance Benchmarking Platform</strong>
</p>

<p align="center">
  <a href="README_zh.md">中文</a> &nbsp;|&nbsp; <strong>English</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-%E2%89%A53.11-0EA5E9?style=flat-square" alt="Python >= 3.11" />
  <img src="https://img.shields.io/badge/frontend-Vue%203%20%2B%20Naive%20UI%20%2B%20ECharts-42b883?style=flat-square" alt="Vue 3 + Naive UI + ECharts" />
  <img src="https://img.shields.io/badge/backend-Flask%20%2B%20Pydantic%20v2-0284C7?style=flat-square" alt="Flask + Pydantic v2" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat-square" alt="License Apache-2.0" />
</p>

---

## Origin & Design Philosophy

**EvalPerf** builds on [EvalScope](https://github.com/modelscope/evalscope) (Apache-2.0), combining its extensible LLM stress-testing engine with fixed-history multi-turn agentic replay and inline accuracy verification (adapting the Raw IoU baseline from [MLCommons / MLPerf Inference `endpoints`](https://github.com/mlcommons/endpoints), Apache-2.0, and extending it with Semantic + Path and AI Judge scoring).

Rather than a shallow wrapper or glue layer, EvalPerf is a deep architectural and functional redesign tailored for diagnosing modern inference engines (such as vLLM / SGLang) under long-context, multi-turn, tool-calling agent workloads:

- **Complete Frontend / Backend Decoupling**: Stripped out legacy server-rendered Plotly HTML reports, iframe chart embeds, and the original React SPA. Rebuilt the Web console from scratch as a pure JSON-driven **Vue 3 + TypeScript + Naive UI + ECharts** application backed by Pydantic v2 API contracts.
- **Beyond Raw IoU — Semantic + Path Inline Scoring**: Extended MLPerf's inline executable multiset IoU with a **Semantic Action + Repository Path** scorer, tool-call syntactic validity checks, Output Sequence Length (OSL) ratios, and full per-turn expected-vs-actual inspection.
- **Run → Trace → Turn Deep Observability**: Added wall-clock physical-phase timelines, interactive worker Gantt timelines, TPOT-vs-Context-Length diagnostics (split by first-output type), and 2-step KV-cache reproduction JSONL export.
- **Structured Side-by-Side Comparison**: Built a dedicated Baseline-vs-Candidate comparison workspace covering configuration diffs, cross-run concurrency scaling, percentile distributions, matched traces, and single-trace turn profiles.
- **CLI & Coding Agent Diagnosis (`evalperf analyze` + Skill)**: Added a Flask-free Python diagnostic kernel (`evalscope/perf/analysis/`), a TTY-adaptive CLI (`evalperf analyze`, rendering color-coded Rich tables on interactive terminals and zero-ANSI Markdown/JSON for pipes & AI agents), and a ready-to-use Coding Agent skill ([`skills/evalperf/`](skills/evalperf/SKILL.md)).

> **Current Scope**: The **Performance** &amp; **Agentic Replay** pipeline (`Tasks` → `Performance Reports` → `Performance Compare`) is fully rewritten and verified. The legacy `Evaluations` dashboard page and the `Evaluation` tab in `Tasks` are temporarily disabled while awaiting migration to the new Vue architecture.

---

## Key Capabilities

### 1. Decoupled Architecture & Modern Web Dashboard

- **Vue 3 + TypeScript + Naive UI + ECharts 6**: Every chart renders natively client-side in ECharts with light/dark theme synchronization, CSV/data export, and zero `plotly` dependency (removed from both Python and JavaScript).
- **Contract-First API**: Backend Flask blueprints validate responses against Pydantic v2 models (`evalscope/service/api_models/`), which generate the frontend's JSON Schema and TypeScript types (`pnpm contracts:generate` / `pnpm contracts:check`).
- **Smooth Large-Report Navigation**: Per-run LRU query caching (`useCachedQuery`) eliminates reload flicker when switching concurrency runs, paired with a draggable **Floating Table of Contents** for rapid section jumping and auto-expansion.
- **One-Step Packaging**: Custom `setuptools` hooks in [`setup.py`](setup.py) automatically run `pnpm run build` during `uv build` / `uv pip install .` and prune dev files via [`MANIFEST.in`](MANIFEST.in), so wheel/sdist consumers never need Node.js or pnpm.

### 2. Agentic Multi-Turn Replay & Semantic + Path Inline Scoring

When benchmarking OpenAI-compatible serving engines on multi-turn agent trajectories (`--dataset agentic_replay_verified`), EvalPerf replays fixed conversation histories in parallel across workers (supporting 1-based `conversation_indices` and explicit per-worker trace slot assignment) and evaluates output fidelity inline without running a separate evaluation pass:

- **MLPerf Baseline Metrics**:
  - `workflow` domain (`sim_*` conversations): intent code extraction and exact-set matching.
  - `coding` domain: normalized shell executable multiset IoU (**Raw IoU**).
- **EvalPerf Semantic + Path Scoring** (`evalscope/perf/utils/agentic_inline_scorer.py`):
  - **Action Family Classification**: Strips shell wrappers and normalizes executable aliases to map bash/tool calls into semantic action families (`inspect`, `edit`, `exec`, `vcs_read`, `vcs_write`, `env`, etc.).
  - **Soft Repository Path Similarity**: Computes symmetric Jaccard similarity over extracted repository target paths (`1.0` for exact path match, `0.5` for parent/child directory containment).
  - **Combined Semantic Score**: Blends action and path similarity as `0.6 × ActionSim + 0.4 × PathSim` (falling back to `ActionSim` when no paths are present).
- **Diagnostic Signals**:
  - **Tool-Call Validity Rate**: Tracks syntactically valid structured tool calls across turns.
  - **OSL Diagnostics**: Mean completion tokens and Output / Ground-Truth length ratio to catch thinking-mode truncation or verbosity regressions.
  - **Interactive Turn Inspection**: Click any bar in the Per-Turn Score chart to filter and expand the exact expected reference vs. actual model reasoning, content, and tool calls.

### 3. Single-Report Deep Diagnostics (`/perf-report`)

- **Overview Tab**: Concurrency sweep curves (Latency, TTFT, TPOT, RPS, Throughput, Success Rate) and run summary tables with dataset path metadata.
- **Runs Tab (`Run → Trace → Turn`)**:
  - **Run Metrics**: Physical-phase **Wall-Clock Timeline**, **Percentile Distributions**, **Request Latency / TTFT / TPOT** scatter and distribution views, plus **TPOT vs. Context Length** (automatically splitting `Text / Reasoning first` vs. `Tool-call first` series when tool-call data is present, with built-in interpretation guide).
  - **Traces Overview**: Interactive **Worker Execution Timeline** (Gantt chart) synchronized with the **Per-Trace Summary** table (auto-paginating to the clicked trace).
  - **Inline Accuracy**: Semantic Score vs. Raw IoU summary, domain breakdown, per-turn bar charts linked to expandable turn verification details, and excluded-turn auditing.
  - **Requests Inspector**: Paginated SQLite-backed request viewer with conversation context and one-click **2-step KV-cache reproduction JSONL** generation.

### 4. Side-by-Side Performance Comparison (`/perf-compare`)

Select any two reports from the Performance table to open a dedicated comparison tab:

- **Header & Instant Swap**: Baseline (blue) vs. Candidate (amber) segmented cards showing model, dataset, endpoint, report path, and creation timestamp (`YYYY-MM-DD HH:MM:SS`), with instant in-memory swapping without re-fetching.
- **Configuration Diff**: Always-visible diff table comparing workload, sampling, endpoint, and dataset parameters, with a *Differences only* switch and clean empty state when identical.
- **Multi-Run Overview Tab**: **Cross-Run Summary** matrix across all matched `(Parallel, Request Rate)` points plus overlaid **Concurrency Scaling** charts.
- **Runs Tab**: Unified matched-run selector driving **Key Metrics Delta** (Core Performance, including `Prompt tok/s`, `Gen. tok/s`, and `KV Cache Hit(%)` when reported, plus Inline Accuracy breakdown), **Percentile Distributions**, and **Matched Traces** (per-trace delta table with both Semantic Score and Raw IoU, plus single-trace **Turn Profile** featuring TTFT/TPOT/Cache Hit curves and grouped bar charts for Semantic Score & Raw IoU by Turn).

### 5. Unified Output Layout & Task Management

- **Unified Directory Convention**: Both CLI (`evalperf perf` / `evalperf eval`) and Web Tasks write to chronologically sortable directories:
  - Perf runs: `outputs/<YYYYMMDD_HHMMSS>_perf/<model_id>/`
  - Eval runs: `outputs/<YYYYMMDD_HHMMSS>_eval/`
- **Run Descriptions**: Optional multi-line `Description` field in the Tasks Performance form (and `--description` CLI flag), rendered via expandable rows and searchable directly in the Performance reports table.
- **Tasks Console (`/tasks`)**: Preflight connection probing, live hierarchical progress & log pagination, and browser-local connection/config presets with JSON import/export.

### 6. CLI & Coding Agent Performance Diagnosis

- **Flask-Free Diagnostic CLI (`evalperf analyze`)**: Inspect and compare reports directly from `outputs/` without running the Web server (`list`, `report`, `compare`, `trace`, `turn`, `request --repro`). Supports flexible references (`latest`, `latest~N`, timestamp parent folder, path, unique alias) and TTY-adaptive formatting (`--format auto|rich|md|json`).
- **Coding Agent Skill ([`skills/evalperf/`](skills/evalperf/SKILL.md))**: Encodes how to run `evalperf perf`, EvalPerf's 4-step progressive diagnosis SOP, domain troubleshooting rules (Prefill/KV cache, TPOT scaling, special-token SSE swallowing, Tail Drain & worker balance, Semantic vs. Raw IoU, OSL/thinking truncation), and execution architecture / SQLite artifact schemas for custom ad-hoc analysis.

---

## Architecture Overview

```text
evalscope/
├── cli/
│   └── analyze.py                 # `evalperf analyze` CLI (Rich TTY / Markdown / JSON)
├── perf/                          # Performance & multi-turn agentic replay engine
│   ├── analysis/                  # Flask-free diagnostic kernel (report, compare, drill-down, Rich/MD formatters)
│   ├── arguments.py               # Pydantic Arguments (alias, description, conversation_indices, ...)
│   ├── multi_turn_benchmark.py    # Multi-turn replay scheduler & worker execution
│   ├── plugin/datasets/           # Built-in & agentic replay datasets (agentic_replay_verified, trie_*, ...)
│   └── utils/
│       ├── agentic_inline_scorer.py  # MLPerf Raw IoU + Semantic/Path scorer + OSL & tool validity
│       └── report/                # SQLite run loader & summary view-model builders
├── service/                       # Decoupled Flask REST API & static SPA host
│   ├── api_models/                # Pydantic v2 response contracts (source of truth for TS types)
│   ├── blueprints/                # /api/v1/perf, /api/v1/tasks, /api/v1/reports, /api/v1/eval
│   └── perf_archive.py            # Lazy archive scanner, SQLite request paging, trace & inline-accuracy loaders
└── web/                           # Vue 3 + TypeScript + Naive UI + ECharts SPA
    ├── public/favicon.svg         # EvalPerf logo
    ├── scripts/generateApiContracts.ts  # Pydantic -> JSON Schema -> TypeScript codegen
    └── src/
        ├── charts/                # Unified ChartSpec + ECharts adapter & ChartCard
        ├── domain/perf/           # Comparison models, trace matching & chart builders
        └── pages/                 # PerformancePage, PerfReportPage, PerfComparePage, TasksPage
skills/
└── evalperf/                      # Coding Agent skill (SKILL.md + perf/diagnosis/architecture references)
```

---

## Installation

### Prerequisites

- **Python** ≥ 3.11
- **Node.js** & **pnpm** (only required when building from a git source checkout; installing from a pre-built wheel or sdist does **not** require Node.js)

### Build & Install from Source

`setup.py` automatically runs `pnpm run build` and bundles `evalscope/web/dist/` into the package:

```bash
git clone https://github.com/CS-liujf/evalperf.git
cd evalperf

# Build wheel (automatically compiles Vue frontend) and install with service + perf extras
uv build --wheel
uv pip install "dist/evalperf-*.whl[service]"
```

If you only modified Python code and want to skip rebuilding the frontend:

```bash
EVALPERF_SKIP_WEB_BUILD=1 uv build --wheel
```

---

## Quick Start

### 1. Launch the Web Dashboard

```bash
evalperf service --port 9000 --outputs ./outputs
```

Open `http://127.0.0.1:9000` in your browser:

- **Tasks (`/tasks`)**: Configure your OpenAI-compatible endpoint, fill in optional **Name** (`alias`) and **Description**, pick a dataset (e.g. `agentic_replay_verified`), preview the JSON payload, and launch.
- **Performance (`/performance`)**: Browse all CLI and Web runs, expand rows with descriptions, click any report cell to open its full analysis in a new tab, or check 2 reports and click **Compare (2)**.

### 2. Run from CLI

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
  --description "vLLM TP=8, prefix caching enabled"
```

Results are saved under `outputs/<YYYYMMDD_HHMMSS>_perf/qwen3.8-27b-fp8/` and immediately discoverable in the Web dashboard.

### 3. CLI & Coding Agent Diagnosis

```bash
# List reports (auto Rich tables on TTY; zero-ANSI Markdown when piped or called by an agent)
evalperf analyze list --outputs ./outputs

# Automated single-report bottleneck diagnosis & Baseline-vs-Candidate comparison
evalperf analyze report latest --outputs ./outputs
evalperf analyze compare latest~1 latest --outputs ./outputs

# Drill down into a trace, inline-accuracy turn, or export a 2-step KV repro JSONL
evalperf analyze trace latest --outputs ./outputs --trace "<trace_id>"
evalperf analyze turn latest --outputs ./outputs --index 0
evalperf analyze request latest --outputs ./outputs --row-id 1 --repro /tmp/repro.jsonl
```

To teach your local Coding Agent (Antigravity, Claude Code, Codex, etc.) how to run `evalperf perf` and diagnose reports, install or symlink [`skills/evalperf/`](skills/evalperf/SKILL.md) into your agent's skills directory.

*(Compatibility note: the legacy `evalscope` CLI alias is retained alongside `evalperf`, and the internal Python import namespace remains `evalscope` to facilitate tracking upstream fixes.)*

---

## Development Workflow

```bash
# 1. Start the Flask backend (port 9000)
evalperf service --port 9000 --outputs ./outputs

# 2. Start the Vite dev server (port 9001, proxies /api -> 9000)
cd evalscope/web
pnpm install
pnpm dev

# 3. Format, lint, type-check, and verify API contracts
pnpm format
pnpm lint
pnpm typecheck
pnpm contracts:check
```

---

## Acknowledgments & License

EvalPerf is licensed under the **Apache License 2.0** (see [LICENSE](LICENSE) and [NOTICE](NOTICE)).

- Based on [EvalScope](https://github.com/modelscope/evalscope) by the ModelScope team (Apache-2.0).
- Inline agentic replay scoring adapted from and extended beyond [MLCommons / MLPerf Inference `endpoints`](https://github.com/mlcommons/endpoints) (Apache-2.0).
