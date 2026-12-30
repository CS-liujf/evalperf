import asyncio
import copy
import json
import math
import os
from typing import Optional

from flask import Blueprint, Response, current_app, jsonify, request
from tabulate import tabulate

from evalscope.metrics.semantics import resolve_perf_semantics
from evalscope.perf.arguments import Arguments as PerfArguments
from evalscope.perf.core.http_client import probe_connection
from evalscope.perf.plugin.api.base import ApiPluginBase
from evalscope.perf.plugin.datasets.dataset_args import BaseDatasetArgs
from evalscope.perf.plugin.registry import ApiRegistry, DatasetRegistry
from evalscope.perf.sla.sla_run import SLAResult, format_sla_tables
from evalscope.perf.utils.benchmark_util import Metrics
from evalscope.perf.utils.rich_display import EmbeddingResultAnalyzer, LLMResultAnalyzer
from evalscope.service.api_models import (
    DeletePerfRunResponse,
    EvalInvokeResponse,
    ListPerfDatasetsResponse,
    ListPerfRunsResponse,
    LogResponse,
    PerfAiJudgeResponse,
    PerfDetailResponse,
    PerfInlineAccuracyResponse,
    PerfInlineAccuracyTurnDetailResponse,
    PerfRequestConversationResponse,
    PerfRequestMetricsResponse,
    PerfRequestReproResponse,
    PerfReproMaterializeResponse,
    PerfRequestsResponse,
    PerfRunsListResponse,
    PerfTracePercentilesResponse,
    ProgressResponse,
    TaskStatusResponse,
)
from evalscope.utils.logger import get_logger
from evalscope.utils.uri_utils import sanitize_endpoint, validate_http_endpoint

from .. import ai_judge, perf_archive
from ..perf_archive import PerfArchiveError
from ..responses import json_response
from ..utils import (
    OUTPUT_DIR,
    TaskStoppedError,
    active_task_ids,
    build_task_info,
    create_log_file,
    finish_task,
    get_log_content,
    resolve_perf_subdir,
    run_in_subprocess,
    run_perf_wrapper,
    sanitize_perf_subdir,
    serialize_result,
    stop_process,
    task_file_path,
    validate_task_id,
)

logger = get_logger()


def _root_path() -> str:
    """Resolve the outputs root: query param > app config > OUTPUT_DIR."""
    return request.args.get('root_path', current_app.config.get('OUTPUTS_ROOT') or OUTPUT_DIR)


def _build_perf_table(result, api_type: str = None) -> str:
    """Build a Markdown pipe-table from perf benchmark results with Chinese headers.

    Returns an empty string when no valid results are found.
    """
    if isinstance(result, SLAResult):
        return format_sla_tables(result)
    try:
        is_emb = Metrics.is_embedding_or_rerank(api_type)
        analyzer = EmbeddingResultAnalyzer() if is_emb else LLMResultAnalyzer()
        analysis = analyzer.analyze(result)
        if not analysis.rows:
            return ''
        if is_emb:
            headers = [
                '并发数',
                '请求速率',
                '每秒请求数',
                '平均延迟(s)',
                'P99延迟(s)',
                '平均输入TPS',
                'P99输入TPS',
                '平均输入Token数',
                '成功率',
            ]
        else:
            headers = [
                '并发数',
                '请求速率',
                '请求数',
                '每秒请求数',
                '平均延迟(s)',
                'P99延迟(s)',
                '平均首字延迟(s)',
                'P99首字延迟(s)',
                '平均每Token延迟(s)',
                'P99每Token延迟(s)',
                '生成速度(toks/s)',
                '成功率',
            ]
        return tabulate([list(r.values()) for r in analysis.rows], headers=headers, tablefmt='pipe')
    except Exception as e:
        logger.warning(f'Failed to build perf table: {e}')
        return ''


bp_perf = Blueprint('perf', __name__, url_prefix='/api/v1/perf')


