/* eslint-disable */
/** Generated from Pydantic Web API response models. Do not edit. */

/**
 * Whether a score is usable, and why it is not.
 *
 * A failed judge is not a zero: only ``SUCCESS`` and ``FALLBACK`` carry a score that may
 * enter aggregation. The remaining values mean the score is unavailable and the sample
 * must be excluded from the affected metric rather than counted as 0.
 */
export type ScoreStatus =
  "success" | "transport_error" | "parse_error" | "invalid_session" | "fallback" | "degraded" | "excluded";
/**
 * Optimization direction of a metric.
 */
export type MetricDirection = "higher_is_better" | "lower_is_better" | "none";
/**
 * How a metric value is rendered.
 */
export type MetricDisplayKind = "number" | "percent";
/**
 * Whether a metric grades quality or only describes a run.
 */
export type MetricKind = "quality" | "diagnostic";
/**
 * Canonical event kinds emitted by the AgentLoop or external-agent bridge.
 */
export type EventType =
  | "model_generate"
  | "tool_call"
  | "tool_result"
  | "env_exec"
  | "env_reset"
  | "error"
  | "submit"
  | "nudge"
  | "run_start"
  | "run_end";

/**
 * Schema-only root that keeps every public Web API type reachable for code generation.
 */
export interface WebApiContracts {
  active_task_info: ActiveTaskInfo;
  analysis_response: AnalysisResponse;
  benchmark_entry: BenchmarkEntry;
  benchmarks_response: BenchmarksResponse;
  chat_message: ChatMessage;
  config_response: ConfigResponse;
  content_block: ContentBlock;
  data_frame_response: DataFrameResponse;
  delete_perf_run_response: DeletePerfRunResponse;
  delete_report_response: DeleteReportResponse;
  eval_invoke_response: EvalInvokeResponse;
  execution_summary: ExecutionSummary;
  judge_attempt: JudgeAttempt;
  judge_summary: JudgeSummary;
  list_active_tasks_response: ListActiveTasksResponse;
  list_perf_datasets_response: ListPerfDatasetsResponse;
  list_perf_runs_response: ListPerfRunsResponse;
  list_reports_grouped_response: ListReportsGroupedResponse;
  list_reports_response: ListReportsResponse;
  load_report_response: LoadReportResponse;
  log_response: LogResponse;
  metric_display_kind: MetricDisplayKind;
  metric_identity: MetricIdentity;
  metric_semantics: MetricSemantics;
  percentile_stats: PercentileStats;
  perf_ai_judge_response: PerfAiJudgeResponse;
  perf_ai_judge_turn: PerfAiJudgeTurn;
  perf_conversation_message: PerfConversationMessage;
  perf_dataset_entry: PerfDatasetEntry;
  perf_detail_response: PerfDetailResponse;
  perf_inline_accuracy_domain: PerfInlineAccuracyDomain;
  perf_inline_accuracy_excluded_turn: PerfInlineAccuracyExcludedTurn;
  perf_inline_accuracy_message: PerfInlineAccuracyMessage;
  perf_inline_accuracy_osl: PerfInlineAccuracyOsl;
  perf_inline_accuracy_response: PerfInlineAccuracyResponse;
  perf_inline_accuracy_turn: PerfInlineAccuracyTurn;
  perf_inline_accuracy_turn_detail_response: PerfInlineAccuracyTurnDetailResponse;
  perf_inline_accuracy_turns: PerfInlineAccuracyTurns;
  perf_metrics: PerfMetrics;
  perf_repro_materialize_response: PerfReproMaterializeResponse;
  perf_request_conversation_response: PerfRequestConversationResponse;
  perf_request_metrics: PerfRequestMetrics;
  perf_request_metrics_response: PerfRequestMetricsResponse;
  perf_request_repro_response: PerfRequestReproResponse;
  perf_requests_response: PerfRequestsResponse;
  perf_run_item: PerfRunItem;
  perf_run_summary: PerfRunSummary;
  perf_runs_list_response: PerfRunsListResponse;
  perf_trace_item: PerfTraceItem;
  perf_trace_percentiles_response: PerfTracePercentilesResponse;
  perf_trace_summary_row: PerfTraceSummaryRow;
  prediction_row: PredictionRow;
  prediction_score: PredictionScore;
  predictions_response: PredictionsResponse;
  progress_response: ProgressResponse;
  report_data: ReportData;
  report_group: ReportGroup;
  report_metric: ReportMetric;
  report_summary: ReportSummary;
  task_status_response: TaskStatusResponse;
  tool_call: PredictionToolCall;
  value_range: ValueRange;
  [k: string]: any;
}
/**
 * Display identity of a task whose subprocess is currently registered.
 */
