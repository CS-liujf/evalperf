import math
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import AfterValidator, Field

from .common import ApiResponseModel
from .reports import MetricSemantics


def _finite_or_none(value: Optional[float]) -> Optional[float]:
    return value if value is not None and math.isfinite(value) else None


MetricValue = Annotated[Optional[float], AfterValidator(_finite_or_none)]
TableCell = Union[str, MetricValue]


class PerfRunSummary(ApiResponseModel):
    path: str
    model: str
    api_type: str
    dataset: str
    alias: Optional[str] = None
    description: Optional[str] = None
    num_runs: int
    total_requests: int
    success_rate: float
    best_rps: float
    best_latency: float
    avg_input_tokens: Optional[float] = None
    avg_output_tokens: Optional[float] = None
    is_embedding: bool
    has_html: bool
    timestamp: str
    provider: Optional[str] = None
    protocol: Optional[str] = None
    api_host: Optional[str] = None
    concurrency: Optional[List[int]] = None


class ListPerfRunsResponse(ApiResponseModel):
    runs: List[PerfRunSummary]
    total: int
    metric_semantics: Dict[str, MetricSemantics] = Field(default_factory=dict)


class PerfSummaryColumn(ApiResponseModel):
    key: str
    label: str
    semantics: Optional[MetricSemantics]


class PerfSummaryRow(ApiResponseModel):
    values: Dict[str, MetricValue]
    sample_counts: Dict[str, int]


class PerfDetailResponse(ApiResponseModel):
    path: str
    model: str
    api_type: str
    dataset: str
    alias: Optional[str] = None
    description: Optional[str] = None
    generated_at: str
    basic_info: Dict[str, str]
    configuration: Optional[Dict[str, str]] = None
    summary_columns: List[PerfSummaryColumn]
    summary_rows: List[PerfSummaryRow]
    total_requests: int
    best_config: Dict[str, str]
    recommendations: List[str]
    num_runs: int
    is_embedding: bool
    has_html: bool


class PerfRunItem(ApiResponseModel):
    dir_name: str
    name: str
    parallel: int
    number: int
    rate: Optional[float]
    total_requests: int
    succeed_requests: int
    success_rate: float
    num_requests: int
    has_requests: bool
    has_inline_accuracy: bool = False
    percentile_columns: List[str]
    percentile_rows: List[List[TableCell]]


class PerfRunsListResponse(ApiResponseModel):
    runs: List[PerfRunItem]
    total: int


class PerfRequestsResponse(ApiResponseModel):
    columns: List[str]
    rows: List[Dict[str, Any]]
    total: int
    page: int
    page_size: int
    has_db: bool


class PerfConversationMessage(ApiResponseModel):
    role: Literal['system', 'user', 'assistant', 'tool']
    content: Optional[str] = None
    reasoning_content: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None
    tool_call_id: Optional[str] = None
    name: Optional[str] = None


class PerfRequestConversationResponse(ApiResponseModel):
    """Conversation window for one request row (last two turns for chat, previous step + reply for agentic)."""

    row_id: int
    index: int
    mode: Literal['chat', 'agentic'] = 'chat'
    messages: List[PerfConversationMessage]
    previous_step: Optional[List[PerfConversationMessage]] = None
    model_output: Optional[PerfConversationMessage] = None
    total_messages: Optional[int] = None
    omitted_messages: Optional[int] = None
    step_index: Optional[int] = None
    tools: Optional[List[str]] = None
    prompt_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    success: Optional[bool] = None
    latency_s: Optional[float] = None
    error: Optional[str] = None
    status_code: Optional[int] = None
    decode_errors: Optional[int] = None
    sse_parse_errors: Optional[int] = None
    has_kv_repro: bool = False


class PerfRequestReproResponse(ApiResponseModel):
    """On-demand L0 (2-step), L1 (full trace turns 1..k), or L2 (turns 1..k + recorded M_i) KV-cache reproduction payload."""

    row_id: int
    index: int
    mode: Literal['chat', 'agentic']
    level: Literal['l0', 'l1', 'l2'] = 'l0'
    has_warmup: bool
    warmup_count: int = 0
    warmup_message_count: int = 0
    target_message_count: int = 0
    line_count: int = 1
    seeded_reply_count: int = 0
    trace_id: Optional[str] = None
    conversation_id: Optional[str] = None
    turn_index: Optional[int] = None
    has_trace_l1: bool = False
    has_trace_l2: bool = False
    requests: List[Dict[str, Any]]
    jsonl: str


