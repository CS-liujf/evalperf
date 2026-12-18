"""Unit tests for evalscope.perf.analysis and the `evalscope analyze` CLI."""

from __future__ import annotations

import base64
import json
import os
import pickle
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def _write_json(path: str, payload: object) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False)


def _create_benchmark_db(sub_dir: str, rows: list[dict]) -> None:
    db_path = os.path.join(sub_dir, 'benchmark_data.db')
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE result (
                request TEXT,
                start_time REAL,
                chunk_times TEXT,
                success INTEGER,
                response_messages TEXT,
                completed_time REAL,
                latency REAL,
                first_chunk_latency REAL,
                n_chunks INTEGER,
                prompt_tokens INTEGER,
                completion_tokens INTEGER,
                cached_tokens INTEGER,
                prompt_tokens_details TEXT,
                max_gpu_memory_cost REAL,
                time_per_output_token REAL,
                inter_token_latencies TEXT,
                request_id TEXT,
                is_stream INTEGER,
                trace_id TEXT,
                conversation_id TEXT,
                turn_index INTEGER,
                worker_id INTEGER
            )
            """
        )
        for r in rows:
            req_blob = json.dumps(r['request'], ensure_ascii=False)
            resp_blob = base64.b64encode(pickle.dumps(r['response_messages'])).decode('ascii')
            itl_blob = json.dumps(r.get('itl_s') or [])
            conn.execute(
                """
                INSERT INTO result (
                    request, start_time, chunk_times, success, response_messages,
                    completed_time, latency, first_chunk_latency, n_chunks,
                    prompt_tokens, completion_tokens, cached_tokens, prompt_tokens_details,
                    max_gpu_memory_cost, time_per_output_token, inter_token_latencies,
                    request_id, is_stream, trace_id, conversation_id, turn_index, worker_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    req_blob,
                    r['start_time'],
                    '',
                    1 if r.get('success', True) else 0,
                    resp_blob,
                    r['completed_time'],
                    r['latency'],
                    r['ttft_s'],
                    r.get('n_chunks', len(r.get('itl_s') or []) + 1),
                    r['prompt_tokens'],
                    r['completion_tokens'],
                    r.get('cached_tokens'),
                    None,
                    0.0,
                    r['tpot_s'],
                    itl_blob,
                    r.get('request_id', 'req'),
                    1,
                    r.get('trace_id'),
                    r.get('conversation_id'),
                    r.get('turn_index'),
                    r.get('worker_id'),
                ),
            )
        conn.commit()