export interface ActiveTaskInfo {
  alias?: string | null;
  config?: TaskConfigSummary | null;
  endpoint?: string | null;
  html_report_url?: string | null;
  kind: string;
  model?: string;
  percent?: number | null;
  report_url?: string | null;
  started_at?: string;
  status?: "preparing" | "running" | "finalizing" | "completed" | "stopped" | "error" | "unknown";
  task_id: string;
}
export interface TaskConfigSummary {
  api?: string | null;
  dataset?: string | null;
  datasets?: string[] | null;
  eval_batch_size?: number | null;
  limit?: number | null;
  max_output_tokens?: number | number[] | null;
  max_prompt_length?: number | null;
  min_output_tokens?: number | null;
  min_prompt_length?: number | null;
  number?: number | number[] | null;
  parallel?: number | number[] | null;
  rate?: number | number[] | null;
  repeats?: number | null;
  temperature?: number | null;
  top_k?: number | null;
  top_p?: number | null;
}
export interface AnalysisResponse {
  analysis: string;
}
export interface BenchmarkEntry {
  category: "llm" | "vlm" | "agent" | "aigc";
  dataset_id: string;
  description: BenchmarkDescription;
  few_shot_num: number;
  meta: {
    [k: string]: any;
  };
  metrics: string[];
  name: string;
  paper_url?: string | null;
  pretty_name: string;
  subset_list: string[];
  tags: string[];
  total_samples: number;
}
export interface BenchmarkDescription {
  en?: BenchmarkDescriptionLocale | null;
  zh?: BenchmarkDescriptionLocale | null;
}
export interface BenchmarkDescriptionLocale {
  full: string;
  sections: {
    [k: string]: string;
  };
}
export interface BenchmarksResponse {
  agent?: BenchmarkEntry[] | null;
  aigc?: BenchmarkEntry[] | null;
  multimodal?: BenchmarkEntry[] | null;
  text?: BenchmarkEntry[] | null;
}
export interface ChatMessage {
  content: string | ContentBlock[];
  error?: ToolMessageError | null;
  function?: string | null;
  id?: string | null;
  metadata?: {
    [k: string]: any;
  } | null;
  model?: string | null;
  perf_metrics?: SamplePerfMetrics | null;
  role: "system" | "user" | "assistant" | "tool";
  source?: ("input" | "generate") | null;
  tool_call_id?: string | string[] | null;
  tool_calls?: PredictionToolCall[] | null;
}
export interface ContentBlock {
  audio?: string | null;
  data?: {
    [k: string]: any;
  } | null;
  detail?: string | null;
  format?: string | null;
  image?: string | null;
  reasoning?: string | null;
  reasoning_tokens?: number | null;
  text?: string | null;
  type: "text" | "reasoning" | "image" | "audio" | "video" | "data";
  video?: string | null;
  [k: string]: any;
}
export interface ToolMessageError {
  message: string;
  type?: string | null;
}
export interface SamplePerfMetrics {
  input_tokens: number;
  latency: number;
  output_tokens: number;
  tpot?: number | null;
  ttft?: number | null;
}
export interface PredictionToolCall {
  arguments: {
    [k: string]: any;
  };
  function: string;
  id: string;
}
export interface ConfigResponse {
  outputs_root: string;
  version: string;
}
export interface DataFrameResponse {
  columns: string[];
  data: {
    [k: string]: any;
  }[];
}
export interface DeletePerfRunResponse {
  path: string;
  success: boolean;
}
export interface DeleteReportResponse {
  model_id: string;
  run_id: string;
  success: boolean;
}
export interface EvalInvokeResponse {
  error?: string | null;
  result?: {
    [k: string]: any;
  };
  status: "ok" | "completed" | "error" | "stopped";
  table?: string | null;
  task_id: string;
}
/**
 * Run completeness kept separate from aggregation-specific metric counts.
 */