def _validate_performance_config(args: PerfArguments) -> None:
    plugin = ApiRegistry.get_class(args.api)
    if plugin.process_request is ApiPluginBase.process_request:
        raise ValueError('This API protocol does not implement HTTP benchmarking; use a supported protocol')
    dataset_cls = DatasetRegistry.get_class(args.dataset)
    if getattr(dataset_cls, 'requires_multi_turn', False) and not args.multi_turn:
        raise ValueError(f'{args.dataset} requires multi_turn=True; enable multi-turn mode.')
    if dataset_cls.dataset_path_usage == 'required' and not args.dataset_path:
        raise ValueError(f'{args.dataset} requires dataset_path')
    if any(not math.isfinite(rate) or (rate != -1 and rate <= 0) for rate in args.rate):
        raise ValueError('Rate must be -1 (unlimited) or positive')
    if any(number <= 0 for number in args.number):
        raise ValueError('Request counts must be positive integers')
    if args.min_output_tokens is not None and args.min_output_tokens < 0:
        raise ValueError('Min Output Tokens cannot be negative')
    if isinstance(args.max_output_tokens, int):
        if args.max_output_tokens <= 0:
            raise ValueError('Max Output Tokens must be positive')
        if args.min_output_tokens is not None and args.min_output_tokens > args.max_output_tokens:
            raise ValueError('Min Output Tokens cannot exceed Max Output Tokens')
    if args.min_prompt_length < 0 or args.max_prompt_length < args.min_prompt_length:
        raise ValueError('Invalid prompt length range')
    if args.read_timeout is not None and args.read_timeout < 0:
        raise ValueError('Read timeout cannot be negative')
    if args.max_consecutive_timeouts < 0:
        raise ValueError('Max consecutive timeouts cannot be negative')
    if args.dataset == 'random' and not args.tokenizer_path:
        raise ValueError('The random dataset requires tokenizer_path')


def _run_preflight_connection_test(perf_args: PerfArguments) -> Optional[str]:
    """Run the connection test before registering or spawning the benchmark subprocess.

    Returns ``None`` on success (or when skipped), otherwise a failure reason string.
    """
    if Metrics.is_input_only(perf_args.api) or perf_args.no_test_connection:
        return None
    if perf_args.api in ('local', 'local_vllm') and not perf_args.url:
        return None
    probe_args = copy.copy(perf_args)
    probe_args.parallel = 1
    probe_args.number = 1
    probe_args.rate = -1
    probe_args.conversation_indices = None
    if not probe_args.tokenize_prompt:
        probe_args.tokenizer_path = None
    api_plugin_class = ApiRegistry.get_class(probe_args.api)
    api_plugin = api_plugin_class(probe_args)
    return asyncio.run(probe_connection(probe_args, api_plugin))