class PerfReproMaterializeResponse(ApiResponseModel):
    """Server-side materialized (or uploaded) KV-cache repro JSONL ready for line_by_line execution."""

    file_path: str
    file_name: str
    level: Literal['l0', 'l1', 'l2', 'upload']
    line_count: int
    warmup_count: int = 0
    stream: bool = True
    suggested_alias: str
    source_model: Optional[str] = None
    trace_id: Optional[str] = None
    conversation_id: Optional[str] = None
    turn_index: Optional[int] = None
    model_stripped: bool = True


class PerfRequestMetrics(ApiResponseModel):
    """Timing and token counts of one request of a run."""

    index: int
    row_id: Optional[int] = None
    latency_s: MetricValue
    ttft_ms: MetricValue
    tpot_ms: MetricValue
    avg_itl_ms: MetricValue
    median_itl_ms: MetricValue = None
    sse_chunks: Optional[int] = None
    """Number of output-bearing SSE chunks received for streaming requests; None when unavailable."""
    first_output_type: Optional[Literal['text', 'reasoning', 'tool_call']] = None
    """Kind of the first non-empty output chunk ('text', 'reasoning', or 'tool_call')."""
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: Optional[int]
    """Prompt tokens the server reported as served from its KV cache; None when it reported nothing."""
    success: bool
    start_offset_s: Optional[float] = None
    completed_offset_s: Optional[float] = None
    trace_id: Optional[str] = None
    conversation_id: Optional[str] = None
    turn_index: Optional[int] = None
    worker_id: Optional[int] = None
    status_code: Optional[int] = None
    decode_errors: Optional[int] = None
    sse_parse_errors: Optional[int] = None


class PerfTraceItem(ApiResponseModel):
    """Aggregated summary of one multi-turn conversation trace within a run."""

    trace_id: str
    conversation_id: Optional[str] = None
    worker_id: Optional[int] = None
    turn_count: int
    success_count: int
    failed_count: int
    start_offset_s: float
    completed_offset_s: float
    trace_latency_s: float
    first_turn_ttft_ms: Optional[float] = None
    avg_ttft_ms: Optional[float] = None
    avg_tpot_ms: Optional[float] = None
    total_prompt_tokens: int
    total_completion_tokens: int
    total_cached_tokens: Optional[int] = None
    cache_hit_rate: Optional[float] = None
    cache_request_coverage_pct: Optional[float] = None
    cache_token_coverage_pct: Optional[float] = None
    first_request_index: int
    last_request_index: int


class PerfTraceSummaryRow(ApiResponseModel):
    """One row of ``trace_summary.json`` (trace-level distribution statistics)."""

    metric: str
    mean: MetricValue = None
    min: MetricValue = None
    p50: MetricValue = None
    p90: MetricValue = None
    p95: MetricValue = None
    p99: MetricValue = None
    max: MetricValue = None


class PerfRequestMetricsResponse(ApiResponseModel):
    """Every request of one run, in the order they were sent."""

    run: str
    requests: List[PerfRequestMetrics]
    has_cached_tokens: bool
    parallel: Optional[int] = None
    traces: Optional[List[PerfTraceItem]] = None
    trace_summary: Optional[List[PerfTraceSummaryRow]] = None


class PerfTracePercentilesResponse(ApiResponseModel):
    """Percentile table recomputed from successful requests of a single trace."""

    run: str
    trace_id: str
    percentile_columns: List[str]
    percentile_rows: List[List[TableCell]]


class PerfInlineAccuracyTurns(ApiResponseModel):
    issued: int
    expected: int
    observed: int
    missing: int
    scored: int
    excluded: int


class PerfInlineAccuracyDomain(ApiResponseModel):
    score: Optional[float] = None
    semantic_score: Optional[float] = None
    scored: int


class PerfInlineAccuracyOsl(ApiResponseModel):
    mean_completion_tokens: Optional[float] = None
    median_completion_tokens: Optional[float] = None
    mean_expected_completion_tokens: Optional[float] = None
    median_expected_completion_tokens: Optional[float] = None
    token_length_ratio: Optional[float] = None
    mean_model_chars: Optional[float] = None
    mean_gt_chars: Optional[float] = None
    char_length_ratio: Optional[float] = None


