---
name: evalperf
description: >-
  LLM inference performance benchmarking, Agentic multi-turn replay, and
  automated bottleneck diagnosis with EvalPerf (`evalperf perf`,
  `evalperf analyze`, `evalperf service`). Use when the user asks to:
  (1) run inference stress tests, concurrency sweeps, open-loop rate tests,
  SLA auto-tuning, or Agentic multi-turn replay (`agentic_replay_verified`,
  `trie_*`); (2) analyze a performance report or compare Baseline vs.
  Candidate runs (TTFT, TPOT, ITL, KV cache hit rate, tail drain, worker
  balance, throughput, Inline Accuracy Semantic + Path vs. Raw IoU, OSL /
  thinking truncation); (3) drill down into slow traces, low-scoring turns,
  or export L0/L1/L2 KV-cache reproduction JSONL; (4) launch the EvalPerf Web
  dashboard. Trigger on: evalperf, evalperf perf, evalperf analyze,
  evalscope perf, evalscope analyze, 压测, 性能测试, 跑 benchmark,
  分析压测报告, 对比两次压测, 性能诊断, TTFT, TPOT, KV cache 命中率,
  tail drain, Inline Accuracy, Semantic Score, Raw IoU, agentic replay,
  轨迹回放. Do NOT trigger for: model training / finetuning or unrelated
  application code changes.
---

# EvalPerf

**EvalPerf** combines EvalScope's inference benchmarking engine with fixed-history multi-turn agentic replay, inline accuracy verification (Raw IoU adapted from MLPerf + Semantic + Path + AI Judge), a Vue 3 + ECharts Web console, and a Flask-free Python diagnostic CLI (`evalperf analyze`).

> **Scope note**: EvalPerf currently focuses on **Performance** & **Agentic Replay**. The legacy `evalperf eval` workflow is disabled in the Web UI pending refactor. *(The legacy `evalscope` CLI alias and internal `evalscope.*` Python import namespace remain available for compatibility.)*

## Progressive Disclosure — Read Only What Matches

Do not preload every reference file; open only what the current request needs:

| Need | Reference File |
| --- | --- |
| Run `evalperf perf` (flags, sweeps, Agentic Replay, `trie_*`, SLA auto-tune, Web UI) | [references/perf-run-reference.md](references/perf-run-reference.md) |
| Interpret bottlenecks, anomalies, or Baseline-vs-Candidate deltas | [references/diagnosis-playbook.md](references/diagnosis-playbook.md) |
| Understand how EvalPerf executes tests, source code map, artifact schemas, or run custom SQLite/Python queries | [references/architecture-and-artifacts.md](references/architecture-and-artifacts.md) |

---

## Workflow 1: Run Performance Benchmarks & Web Dashboard