export interface ExecutionSummary {
  errored?: number;
  incomplete?: boolean;
  requested?: number;
  subsets?: {
    [k: string]: ExecutionSubset;
  };
  succeeded?: number;
  [k: string]: any;
}
/**
 * Completion counts for one evaluated subset.
 */
export interface ExecutionSubset {
  errored?: number;
  requested?: number;
  succeeded?: number;
  [k: string]: any;
}
export interface JudgeAttempt {
  case_id: string;
  error?: string | null;
  judge_id: string;
  latency?: number | null;
  messages?: any[];
  model_output?: {
    [k: string]: any;
  };
  parsed_value?: {
    [k: string]: any;
  };
  placement?: "original" | "swapped";
  raw_response?: string | null;
  repeat_id?: number;
  status: ScoreStatus;
}
/**
 * First-class summary of a judge session, for reports and offline inspection.
 */
export interface JudgeSummary {
  coverage?: number;
  disagreement?: {
    [k: string]: any;
  };
  error?: string | null;
  failures?: {
    [k: string]: number;
  };
  judge_models?: string[];
  scored?: number;
  /**
   * Whether a score is usable, and why it is not.
   *
   * A failed judge is not a zero: only ``SUCCESS`` and ``FALLBACK`` carry a score that may
   * enter aggregation. The remaining values mean the score is unavailable and the sample
   * must be excluded from the affected metric rather than counted as 0.
   */
  status?: "success" | "transport_error" | "parse_error" | "invalid_session" | "fallback" | "degraded" | "excluded";
  total?: number;
  total_observations?: number;
  valid_observations?: number;
  [k: string]: any;
}
export interface ListActiveTasksResponse {
  tasks: ActiveTaskInfo[];
  total: number;
}
export interface ListPerfDatasetsResponse {
  datasets: PerfDatasetEntry[];
  total: number;
}
/**
 * One dataset plugin the performance benchmark can run.
 */
export interface PerfDatasetEntry {
  accepts_dataset_args: boolean;
  dataset_path_usage: "required" | "optional" | "unused";
  name: string;
  requires_tokenizer: boolean;
}
export interface ListPerfRunsResponse {
  metric_semantics?: {
    [k: string]: MetricSemantics;
  };
  runs: PerfRunSummary[];
  total: number;
}
export interface MetricSemantics {
  direction: MetricDirection;
  display_kind: MetricDisplayKind;
  display_multiplier?: number | null;
  display_name?: string | null;
  display_precision: number;
  display_unit?: string | null;
  kind: MetricKind;
  metric_name: string;
  raw_unit?: string | null;
  semantic_id: string;
  value_range?: ValueRange | null;
}
export interface ValueRange {
  max: number;
  min: number;
}
export interface PerfRunSummary {
  alias?: string | null;
  api_host?: string | null;
  api_type: string;
  avg_input_tokens?: number | null;
  avg_output_tokens?: number | null;
  best_latency: number;
  best_rps: number;
  concurrency?: number[] | null;
  dataset: string;
  description?: string | null;
  has_html: boolean;
  is_embedding: boolean;
  model: string;
  num_runs: number;
  path: string;
  protocol?: string | null;
  provider?: string | null;
  success_rate: number;
  timestamp: string;
  total_requests: number;
}
export interface ListReportsGroupedResponse {
  filters: ReportFilters;
  page: number;
  page_size: number;
  reports: ReportGroup[];
  total: number;
}
export interface ReportFilters {
  available_datasets: string[];
  available_models: string[];
}
/**
 * One row per model in a `group_by=model` listing - display-only rollup, never a merged report.
 */
