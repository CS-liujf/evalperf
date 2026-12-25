# EvalPerf Diagnosis Playbook

Domain interpretation rules distilled from EvalPerf's diagnostic kernel (`evalscope/perf/analysis/`) and Web UI guides (`WALL_CLOCK_TIMELINE_GUIDE_MD`, `TURN_PROFILE_GUIDE_MD`, `TPOT_SCALING_GUIDE_MD`, `SEMANTIC_PATH_GUIDE_MD`, `compareModel.ts`).

Use this playbook during **Step 2** and **Step 3** of diagnosis to separate real inference engine bottlenecks from workload or measurement artifacts.

---

## 1. Comparison Fairness & Sample Confidence (Check First!)

Before drawing conclusions from any `compare` or `report` output:

| Check | Signal | Interpretation & Action |
| --- | --- | --- |
| **Mode conflict** | `[CRITICAL] Mode conflict` | One report is input-only (embedding/rerank) and the other is token generation. Stop — not comparable. |
| **Workload mismatch** | `[WARN] Workload mismatch` | Different `dataset`, `dataset_path`, `max_output_tokens`, `min/max_turns`, or `api` between Baseline and Candidate. Call out clearly; deltas are confounded. |
| **Configuration Diff** | Non-empty diff table | Volatile keys (`alias`, `total_test_time`, etc.) are already ignored. Every remaining diff (including `description` notes) is a candidate causal variable. |
| **Sample tier `critical`** | `n < 30` requests | Low-sample regime. P90/P95/P99 are marked `(low-n)` and de-emphasized. Report trends only as preliminary signals, never hard regressions. |
| **Sample tier `warn`** | `30 <= n < 100` requests | Moderate sample size. Means and P50 are usable; interpret P95/P99 cautiously. |
| **Sample tier `ok`** | `n >= 100` requests | Sufficient sample size for percentile comparisons (still verify matched trace turns and error rate). |

---

## 2. Prefill & KV Cache Diagnostics

Metrics come from `Prefill & KV Cache` and `Low-Cache-Hit Prefill Windows` (which bucket prefill events by first-token timestamp `start + TTFT`).

| Symptom | Key Signals | Likely Cause | Next Verification / Action |
| --- | --- | --- | --- |
| **Cold Turn 1 slow, Warm Turns fast** | High `Turn 1 TTFT`, high `Warm Turns Cache Hit (>80%)`, low `Warm TTFT` | Expected cold prefill on fresh system prompt + tools + repo context. | Normal if within SLA; optimize prefill compute (chunked prefill, TP/prefill parallelism) or system-prompt prefix sharing across traces. |
| **Warm Turns (Turn >= 2) low cache hit** | `Warm Turns Cache Hit < 60%` or `Low-Cache-Hit Prefill Windows` coinciding with `TTFT P50` spikes | 1) Prefix caching disabled on server; 2) KV cache memory pressure causing prefix eviction under concurrency; 3) Prefix drift (non-deterministic prompt/tool formatting or `enable_salt: true`). | Inspect a slow warm turn via `evalperf analyze trace` → `evalperf analyze request --row-id <id> --repro repro.jsonl --repro-level l0` (or `l1` / `l2` for progressive multi-turn KV state). If isolated **L0** hits cache while full run misses, escalate to **L1/L2** to distinguish **KV cache eviction / fragmentation across turns** vs **concurrency pressure**; if even L0 misses, check **prefix caching config or prompt prefix drift**. |
| **TTFT grows super-linearly with prompt buckets** | `TTFT by New/Prompt Tokens` bucket jump | Prefill compute saturation, quadratic attention overhead at long context, or queuing behind concurrent prefills (`In-flight at start` elevated). | Check `In-flight at start` on outlier requests: high in-flight points to **prefill queuing / scheduling**; `in_flight == 1` points to **single-request prefill compute**. |

---

## 3. Decode & TPOT Scaling Diagnostics

Metrics come from `Decode & TPOT Scaling`. Context Length is `prompt_tokens + completion_tokens`.

