# EvalPerf Execution Architecture, Code Map & Artifact Schemas

Read this reference when you need to understand **how EvalPerf schedules requests and computes metrics**, locate source code for deeper verification, or write a **custom Python/SQLite analysis script** beyond what `evalperf analyze` reports.

> **Package naming note**: The distribution package (`pip`/`uv`) and primary CLI command are **`evalperf`** (with `evalscope` retained as a compatibility CLI alias), while the internal Python source tree and import namespace remain **`evalscope`** so upstream `modelscope/evalscope` fixes remain easy to diff and reference.

---

## 1. How EvalPerf Executes Benchmarks

### Execution Modes

1. **Single-Turn Closed-Loop** (`evalscope/perf/benchmark.py` → `evalscope/perf/core/strategies/closed_loop.py`)
   - Maintains up to `--parallel` concurrent in-flight requests until `--number` requests (or `--duration`) complete.
   - If `--rate > 0`, pacing is rate-capped.
2. **Single-Turn Open-Loop** (`evalscope/perf/core/strategies/open_loop.py`, enabled via `--open-loop` or multi-rate sweeps)
   - Dispatches requests at target `--rate` regardless of prior completion, revealing true queuing buildup under overload.
   - **Not supported** for `--multi-turn` because turn `k` depends sequentially on turn `k-1`.
3. **Multi-Turn & Agentic Replay** (`evalscope/perf/multi_turn_benchmark.py` → `evalscope/perf/core/strategies/multi_turn.py`)
   - Spawns `--parallel` async workers; each worker holds **one active conversation** at a time and steps through its turns sequentially.
   - **`--number` means total conversations**, NOT total HTTP requests (total requests ≈ `conversations × turns_per_conversation`).
   - Two multi-turn dataset styles:
     - **Fixed-history replay (`agentic_replay_verified`)**: Every turn sends the exact recorded conversation history + `tools` declaration + `X-Session-ID` header (so errors in turn `k` do not derail turn `k+1`), while pairing each model response against the recorded reference assistant row for post-run **Inline Accuracy** scoring (`evalscope/perf/utils/agentic_inline_scorer.py`).
     - **Live-append / length-replay (`random_multi_turn`, `trie_*`, `share_gpt_*_multi_turn`)**: Appends live replies or synthesizes token-length-matched prompts + `tool_call_latency` sleeps between turns.
   - **Why Tail Drain happens**: Because each worker finishes its assigned conversations sequentially, if one worker receives significantly longer traces (more turns or longer generations), all other workers go idle while the last worker drains — lowering `Overall` throughput relative to `Steady State`.

### How Metrics Are Measured

- **HTTP / SSE client** (`evalscope/perf/core/http_client.py`): Records wall-clock `start_time`, `first_chunk_latency` (TTFT, seconds), per-SSE-chunk gaps `inter_chunk_latency` (list of seconds), `completed_time`, `latency` (seconds), and `response_messages`.
- **Token counts & KV cache** (`evalscope/perf/utils/benchmark_util.py`): Extracts `prompt_tokens`, `completion_tokens`, and `cached_tokens` (from `usage.prompt_tokens_details.cached_tokens`), computes `time_per_output_token` (`TPOT = (latency - ttft) / (completion_tokens - 1)` in seconds), and detects `first_output_type` (`text`, `reasoning`, `tool_call`).
- **Workload throughput windows** (`evalscope/perf/utils/workload_timeline.py`): Computes `Overall`, `Last 30s`, and `Steady-state` (drops the initial `warmup_frac = 20%` of wall-clock duration) for Total Prompt, New Prompt (`prompt - cached`), Cached Prompt, and Completion tokens/s.
- **Multi-run sweeps** (`evalscope/perf/main.py`): Loops over paired `(--parallel, --number)` or `--rate` points, writing one subdirectory per run point under a single timestamped report folder.

---

## 2. Source Code Map