export interface ReportGroup {
  children: ReportSummary[];
  dataset_count: number;
  dataset_name: string;
  model_name: string;
  num_samples: number;
  refs: string[];
  report_count: number;
  timestamp: string;
}
export interface ReportSummary {
  alias?: string | null;
  api_host?: string | null;
  dataset_name: string;
  dataset_pretty_name?: string;
  model_id: string;
  model_name: string;
  num_samples: number;
  primary_metrics: PrimaryMetricRef[];
  run_id: string;
  timestamp: string;
}
export interface PrimaryMetricRef {
  dataset_name: string;
  dataset_pretty_name?: string;
  identity: MetricIdentity;
  score: number;
  semantics: MetricSemantics;
}
export interface MetricIdentity {
  aggregation: string;
  dimensions: {
    [k: string]: string | number | boolean;
  };
  name: string;
}
export interface ListReportsResponse {
  filters: ReportFilters;
  page: number;
  page_size: number;
  reports: ReportSummary[];
  total: number;
}
export interface LoadReportResponse {
  datasets: string[];
  report_list: ReportData[];
  task_config: {
    [k: string]: any;
  };
}
/**
 * Canonical report payload emitted by ``Report.to_dict``.
 */
export interface ReportData {
  analysis: string;
  dataset_description?: string;
  dataset_name: string;
  dataset_pretty_name?: string;
  execution_summary?: ExecutionSummary | null;
  judge_summary?: JudgeSummary | null;
  metrics: ReportMetric[];
  model_name: string;
  name: string;
  num?: number;
  perf_metrics?: PerfMetrics | null;
  primary_metric_identity?: MetricIdentity | null;
  primary_metric_unavailable_reason?: string | null;
  schema_version: 2;
}
export interface ReportMetric {
  categories: ReportCategory[];
  identity: MetricIdentity;
  legacy_name?: string | null;
  macro_score?: number;
  num: number;
  num_correct?: number | null;
  score: number;
  semantics: MetricSemantics;
}
export interface ReportCategory {
  macro_score?: number;
  name: string[];
  num: number;
  num_correct?: number | null;
  score: number;
  subsets: ReportSubset[];
}
export interface ReportSubset {
  is_aggregate?: boolean;
  metadata?: {
    [k: string]: any;
  } | null;
  name: string;
  num: number;
  num_correct?: number | null;
  score: number;
}
export interface PerfMetrics {
  coverage?: PerfCoverage | null;
  metric_semantics?: {
    [k: string]: MetricSemantics;
  };
  summary?: PerfMetricsSummary | null;
}
export interface PerfCoverage {
  requests_with_metrics: number;
  total_requests: number;
}
export interface PerfMetricsSummary {
  latency: PercentileStats;
  n_samples: number;
  throughput: ThroughputSummary;
  tpot?: PercentileStats | null;
  ttft?: PercentileStats | null;
  usage: UsageSummary;
}
export interface PercentileStats {
  "25%": number;
  "50%": number;
  "75%": number;
  "90%": number;
  "99%": number;
  max: number;
  mean: number;
  min: number;
  std: number | null;
}
export interface ThroughputSummary {
  avg_output_tps: number;
  avg_req_ps: number;
}
export interface UsageSummary {
  input_tokens: PercentileStats;
  output_tokens: PercentileStats;
  total_input_tokens?: number | null;
  total_output_tokens?: number | null;
  total_tokens: PercentileStats;
  total_tokens_count?: number | null;
}
export interface LogResponse {
  head_line: number;
  tail_line: number;
  text: string;
  total_lines: number;
}
export interface PerfAiJudgeResponse {
  api_format?: ("openai" | "anthropic") | null;
  done?: number;
  eligible_count?: number;
  endpoint?: string | null;
  error?: string | null;
  error_count?: number;
  exists?: boolean;
  grade_counts?: {
    [k: string]: number;
  };
  include_reasoning?: boolean;
  judge_model?: string | null;
  judged_count?: number;
  per_turn?: PerfAiJudgeTurn[];
  prompt_version?: string | null;
  run: string;
  score?: number | null;
  status: "idle" | "running" | "completed" | "cancelled" | "failed";
  total?: number;
  updated_at?: string | null;
}
export interface PerfAiJudgeTurn {
  conversation_id: string;
  domain?: string;
  error?: string | null;
  executable?: boolean | null;
  grade?: number | null;
  hallucinated_or_redundant?: boolean | null;
  intent_aligned?: boolean | null;
  judge_model?: string | null;
  prompt_version?: string | null;
  reason?: string | null;
  repeat?: number;
  score?: number | null;
  source?: "judge" | "rule" | "error";
  turn: number;
  updated_at?: string | null;
}
export interface PerfConversationMessage {
  content?: string | null;
  name?: string | null;
  reasoning_content?: string | null;
  role: "system" | "user" | "assistant" | "tool";
  tool_call_id?: string | null;
  tool_calls?:
    | {
        [k: string]: any;
      }[]
    | null;
}
export interface PerfDetailResponse {
  alias?: string | null;
  api_type: string;
  basic_info: {
    [k: string]: string;
  };
  best_config: {
    [k: string]: string;
  };
  configuration?: {
    [k: string]: string;
  } | null;
  dataset: string;
  description?: string | null;
  generated_at: string;
  has_html: boolean;
  is_embedding: boolean;
  model: string;
  num_runs: number;
  path: string;
  recommendations: string[];
  summary_columns: PerfSummaryColumn[];
  summary_rows: PerfSummaryRow[];
  total_requests: number;
}
export interface PerfSummaryColumn {
  key: string;
  label: string;
  semantics: MetricSemantics | null;
}
export interface PerfSummaryRow {
  sample_counts: {
    [k: string]: number;
  };
  values: {
    [k: string]: number | null;
  };
}
export interface PerfInlineAccuracyDomain {
  score?: number | null;
  scored: number;
  semantic_score?: number | null;
}
export interface PerfInlineAccuracyExcludedTurn {
  conversation_id: string;
  dataset_turn?: number | null;
  domain: string;
  exclude_reason: string;
  repeat?: number;
  trace_id?: string | null;
  turn: number;
}
/**
 * Raw assistant payload (content, reasoning, tool calls, or workflow intents) for one turn.
 */