@bp_perf.route('/invoke', methods=['POST'])
def run_performance_test():
    """Run a performance benchmark task (blocking).

    Returns the benchmark result when the task completes.
    """
    data = request.get_json()
    if not isinstance(data, dict) or not data:
        return jsonify({'error': 'Request body must be a JSON object'}), 400

    required_fields = ['model']
    for field in required_fields:
        if field not in data:
            return jsonify({'error': f'{field} is required'}), 400

    task_id = request.headers.get('EvalScope-Task-Id')
    if not task_id:
        return jsonify({'error': 'EvalScope-Task-Id header is required'}), 400
    try:
        validate_task_id(task_id)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    # Default to openai API
    if 'api' not in data:
        data['api'] = 'openai'

    requires_url = data['api'] not in ('local', 'local_vllm') or bool(data.get('url'))
    if requires_url:
        try:
            validate_http_endpoint(data.get('url'))
        except ValueError as error:
            return jsonify({'error': str(error)}), 400
        data['url'] = data['url'].strip()

    try:
        perf_args = PerfArguments.from_dict(data)
    except (ValueError, TypeError) as error:
        return jsonify({'error': f'Invalid performance configuration: {error}'}), 400
    try:
        _validate_performance_config(perf_args)
    except ValueError as error:
        return jsonify({'error': str(error)}), 400

    perf_subdir = sanitize_perf_subdir(perf_args.name or perf_args.model_id)
    perf_args.no_timestamp = True
    perf_args.outputs_dir = os.path.join(OUTPUT_DIR, task_id)
    perf_args.name = perf_subdir
    perf_args.enable_progress_tracker = True

    logger.info(f'[{task_id}] Running performance benchmark for model: {perf_args.model}')
    logger.info(f'[{task_id}] Endpoint: {sanitize_endpoint(perf_args.url)}')

    try:
        probe_error = _run_preflight_connection_test(perf_args)
    except Exception as e:
        logger.warning(f'[{task_id}] Preflight connection test configuration error: {e}')
        return jsonify({'error': f'Connection test failed: {e}'}), 400
    if probe_error is not None:
        logger.warning(f'[{task_id}] Preflight connection test failed: {probe_error}')
        return jsonify({'status': 'error', 'task_id': task_id, 'error': f'Connection test failed: {probe_error}'}), 502
    # Connection already verified; skip repeating the probe inside the benchmark subprocess.
    perf_args.no_test_connection = True

    create_log_file(task_id, os.path.join(perf_subdir, 'benchmark.log'))

    task_meta = build_task_info(task_id, 'perf', perf_args, perf_args.alias)
    try:
        result = run_in_subprocess(run_perf_wrapper, perf_args, task_id=task_id, task_meta=task_meta)
        table_str = _build_perf_table(result, api_type=perf_args.api)
        finish_task(task_id, 'completed')
        logger.info(f'[{task_id}] Task completed successfully')
        return json_response(
            EvalInvokeResponse,
            {'status': 'completed', 'task_id': task_id, 'result': serialize_result(result), 'table': table_str},
        )
    except TaskStoppedError:
        finish_task(task_id, 'stopped')
        logger.info(f'[{task_id}] Task stopped by user.')
        return json_response(EvalInvokeResponse, {'status': 'stopped', 'task_id': task_id})
    except Exception as e:
        finish_task(task_id, 'error')
        logger.error(f'[{task_id}] Task failed: {e}')
        return jsonify({'status': 'error', 'task_id': task_id, 'error': 'Task failed; check the task log'}), 500


@bp_perf.route('/stop', methods=['POST'])
def stop_performance_test():
    """Stop a running performance benchmark task.

    Query params:
        task_id (str): the task identifier
    """
    task_id = request.args.get('task_id')
    if not task_id:
        return jsonify({'error': 'task_id is required'}), 400

    try:
        validate_task_id(task_id)
        stopped = stop_process(task_id)
    except ValueError:
        return jsonify({'error': 'Invalid task_id'}), 400
    if stopped:
        return json_response(TaskStatusResponse, {'status': 'stopped', 'task_id': task_id})
    else:
        return jsonify({'error': f'No running task found for task_id: {task_id}'}), 404


@bp_perf.route('/log', methods=['GET'])
def get_performance_log():
    """Get performance benchmark log content with pagination.

    Query params:
        task_id    (str): the task identifier
        start_line (int, optional): if not provided, read last `page` lines from end
        page       (int): number of lines to read (default 500)

    Returns:
        dict with text, head_line, tail_line, total_lines
    """
    task_id = request.args.get('task_id')
    if not task_id:
        return jsonify({'error': 'task_id is required'}), 400

    start_line = request.args.get('start_line', type=int)
    page = request.args.get('page', 500, type=int)

    try:
        perf_subdir = resolve_perf_subdir(task_id)
        result = get_log_content(task_id, os.path.join(perf_subdir, 'benchmark.log'), start_line, page)
        return json_response(LogResponse, result)
    except Exception as e:
        logger.error(f'Failed to get performance log: {str(e)}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/progress', methods=['GET'])