- **`TPOT`** = `(Latency - TTFT) / (Completion Tokens - 1)`: true backend per-token decode cost.
- **`Median ITL`**: median client-perceived interval between consecutive SSE chunks.

| Symptom | Key Signals | Likely Cause | Next Verification / Action |
| --- | --- | --- | --- |
| **Special-token SSE swallowing (FALSE POSITIVE ITL spike!)** | `special_token_swallow_count > 0` (`Median ITL >= 1.6x TPOT` AND `sse_chunks < 0.75x completion_tokens`) | Common with `ignore_eos: true` (e.g., `trie_*`) + server `skip_special_tokens=True`: model emits filtered special tokens (`<\|im_end\|>`, etc.) that consume real decode steps without emitting SSE chunks, multiplying client ITL to `2x`/`3x` TPOT while actual GPU decode (`TPOT`) stays normal. | **Do NOT report as a GPU decode slowdown.** Confirm `TPOT` follows the main curve and inspect the flagged request's `sse_chunks` vs `completion_tokens`. |
| **Steep TPOT context-length slope** | High `slope_ms_per_10k_tokens` (e.g., `>= 8 ms / 10k tok`, positive `r`) | KV-cache memory-bandwidth bottleneck during attention decode as context grows. | Check KV cache quantization (FP8 KV), attention backend (FlashAttention / FlashInfer / MLA), tensor parallelism, or memory bandwidth utilization. |
| **High TPOT at short context or rising with concurrency** | Flat context slope, but TPOT jumps from `Parallel 1` to `Parallel N` (or correlates with high `In-flight at start`) | Continuous batching contention, prefill chunks stalling decode steps, or scheduler overhead. | Compare `Parallel 1` vs `Parallel N` in `compare` / `Run Overview`; check server `max_num_batched_tokens`, chunked prefill chunk size, or PD disaggregation. |
| **`Tool-call first` slower than `Text/Reasoning first`** | Gap in `By First Output Type` (`Tool-call first` vs `Text/Reasoning first`) | Structured tool-call parser buffering or grammar/constrained-decoding overhead on tool calls. | Note that when thinking mode is on (`reasoning -> tool_calls`), all turns start with reasoning so the series collapses to `Text/Reasoning first`. If a split appears with higher TTFT/TPOT on `Tool-call first`, audit server tool-call parser / guided decoding overhead. |

---

## 4. Wall-Clock Concurrency, Tail Drain & Worker Balance

Physical-phase bucketing aligns `In-flight`, `Completion tok/s`, `TTFT`, `TPOT`, `Cache Hit`, and `New Prompt tok/s` on wall-clock time (`bucketCount = clamp(round(sqrt(N) * 3), 10, 48)`).

| Symptom | Key Signals | Likely Cause | Next Verification / Action |
| --- | --- | --- | --- |
| **Low overall throughput with heavy tail drain** | High `Tail drain %` (e.g. `>= 25%–50%`), `Worker span imbalance >= 1.5x` | **Workload straggler / Tail Drain**: short traces finished early while 1–2 long traces drained alone on one worker (`In-flight` stepped down `P → ... → 1`). **Not an engine throughput regression.** | Look at `Worker Balance` and `Slowest Traces`. For fairer measurement, increase `--number` (more conversations per worker) or balance trace lengths via 2D `--conversation-indices`, and inspect per-request `TPOT`/`TTFT` during full-concurrency windows when tail drain differs. |
| **Low concurrency utilization even before tail drain** | `avg_inflight << target_parallel`, high `Idle windows` | Client pacing gap (e.g., `inject_tool_delay` / `tool_call_latency` sleeps between turns, or `--rate` cap), or insufficient traces (`number < parallel`). | Verify `--number >= --parallel` and whether simulated tool-call sleeps are intentionally enabled. |
| **Decode-only windows** | `decode_only_windows > 0` | Normal in long-output runs: no new prefill finished during those buckets while existing requests continued decoding. | Not an error by itself; expect `TTFT`/`Cache Hit` gaps in those windows while `Completion tok/s` and `TPOT` stay active. |