export interface PerfInlineAccuracyMessage {
  content?: string | null;
  intent_codes?: string[] | null;
  reasoning_content?: string | null;
  tool_calls?:
    | {
        [k: string]: any;
      }[]
    | null;
}
export interface PerfInlineAccuracyOsl {
  char_length_ratio?: number | null;
  mean_completion_tokens?: number | null;
  mean_expected_completion_tokens?: number | null;
  mean_gt_chars?: number | null;
  mean_model_chars?: number | null;
  median_completion_tokens?: number | null;
  median_expected_completion_tokens?: number | null;
  token_length_ratio?: number | null;
}
/**
 * Inline accuracy report loaded from ``inline_accuracy.json`` for one run.
 */
export interface PerfInlineAccuracyResponse {
  domains: {
    [k: string]: PerfInlineAccuracyDomain;
  };
  excluded_turns?: PerfInlineAccuracyExcludedTurn[];
  osl?: PerfInlineAccuracyOsl | null;
  per_turn: PerfInlineAccuracyTurn[];
  run: string;
  score?: number | null;
  semantic_score?: number | null;
  tool_call_validity_rate?: number | null;
  turns: PerfInlineAccuracyTurns;
}
export interface PerfInlineAccuracyTurn {
  client_turn?: number | null;
  completion_tokens?: number | null;
  conversation_id: string;
  dataset_turn?: number | null;
  domain: string;
  expected_completion_tokens?: number | null;
  gt_actions?: string[] | null;
  gt_chars?: number | null;
  gt_intents?: string[] | null;
  gt_semantic_actions?: string[] | null;
  gt_targets?: string[] | null;
  missing?: boolean;
  model_actions?: string[] | null;
  model_chars?: number | null;
  model_intent?: string | null;
  model_semantic_actions?: string[] | null;
  model_targets?: string[] | null;
  repeat?: number;
  score: number;
  semantic_score?: number | null;
  tool_call_valid?: boolean | null;
  trace_id?: string | null;
  turn: number;
}
export interface PerfInlineAccuracyTurns {
  excluded: number;
  expected: number;
  issued: number;
  missing: number;
  observed: number;
  scored: number;
}
/**
 * Expected reference and actual model output for a single scored inline-accuracy turn.
 */