def get_performance_progress():
    """Get the real-time hierarchical progress of a running perf benchmark task.

    Query params:
        task_id (str): the task identifier
    """
    task_id = request.args.get('task_id')
    if not task_id:
        return jsonify({'error': 'task_id is required'}), 400

    try:
        validate_task_id(task_id)
    except ValueError:
        return jsonify({'error': 'Invalid task_id'}), 400
    try:
        perf_subdir = resolve_perf_subdir(task_id)
        progress_file = task_file_path(task_id, os.path.join(perf_subdir, 'progress.json'))
        with open(progress_file, 'r', encoding='utf-8') as f:
            progress = json.load(f)
        return json_response(ProgressResponse, progress)
    except ValueError:
        return jsonify({'error': 'Invalid progress data or path'}), 400
    except FileNotFoundError:
        return json_response(ProgressResponse, {'percent': 0.0})
    except Exception as e:
        logger.error(f'Failed to get progress for task {task_id}: {e}')
        return jsonify({'error': str(e)}), 500


# ------------------------------------------------------------------
# Historical perf-run archive
#
# These endpoints stay thin: request parsing + JSON/error translation only.
# All discovery / view-model / chart / paging logic lives in
# :mod:`evalscope.service.perf_archive`.
# ------------------------------------------------------------------


@bp_perf.route('/datasets', methods=['GET'])
def list_perf_datasets():
    """List the datasets the performance benchmark can run.

    The names come straight from the dataset plugin registry, so a dataset added
    to evalscope is offered by the Web UI without any change to the UI itself.
    """
    datasets = [
        {
            'name': name,
            'requires_tokenizer': bool(plugin.requires_tokenizer),
            'dataset_path_usage': plugin.dataset_path_usage,
            'accepts_dataset_args': plugin.args_schema is not BaseDatasetArgs,
        }
        for name in sorted(DatasetRegistry.all_classes())
        for plugin in (DatasetRegistry.get_class(name),)
    ]
    return json_response(ListPerfDatasetsResponse, {'datasets': datasets, 'total': len(datasets)})


@bp_perf.route('/list', methods=['GET'])
def list_perf_runs():
    """List historical performance-benchmark runs discovered under the output root.

    Query params:
        root_path (str): output root directory (optional; falls back to config)
    """
    try:
        root = _root_path()
        if not root or not os.path.isdir(root):
            return jsonify({'error': 'root_path is required and must be an existing directory'}), 400

        runs = perf_archive.list_run_summaries(root)
        # The run list exposes its numbers under stable API paths, so the semantics map is keyed
        # by those paths. The run objects themselves are unchanged.
        semantics = resolve_perf_semantics(('best_rps', 'best_latency', 'success_rate'))
        return json_response(
            ListPerfRunsResponse,
            {
                'runs': runs,
                'total': len(runs),
                'metric_semantics': semantics,
            },
        )
    except Exception as e:
        logger.error(f'Failed to list perf runs: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/detail', methods=['GET'])