| Responsibility | Path |
| --- | --- |
| CLI entry point & subcommands | `evalscope/cli/cli.py`, `evalscope/cli/start_perf.py`, `evalscope/cli/analyze.py`, `evalscope/cli/start_service.py` |
| Perf arguments & validation | `evalscope/perf/arguments.py`, `evalscope/perf/multi_turn_args.py` |
| Sweep runner & single/multi-turn orchestration | `evalscope/perf/main.py`, `evalscope/perf/benchmark.py`, `evalscope/perf/multi_turn_benchmark.py` |
| Async execution strategies & HTTP SSE client | `evalscope/perf/core/pipeline.py`, `evalscope/perf/core/http_client.py`, `evalscope/perf/core/strategies/{closed_loop,open_loop,multi_turn}.py` |
| Agentic & Trie replay datasets | `evalscope/perf/plugin/datasets/agentic_replay_verified.py`, `evalscope/perf/plugin/datasets/trie.py`, `evalscope/perf/plugin/datasets/multi_turn.py` |
| Inline Accuracy (MLPerf Raw IoU + Semantic/Path + OSL) | `evalscope/perf/utils/agentic_inline_scorer.py` |
| SQLite writer, summaries, traces, timelines | `evalscope/perf/utils/db_util.py`, `evalscope/perf/utils/trace_metrics.py`, `evalscope/perf/utils/workload_timeline.py` |
| Report & SQLite reader (reusable Python loader!) | `evalscope/perf/utils/report/perf_data.py`, `evalscope/perf/utils/report/summary.py`, `evalscope/service/perf_archive.py` |
| Flask-free analysis kernel & formatters | `evalscope/perf/analysis/{diagnostics,compare,drilldown,formatter,rich_formatter}.py` |
| Web UI domain logic & chart guides | `evalscope/web/src/domain/perf/{compareModel,multiTraceCharts,requestCharts,semanticGuide,traceMatch}.ts` |

---

## 3. Output Directory Layout

Both CLI (`evalperf perf`) and Web Tasks write to the same directory convention:

```text
outputs/<YYYYMMDD_HHMMSS>_perf/<model_id>/
├── benchmark.log                  # Execution log
├── performance_summary.txt        # Human-readable table printed at run end
├── progress.json                  # Optional progress tracker snapshot
└── parallel_<P>_number_<N>/       # One dir per run point (or rate_<R>_number_<N>/)
    ├── benchmark_args.json        # Full Arguments config (model, dataset, alias, description, ...)
    ├── benchmark_data.db          # SQLite DB with `result` table (and optional `transition` table)
    ├── benchmark_summary.json     # Run-level aggregate metrics
    ├── benchmark_percentile.json  # Percentile rows (10%..99%)
    ├── trace_summary.json         # Per-trace rollups (multi-turn runs)
    ├── workload_throughput.json   # Overall / Last 30s / Steady-state tok/s
    ├── workload_timeline.json     # Cumulative token timeline points
    └── inline_accuracy.json       # Per-turn Semantic + Path & Raw IoU verification (agentic_replay_verified)
```

*(Older historical reports may use `<task_id>/perf/` instead of `<YYYYMMDD_HHMMSS>_perf/<model_id>/`; `evalperf analyze` supports both.)*

---

## 4. Artifact Schemas & Unit Gotchas (Critical for Custom Scripts!)

### Unit Conventions — Watch Out!

| Source | Latency / TTFT / TPOT / ITL Unit |
| --- | --- |
| `benchmark_data.db` (`result` table) | **Seconds** (`latency`, `first_chunk_latency`, `time_per_output_token`, `inter_token_latencies`) |
| `RunLoader.load_all(...)` (`RequestRecord`) | **Seconds** (raw DB fields: `latency`, `first_chunk_latency`, `time_per_output_token`, `inter_token_latencies`) |
| `benchmark_percentile.json` | **`latency` in seconds; `ttft`, `tpot`, `itl` ALREADY in milliseconds!** |
| `evalscope.service.perf_archive` (`list_request_metrics`) & `evalperf analyze` | **`latency_s` in seconds; `ttft_ms`, `tpot_ms`, `median_itl_ms` in milliseconds** |

### SQLite `benchmark_data.db` (`result` table) Encoding

Defined in `evalscope/perf/utils/db_util.py`:

