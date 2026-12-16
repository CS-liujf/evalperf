"""Pure-Python read-only performance report analysis package for EvalPerf."""

from .compare import compare_reports
from .diagnostics import (
    PerfAnalysisError,
    build_trace_identity_map,
    classify_sample_size,
    compute_inflight_at_start,
    diagnose_report,
    list_reports,
    resolve_report_ref,
    select_run_item,
    trace_identity_key,
    worst_sample_tier,
)
from .drilldown import export_repro, inspect_request, inspect_trace, inspect_turn
from .formatter import (
    format_comparison_md,
    format_diagnosis_md,
    format_report_list_md,
    format_request_md,
    format_trace_md,
    format_turn_md,
)
from .rich_formatter import (
    is_rich_available,
    render_comparison_rich,
    render_diagnosis_rich,
    render_report_list_rich,
    render_request_rich,
    render_trace_rich,
    render_turn_rich,
)

__all__ = [
    'PerfAnalysisError',
    'build_trace_identity_map',
    'classify_sample_size',
    'compare_reports',
    'compute_inflight_at_start',
    'diagnose_report',
    'export_repro',
    'format_comparison_md',
    'format_diagnosis_md',
    'format_report_list_md',
    'format_request_md',
    'format_trace_md',
    'format_turn_md',
    'inspect_request',
    'inspect_trace',
    'inspect_turn',
    'is_rich_available',
    'list_reports',
    'render_comparison_rich',
    'render_diagnosis_rich',
    'render_report_list_rich',
    'render_request_rich',
    'render_trace_rich',
    'render_turn_rich',
    'resolve_report_ref',
    'select_run_item',
    'trace_identity_key',
    'worst_sample_tier',
]