export interface PerfInlineAccuracyTurnDetailResponse {
  conversation_id: string;
  dataset_turn?: number | null;
  domain: string;
  expected?: PerfInlineAccuracyMessage | null;
  index: number;
  missing?: boolean;
  model?: PerfInlineAccuracyMessage | null;
  run: string;
  turn: number;
}
/**
 * Server-side materialized (or uploaded) KV-cache repro JSONL ready for line_by_line execution.
 */
export interface PerfReproMaterializeResponse {
  conversation_id?: string | null;
  file_name: string;
  file_path: string;
  level: "l0" | "l1" | "l2" | "upload";
  line_count: number;
  model_stripped?: boolean;
  source_model?: string | null;
  stream?: boolean;
  suggested_alias: string;
  trace_id?: string | null;
  turn_index?: number | null;
  warmup_count?: number;
}
/**
 * Conversation window for one request row (last two turns for chat, previous step + reply for agentic).
 */
export interface PerfRequestConversationResponse {
  cached_tokens?: number | null;
  completion_tokens?: number | null;
  decode_errors?: number | null;
  error?: string | null;
  has_kv_repro?: boolean;
  index: number;
  latency_s?: number | null;
  messages: PerfConversationMessage[];
  mode?: "chat" | "agentic";
  model_output?: PerfConversationMessage | null;
  omitted_messages?: number | null;
  previous_step?: PerfConversationMessage[] | null;
  prompt_tokens?: number | null;
  row_id: number;
  sse_parse_errors?: number | null;
  status_code?: number | null;
  step_index?: number | null;
  success?: boolean | null;
  tools?: string[] | null;
  total_messages?: number | null;
}
/**
 * Timing and token counts of one request of a run.
 */
export interface PerfRequestMetrics {
  avg_itl_ms: number | null;
  cached_tokens: number | null;
  completed_offset_s?: number | null;
  completion_tokens: number;
  conversation_id?: string | null;
  decode_errors?: number | null;
  first_output_type?: ("text" | "reasoning" | "tool_call") | null;
  index: number;
  latency_s: number | null;
  median_itl_ms?: number | null;
  prompt_tokens: number;
  row_id?: number | null;
  sse_chunks?: number | null;
  sse_parse_errors?: number | null;
  start_offset_s?: number | null;
  status_code?: number | null;
  success: boolean;
  tpot_ms: number | null;
  trace_id?: string | null;
  ttft_ms: number | null;
  turn_index?: number | null;
  worker_id?: number | null;
}
/**
 * Every request of one run, in the order they were sent.
 */
export interface PerfRequestMetricsResponse {
  has_cached_tokens: boolean;
  parallel?: number | null;
  requests: PerfRequestMetrics[];
  run: string;
  trace_summary?: PerfTraceSummaryRow[] | null;
  traces?: PerfTraceItem[] | null;
}
/**
 * One row of ``trace_summary.json`` (trace-level distribution statistics).
 */
export interface PerfTraceSummaryRow {
  max?: number | null;
  mean?: number | null;
  metric: string;
  min?: number | null;
  p50?: number | null;
  p90?: number | null;
  p95?: number | null;
  p99?: number | null;
}
/**
 * Aggregated summary of one multi-turn conversation trace within a run.
 */
export interface PerfTraceItem {
  avg_tpot_ms?: number | null;
  avg_ttft_ms?: number | null;
  cache_hit_rate?: number | null;
  cache_request_coverage_pct?: number | null;
  cache_token_coverage_pct?: number | null;
  completed_offset_s: number;
  conversation_id?: string | null;
  failed_count: number;
  first_request_index: number;
  first_turn_ttft_ms?: number | null;
  last_request_index: number;
  start_offset_s: number;
  success_count: number;
  total_cached_tokens?: number | null;
  total_completion_tokens: number;
  total_prompt_tokens: number;
  trace_id: string;
  trace_latency_s: number;
  turn_count: number;
  worker_id?: number | null;
}
/**
 * On-demand L0 (2-step) or L1 (full trace turns 1..k) KV-cache reproduction payload.
 */
