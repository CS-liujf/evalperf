# EvalPerf Run & Web Dashboard Reference

Complete practical reference for running `evalperf perf` benchmarks and launching the `evalperf service` Web dashboard. All CLI flags can also be checked live via `evalperf perf --help` and `evalperf service --help`.

---

## 1. Model, Endpoint & Connection

| Flag | Default | Notes |
| --- | --- | --- |
| `--model` | *(required)* | Model name sent in API requests (also used as output subdir `<model_id>`) |
| `--api` | `openai` | `openai`, `openai_responses`/`responses`, `openai_embedding`/`embedding`, `openai_rerank`/`rerank`, `local`, `local_vllm` |
| `--url` | `http://127.0.0.1:8877/v1/chat/completions` | Target inference endpoint |
| `--api-key` | `None` | Bearer API key |
| `--headers` | `None` | Extra HTTP headers (`--headers K1=V1 K2=V2`) |
| `--tokenizer-path` | `None` | Local/HF tokenizer path for accurate token counting & `random`/`trie_*` length synthesis |
| `--connect-timeout` / `--read-timeout` / `--total-timeout` | `None` / `None` / `21600` | Timeout controls in seconds |
| `--no-test-connection` | `False` | Skip preflight connection probe |

---

## 2. Concurrency, Sweeps, Rate & Warmup

| Flag | Default | Notes |
| --- | --- | --- |
| `--parallel` | `1` | Concurrency level(s). Accepts multiple values for sweeps (e.g. `--parallel 1 2 4`) |
| `-n, --number` | `1000` | Total requests (single-turn) or **total conversations** (`--multi-turn`). Must pair positionally with `--parallel` |
| `--rate` | `-1` | Requests/sec cap (`-1` = closed-loop without rate limit). Accepts multiple values for open-loop rate sweeps (e.g. `--rate 5 10 20`) |
| `--open-loop` | `False` | Enable open-loop Poisson/fixed-rate dispatch (single-turn only; **not supported** for `--multi-turn`) |
| `--duration` | `None` | Optional time-bounded run duration |
| `--warmup-num` | `0` | Warmup count (`>= 1`) or fraction of `--number` (`0 < v < 1`) |
| `--exclude-warmup-overlap` | `False` | Exclude requests overlapping the warmup phase from steady metrics |
| `--sleep-interval` | `5` | Cooldown seconds between consecutive sweep runs |
| `--enable-pd-metrics` | `False` | Record PD-disaggregation handoff metrics from streaming inter-chunk latencies |

### Pairing Multi-Run Sweeps

```bash
# 3 closed-loop runs: (p=1, n=20), (p=4, n=80), (p=16, n=320)
evalperf perf --model my-model --url http://127.0.0.1:8001/v1/chat/completions \
  --parallel 1 4 16 --number 20 80 320 --stream
```

---

## 3. Datasets & Multi-Turn / Agentic Replay

### Built-in Datasets

| `--dataset` | Mode | Purpose |
| --- | --- | --- |
| `agentic_replay_verified` | Multi-turn (fixed history) | MLPerf-schema Agentic JSONL replay + **Semantic + Path** & **Raw IoU** Inline Accuracy (`--dataset-path` required) |
| `trie_agentic_coding` / `trie_code_qa` / `trie_office_work` | Multi-turn | Replays `applied-compute/trie` 8k agentic traces (synthesized prompts, `tool_call_latency` sleep, length-capped replies) |
| `trie_custom` | Multi-turn | Custom trie-schema JSONL via `--dataset-path` |
| `random_multi_turn` / `share_gpt_zh_multi_turn` / `share_gpt_en_multi_turn` / `custom_multi_turn` | Multi-turn (live append) | Appends live assistant outputs into conversation history across turns |
| `openqa` | Single-turn | General open-ended QA prompts (default) |
| `random` | Single-turn | Exact prompt/output length control (`--min-prompt-length`, `--max-prompt-length`, `--prefix-length`, `--prefix-count`) |
| `line_by_line` / `longalpaca` / `share_gpt_zh` / `share_gpt_en` / `speed_benchmark` / `swe_smith` / `workload_trace` / `custom` | Single-turn | Standard prompt/trace replay datasets |
| `random_vl` / `flickr8k` / `mmmu_multi_image` / `kontext_bench` | Multimodal | Vision-language benchmarks (`--image-width`, `--image-height`, `--image-num`) |
| `embedding` / `random_embedding` / `embedding_batch` / `random_embedding_batch` | Embedding | Pair with `--api embedding` |
| `rerank` / `random_rerank` | Rerank | Pair with `--api rerank` |