def get_perf_detail():
    """Return native-render metadata for a single perf-run directory.

    Query params:
        root_path (str): output root directory
        path      (str): run directory path relative to root
    """
    rel_path = request.args.get('path')
    if not rel_path:
        return jsonify({'error': 'path is required'}), 400
    try:
        return json_response(PerfDetailResponse, perf_archive.build_run_detail(_root_path(), rel_path))
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to load perf detail for {rel_path}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/runs', methods=['GET'])
def list_perf_run_details():
    """List individual runs (parallel_*/rate_*) within a perf-run directory.

    Query params:
        root_path (str): output root directory
        path      (str): run directory path relative to root
    """
    rel_path = request.args.get('path')
    if not rel_path:
        return jsonify({'error': 'path is required'}), 400
    try:
        items = perf_archive.list_run_items(_root_path(), rel_path)
        return json_response(PerfRunsListResponse, {'runs': items, 'total': len(items)})
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to list perf run details for {rel_path}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/requests', methods=['GET'])
def get_perf_requests():
    """Return paginated per-request records (from benchmark_data.db) for one run.

    Query params:
        root_path (str): output root directory
        path      (str): run directory path relative to root
        run       (str): the run sub-dir name (parallel_*/rate_*)
        status    (str): optional 'success' | 'failed' filter
        page      (int): 1-based page (default 1)
        page_size (int): rows per page (default 50, max 500)
    """
    rel_path = request.args.get('path')
    run_name = request.args.get('run')
    if not rel_path or not run_name:
        return jsonify({'error': 'path and run are required'}), 400
    try:
        result = perf_archive.query_request_page(
            _root_path(),
            rel_path,
            run_name,
            request.args.get('status'),
            request.args.get('page', 1, type=int),
            request.args.get('page_size', 50, type=int),
            trace_id=request.args.get('trace_id'),
        )
        return json_response(PerfRequestsResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to load perf requests for {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/requests/csv', methods=['GET'])
def export_perf_requests_csv():
    """Export all matching per-request records for one run as a CSV attachment."""
    rel_path = request.args.get('path')
    run_name = request.args.get('run')
    if not rel_path or not run_name:
        return jsonify({'error': 'path and run are required'}), 400
    try:
        csv_text, filename = perf_archive.export_requests_csv(
            _root_path(),
            rel_path,
            run_name,
            status=request.args.get('status'),
            trace_id=request.args.get('trace_id'),
        )
        return Response(
            csv_text,
            mimetype='text/csv; charset=utf-8',
            headers={'Content-Disposition': f'attachment; filename="{filename}"'},
        )
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to export perf requests CSV for {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/request-conversation', methods=['GET'])
def get_perf_request_conversation():
    """Return the last two turns of the conversation one request belongs to.

    Query params:
        root_path (str): output root directory
        path      (str): run directory path relative to root
        run       (str): the run sub-dir name (parallel_*/rate_*)
        row_id    (int): the request's ``_rowid`` from the /requests response
    """
    rel_path = request.args.get('path')
    run_name = request.args.get('run')
    row_id = request.args.get('row_id', type=int)
    if not rel_path or not run_name or row_id is None:
        return jsonify({'error': 'path, run and row_id are required'}), 400
    try:
        result = perf_archive.query_request_conversation(_root_path(), rel_path, run_name, row_id)
        return json_response(PerfRequestConversationResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to load the conversation of request {row_id} for {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/request-repro', methods=['GET'])
def get_perf_request_repro():
    """Return an on-demand L0 (2-step), L1 (turns 1..k), or L2 (turns 1..k + recorded M_i) KV-cache repro payload.

    Query params:
        root_path (str): output root directory
        path      (str): run directory path relative to root
        run       (str): the run sub-dir name (parallel_*/rate_*)
        row_id    (int): the request's ``_rowid`` from the /requests response
        level     (str): ``l0`` (default, 2-step warmup + target), ``l1`` (turns 1..k), or ``l2`` (turns 1..k + M_i)
    """
    rel_path = request.args.get('path')
    run_name = request.args.get('run')
    row_id = request.args.get('row_id', type=int)
    level = request.args.get('level', 'l0')
    if not rel_path or not run_name or row_id is None:
        return jsonify({'error': 'path, run and row_id are required'}), 400
    try:
        result = perf_archive.query_request_repro(_root_path(), rel_path, run_name, row_id, level=level)
        return json_response(PerfRequestReproResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to build repro payload for request {row_id} in {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/request-repro/materialize', methods=['POST'])
def materialize_perf_request_repro():
    """Write an L0 or L1 KV-cache repro JSONL under ``<root>/_repro/`` for Tasks execution."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Request body must be a JSON object'}), 400
    rel_path = data.get('path')
    run_name = data.get('run')
    raw_row_id = data.get('row_id')
    if not rel_path or not run_name or raw_row_id is None:
        return jsonify({'error': 'path, run and row_id are required'}), 400
    try:
        row_id = int(raw_row_id)
    except (TypeError, ValueError):
        return jsonify({'error': 'row_id must be an integer'}), 400
    level = str(data.get('level') or 'l0')
    strip_model = data.get('strip_model', True) is not False
    root = data.get('root_path') or _root_path()
    try:
        result = perf_archive.materialize_request_repro(
            root,
            rel_path,
            run_name,
            row_id,
            level=level,
            strip_model=strip_model,
        )
        return json_response(PerfReproMaterializeResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to materialize repro JSONL for request {row_id} in {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/repro/upload', methods=['POST'])
def upload_perf_repro():
    """Validate and save a local KV-cache repro JSONL under ``<root>/_repro/`` for Tasks execution."""
    if 'file' in request.files:
        uploaded = request.files['file']
        filename = uploaded.filename or 'repro.jsonl'
        raw_bytes = uploaded.read()
        try:
            raw_text = raw_bytes.decode('utf-8')
        except UnicodeDecodeError:
            return jsonify({'error': 'Uploaded file must be valid UTF-8 text'}), 400
        strip_raw = request.form.get('strip_model', 'true').strip().lower()
        strip_model = strip_raw not in ('0', 'false', 'no')
        root = request.form.get('root_path') or _root_path()
    else:
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get('content'), str):
            return jsonify({'error': 'Upload a "file" (multipart/form-data) or JSON with "content"'}), 400
        filename = str(data.get('filename') or 'repro.jsonl')
        raw_text = data['content']
        strip_model = data.get('strip_model', True) is not False
        root = data.get('root_path') or _root_path()

    try:
        result = perf_archive.save_uploaded_repro_jsonl(root, filename, raw_text, strip_model=strip_model)
        return json_response(PerfReproMaterializeResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to save uploaded repro JSONL {filename}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/request-metrics', methods=['GET'])
def get_perf_request_metrics():
    """Return timings and token counts of every request of one run, in sent order.

    Query params:
        root_path (str): output root directory
        path      (str): run directory path relative to root
        run       (str): the run sub-dir name (parallel_*/rate_*)
    """
    rel_path = request.args.get('path')
    run_name = request.args.get('run')
    if not rel_path or not run_name:
        return jsonify({'error': 'path and run are required'}), 400
    try:
        result = perf_archive.list_request_metrics(_root_path(), rel_path, run_name)
        return json_response(PerfRequestMetricsResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to load the request metrics for {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/trace-percentiles', methods=['GET'])
def get_perf_trace_percentiles():
    """Return exact percentile rows (including token-level ITL) for a single trace.

    Query params:
        root_path (str): output root directory
        path      (str): run directory path relative to root
        run       (str): the run sub-dir name (parallel_*/rate_*)
        trace_id  (str): trace_id to compute percentiles for
    """
    rel_path = request.args.get('path')
    run_name = request.args.get('run')
    trace_id = request.args.get('trace_id')
    if not rel_path or not run_name or not trace_id:
        return jsonify({'error': 'path, run and trace_id are required'}), 400
    try:
        result = perf_archive.load_trace_percentiles(_root_path(), rel_path, run_name, trace_id)
        return json_response(PerfTracePercentilesResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to compute trace percentiles for {rel_path}/{run_name} ({trace_id}): {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/inline-accuracy', methods=['GET'])
def get_perf_inline_accuracy():
    """Return the post-run inline accuracy report for one run (agentic_replay_verified).

    Query params:
        root_path (str): output root directory
        path      (str): run directory path relative to root
        run       (str): the run sub-dir name (parallel_*/rate_*)
    """
    rel_path = request.args.get('path')
    run_name = request.args.get('run')
    if not rel_path or not run_name:
        return jsonify({'error': 'path and run are required'}), 400
    try:
        result = perf_archive.load_inline_accuracy(_root_path(), rel_path, run_name)
        return json_response(PerfInlineAccuracyResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to load inline accuracy for {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/inline-accuracy-turn', methods=['GET'])
def get_perf_inline_accuracy_turn():
    """Return expected reference and actual model messages for one inline-accuracy turn.

    Query params:
        root_path (str): output root directory
        path      (str): run directory path relative to root
        run       (str): the run sub-dir name (parallel_*/rate_*)
        index     (int): 0-based index into ``per_turn``
    """
    rel_path = request.args.get('path')
    run_name = request.args.get('run')
    turn_index = request.args.get('index', type=int)
    if not rel_path or not run_name or turn_index is None:
        return jsonify({'error': 'path, run and index are required'}), 400
    try:
        result = perf_archive.load_inline_accuracy_turn(_root_path(), rel_path, run_name, turn_index)
        return json_response(PerfInlineAccuracyTurnDetailResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to load inline accuracy turn {turn_index} for {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/ai-judge', methods=['GET'])
def get_perf_ai_judge():
    """Return active AI Judge job progress or persisted ``inline_ai_judge.json``."""
    rel_path = request.args.get('path')
    run_name = request.args.get('run')
    if not rel_path or not run_name:
        return jsonify({'error': 'path and run are required'}), 400
    try:
        result = ai_judge.get_ai_judge_status(_root_path(), rel_path, run_name)
        return json_response(PerfAiJudgeResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to load AI Judge status for {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/ai-judge', methods=['POST'])
def start_perf_ai_judge():
    """Start an on-demand asynchronous AI Judge run for one perf run directory."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Request body must be a JSON object'}), 400
    rel_path = data.get('path')
    run_name = data.get('run')
    base_url = data.get('base_url')
    model = data.get('model')
    if not rel_path or not run_name:
        return jsonify({'error': 'path and run are required'}), 400
    root_override = data.get('root_path')
    root = root_override if isinstance(root_override, str) and root_override.strip() else _root_path()
    try:
        result = ai_judge.start_ai_judge(
            root,
            str(rel_path),
            str(run_name),
            base_url=str(base_url or ''),
            model=str(model or ''),
            api_format=data.get('api_format'),
            api_key=data.get('api_key') if isinstance(data.get('api_key'), str) else None,
            conversation_id=data.get('conversation_id') if isinstance(data.get('conversation_id'), str) else None,
            repeat=data.get('repeat'),
            turn=data.get('turn'),
            concurrency=data.get('concurrency', ai_judge.DEFAULT_CONCURRENCY),
            include_reasoning=bool(data.get('include_reasoning', False)),
            timeout_s=data.get('timeout_s', ai_judge.DEFAULT_TIMEOUT_S),
        )
        return json_response(PerfAiJudgeResponse, result, status=202)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to start AI Judge for {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/ai-judge/cancel', methods=['POST'])
def cancel_perf_ai_judge():
    """Cancel an in-flight AI Judge run (already-saved turns remain on disk)."""
    data = request.get_json(silent=True) if request.is_json else {}
    data = data if isinstance(data, dict) else {}
    rel_path = data.get('path') or request.args.get('path')
    run_name = data.get('run') or request.args.get('run')
    if not rel_path or not run_name:
        return jsonify({'error': 'path and run are required'}), 400
    root_override = data.get('root_path')
    root = root_override if isinstance(root_override, str) and root_override.strip() else _root_path()
    try:
        result = ai_judge.cancel_ai_judge(root, str(rel_path), str(run_name))
        return json_response(PerfAiJudgeResponse, result)
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to cancel AI Judge for {rel_path}/{run_name}: {e}')
        return jsonify({'error': str(e)}), 500


@bp_perf.route('/run', methods=['DELETE'])
def delete_perf_run():
    """Delete a historical perf-run directory under the output root.

    Query params:
        root_path (str): output root directory (optional; falls back to config)
        path      (str): run directory path relative to root

    Returns 409 when the run belongs to a task that is still executing.
    """
    rel_path = request.args.get('path')
    if not rel_path:
        return jsonify({'error': 'path is required'}), 400

    # Running-task protection: in the service layout the run path is
    # ``<task_id>/<model_id>`` (or legacy ``<task_id>/perf``), so refuse deletion while active.
    segments = set(rel_path.replace('\\', '/').strip('/').split('/'))
    running = segments & active_task_ids()
    if running:
        return jsonify({'error': f'Task is still running: {sorted(running)[0]}'}), 409

    try:
        perf_archive.delete_run(_root_path(), rel_path)
        return json_response(DeletePerfRunResponse, {'success': True, 'path': rel_path})
    except PerfArchiveError as e:
        return jsonify({'error': e.message}), e.status
    except Exception as e:
        logger.error(f'Failed to delete perf run {rel_path}: {e}')
        return jsonify({'error': str(e)}), 500