def _build_synthetic_report(
    root: str,
    task_dir: str,
    *,
    alias: str,
    description: str,
    tpot_scale: float = 1.0,
    sem_score: float = 0.85,
    raw_score: float = 0.55,
    include_swallow: bool = False,
) -> str:
    rel_path = f'{task_dir}/demo-model'
    report_dir = os.path.join(root, rel_path)
    sub_dir = os.path.join(report_dir, 'parallel_2_number_2')
    os.makedirs(sub_dir, exist_ok=True)

    _write_json(
        os.path.join(sub_dir, 'benchmark_args.json'),
        {
            'model': 'demo-model',
            'api': 'openai',
            'url': 'http://127.0.0.1:8001/v1/chat/completions',
            'dataset': 'agentic_replay_verified',
            'dataset_path': '/tmp/dataset.jsonl',
            'alias': alias,
            'description': description,
            'parallel': 2,
            'number': 2,
            'max_output_tokens': 512,
        },
    )
    _write_json(
        os.path.join(sub_dir, 'benchmark_summary.json'),
        {
            'Time taken for tests (s)': 100.0 * tpot_scale,
            'Number of concurrency': 2,
            'Request Rate (req/s)': -1,
            'Total requests': 6,
            'Succeed requests': 6,
            'Failed requests': 0,
            'Output token throughput (tok/s)': round(20.0 / tpot_scale, 3),
            'Total token throughput (tok/s)': round(200.0 / tpot_scale, 3),
            'Request throughput (req/s)': round(0.06 / tpot_scale, 4),
            'Average latency (s)': round(10.0 * tpot_scale, 3),
            'Average time to first token (s)': 0.35,
            'Average time per output token (s)': round(0.05 * tpot_scale, 4),
            'Average input tokens per request': 4000.0,
            'Average output tokens per request': 200.0,
            'Inline Accuracy (%)': round(raw_score * 100, 2),
        },
    )
    _write_json(
        os.path.join(sub_dir, 'benchmark_percentile.json'),
        [
            {
                'Percentiles': '50%',
                'Latency (s)': round(9.0 * tpot_scale, 3),
                'TTFT (ms)': 340.0,
                'TPOT (ms)': round(50.0 * tpot_scale, 2),
                'ITL (ms)': round(50.0 * tpot_scale, 2),
                'Input (tok)': 4000,
                'Output (tok)': 200,
            },
            {
                'Percentiles': '90%',
                'Latency (s)': round(18.0 * tpot_scale, 3),
                'TTFT (ms)': 600.0,
                'TPOT (ms)': round(75.0 * tpot_scale, 2),
                'ITL (ms)': round(75.0 * tpot_scale, 2),
                'Input (tok)': 12000,
                'Output (tok)': 400,
            },
            {
                'Percentiles': '99%',
                'Latency (s)': round(24.0 * tpot_scale, 3),
                'TTFT (ms)': 800.0,
                'TPOT (ms)': round(90.0 * tpot_scale, 2),
                'ITL (ms)': round(90.0 * tpot_scale, 2),
                'Input (tok)': 20000,
                'Output (tok)': 510,
            },
        ],
    )
    _write_json(
        os.path.join(sub_dir, 'inline_accuracy.json'),
        {
            'score': raw_score,
            'semantic_score': sem_score,
            'tool_call_validity_rate': 1.0,
            'turns': {'scored': 2, 'observed': 2, 'missing': 0},
            'domains': {'coding': {'turns': 2, 'score': raw_score, 'semantic_score': sem_score}},
            'osl': {'mean_completion_tokens': 250.0, 'mean_expected_completion_tokens': 50.0, 'token_length_ratio': 5.0},
            'per_turn': [
                {
                    'conversation_id': 'repo__issue-1',
                    'repeat': 1,
                    'turn': 2,
                    'domain': 'coding',
                    'score': raw_score,
                    'semantic_score': sem_score,
                    'tool_call_valid': True,
                    'completion_tokens': 510,
                    'expected_completion_tokens': 40,
                    'gt_semantic_actions': ['inspect'],
                    'model_semantic_actions': ['inspect'],
                    'gt_targets': ['a/b.py'],
                    'model_targets': ['a/b.py'],
                    'expected_message': {'role': 'assistant', 'content': 'check file'},
                    'model_message': {'role': 'assistant', 'reasoning_content': 'thinking', 'content': 'inspecting'},
                },
                {
                    'conversation_id': 'repo__issue-2',
                    'repeat': 1,
                    'turn': 2,
                    'domain': 'coding',
                    'score': raw_score,
                    'semantic_score': sem_score,
                    'tool_call_valid': True,
                    'completion_tokens': 120,
                    'expected_completion_tokens': 60,
                    'gt_semantic_actions': ['edit'],
                    'model_semantic_actions': ['exec'],
                    'gt_targets': ['c/d.py'],
                    'model_targets': [],
                    'expected_message': {'role': 'assistant', 'content': 'edit file'},
                    'model_message': {'role': 'assistant', 'content': 'run test'},
                },
            ],
            'excluded_turns': [],
        },
    )

    t0 = 1000.0
    sample_body = {
        'model': 'demo-model',
        'messages': [
            {'role': 'system', 'content': 'sys'},
            {'role': 'user', 'content': 'u1'},
            {'role': 'assistant', 'content': 'a1'},
            {'role': 'user', 'content': 'u2'},
        ],
    }
    text_chunk = json.dumps({'choices': [{'delta': {'content': 'hi'}}]})
    tool_chunk = json.dumps({'choices': [{'delta': {'tool_calls': [{'function': {'name': 'bash', 'arguments': '{}'}}]}}]})

    db_rows = [
        # Worker 0: trace 1 (long trace, 4 turns, context grows -> TPOT grows)
        {
            'request': sample_body,
            'response_messages': [text_chunk],
            'start_time': t0,
            'completed_time': t0 + 10.0 * tpot_scale,
            'latency': 10.0 * tpot_scale,
            'ttft_s': 0.5,
            'tpot_s': 0.04 * tpot_scale,
            'itl_s': [0.04 * tpot_scale] * 100,
            'prompt_tokens': 2000,
            'cached_tokens': 0,
            'completion_tokens': 101,
            'trace_id': 't-0',
            'conversation_id': 'repo__issue-1',
            'turn_index': 1,
            'worker_id': 0,
        },
        {
            'request': sample_body,
            'response_messages': [text_chunk],
            'start_time': t0 + 10.0 * tpot_scale,
            'completed_time': t0 + 25.0 * tpot_scale,
            'latency': 15.0 * tpot_scale,
            'ttft_s': 0.3,
            'tpot_s': 0.055 * tpot_scale,
            'itl_s': ([0.11 * tpot_scale] * 40) if include_swallow else ([0.055 * tpot_scale] * 200),
            'prompt_tokens': 10000,
            'cached_tokens': 8500,
            'completion_tokens': 201,
            'trace_id': 't-0',
            'conversation_id': 'repo__issue-1',
            'turn_index': 2,
            'worker_id': 0,
        },
        {
            'request': sample_body,
            'response_messages': [tool_chunk],
            'start_time': t0 + 25.0 * tpot_scale,
            'completed_time': t0 + 55.0 * tpot_scale,
            'latency': 30.0 * tpot_scale,
            'ttft_s': 0.35,
            'tpot_s': 0.075 * tpot_scale,
            'itl_s': [0.075 * tpot_scale] * 300,
            'prompt_tokens': 20000,
            'cached_tokens': 18000,
            'completion_tokens': 301,
            'trace_id': 't-0',
            'conversation_id': 'repo__issue-1',
            'turn_index': 3,
            'worker_id': 0,
        },
        {
            'request': sample_body,
            'response_messages': [text_chunk],
            'start_time': t0 + 55.0 * tpot_scale,
            'completed_time': t0 + 100.0 * tpot_scale,
            'latency': 45.0 * tpot_scale,
            'ttft_s': 0.4,
            'tpot_s': 0.09 * tpot_scale,
            'itl_s': [0.09 * tpot_scale] * 509,
            'prompt_tokens': 32000,
            'cached_tokens': 29000,
            'completion_tokens': 510,
            'trace_id': 't-0',
            'conversation_id': 'repo__issue-1',
            'turn_index': 4,
            'worker_id': 0,
        },
        # Worker 1: trace 2 (short trace, finishes early -> creates tail drain & worker imbalance)
        {
            'request': sample_body,
            'response_messages': [text_chunk],
            'start_time': t0,
            'completed_time': t0 + 12.0 * tpot_scale,
            'latency': 12.0 * tpot_scale,
            'ttft_s': 0.45,
            'tpot_s': 0.045 * tpot_scale,
            'itl_s': [0.045 * tpot_scale] * 120,
            'prompt_tokens': 3000,
            'cached_tokens': 0,
            'completion_tokens': 121,
            'trace_id': 't-1',
            'conversation_id': 'repo__issue-2',
            'turn_index': 1,
            'worker_id': 1,
        },
        {
            'request': sample_body,
            'response_messages': [text_chunk],
            'start_time': t0 + 12.0 * tpot_scale,
            'completed_time': t0 + 24.0 * tpot_scale,
            'latency': 12.0 * tpot_scale,
            'ttft_s': 0.25,
            'tpot_s': 0.048 * tpot_scale,
            'itl_s': [0.048 * tpot_scale] * 120,
            'prompt_tokens': 5000,
            'cached_tokens': 4500,
            'completion_tokens': 121,
            'trace_id': 't-1',
            'conversation_id': 'repo__issue-2',
            'turn_index': 2,
            'worker_id': 1,
        },
    ]
    _create_benchmark_db(sub_dir, db_rows)
    return rel_path