### Multi-Turn & Agentic Replay Flags

| Flag | Default | Notes |
| --- | --- | --- |
| `--multi-turn` | `False` | Enable multi-turn conversation scheduler (`multi_turn_benchmark.py`) |
| `--min-turns` / `--max-turns` | `None` | Min/max turns per conversation |
| `--conversation-indices` | `None` | 1-based conversation selection; supports 1D list (shared pool) or 2D per-worker pinned lists (e.g. `[[1, 3], [2, 4]]`) |
| `--dataset-args` | `None` | JSON object of dataset-specific options (for `agentic_replay_verified`: `{"enable_salt": false, "inject_tool_delay": false, "shuffle": true, "seed": 42}`) |
| `--multi-turn-args` | `None` | JSON object for `random_multi_turn` (`first_turn_length`, `subsequent_turn_length`, `chars_per_token`, `num_workers`) |

### `trie_*` Note (`ignore_eos`)

`trie_*` datasets cap each turn to recorded output lengths and expect the model not to stop early; pass `--extra-args '{"ignore_eos": true}'`. Note that `ignore_eos: true` with server-side `skip_special_tokens=True` can cause special-token SSE swallowing (see [diagnosis-playbook.md](diagnosis-playbook.md)).

### Prompt & Sampling Settings

| Flag | Default | Notes |
| --- | --- | --- |
| `--max-output-tokens` | `2048` | Max generated output tokens (set `4096`–`8192` for thinking/reasoning models to avoid truncation!) |
| `--min-output-tokens` | `None` | Minimum generated output tokens |
| `--temperature` / `--top-p` / `--top-k` | `0.0` / `None` / `None` | Sampling controls (`0.0` recommended for deterministic inline-accuracy comparison) |
| `--stream` / `--no-stream` | `--stream` | Streaming must be enabled to measure accurate TTFT, TPOT, and ITL |
| `--extra-args` | `{}` | Arbitrary JSON merged into the API request body (e.g. `'{"chat_template_kwargs": {"enable_thinking": false}}'`) |
| `--min-prompt-length` / `--max-prompt-length` | `0` / `131072` | Measured in **tokens** if `--tokenizer-path` is provided, else **characters** |

---

## 4. Naming, Descriptions & Outputs

| Flag | Default | Notes |
| --- | --- | --- |
| `--outputs-dir` | `outputs` | Root output directory |
| `--alias` | `None` | Human-friendly report title shown in Web UI and `evalperf analyze` |
| `--description` | `None` | Optional multi-line experiment notes (searchable & diffed in Compare) |
| `--name` | `None` | Custom internal run name |
| `--no-timestamp` | `False` | Omit `<YYYYMMDD_HHMMSS>_perf` timestamp prefix |
| `--enable-progress-tracker` | `False` | Emit `progress.json` for external monitoring |
| `--debug` | `False` | Verbose request/response logging |

### Reproducing an Outlier Request (KV Cache Repro: L0 / L1 / L2)

Both the CLI (`evalperf analyze request <ref> --row-id <id> --repro /tmp/repro.jsonl --repro-level <l0|l1|l2>`) and the Web UI (**Request Conversation → KV Cache Repro → Download JSONL / Reproduce in Tasks**) can export a standalone OpenAI chat-completions JSONL sequence to isolate a slow turn without re-running the entire benchmark:

| Level | Sequence Exported | Best For |
| --- | --- | --- |
| **L0** (`l0`, default) | 2 lines: prefix warmup up to previous assistant (`max_tokens=1`) + target turn | Fastest isolated check for single-turn TTFT, prefix-cache hit, or shape cold-start |
| **L1** (`l1`) | `k` lines: trace turns `1..k`, with turns `1..k-1` capped at `max_tokens=1` and turn `k` full | Reproducing multi-turn progressive prefix growth and paged KV-cache layout without paying full decode time for earlier turns |
| **L2** (`l2`) | `k` lines: trace turns `1..k`, appending each preceding turn's recorded model reply `M_i` with `max_tokens=1`, and turn `k` full | **`agentic_replay_verified` (fixed-history replay) only**: seeds both the shared prefix trunk AND each turn's diverged `M_i` KV-cache side branch via fast prefill without waiting for full decode. *(Live-append multi-turn datasets like `trie_*` or `*_multi_turn` already carry `M_i` in the next turn's prompt, so they have no side branches — use L0 or L1.)* |

**Concrete 3-turn example** (suppose a fixed-history trace has user/tool inputs `U_i`, reference assistant turns `A_i`, and actual model replies `M_i`, and we want to reproduce Turn 3):

```text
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
```

**How to replay**:
- **Web UI**: Click **Reproduce in Tasks** to materialize the JSONL into `outputs/_repro/` and pre-fill a `line_by_line` task (`--parallel 1`, `--number <lines>`).
- **CLI / Script**: Replay lines sequentially against the target `/v1/chat/completions` endpoint (or via `evalperf perf --dataset line_by_line --dataset-path /tmp/repro.jsonl --parallel 1 --number <lines> --stream`).
- **Cache-isolation caveat**: If the inference server still holds the prefix KV cache from the original benchmark run, replaying the exact same prompt will immediately hit 100% cache. To test cold prefill or shape compilation, either restart the server / clear prefix cache, or prepend a unique salt to the system prompt in the exported JSONL.

---

## 5. SLA Auto-Tuning

Binary-search maximum `--parallel` or `--rate` satisfying SLA thresholds:

```bash
evalperf perf \
  --model qwen3-32b \
  --url http://127.0.0.1:8001/v1/chat/completions \
  --dataset random --tokenizer-path /path/to/model \
  --sla-auto-tune --sla-variable parallel \
  --sla-lower-bound 1 --sla-upper-bound 128 \
  --sla-num-runs 2 --sla-number-multiplier 4 \
  --sla-params '[{"name": "ttft", "operator": "<=", "value": 0.5}, {"name": "tpot", "operator": "<=", "value": 0.05}]'
```

Constraint names: `latency`, `ttft`, `tpot`, `request_throughput`, `output_token_throughput`, `total_token_throughput`. Operators: `<=`, `>=`, `<`, `>`, `==`.

---

## 6. Web Dashboard (`evalperf service`)

```bash
evalperf service --host 0.0.0.0 --port 9000 --outputs ./outputs
```

- Serves both the REST API (`/api/v1/*`) and the built Vue 3 + Naive UI + ECharts SPA on the same port.
- Supports launching tasks from `/tasks`, browsing & searching reports with expandable descriptions on `/performance`, inspecting full `Run → Trace → Turn` diagnostics on `/perf-report`, and side-by-side comparison on `/perf-compare`.
- Requires `[service]` extra (`flask`, etc.). By contrast, `evalperf analyze` is Flask-free and works in minimal `[perf]` installs.

---

## 7. Quick Troubleshooting When Running `perf`

- **Connection test fails**: Verify endpoint URL path (`/v1/chat/completions` vs `/v1/embeddings` vs `/v1/rerank`), `--api` matches the protocol, or inspect server readiness. Use `--no-test-connection` only when probing is unsupported.
- **High `near_max_output_tokens_count` or empty tool calls on reasoning models**: Raise `--max-output-tokens` (e.g. `8192`) or disable thinking via `--extra-args` if benchmarking non-thinking behavior.
- **`cached_tokens` always 0 / `—`**: Ensure the inference server reports `usage.prompt_tokens_details.cached_tokens` (e.g., vLLM with `--enable-prefix-caching` and OpenAI-compatible usage reporting in streaming chunks).
- **Large Tail Drain in multi-turn runs**: Increase `--number` relative to `--parallel` (e.g., `number >= 3 * parallel`) or use 2D `--conversation-indices` to balance long vs. short traces across workers.