Verify the environment first (use the project's virtualenv if present, e.g., `.venv/bin/evalperf`):

```bash
evalperf --version
```

### Common `evalperf perf` Patterns

**1. Standard throughput / concurrency sweep** (`--parallel` and `--number` pair positionally):

```bash
evalperf perf \
  --model qwen3-32b \
  --url http://127.0.0.1:8001/v1/chat/completions \
  --api openai \
  --dataset random \
  --tokenizer-path /path/to/model \
  --min-prompt-length 1024 --max-prompt-length 1024 \
  --max-output-tokens 512 \
  --parallel 1 4 16 --number 20 80 320 \
  --stream \
  --alias "qwen3-32b-sweep" \
  --description "vLLM TP=4, prefix caching on"
```

**2. Agentic multi-turn replay with Inline Accuracy (`agentic_replay_verified`)**:

```bash
evalperf perf \
  --model qwen3.8-27b-fp8 \
  --url http://127.0.0.1:8001/v1/chat/completions \
  --api openai \
  --dataset agentic_replay_verified \
  --dataset-path ./agentic_coding_2.5h.jsonl \
  --tokenizer-path /path/to/Qwen3.8-27B-FP8 \
  --multi-turn \
  --parallel 2 --number 4 \
  --min-turns 1 --max-turns 10 \
  --max-output-tokens 8192 \
  --stream \
  --alias "agentic-fp8-p2" \
  --description "vLLM TP=8, thinking enabled"
```

> **Thinking-model tip**: When reasoning/thinking mode is enabled, set `--max-output-tokens` large enough (e.g., `4096`–`8192`) so thinking tokens do not exhaust the budget before the model emits its final answer or tool call.

**3. Launch the Web Dashboard**:

```bash
evalperf service --port 9000 --outputs ./outputs
```

*(Note: `evalperf app` is a deprecated alias for `evalperf service`.)*

Outputs land in chronologically sortable directories: `outputs/<YYYYMMDD_HHMMSS>_perf/<model_id>/`. For full parameter details (`--rate`, `--open-loop`, `--warmup-num`, `--conversation-indices`, `trie_*`, `--sla-auto-tune`, embedding/rerank), read [references/perf-run-reference.md](references/perf-run-reference.md).

---

## Workflow 2: Diagnose & Compare Performance Reports

### Working Principles (Preferred-First, With Escape Hatch)

1. **Start with `evalperf analyze` + explicit `--format md` (or `--format json`)**:
   - `evalperf analyze` computes metrics with exact parity to the EvalPerf Web UI and runs without Flask.
   - Always pass `--format md` (for reading) or `--format json` (for programmatic post-processing) so output is clean and zero-ANSI even inside a PTY. (Interactive human terminals without `--format` auto-render colored Rich tables.)
2. **Escape hatch — custom SQLite/Python analysis is welcome when needed**:
   - If `evalperf analyze` does not cover a specialized question (custom latency buckets, raw `inter_token_latencies` distributions, cross-turn text/tool-call regexes, custom correlations), write a focused Python/SQLite script against `benchmark_data.db` or the run's JSON artifacts.
   - Before querying raw files, read [references/architecture-and-artifacts.md](references/architecture-and-artifacts.md) for the exact schema, unit rules (DB latencies are in **seconds**; `benchmark_percentile.json` is in **milliseconds**), and how to reuse `RunLoader` directly.
   - Avoid dumping unfiltered multi-MB JSON files or full SQLite tables straight to stdout.
3. **Never skip fairness & sample-size checks**:
   - On comparisons, inspect `Configuration Diff` and `Alerts` (mode conflict / workload mismatch) **before** interpreting metric deltas.
   - Respect sample confidence tiers (`< 30` requests = `critical`, `< 100` = `warn`): do not call a single low-n P95/P99 blip a confirmed regression.

### 4-Step Progressive Diagnosis SOP

#### Step 1 — Discover target report(s)

Identify the `outputs` root (default `./outputs`) and list reports newest-first:

```bash
evalperf analyze list --outputs ./outputs --limit 20 --format md
```

Flexible report references accepted by every subcommand: `latest`, `latest~1`, `latest~N`, parent timestamp folder (e.g. `20261214_153454_perf`), exact/suffix relative path, unique `alias`, or direct filesystem path. Optional `--run` accepts full dir names (e.g. `parallel_2_number_3`) or shorthands (`p2`).

#### Step 2 — Run macro diagnosis or Baseline-vs-Candidate comparison

- **Single report**:
  ```bash
  evalperf analyze report latest --outputs ./outputs --format md
  ```
- **Two-report comparison**:
  ```bash
  evalperf analyze compare latest~1 latest --outputs ./outputs --format md
  ```

Inspect `Automated Findings`, `Configuration Diff`, `Sample confidence`, Prefill/KV Cache, Decode/TPOT scaling, Wall-Clock concurrency / Tail Drain / Worker balance, and Inline Accuracy. Consult [references/diagnosis-playbook.md](references/diagnosis-playbook.md) whenever an anomaly appears.

#### Step 3 — Drill down ONLY on flagged anchors

- **Slow or low-scoring multi-turn trace**:
  ```bash
  evalperf analyze trace latest --outputs ./outputs --run p2 --trace "django__django-16899" --format md
  ```
- **Inline Accuracy drop, invalid tool call, or thinking truncation** (`--index` from `Lowest-Scoring Turns`):
  ```bash
  evalperf analyze turn latest --outputs ./outputs --run p2 --index 29 --format md
  ```
  *(Add `--full` or `--max-chars 8000` only if truncated text hides the root cause.)*
- **Outlier request or KV-cache miss spike** (`--row-id` from `Slowest Requests` / `Failed Requests`):
  ```bash
  evalperf analyze request latest --outputs ./outputs --run p2 --row-id 25 --format md
  ```
  - Pass `--show-content` (and optionally `--max-chars 8000` / `--full`) to inspect only the current turn's input and model output (hidden by default).
  - Pass `--repro /tmp/repro_row25.jsonl [--repro-level l0|l1|l2]` to export an OpenAI JSONL reproduction sequence:
    - `l0` *(default)*: 2-step prefix warmup (`max_tokens=1`) + target turn — fastest check for prefix-cache hit / single-turn TTFT.
    - `l1`: Trace turns `1..k` with warmup turns capped at `max_tokens=1` — reproduces progressive prefix-cache growth without waiting for prior decodes.
    - `l2`: (`agentic_replay_verified` only) Trace turns `1..k` with each preceding turn's recorded model reply `M_i` appended (`max_tokens=1`) — seeds both the shared prefix trunk and diverged `M_i` KV-cache side branches via fast prefill without waiting for full decode.

#### Step 4 — Synthesize root causes & actionable next steps

If the workspace contains inference server launch scripts, configs, or engine source code (e.g., vLLM / SGLang flags, Slurm scripts), cross-check them against the observed bottleneck before finalizing advice.

Present findings in this structure:

1. **Summary Verdict**: 2–3 sentences answering the user's question directly (explicitly noting sample confidence and any config differences).
2. **Key Evidence**: Concrete metrics with exact report/run/trace/turn/`row_id` anchors.
3. **Root-Cause Hypotheses (Ranked)**: Distinguish engine bottlenecks (prefill, KV eviction, decode bandwidth, scheduling) from workload/measurement artifacts (tail drain, worker imbalance, special-token SSE swallowing, Raw IoU vs. Semantic equivalence).
4. **Recommended Next Verification**: Minimal concrete experiment (specific server flag change, `--max-output-tokens` adjustment, targeted `--conversation-indices` rerun, or `--repro` replay).