---

## 5. Agentic Inline Accuracy & OSL Diagnostics

Applies to `agentic_replay_verified` runs (`evalscope/perf/utils/agentic_inline_scorer.py`).

### Understanding Semantic Score vs. Raw IoU

Both metrics evaluate the **exact same turns and commands**; only feature granularity differs:

- **Raw IoU** (MLPerf baseline): Multiset IoU of normalized raw shell executables (for `coding` domain) or exact intent set match (for `workflow` domain). Penalizes valid alternative tools (e.g. `rg` vs `grep`, `cat` vs `sed -n`) as `0%`.
- **Semantic Score** (EvalPerf Semantic + Path):
  1. Strips formatting pipe tails (`| head`, `| tail`, `| sort`, `| tee`) and maps commands into **6 semantic action families**:
     - `inspect`: `cat` (no redirect), `sed -n`, `grep`/`rg`, `find`, `ls`, `head`/`tail`, `awk`
     - `edit`: `sed -i`, `cat >`, `patch`/`apply_patch`, file-writing `python`, `cp`/`mv`/`rm`/`mkdir`
     - `exec`: `pytest`, `python`/`python3`, `node`, `go`, `cargo`, `make`, `bash`/`sh`
     - `env`: `pip`/`uv`, `conda`/`poetry`, `npm`/`pnpm`/`yarn`, `apt`
     - `vcs_read`: `git diff`, `git log`, `git status`, `git show`, `git blame`
     - `vcs_write`: `git checkout`, `git apply`, `git reset`, `git add`/`git commit`
     *(Non-bash structured tools map directly to `tool:<name>`.)*
  2. Extracts repository-relative target paths (ignoring `/tmp/` and `/dev/`) and computes soft Jaccard similarity (`1.0` exact path match, `0.5` parent/child directory containment).
  3. Blends as `0.6 × ActionSim + 0.4 × PathSim` (or `ActionSim` when neither side touches repo paths).

### Inline Accuracy Triage Matrix

| Symptom | Key Signals | Likely Cause | Next Verification / Action |
| --- | --- | --- | --- |
| **High Semantic Score, Low Raw IoU** | `Semantic - Raw IoU >= +15 pp` (e.g., `85%` vs `57%`) | Model chose semantically equivalent commands/tools targeting the same files (`rg` instead of `grep`, `python` test runner vs `pytest`). **Usually benign**, not an accuracy regression. | Spot-check 1–2 turns via `evalperf analyze turn` to confirm actions & targets match intent. |
| **Both Semantic & Raw IoU drop** | Low `Semantic` AND low `Raw IoU` on Candidate vs Baseline | Real behavioral divergence (wrong action family, wrong target path, quantization degradation, wrong chat template/tool schema, or truncated output). | Drill down on `Lowest-Scoring Turns` using `evalperf analyze turn --index <idx>`. Check `GT -> Model Actions`, `Target Paths`, `Tool-Call Valid`, and actual model output. |
| **`near_max_output_tokens_count > 0` or high OSL ratio** | `Output/GT ratio` very high (e.g., `> 5x`) and turns hitting `max_output_tokens` | Thinking/reasoning budget consumed `max_output_tokens` before the model emitted its tool call or final reply, causing missing/broken tool calls and `0%` turn scores (plus inflated latency!). | Inspect flagged turns with `evalperf analyze turn --index <idx> --full`. Raise `--max-output-tokens` (e.g., `8192`) or review server thinking/reasoning config. |
| **Low `Tool-Call Valid` (< 95%)** | `tool_call_validity_pct` drop | Malformed JSON arguments, broken tool-call parser on serving engine, or prompt/chat-template mismatch. | Inspect failed turns via `evalperf analyze turn --index <idx>` and inspect server tool-call parser flags (e.g., vLLM `--tool-call-parser`). |