class TestPerfAnalysis(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.base_rel = _build_synthetic_report(
            self.tmp,
            '20261215_100000_perf',
            alias='baseline-run',
            description='Baseline TP=8',
            tpot_scale=1.0,
            sem_score=0.85,
            raw_score=0.55,
            include_swallow=True,
        )
        self.cand_rel = _build_synthetic_report(
            self.tmp,
            '20261215_110000_perf',
            alias='candidate-run',
            description='Candidate TP=8 + optimization',
            tpot_scale=0.8,
            sem_score=0.90,
            raw_score=0.60,
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_works_without_flask_installed(self) -> None:
        repo_root = str(Path(__file__).resolve().parents[2])
        code = (
            'import sys; sys.modules["flask"] = None; '
            'from evalscope.perf.analysis import list_reports; '
            f'res = list_reports({self.tmp!r}); '
            'assert res["total"] == 2'
        )
        env = dict(os.environ, PYTHONPATH=repo_root)
        proc = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_resolve_refs_and_list(self) -> None:
        from evalscope.perf.analysis import list_reports, resolve_report_ref

        listed = list_reports(self.tmp)
        self.assertEqual(listed['total'], 2)
        self.assertEqual(listed['reports'][0]['ref'], 'latest')
        self.assertEqual(listed['reports'][0]['path'], self.cand_rel)
        self.assertEqual(listed['reports'][1]['ref'], 'latest~1')
        self.assertEqual(listed['reports'][1]['path'], self.base_rel)

        # Parent task folder, alias, latest, and direct path all resolve cleanly
        self.assertEqual(resolve_report_ref(self.tmp, 'latest')[1], self.cand_rel)
        self.assertEqual(resolve_report_ref(self.tmp, 'latest~1')[1], self.base_rel)
        self.assertEqual(resolve_report_ref(self.tmp, '20261215_100000_perf')[1], self.base_rel)
        self.assertEqual(resolve_report_ref(self.tmp, 'baseline-run')[1], self.base_rel)

    def test_diagnose_report_metrics_units_and_findings(self) -> None:
        from evalscope.perf.analysis import diagnose_report, format_diagnosis_md

        diag = diagnose_report(self.tmp, 'latest~1', top_k=3)
        self.assertEqual(diag['report']['description'], 'Baseline TP=8')
        run = diag['runs'][0]

        # Percentile units must remain in milliseconds (not 1000x inflated!)
        p50 = next(p for p in run['percentiles'] if p['percentile'] == '50%')
        self.assertEqual(p50['ttft_ms'], 340.0)
        self.assertEqual(p50['tpot_ms'], 50.0)
        self.assertEqual(p50['itl_ms'], 50.0)

        # Diagnostics detect slope, special-token swallowing, tool-call split, tail drain, truncation, semantic vs iou
        dec = run['decode_and_tpot']
        self.assertGreater(dec['slope_ms_per_10k_tokens'], 10.0)
        self.assertEqual(dec['special_token_swallow_count'], 1)
        self.assertIsNotNone(dec['by_first_output_type'])

        categories = {f['category'] for f in diag['findings']}
        self.assertIn('truncation', categories)
        self.assertIn('decode_tpot', categories)
        self.assertIn('concurrency', categories)
        self.assertIn('accuracy', categories)

        md = format_diagnosis_md(diag)
        self.assertIn('# Performance Diagnosis: baseline-run', md)
        self.assertIn('340.0', md)
        self.assertIn('50.0', md)

    def test_compare_reports_parity(self) -> None:
        from evalscope.perf.analysis import compare_reports, format_comparison_md

        cmp_data = compare_reports(self.tmp, 'latest~1', 'latest')
        self.assertEqual(cmp_data['config_diff']['diff_count'], 0)
        mr = cmp_data['matched_runs'][0]
        core_keys = {r['key'] for r in mr['core_deltas']}
        # Deduplicated: inline_accuracy is shown in inline_accuracy_deltas, not duplicated in core_deltas
        self.assertNotIn('core:inline_accuracy', core_keys)
        self.assertTrue(any(r['key'] == 'inline:semantic_score' for r in mr['inline_accuracy_deltas']))
        self.assertTrue(any(r['key'] == 'inline:raw_iou' for r in mr['inline_accuracy_deltas']))
        # Percentile units remain in ms
        p50_ttft = next(r for r in mr['percentile_deltas'] if r['key'] == 'pct:50%:ttft_ms')
        self.assertEqual(p50_ttft['baseline'], 340.0)
        self.assertEqual(mr['matched_traces']['matched_count'], 2)

        md = format_comparison_md(cmp_data)
        self.assertIn('baseline-run (Baseline) vs candidate-run (Candidate)', md)

    def test_drilldown_trace_turn_request_and_repro(self) -> None:
        from evalscope.perf.analysis import inspect_request, inspect_trace, inspect_turn

        tr = inspect_trace(self.tmp, 'latest~1', 'repo__issue-1')
        self.assertEqual(len(tr['requests']), 4)
        self.assertEqual(len(tr['inline_accuracy_turns']), 1)

        turn = inspect_turn(self.tmp, 'latest~1', 0)
        self.assertEqual(turn['conversation_id'], 'repo__issue-1')
        self.assertEqual(turn['scoring']['semantic_score_pct'], 85.0)
        self.assertEqual(turn['expected']['content'], 'check file')

        repro_path = os.path.join(self.tmp, 'repro.jsonl')
        req = inspect_request(self.tmp, 'latest~1', 1, repro_out=repro_path)
        self.assertTrue(os.path.isfile(repro_path))
        self.assertTrue(req['repro']['has_warmup'])
        self.assertEqual(req['repro']['warmup_message_count'], 2)
        self.assertEqual(req['repro']['target_message_count'], 4)
        lines = Path(repro_path).read_text(encoding='utf-8').strip().splitlines()
        self.assertEqual(len(lines), 2)

    def test_cli_json_and_md_output(self) -> None:
        repo_root = str(Path(__file__).resolve().parents[2])
        env = dict(os.environ, PYTHONPATH=repo_root)
        proc = subprocess.run(
            [sys.executable, '-m', 'evalscope.cli.cli', 'analyze', 'compare', 'latest~1', 'latest', '--outputs', self.tmp, '--format', 'json'],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload['baseline']['alias'], 'baseline-run')
        self.assertEqual(payload['candidate']['alias'], 'candidate-run')

    def test_rich_renderers_all_commands_and_markup_safety(self) -> None:
        import io
        from unittest import mock

        from rich.console import Console

        from evalscope.perf.analysis import (
            compare_reports,
            diagnose_report,
            inspect_request,
            inspect_trace,
            inspect_turn,
            list_reports,
            render_comparison_rich,
            render_diagnosis_rich,
            render_report_list_rich,
            render_request_rich,
            render_trace_rich,
            render_turn_rich,
        )

        def _capture(fn, payload, width: int = 120) -> str:
            with mock.patch.dict(os.environ, {'TERM': 'xterm-256color'}, clear=False):
                con = Console(file=io.StringIO(), record=True, width=width, force_terminal=True)
                fn(payload, console=con)
                return con.export_text()

        # Inject square brackets to ensure Rich never parses user data as markup tags
        lst = list_reports(self.tmp)
        lst['reports'][0]['alias'] = 'candidate [fp8] [unclosed'
        out_list_120 = _capture(render_report_list_rich, lst, width=120)
        self.assertIn('Performance Reports', out_list_120)
        self.assertIn('candidate [fp8] [unclosed', out_list_120)
        # Also verify narrow 80-col terminal never collapses the Report column
        out_list_80 = _capture(render_report_list_rich, lst, width=80)
        self.assertIn('candidate', out_list_80)

        diag = diagnose_report(self.tmp, 'latest~1')
        diag['report']['alias'] = 'baseline [v2] [unclosed'
        out_diag = _capture(render_diagnosis_rich, diag)
        self.assertIn('baseline [v2] [unclosed', out_diag)
        self.assertIn('Automated Findings', out_diag)
        self.assertIn('Percentiles', out_diag)

        cmp_data = compare_reports(self.tmp, 'latest~1', 'latest')
        out_cmp = _capture(render_comparison_rich, cmp_data)
        self.assertIn('Performance Comparison:', out_cmp)
        self.assertIn('Core Performance Delta', out_cmp)
        self.assertIn('Matched Traces', out_cmp)

        tr = inspect_trace(self.tmp, 'latest~1', 'repo__issue-1')
        out_tr = _capture(render_trace_rich, tr)
        self.assertIn('Per-Turn Request Timings', out_tr)
        self.assertIn('Per-Turn Inline Accuracy', out_tr)

        turn = inspect_turn(self.tmp, 'latest~1', 0)
        out_turn = _capture(render_turn_rich, turn)
        self.assertIn('Expected Reference', out_turn)
        self.assertIn('Actual Model Output', out_turn)

        req = inspect_request(self.tmp, 'latest~1', 1)
        out_req = _capture(render_request_rich, req)
        self.assertIn('Request row_id=1', out_req)
        self.assertIn('Conversation Context', out_req)

    def test_cli_format_auto_and_explicit_rich(self) -> None:
        from unittest import mock

        from evalscope.cli.analyze import _resolve_output_format

        # Non-TTY subprocess with default --format auto must produce zero-ANSI Markdown
        repo_root = str(Path(__file__).resolve().parents[2])
        env = dict(os.environ, PYTHONPATH=repo_root)
        proc_auto = subprocess.run(
            [sys.executable, '-m', 'evalscope.cli.cli', 'analyze', 'list', '--outputs', self.tmp],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_auto.returncode, 0, proc_auto.stderr)
        self.assertIn('# Performance Reports', proc_auto.stdout)
        self.assertNotIn('\x1b[', proc_auto.stdout)

        # Explicit --format rich renders box-drawn tables & ANSI even when piped
        proc_rich = subprocess.run(
            [sys.executable, '-m', 'evalscope.cli.cli', 'analyze', 'report', 'latest~1', '--outputs', self.tmp, '--format', 'rich'],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_rich.returncode, 0, proc_rich.stderr)
        self.assertIn('╭', proc_rich.stdout)
        self.assertIn('\x1b[', proc_rich.stdout)

        # Verify TTY / NO_COLOR / TERM=dumb decision matrix
        with mock.patch.object(sys.stdout, 'isatty', return_value=True):
            with mock.patch.dict(os.environ, {'TERM': 'xterm-256color'}, clear=False):
                os.environ.pop('NO_COLOR', None)
                self.assertEqual(_resolve_output_format('auto', lambda: True), 'rich')
                self.assertEqual(_resolve_output_format('auto', lambda: False), 'md')
            with mock.patch.dict(os.environ, {'NO_COLOR': '1', 'TERM': 'xterm-256color'}, clear=False):
                self.assertEqual(_resolve_output_format('auto', lambda: True), 'md')
            with mock.patch.dict(os.environ, {'TERM': 'dumb'}, clear=False):
                os.environ.pop('NO_COLOR', None)
                self.assertEqual(_resolve_output_format('auto', lambda: True), 'md')


    def test_inline_scorer_uses_inference_turn_and_preserves_dataset_turn(self) -> None:
        from evalscope.perf.utils.agentic_inline_scorer import score_agentic_replay

        bash_msg = lambda cmd: {
            'role': 'assistant',
            'tool_calls': [{'id': '1', 'type': 'function', 'function': {'name': 'bash', 'arguments': json.dumps({'command': cmd})}}],
        }
        records = [
            {
                'conversation_id': 'repo__issue-9',
                'repeat': 1,
                'turn': 1,
                'client_turn': 1,
                'expected_assistant': {**bash_msg('ls -la'), '_assistant_turn': 2},
                'model_message': bash_msg('ls'),
            },
            {
                'conversation_id': 'repo__issue-9',
                'repeat': 1,
                'turn': 2,
                'client_turn': 3,
                # No tool calls -> excluded turn must NOT shift turn 3 down to 2
                'expected_assistant': {'role': 'assistant', 'content': 'thinking only', '_assistant_turn': 4},
                'model_message': {'role': 'assistant', 'content': 'done'},
            },
            {
                'conversation_id': 'repo__issue-9',
                'repeat': 1,
                'turn': 3,
                'client_turn': 5,
                'expected_assistant': {**bash_msg('pytest'), '_assistant_turn': 6},
                'model_message': bash_msg('pytest'),
            },
        ]
        res = score_agentic_replay(records)
        self.assertEqual([(t['turn'], t['dataset_turn'], t['client_turn']) for t in res['per_turn']], [(1, 2, 1), (3, 6, 5)])
        self.assertEqual([(t['turn'], t['dataset_turn']) for t in res['excluded_turns']], [(2, 4)])

    def test_inline_scorer_includes_reasoning_in_osl_counts(self) -> None:
        from evalscope.perf.utils.agentic_inline_scorer import (
            _assistant_payload_chars,
            _assistant_payload_text,
            score_agentic_replay,
        )

        class _CharTokenizer:
            def encode(self, text: str, add_special_tokens: bool = False) -> list[int]:
                assert add_special_tokens is False
                return list(range(len(text)))

        gt_args = json.dumps({'command': 'ls'})
        model_args = json.dumps({'command': 'ls -la'})
        gt_msg = {
            'role': 'assistant',
            'reasoning_content': 'step 1\nstep 2',
            'reasoning': 'ignored fallback',
            'tool_calls': [{'id': '1', 'type': 'function', 'function': {'name': 'bash', 'arguments': gt_args}}],
        }
        model_msg = {
            'role': 'assistant',
            'reasoning': 'short',
            'content': 'ok',
            'tool_calls': [{'id': '2', 'type': 'function', 'function': {'name': 'bash', 'arguments': model_args}}],
        }
        no_reasoning_msg = {
            'role': 'assistant',
            'reasoning_content': '',
            'content': 'hi',
            'tool_calls': [{'id': '3', 'type': 'function', 'function': {'name': 'bash', 'arguments': gt_args}}],
        }

        self.assertEqual(_assistant_payload_text(gt_msg), f'step 1\nstep 2\nbash\n{gt_args}')
        self.assertEqual(_assistant_payload_chars(gt_msg), len('step 1\nstep 2') + len('bash') + len(gt_args))
        self.assertEqual(_assistant_payload_text(model_msg), f'short\nok\nbash\n{model_args}')
        self.assertEqual(_assistant_payload_chars(model_msg), len('short') + len('ok') + len('bash') + len(model_args))
        self.assertEqual(_assistant_payload_text(no_reasoning_msg), f'hi\nbash\n{gt_args}')

        expected_gt_tok = len(_assistant_payload_text(gt_msg))
        expected_nr_tok = len(_assistant_payload_text(no_reasoning_msg))
        records = [
            {
                'conversation_id': 'repo__issue-1',
                'repeat': 1,
                'turn': 1,
                'client_turn': 1,
                'expected_assistant': gt_msg,
                'model_message': model_msg,
                'completion_tokens': 50,
            },
            {
                'conversation_id': 'repo__issue-1',
                'repeat': 1,
                'turn': 2,
                'client_turn': 3,
                'expected_assistant': no_reasoning_msg,
                'model_message': None,
                'completion_tokens': None,
            },
        ]
        res = score_agentic_replay(records, tokenizer=_CharTokenizer())
        t1, t2 = res['per_turn']
        self.assertEqual(t1['expected_completion_tokens'], expected_gt_tok)
        self.assertEqual(t1['gt_chars'], _assistant_payload_chars(gt_msg))
        self.assertEqual(t1['model_chars'], _assistant_payload_chars(model_msg))
        self.assertEqual(t2['expected_completion_tokens'], expected_nr_tok)
        self.assertEqual(t2['model_chars'], 0)
        self.assertEqual(res['osl']['mean_expected_completion_tokens'], round((expected_gt_tok + expected_nr_tok) / 2, 2))
        self.assertEqual(res['osl']['token_length_ratio'], round(50 / expected_gt_tok, 4))
        self.assertEqual(
            res['osl']['char_length_ratio'],
            round(_assistant_payload_chars(model_msg) / _assistant_payload_chars(gt_msg), 4),
        )

    def test_load_trace_percentiles_filters_by_trace_and_handles_missing(self) -> None:
        import sqlite3
        from evalscope.perf.utils.db_util import get_percentile_results
        from evalscope.service.api_models import PerfTracePercentilesResponse
        from evalscope.service.perf_archive import load_trace_percentiles

        with tempfile.TemporaryDirectory() as root:
            sub_dir = os.path.join(root, '20261218_000000_perf', 'demo-model', 'parallel_2_number_2')
            os.makedirs(sub_dir, exist_ok=True)
            with open(os.path.join(sub_dir, 'benchmark_args.json'), 'w', encoding='utf-8') as f:
                json.dump({'api': 'openai', 'enable_pd_metrics': False}, f)
            db_path = os.path.join(sub_dir, 'benchmark_data.db')
            con = sqlite3.connect(db_path)
            try:
                con.execute(
                    """CREATE TABLE result (
                        start_time REAL, inter_token_latencies TEXT, success INTEGER,
                        completed_time REAL, latency REAL, first_chunk_latency REAL,
                        prompt_tokens INTEGER, completion_tokens INTEGER,
                        time_per_output_token REAL, is_stream INTEGER, trace_id TEXT
                    )"""
                )
                rows = [
                    (1.0, json.dumps([0.01, 0.02]), 1, 2.0, 1.0, 0.2, 100, 10, 0.05, 1, 'trace-a'),
                    (2.0, json.dumps([0.03, 0.04]), 1, 5.0, 3.0, 0.6, 200, 20, 0.09, 1, 'trace-a'),
                    (3.0, json.dumps([0.99]), 0, 9.0, 99.0, 9.0, 300, 0, 0.0, 1, 'trace-a'),
                    (1.5, json.dumps([0.5]), 1, 11.5, 10.0, 2.0, 400, 50, 0.2, 1, 'trace-b'),
                ]
                con.executemany('INSERT INTO result VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', rows)
                con.commit()
            finally:
                con.close()

            res_a = PerfTracePercentilesResponse.model_validate(
                load_trace_percentiles(root, '20261218_000000_perf/demo-model', 'parallel_2_number_2', 'trace-a')
            )
            by_pct = {r[0]: dict(zip(res_a.percentile_columns, r)) for r in res_a.percentile_rows}
            self.assertEqual(by_pct['min']['Latency (s)'], 1.0)
            self.assertEqual(by_pct['max']['Latency (s)'], 3.0)
            self.assertEqual(by_pct['min']['TTFT (ms)'], 200.0)
            self.assertEqual(by_pct['max']['TTFT (ms)'], 600.0)
            self.assertEqual(by_pct['min']['TPOT (ms)'], 50.0)
            self.assertEqual(by_pct['max']['TPOT (ms)'], 90.0)
            # Token-level ITL pooled across the 2 successful trace-a rows only (10, 20, 30, 40 ms)
            self.assertEqual(by_pct['min']['ITL (ms)'], 10.0)
            self.assertEqual(by_pct['50%']['ITL (ms)'], 20.0)
            self.assertEqual(by_pct['max']['ITL (ms)'], 40.0)

            res_missing = load_trace_percentiles(
                root, '20261218_000000_perf/demo-model', 'parallel_2_number_2', 'trace-none'
            )
            self.assertEqual(res_missing['percentile_columns'], [])
            self.assertEqual(res_missing['percentile_rows'], [])
            self.assertEqual(get_percentile_results(db_path, api_type='openai', trace_id='trace-none').rows, [])

            # Legacy DB without trace_id column returns empty safely
            legacy_db = os.path.join(root, 'legacy.db')
            lcon = sqlite3.connect(legacy_db)
            try:
                lcon.execute(
                    """CREATE TABLE result (
                        start_time REAL, inter_token_latencies TEXT, success INTEGER,
                        completed_time REAL, latency REAL, first_chunk_latency REAL,
                        prompt_tokens INTEGER, completion_tokens INTEGER,
                        time_per_output_token REAL, is_stream INTEGER
                    )"""
                )
                lcon.commit()
            finally:
                lcon.close()
            self.assertEqual(get_percentile_results(legacy_db, trace_id='trace-a').rows, [])


if __name__ == '__main__':
    unittest.main()