| Column | SQL Type | Encoding / Meaning |
| --- | --- | --- |
| `rowid` | `INTEGER` | 1-based SQLite row ID (matches `--row-id` in `evalperf analyze request`) |
| `request` | `TEXT` | **Plain JSON string** (`json.loads(row)`) of the outgoing API request body |
| `response_messages` | `TEXT` | **Base64-encoded `pickle.dumps(...)`** (`pickle.loads(base64.b64decode(row))`) — list of raw SSE/JSON response chunks |
| `inter_token_latencies` | `TEXT` | **Plain JSON string** (`json.loads(row)`) — list of inter-chunk intervals in **seconds** |
| `start_time`, `completed_time` | `REAL` | Wall-clock timestamps in **seconds** |
| `latency`, `first_chunk_latency`, `time_per_output_token` | `REAL` | Per-request timings in **seconds** |
| `success`, `is_stream` | `INTEGER` | `1` / `0` booleans |
| `prompt_tokens`, `completion_tokens`, `cached_tokens` | `INTEGER` | Token counts (`cached_tokens` is `NULL` when the server did not report prompt token details, e.g. missing `--enable-prompt-tokens-details`, NOT a cache miss) |
| `first_output_type` | `TEXT` | `'text'`, `'reasoning'`, `'tool_call'`, or `NULL` |
| `trace_id`, `conversation_id`, `turn_index`, `worker_id` | `TEXT`/`INT` | Multi-turn trace & worker attribution (`NULL` for single-turn runs) |

---

## 5. Escape Hatch: Reusing `RunLoader` & `perf_archive` in Custom Python

When writing an ad-hoc Python script for deep custom slicing, prefer reusing `resolve_report_ref`, `RunLoader`, or `evalscope.service.perf_archive` (all **Flask-free**!) instead of hand-decoding base64 pickles or risking unit mismatches:

```python
import os
from statistics import median

from evalscope.perf.analysis import resolve_report_ref
from evalscope.perf.utils.report.perf_data import RunLoader
from evalscope.service.perf_archive import list_request_metrics, load_inline_accuracy

root_dir, rel_path = resolve_report_ref('./outputs', 'latest')
report_dir = os.path.join(root_dir, rel_path)

# Option A: Typed RunData / RequestRecord objects (note: RequestRecord timings are in SECONDS)
runs = RunLoader.load_all(report_dir, with_requests=True)
run = runs[0]
for rec in run.requests:
    if rec.time_per_output_token and rec.inter_token_latencies:
        med_itl_ms = median(rec.inter_token_latencies) * 1000.0
        tpot_ms = rec.time_per_output_token * 1000.0
        if med_itl_ms > 1.5 * tpot_ms:
            print(rec.conversation_id, rec.turn_index, round(tpot_ms, 2), round(med_itl_ms, 2), len(rec.inter_token_latencies), rec.completion_tokens)

# Option B: Pre-normalized request metrics (ttft_ms/tpot_ms in ms) & inline_accuracy.json
metrics_payload = list_request_metrics(root_dir, rel_path, run.dir_name)
# Raises PerfArchiveError(404) if the run has no inline_accuracy.json
inline_acc = load_inline_accuracy(root_dir, rel_path, run.dir_name)  # keys: score, semantic_score, osl, per_turn, ...
```

For raw SQLite queries directly on `benchmark_data.db`:

```python
import os, sqlite3
from evalscope.perf.analysis import resolve_report_ref

root_dir, rel_path = resolve_report_ref('./outputs', 'latest')
db_path = os.path.join(root_dir, rel_path, 'parallel_2_number_3', 'benchmark_data.db')

with sqlite3.connect(db_path) as conn:
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        'SELECT rowid, conversation_id, turn_index, latency, first_chunk_latency * 1000 AS ttft_ms, '
        'time_per_output_token * 1000 AS tpot_ms, prompt_tokens, cached_tokens, completion_tokens '
        'FROM result WHERE success = 1 ORDER BY latency DESC LIMIT 10'
    ).fetchall()
    for r in rows:
        print(dict(r))
```
