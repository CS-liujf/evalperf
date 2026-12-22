from pydantic import BaseModel

from evalscope.api.metric import JudgeSummary
from evalscope.api.metric.semantics import MetricDisplayKind
from evalscope.report.report import ExecutionSummary

from .common import (
    ActiveTaskInfo,
    ApiResponseModel,
    ConfigResponse,
    DataFrameResponse,
    ListActiveTasksResponse,
    LogResponse,
    ProgressResponse,
    TaskConfigSummary,
    TaskStatusResponse,
)
from .eval import BenchmarkEntry, BenchmarksResponse, EvalInvokeResponse
from .perf import (
    DeletePerfRunResponse,
    ListPerfDatasetsResponse,
    ListPerfRunsResponse,
    PerfAiJudgeResponse,
    PerfAiJudgeTurn,
    PerfConversationMessage,
    PerfDatasetEntry,
    PerfDetailResponse,
    PerfInlineAccuracyDomain,
    PerfInlineAccuracyExcludedTurn,
    PerfInlineAccuracyMessage,
    PerfInlineAccuracyOsl,
    PerfInlineAccuracyResponse,
    PerfInlineAccuracyTurn,
    PerfInlineAccuracyTurnDetailResponse,
    PerfInlineAccuracyTurns,
    PerfRequestConversationResponse,
    PerfRequestMetrics,
    PerfRequestMetricsResponse,
    PerfRequestReproResponse,
    PerfReproMaterializeResponse,
    PerfRequestsResponse,
    PerfRunItem,
    PerfRunsListResponse,
    PerfRunSummary,
    PerfTraceItem,
    PerfTracePercentilesResponse,
    PerfTraceSummaryRow,
)
from .reports import (
    AnalysisResponse,
    ChatMessage,
    ContentBlock,
    DeleteReportResponse,
    JudgeAttempt,
    ListReportsGroupedResponse,
    ListReportsResponse,
    LoadReportResponse,
    MetricIdentity,
    MetricSemantics,
    PercentileStats,
    PerfMetrics,
    PredictionRow,
    PredictionScore,
    PredictionsResponse,
    PredictionToolCall,
    ReportData,
    ReportGroup,
    ReportMetric,
    ReportSummary,
    ValueRange,
)


class WebApiContracts(BaseModel):
    """Schema-only root that keeps every public Web API type reachable for code generation."""

    config_response: ConfigResponse
    data_frame_response: DataFrameResponse
    log_response: LogResponse
    task_status_response: TaskStatusResponse
    progress_response: ProgressResponse
    eval_invoke_response: EvalInvokeResponse
    benchmark_entry: BenchmarkEntry
    benchmarks_response: BenchmarksResponse
    report_data: ReportData
    report_summary: ReportSummary
    list_reports_response: ListReportsResponse
    report_group: ReportGroup
    list_reports_grouped_response: ListReportsGroupedResponse
    load_report_response: LoadReportResponse
    percentile_stats: PercentileStats
    perf_metrics: PerfMetrics
    content_block: ContentBlock
    tool_call: PredictionToolCall
    chat_message: ChatMessage
    judge_attempt: JudgeAttempt
    judge_summary: JudgeSummary
    prediction_score: PredictionScore
    prediction_row: PredictionRow
    predictions_response: PredictionsResponse
    delete_report_response: DeleteReportResponse
    analysis_response: AnalysisResponse
    perf_run_summary: PerfRunSummary
    list_perf_runs_response: ListPerfRunsResponse
    perf_detail_response: PerfDetailResponse
    perf_run_item: PerfRunItem
    perf_runs_list_response: PerfRunsListResponse
    perf_requests_response: PerfRequestsResponse
    perf_conversation_message: PerfConversationMessage
    perf_request_conversation_response: PerfRequestConversationResponse
    perf_request_repro_response: PerfRequestReproResponse
    perf_repro_materialize_response: PerfReproMaterializeResponse
    perf_request_metrics: PerfRequestMetrics
    perf_trace_item: PerfTraceItem
    perf_trace_summary_row: PerfTraceSummaryRow
    perf_request_metrics_response: PerfRequestMetricsResponse
    perf_trace_percentiles_response: PerfTracePercentilesResponse
    perf_inline_accuracy_turns: PerfInlineAccuracyTurns
    perf_inline_accuracy_domain: PerfInlineAccuracyDomain
    perf_inline_accuracy_osl: PerfInlineAccuracyOsl
    perf_inline_accuracy_turn: PerfInlineAccuracyTurn
    perf_inline_accuracy_excluded_turn: PerfInlineAccuracyExcludedTurn
    perf_inline_accuracy_response: PerfInlineAccuracyResponse
    perf_inline_accuracy_message: PerfInlineAccuracyMessage
    perf_inline_accuracy_turn_detail_response: PerfInlineAccuracyTurnDetailResponse
    perf_ai_judge_turn: PerfAiJudgeTurn
    perf_ai_judge_response: PerfAiJudgeResponse
    delete_perf_run_response: DeletePerfRunResponse
    perf_dataset_entry: PerfDatasetEntry
    list_perf_datasets_response: ListPerfDatasetsResponse
    active_task_info: ActiveTaskInfo
    list_active_tasks_response: ListActiveTasksResponse
    metric_identity: MetricIdentity
    metric_display_kind: MetricDisplayKind
    metric_semantics: MetricSemantics
    value_range: ValueRange
    report_metric: ReportMetric
    execution_summary: ExecutionSummary


__all__ = [
    'ActiveTaskInfo',
    'AnalysisResponse',
    'ApiResponseModel',
    'BenchmarkEntry',
    'BenchmarksResponse',
    'ConfigResponse',
    'DataFrameResponse',
    'DeletePerfRunResponse',
    'DeleteReportResponse',
    'EvalInvokeResponse',
    'ListActiveTasksResponse',
    'ListPerfDatasetsResponse',
    'ListPerfRunsResponse',
    'ListReportsGroupedResponse',
    'ListReportsResponse',
    'LoadReportResponse',
    'LogResponse',
    'PerfAiJudgeResponse',
    'PerfAiJudgeTurn',
    'PerfDatasetEntry',
    'PerfDetailResponse',
    'PerfInlineAccuracyDomain',
    'PerfInlineAccuracyExcludedTurn',
    'PerfInlineAccuracyMessage',
    'PerfInlineAccuracyOsl',
    'PerfInlineAccuracyResponse',
    'PerfInlineAccuracyTurn',
    'PerfInlineAccuracyTurnDetailResponse',
    'PerfInlineAccuracyTurns',
    'PerfConversationMessage',
    'PerfRequestConversationResponse',
    'PerfRequestMetrics',
    'PerfRequestMetricsResponse',
    'PerfRequestReproResponse',
    'PerfReproMaterializeResponse',
    'PerfRequestsResponse',
    'PerfRunsListResponse',
    'PerfTraceItem',
    'PerfTracePercentilesResponse',
    'PerfTraceSummaryRow',
    'PredictionsResponse',
    'ProgressResponse',
    'TaskStatusResponse',
    'TaskConfigSummary',
    'WebApiContracts',
]