class PerfInlineAccuracyTurn(ApiResponseModel):
    trace_id: Optional[str] = None
    conversation_id: str
    repeat: int = 1
    turn: int
    """1-based inference turn within the trace (matches ``benchmark_data.db.turn_index``)."""
    dataset_turn: Optional[int] = None
    """Original reference assistant message row number from the source dataset JSONL."""
    client_turn: Optional[int] = None
    domain: str
    score: float
    semantic_score: Optional[float] = None
    tool_call_valid: Optional[bool] = None
    missing: bool = False
    gt_actions: Optional[List[str]] = None
    model_actions: Optional[List[str]] = None
    gt_semantic_actions: Optional[List[str]] = None
    model_semantic_actions: Optional[List[str]] = None
    gt_targets: Optional[List[str]] = None
    model_targets: Optional[List[str]] = None
    gt_intents: Optional[List[str]] = None
    model_intent: Optional[str] = None
    completion_tokens: Optional[int] = None
    expected_completion_tokens: Optional[int] = None
    model_chars: Optional[int] = None
    gt_chars: Optional[int] = None


class PerfInlineAccuracyExcludedTurn(ApiResponseModel):
    trace_id: Optional[str] = None
    conversation_id: str
    repeat: int = 1
    turn: int
    dataset_turn: Optional[int] = None
    domain: str
    exclude_reason: str


class PerfInlineAccuracyResponse(ApiResponseModel):
    """Inline accuracy report loaded from ``inline_accuracy.json`` for one run."""

    run: str
    score: Optional[float] = None
    semantic_score: Optional[float] = None
    tool_call_validity_rate: Optional[float] = None
    osl: Optional[PerfInlineAccuracyOsl] = None
    turns: PerfInlineAccuracyTurns
    domains: Dict[str, PerfInlineAccuracyDomain]
    per_turn: List[PerfInlineAccuracyTurn]
    excluded_turns: List[PerfInlineAccuracyExcludedTurn] = Field(default_factory=list)


class PerfInlineAccuracyMessage(ApiResponseModel):
    """Raw assistant payload (content, reasoning, tool calls, or workflow intents) for one turn."""

    content: Optional[str] = None
    reasoning_content: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None
    intent_codes: Optional[List[str]] = None


class PerfInlineAccuracyTurnDetailResponse(ApiResponseModel):
    """Expected reference and actual model output for a single scored inline-accuracy turn."""

    run: str
    index: int
    conversation_id: str
    turn: int
    dataset_turn: Optional[int] = None
    domain: str
    missing: bool = False
    expected: Optional[PerfInlineAccuracyMessage] = None
    model: Optional[PerfInlineAccuracyMessage] = None


class PerfAiJudgeTurn(ApiResponseModel):
    conversation_id: str
    repeat: int = 1
    turn: int
    domain: str = 'coding'
    grade: Optional[int] = None
    score: Optional[float] = None
    source: Literal['judge', 'rule', 'error'] = 'judge'
    intent_aligned: Optional[bool] = None
    executable: Optional[bool] = None
    hallucinated_or_redundant: Optional[bool] = None
    reason: Optional[str] = None
    error: Optional[str] = None
    judge_model: Optional[str] = None
    prompt_version: Optional[str] = None
    updated_at: Optional[str] = None


class PerfAiJudgeResponse(ApiResponseModel):
    run: str
    status: Literal['idle', 'running', 'completed', 'cancelled', 'failed']
    exists: bool = False
    done: int = 0
    total: int = 0
    error_count: int = 0
    error: Optional[str] = None
    judge_model: Optional[str] = None
    prompt_version: Optional[str] = None
    endpoint: Optional[str] = None
    api_format: Optional[Literal['openai', 'anthropic']] = None
    include_reasoning: bool = False
    updated_at: Optional[str] = None
    score: Optional[float] = None
    judged_count: int = 0
    eligible_count: int = 0
    grade_counts: Dict[str, int] = Field(default_factory=lambda: {'0': 0, '1': 0, '2': 0, '3': 0})
    per_turn: List[PerfAiJudgeTurn] = Field(default_factory=list)


class DeletePerfRunResponse(ApiResponseModel):
    success: bool
    path: str


class PerfDatasetEntry(ApiResponseModel):
    """One dataset plugin the performance benchmark can run."""

    name: str
    requires_tokenizer: bool
    dataset_path_usage: Literal['required', 'optional', 'unused']
    accepts_dataset_args: bool


class ListPerfDatasetsResponse(ApiResponseModel):
    datasets: List[PerfDatasetEntry]
    total: int