export interface PerfRequestReproResponse {
  conversation_id?: string | null;
  has_trace_l1?: boolean;
  has_trace_l2?: boolean;
  has_warmup: boolean;
  index: number;
  jsonl: string;
  level?: "l0" | "l1" | "l2";
  line_count?: number;
  mode: "chat" | "agentic";
  requests: {
    [k: string]: any;
  }[];
  row_id: number;
  seeded_reply_count?: number;
  target_message_count?: number;
  trace_id?: string | null;
  turn_index?: number | null;
  warmup_count?: number;
  warmup_message_count?: number;
}
export interface PerfRequestsResponse {
  columns: string[];
  has_db: boolean;
  page: number;
  page_size: number;
  rows: {
    [k: string]: any;
  }[];
  total: number;
}
export interface PerfRunItem {
  dir_name: string;
  has_inline_accuracy?: boolean;
  has_requests: boolean;
  name: string;
  num_requests: number;
  number: number;
  parallel: number;
  percentile_columns: string[];
  percentile_rows: (string | number | null)[][];
  rate: number | null;
  succeed_requests: number;
  success_rate: number;
  total_requests: number;
}
export interface PerfRunsListResponse {
  runs: PerfRunItem[];
  total: number;
}
/**
 * Percentile table recomputed from successful requests of a single trace.
 */
export interface PerfTracePercentilesResponse {
  percentile_columns: string[];
  percentile_rows: (string | number | null)[][];
  run: string;
  trace_id: string;
}
export interface PredictionRow {
  AgentTrace?: AgentTrace | null;
  Generated: string;
  Gold: string | string[];
  Index: string;
  Input: string;
  Messages?: ChatMessage[] | null;
  Metadata: any;
  NScore: number | null;
  PerfMetrics?: SamplePerfMetrics | null;
  Pred: string;
  Score: PredictionScore;
  Status?: string | null;
}
export interface AgentTrace {
  environment?: string | null;
  events: AgentTraceEvent[];
  framework?: string | null;
  max_steps: number;
  strategy?: string | null;
  total_usage?: TraceUsage | null;
  trial_id?: string | null;
}
export interface AgentTraceEvent {
  latency_ms?: number | null;
  message_id?: string | null;
  payload: {
    [k: string]: any;
  };
  step: number;
  timestamp: number;
  token_usage?: {
    [k: string]: number;
  } | null;
  type: EventType;
}
/**
 * Mirrors `evalscope.api.model.model_output.ModelUsage`'s shape for the response contract.
 */
export interface TraceUsage {
  input_tokens?: number;
  input_tokens_cache_read?: number | null;
  input_tokens_cache_write?: number | null;
  output_tokens?: number;
  reasoning_tokens?: number | null;
  total_tokens?: number;
}
/**
 * Score fields rendered by the Web UI; metadata remains benchmark-defined.
 */
export interface PredictionScore {
  explanation?: string | null;
  judge_summary?: JudgeSummary | null;
  main_score_name?: string | null;
  metadata?: PredictionMetadata | null;
  /**
   * Whether a score is usable, and why it is not.
   *
   * A failed judge is not a zero: only ``SUCCESS`` and ``FALLBACK`` carry a score that may
   * enter aggregation. The remaining values mean the score is unavailable and the sample
   * must be excluded from the affected metric rather than counted as 0.
   */
  status?: "success" | "transport_error" | "parse_error" | "invalid_session" | "fallback" | "degraded" | "excluded";
  value?: {
    [k: string]: number | boolean;
  };
  [k: string]: any;
}
export interface PredictionMetadata {
  judge_attempts?: JudgeAttempt[] | null;
  judge_skip_reason?: string | null;
  judge_skipped?: boolean | null;
  [k: string]: any;
}
export interface PredictionsResponse {
  predictions: PredictionRow[];
}
/**
 * Progress tracker payload with stable fields and tracker-specific metadata.
 */
export interface ProgressResponse {
  current_step?: string | null;
  percent: number;
  status?: string | null;
  [k: string]: any;
}
export interface TaskStatusResponse {
  status: string;
  task_id: string;
}
