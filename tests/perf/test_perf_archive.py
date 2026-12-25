# Copyright (c) Alibaba, Inc. and its affiliates.
"""Unit tests for the historical perf-run archive service endpoints.

These tests build fake perf output directories in both the CLI layout
(``<ts>/<model>/parallel_*``) and the service layout (``<task_id>/perf/parallel_*``)
and exercise the ``/api/v1/perf/{list,detail,chart,history/report}`` endpoints.

Skipped automatically when Flask (service extra) is not installed.
"""
import json
import os
import shutil
import sqlite3
import tempfile
import unittest

import pytest

flask = pytest.importorskip('flask')  # noqa: F841  (service extra not installed → skip)


def _write_json(path: str, obj: object) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f)


def _make_run(
    run_dir: str,
    *,
    with_html: bool,
    with_tokens: bool = True,
    with_pd: bool = False,
    sub_name: str = 'parallel_1_number_2',
    dataset: str = 'openqa',
) -> None:
    """Create a minimal perf-run directory with one parallel_* sub-run."""
    sub = os.path.join(run_dir, sub_name)
    summary = {
        'Total Requests': 2,
        'Success Requests': 2,
    }
    if with_tokens:
        summary.update({
            'Avg Input Tokens': 10000.0,
            'Avg Output Tokens': 300.0,
        })
    if with_pd:
        summary.update({
            'Avg Steady ITL (ms)': 12.0,
            'Avg PD Handoff Latency (ms)': 30.0,
            'Avg PD Handoff Overhead (ms)': 5.0,
        })
    _write_json(os.path.join(sub, 'benchmark_summary.json'), summary)
    _write_json(os.path.join(sub, 'benchmark_percentile.json'), [])
    _write_json(
        os.path.join(sub, 'benchmark_args.json'), {
            'model': 'my-model',
            'api': 'openai',
            'dataset': dataset,
            'url': 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions',
        }
    )
    if with_html:
        with open(os.path.join(run_dir, 'perf_report.html'), 'w', encoding='utf-8') as f:
            f.write('<html><body>perf report</body></html>')


def _make_db(sub_dir: str, *, n_success: int, n_failed: int) -> None:
    """Create a minimal ``benchmark_data.db`` with a ``result`` table."""
    os.makedirs(sub_dir, exist_ok=True)
    conn = sqlite3.connect(os.path.join(sub_dir, 'benchmark_data.db'))
    try:
        conn.execute(
            'CREATE TABLE result ('
            'start_time REAL, completed_time REAL, latency REAL, '
            'first_chunk_latency REAL, prompt_tokens INTEGER, completion_tokens INTEGER, '
            'inter_token_latencies TEXT, time_per_output_token REAL, success INTEGER, is_stream INTEGER)'
        )
        rows = [(0.0, 1.0, 0.5, 0.1, 10, 20, '[]', 0.01, 1, 1) for _ in range(n_success)]
        rows += [(0.0, 1.0, 0.5, None, 10, 0, '[]', None, 0, 1) for _ in range(n_failed)]
        conn.executemany(
            'INSERT INTO result (start_time, completed_time, latency, first_chunk_latency, '
            'prompt_tokens, completion_tokens, inter_token_latencies, time_per_output_token, success, is_stream) '
            'VALUES (?,?,?,?,?,?,?,?,?,?)',
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def _make_dialogue_db(sub_dir: str) -> None:
    """Create a ``benchmark_data.db`` whose requests stored what was sent and answered.

    Three turns of one conversation, in row order; the third request failed and
    stored no reply.
    """
    from evalscope.perf.utils.db_util import encode_data

    os.makedirs(sub_dir, exist_ok=True)
    conn = sqlite3.connect(os.path.join(sub_dir, 'benchmark_data.db'))
    try:
        conn.execute(
            'CREATE TABLE result ('
            'request TEXT, response_messages TEXT, start_time REAL, completed_time REAL, latency REAL, '
            'first_chunk_latency REAL, prompt_tokens INTEGER, completion_tokens INTEGER, '
            'inter_token_latencies TEXT, time_per_output_token REAL, success INTEGER, is_stream INTEGER)'
        )
        history: list = []
        for turn in range(1, 4):
            answered = turn < 3
            history += [{'role': 'user', 'content': f'question {turn}'}]
            chunks = [{'choices': [{'delta': {'content': f'answer {turn}'}}]}] if answered else []
            conn.execute(
                'INSERT INTO result (request, response_messages, start_time, success, is_stream) VALUES (?,?,?,?,?)',
                (json.dumps({'messages': history}), encode_data(chunks), float(turn), int(answered), 1),
            )
            history += [{'role': 'assistant', 'content': f'answer {turn}'}]
        conn.commit()
    finally:
        conn.close()


# Avg and p99 columns of the optional generation metrics (PD handoff, steady ITL).
_OPTIONAL_KEYS = (
    'avg_pd_handoff_latency',
    'p99_pd_handoff_latency',
    'avg_pd_handoff_overhead',
    'p99_pd_handoff_overhead',
    'avg_steady_itl',
    'p99_steady_itl',
)


class TestPerfArchive(unittest.TestCase):

    def setUp(self):
        from evalscope.service.app import create_app

        self.tmp = tempfile.mkdtemp()
        # CLI layout: <ts>/<model>/  (with generated HTML report)
        self.cli_rel = os.path.join('20260101_120000', 'my-model')
        _make_run(os.path.join(self.tmp, self.cli_rel), with_html=True)
        # Give the CLI run a per-request DB so /runs + /requests can be exercised.
        self.n_success, self.n_failed = 5, 2
        self.n_total = self.n_success + self.n_failed
        _make_db(
            os.path.join(self.tmp, self.cli_rel, 'parallel_1_number_2'),
            n_success=self.n_success,
            n_failed=self.n_failed,
        )
        # Service layout: <task_id>/perf/  (no pre-generated HTML)
        self.svc_rel = os.path.join('task_abc', 'perf')
        _make_run(os.path.join(self.tmp, self.svc_rel), with_html=False)

        self.client = create_app().test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _assert_optional_columns_pruned(self, body):
        # The p99 siblings matter most: a missing percentile row reads back as 0.0,
        # not None, so a p99 column left behind would look like a real measurement.
        column_keys = {column['key'] for column in body['summary_columns']}
        for key in _OPTIONAL_KEYS:
            self.assertNotIn(key, column_keys)
            for row in body['summary_rows']:
                self.assertNotIn(key, row['values'])
                self.assertNotIn(key, row['sample_counts'])

    def test_list_finds_both_layouts(self):
        res = self.client.get('/api/v1/perf/list', query_string={'root_path': self.tmp})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        paths = {r['path'] for r in body['runs']}
        self.assertIn(self.cli_rel, paths)
        self.assertIn(self.svc_rel, paths)
        self.assertEqual(body['total'], 2)
        cli_run = next(run for run in body['runs'] if run['path'] == self.cli_rel)
        self.assertEqual(cli_run['api_host'], 'dashscope.aliyuncs.com')
        self.assertEqual(cli_run['concurrency'], [1])

    def test_open_loop_run_without_fixed_rate_is_served(self):
        # `--open-loop` trace replay runs with --rate -1, so its sub-run is named rate_-1_number_<N>.
        rel = os.path.join('20260104_120000', 'trace-model')
        sub_name = 'rate_-1_number_2'
        _make_run(os.path.join(self.tmp, rel), with_html=False, sub_name=sub_name)
        _make_db(os.path.join(self.tmp, rel, sub_name), n_success=2, n_failed=0)
        query = {'root_path': self.tmp, 'path': rel, 'run': sub_name}

        listed = self.client.get('/api/v1/perf/list', query_string={'root_path': self.tmp}).get_json()
        self.assertIn(rel, {run['path'] for run in listed['runs']})

        runs = self.client.get('/api/v1/perf/runs', query_string=query).get_json()
        self.assertEqual([run['dir_name'] for run in runs['runs']], [sub_name])

        requests = self.client.get('/api/v1/perf/requests', query_string=query)
        self.assertEqual(requests.status_code, 200)
        self.assertEqual(requests.get_json()['total'], 2)

    def test_detail_returns_summary_fields(self):
        res = self.client.get('/api/v1/perf/detail', query_string={'root_path': self.tmp, 'path': self.cli_rel})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body['model'], 'my-model')
        self.assertIn('summary_columns', body)
        self.assertIn('summary_rows', body)
        self.assertEqual(body['summary_columns'][0], {
            'key': 'concurrency', 'label': 'Conc.', 'semantics': None
        })
        latency = next(column for column in body['summary_columns'] if column['key'] == 'avg_latency')
        self.assertEqual(latency['label'], 'Avg Lat.(s)')
        self.assertEqual(latency['semantics']['semantic_id'], 'perf.latency.seconds')
        self.assertIsInstance(body['summary_rows'][0]['values']['avg_latency'], (int, float))
        self.assertEqual(body['summary_rows'][0]['sample_counts']['avg_latency'], self.n_success)
        self.assertEqual(body['summary_rows'][0]['sample_counts']['p99_ttft'], self.n_success)
        self.assertEqual(body['summary_rows'][0]['sample_counts']['success_rate'], self.n_total)
        # Row values mirror the pruned columns exactly and never carry None for
        # metrics this non-PD run did not measure.
        values = body['summary_rows'][0]['values']
        column_keys = {column['key'] for column in body['summary_columns']}
        self.assertEqual(set(values), column_keys)
        self.assertNotIn(None, list(values.values()))
        self._assert_optional_columns_pruned(body)
        self.assertEqual(body['total_requests'], 2)
        self.assertNotIn('summary_sample_counts', body)
        self.assertNotIn('metric_semantics', body)
        self.assertEqual(body['num_runs'], 1)
        self.assertEqual(body['basic_info']['API Host'], 'dashscope.aliyuncs.com')

    def test_decision_reports_use_input_metrics_without_generation_timings(self) -> None:
        for api_type in ('systemone', 'autotrust'):
            with self.subTest(api=api_type):
                _write_json(
                    os.path.join(self.tmp, self.cli_rel, 'parallel_1_number_2', 'benchmark_args.json'),
                    {'model': 'my-model', 'api': api_type, 'dataset': 'line_by_line'},
                )
                query = {'root_path': self.tmp, 'path': self.cli_rel}
                response = self.client.get('/api/v1/perf/detail', query_string=query)
                self.assertEqual(response.status_code, 200)
                body = response.get_json()
                columns = {column['key'] for column in body['summary_columns']}
                self.assertIn('input_token_throughput', columns)
                self.assertIn('Total Input Tokens', body['basic_info'])
                self.assertNotIn('Total Output Tokens', body['basic_info'])
                self.assertNotIn('avg_ttft', columns)
                self.assertNotIn('p99_tpot', columns)
                self.assertNotIn('output_token_throughput', columns)
                self.assertFalse(body['is_embedding'])

    def test_detail_includes_pd_metrics_when_measured(self):
        pd_rel = os.path.join('20260103_120000', 'pd-model')
        _make_run(os.path.join(self.tmp, pd_rel), with_html=False, with_pd=True)
        res = self.client.get('/api/v1/perf/detail', query_string={'root_path': self.tmp, 'path': pd_rel})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        column_keys = {column['key'] for column in body['summary_columns']}
        self.assertIn('avg_pd_handoff_latency', column_keys)
        values = body['summary_rows'][0]['values']
        self.assertEqual(values['avg_pd_handoff_latency'], 30.0)
        self.assertNotIn(None, list(values.values()))

    def test_detail_prunes_pd_column_when_partially_measured(self):
        # Mixed sweep: one run measured PD handoff, another did not. The column is
        # dropped for the whole table so no row leaks a None the float contract rejects.
        mixed_rel = os.path.join('20260104_120000', 'mixed-model')
        mixed_dir = os.path.join(self.tmp, mixed_rel)
        _make_run(mixed_dir, with_html=False, with_pd=True, sub_name='parallel_1_number_2')
        _make_run(mixed_dir, with_html=False, with_pd=False, sub_name='parallel_2_number_4')
        res = self.client.get('/api/v1/perf/detail', query_string={'root_path': self.tmp, 'path': mixed_rel})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        column_keys = {column['key'] for column in body['summary_columns']}
        self.assertNotIn('avg_pd_handoff_latency', column_keys)
        for row in body['summary_rows']:
            self.assertEqual(set(row['values']), column_keys)
            self.assertNotIn(None, list(row['values'].values()))
        self._assert_optional_columns_pruned(body)

    def test_path_traversal_is_rejected(self):
        res = self.client.get('/api/v1/perf/detail', query_string={'root_path': self.tmp, 'path': '../../etc'})
        self.assertEqual(res.status_code, 400)

    def test_runs_reports_request_count(self):
        res = self.client.get('/api/v1/perf/runs', query_string={'root_path': self.tmp, 'path': self.cli_rel})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body['total'], 1)
        run = body['runs'][0]
        self.assertEqual(run['dir_name'], 'parallel_1_number_2')
        self.assertTrue(run['has_requests'])
        self.assertEqual(run['num_requests'], self.n_total)

    def test_requests_pagination_and_status_filter(self):
        base = {'root_path': self.tmp, 'path': self.cli_rel, 'run': 'parallel_1_number_2'}
        # First page of size 3 out of 7 total.
        res = self.client.get('/api/v1/perf/requests', query_string={**base, 'page': 1, 'page_size': 3})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body['total'], self.n_total)
        self.assertEqual(len(body['rows']), 3)
        self.assertTrue(body['has_db'])
        self.assertEqual(body['rows'][0]['#'], 1)
        # Last page carries the remainder.
        res2 = self.client.get('/api/v1/perf/requests', query_string={**base, 'page': 3, 'page_size': 3})
        self.assertEqual(len(res2.get_json()['rows']), 1)
        # Status filter narrows the total (but has_db stays True).
        res3 = self.client.get('/api/v1/perf/requests', query_string={**base, 'status': 'failed'})
        self.assertEqual(res3.get_json()['total'], self.n_failed)
        self.assertTrue(res3.get_json()['has_db'])

    def test_requests_rejects_unknown_run(self):
        res = self.client.get(
            '/api/v1/perf/requests',
            query_string={
                'root_path': self.tmp,
                'path': self.cli_rel,
                'run': 'not_a_run'
            },
        )
        self.assertEqual(res.status_code, 404)

    def test_request_conversation_returns_the_last_two_turns(self):
        rel = os.path.join('20260105_120000', 'chat-model')
        sub_name = 'parallel_1_number_3'
        _make_run(os.path.join(self.tmp, rel), with_html=False, sub_name=sub_name)
        _make_dialogue_db(os.path.join(self.tmp, rel, sub_name))
        base = {'root_path': self.tmp, 'path': rel, 'run': sub_name}

        def conversation(row_id: int):
            return self.client.get('/api/v1/perf/request-conversation', query_string={**base, 'row_id': row_id})

        # The first request has no earlier turn to show.
        first = conversation(1).get_json()
        self.assertEqual(first['index'], 1)
        self.assertEqual(
            first['messages'],
            [{'role': 'user', 'content': 'question 1'}, {'role': 'assistant', 'content': 'answer 1'}],
        )
        second = conversation(2).get_json()
        self.assertEqual([m['content'] for m in second['messages']], ['question 1', 'answer 1', 'question 2', 'answer 2'])
        # A failed request stored no reply, so its turn ends with the user message.
        third = conversation(3).get_json()
        self.assertEqual([m['content'] for m in third['messages']], ['question 2', 'answer 2', 'question 3'])
        self.assertEqual(conversation(4).status_code, 404)

        rows = self.client.get('/api/v1/perf/requests', query_string=base).get_json()['rows']
        self.assertEqual([row['_rowid'] for row in rows], [1, 2, 3])

    def test_agentic_request_conversation_and_kv_repro(self):
        from evalscope.perf.utils.db_util import encode_data

        rel = os.path.join('20260105_130000', 'agentic-model')
        sub_name = 'parallel_1_number_2'
        _make_run(os.path.join(self.tmp, rel), with_html=False, sub_name=sub_name)
        sub_dir = os.path.join(self.tmp, rel, sub_name)

        tools = [{'type': 'function', 'function': {'name': 'bash', 'parameters': {'type': 'object'}}}]
        req1 = {
            'model': 'agentic-model',
            'messages': [
                {'role': 'system', 'content': 'You are a shell agent.'},
                {'role': 'user', 'content': 'Fix blueprint empty name bug.'},
            ],
            'tools': tools,
            'max_tokens': 512,
            'chat_template_kwargs': {'enable_thinking': False},
            'rid': 'conv_1_t1',
        }
        resp1 = [
            {'choices': [{'delta': {'content': 'Checking files.'}}]},
            {
                'choices': [
                    {
                        'delta': {
                            'tool_calls': [
                                {'index': 0, 'id': 'call_1', 'type': 'function', 'function': {'name': 'bash', 'arguments': '{"command": '}},
                            ]
                        }
                    }
                ]
            },
            {
                'choices': [
                    {
                        'delta': {
                            'tool_calls': [
                                {'index': 0, 'function': {'arguments': '"ls src"}'}}
                            ]
                        }
                    }
                ]
            },
        ]
        req2 = {
            'model': 'agentic-model',
            'messages': [
                *req1['messages'],
                {
                    'role': 'assistant',
                    'content': '',
                    'tool_calls': [
                        {'id': 'call_1', 'type': 'function', 'function': {'name': 'bash', 'arguments': '{"command": "ls src"}'}},
                    ],
                },
                {'role': 'tool', 'tool_call_id': 'call_1', 'content': 'blueprints.py\n'},
                {'role': 'tool', 'tool_call_id': 'call_2', 'content': 'test_blueprints.py\n'},
            ],
            'tools': tools,
            'max_tokens': 512,
            'chat_template_kwargs': {'enable_thinking': False},
            'rid': 'conv_1_t2',
        }
        resp2 = [
            {'choices': [{'delta': {'reasoning_content': 'Need to inspect blueprints.py.'}}]},
            {
                'choices': [
                    {
                        'delta': {
                            'tool_calls': [
                                {
                                    'index': 0,
                                    'id': 'call_3',
                                    'type': 'function',
                                    'function': {'name': 'bash', 'arguments': '{"command": "cat src/blueprints.py"}'},
                                }
                            ]
                        }
                    }
                ]
            },
        ]

        conn = sqlite3.connect(os.path.join(sub_dir, 'benchmark_data.db'))
        try:
            conn.execute(
                'CREATE TABLE result ('
                'request TEXT, response_messages TEXT, start_time REAL, completed_time REAL, latency REAL, '
                'first_chunk_latency REAL, prompt_tokens INTEGER, cached_tokens INTEGER, completion_tokens INTEGER, '
                'inter_token_latencies TEXT, time_per_output_token REAL, success INTEGER, is_stream INTEGER)'
            )
            conn.executemany(
                'INSERT INTO result VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                [
                    (json.dumps(req1), encode_data(resp1), 0.0, 1.0, 1.0, 0.2, 500, 0, 40, '[]', 0.02, 1, 1),
                    (json.dumps(req2), encode_data(resp2), 1.0, 2.0, 1.0, 0.1, 900, 480, 50, '[]', 0.02, 1, 1),
                ],
            )
            conn.commit()
        finally:
            conn.close()

        base = {'root_path': self.tmp, 'path': rel, 'run': sub_name}

        c1 = self.client.get('/api/v1/perf/request-conversation', query_string={**base, 'row_id': 1}).get_json()
        self.assertEqual(c1['mode'], 'agentic')
        self.assertEqual(c1['step_index'], 1)
        self.assertEqual(c1['total_messages'], 2)
        self.assertEqual(c1['omitted_messages'], 1)
        self.assertEqual(c1['tools'], ['bash'])
        self.assertTrue(c1['has_kv_repro'])
        self.assertEqual([m['role'] for m in c1['previous_step']], ['user'])
        self.assertEqual(c1['model_output']['content'], 'Checking files.')
        self.assertEqual(c1['model_output']['tool_calls'][0]['function']['arguments'], '{"command": "ls src"}')

        c2 = self.client.get('/api/v1/perf/request-conversation', query_string={**base, 'row_id': 2}).get_json()
        self.assertEqual(c2['mode'], 'agentic')
        self.assertEqual(c2['step_index'], 2)
        self.assertEqual(c2['total_messages'], 5)
        self.assertEqual(c2['omitted_messages'], 2)
        self.assertEqual(c2['prompt_tokens'], 900)
        self.assertEqual(c2['cached_tokens'], 480)
        self.assertEqual([m['role'] for m in c2['previous_step']], ['assistant', 'tool', 'tool'])
        self.assertEqual(c2['model_output']['reasoning_content'], 'Need to inspect blueprints.py.')
        self.assertEqual(c2['model_output']['tool_calls'][0]['function']['name'], 'bash')

        r1 = self.client.get('/api/v1/perf/request-repro', query_string={**base, 'row_id': 1}).get_json()
        self.assertFalse(r1['has_warmup'])
        self.assertEqual(len(r1['requests']), 1)
        self.assertEqual(len(r1['jsonl'].splitlines()), 1)
        self.assertNotIn('rid', r1['requests'][0])

        r2 = self.client.get('/api/v1/perf/request-repro', query_string={**base, 'row_id': 2}).get_json()
        self.assertTrue(r2['has_warmup'])
        self.assertEqual(r2['warmup_message_count'], 2)
        self.assertEqual(r2['target_message_count'], 5)
        self.assertEqual(len(r2['requests']), 2)
        warmup, target = [json.loads(line) for line in r2['jsonl'].splitlines()]
        self.assertEqual(warmup['messages'], req1['messages'])
        self.assertEqual(warmup['max_tokens'], 1)
        self.assertEqual(warmup['tools'], tools)
        self.assertEqual(warmup['chat_template_kwargs'], {'enable_thinking': False})
        self.assertEqual(target['messages'], req2['messages'])
        self.assertEqual(target['max_tokens'], 512)
        self.assertNotIn('rid', warmup)
        self.assertNotIn('rid', target)

    def test_multi_trace_metrics_and_trace_filtering(self):
        from evalscope.perf.utils.benchmark_util import BenchmarkData
        from evalscope.perf.utils.db_util import create_result_table, insert_benchmark_data

        rel = os.path.join('20260106_140000', 'multi-trace-model')
        sub_name = 'parallel_2_number_2'
        _make_run(os.path.join(self.tmp, rel), with_html=False, sub_name=sub_name)
        sub_dir = os.path.join(self.tmp, rel, sub_name)

        _write_json(
            os.path.join(sub_dir, 'trace_summary.json'),
            {'n_traces': 2, 'rows': [{'metric': 'Latency (s)', 'mean': 12.5, 'p50': 12.5, 'p90': 15.0, 'max': 15.0}]},
        )

        def make_bd(
            trace_id: str,
            conv_id: str,
            turn: int,
            worker: int,
            start: float,
            end: float,
            prompt: int,
            cached: int,
            comp: int,
            success: bool = True,
        ) -> BenchmarkData:
            bd = BenchmarkData(
                request=json.dumps({'messages': [{'role': 'user', 'content': f'{conv_id} t{turn}'}]}),
                start_time=start,
                completed_time=end,
                success=success,
                is_stream=True,
                query_latency=end - start,
                first_chunk_latency=0.5,
                prompt_tokens=prompt,
                completion_tokens=comp,
                time_per_output_token=0.02,
                inter_chunk_latency=[0.02, 0.02],
                real_cached_tokens=cached,
                trace_id=trace_id,
                conversation_id=conv_id,
                input_num_turns=turn,
                worker_id=worker,
            )
            return bd

        conn = sqlite3.connect(os.path.join(sub_dir, 'benchmark_data.db'))
        try:
            cur = conn.cursor()
            create_result_table(cur)
            for bd in [
                make_bd('trace-1', 'repo__issue-1', 1, 0, 100.0, 105.0, 1000, 0, 50, True),
                make_bd('trace-2', 'repo__issue-2', 1, 1, 101.0, 106.0, 1200, 0, 60, True),
                make_bd('trace-1', 'repo__issue-1', 2, 0, 105.5, 110.0, 1500, 900, 40, True),
                make_bd('trace-2', 'repo__issue-2', 2, 1, 106.5, 115.0, 1800, 1000, 0, False),
            ]:
                insert_benchmark_data(cur, bd)
            conn.commit()
        finally:
            conn.close()

        base = {'root_path': self.tmp, 'path': rel, 'run': sub_name}
        res = self.client.get('/api/v1/perf/request-metrics', query_string=base)
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body['parallel'], 2)
        self.assertEqual(len(body['traces']), 2)
        self.assertEqual(len(body['trace_summary']), 1)
        self.assertNotIn('workload_throughput', body)

        t1, t2 = body['traces']
        self.assertEqual((t1['trace_id'], t1['conversation_id'], t1['worker_id'], t1['turn_count']), ('trace-1', 'repo__issue-1', 0, 2))
        self.assertEqual((t1['start_offset_s'], t1['completed_offset_s'], t1['trace_latency_s']), (0.0, 10.0, 10.0))
        self.assertEqual(t1['cache_hit_rate'], 36.0)
        self.assertEqual((t2['trace_id'], t2['worker_id'], t2['success_count'], t2['failed_count']), ('trace-2', 1, 1, 1))
        self.assertEqual((t2['start_offset_s'], t2['completed_offset_s'], t2['trace_latency_s']), (1.0, 15.0, 14.0))

        # Requests endpoint shows Trace + Turn columns and filters cleanly by trace_id.
        all_reqs = self.client.get('/api/v1/perf/requests', query_string=base).get_json()
        self.assertIn('Trace', all_reqs['columns'])
        self.assertIn('Turn', all_reqs['columns'])
        self.assertEqual(all_reqs['total'], 4)

        t1_reqs = self.client.get('/api/v1/perf/requests', query_string={**base, 'trace_id': 'trace-1'}).get_json()
        self.assertEqual(t1_reqs['total'], 2)
        self.assertEqual([r['Turn'] for r in t1_reqs['rows']], [1, 2])
        self.assertTrue(all(r['Trace'] == 'repo__issue-1' for r in t1_reqs['rows']))

    def test_request_metrics_come_in_sent_order_with_raw_values(self):
        rel = os.path.join('20260106_120000', 'metrics-model')
        sub_name = 'parallel_1_number_3'
        _make_run(os.path.join(self.tmp, rel), with_html=False, sub_name=sub_name)
        sub_dir = os.path.join(self.tmp, rel, sub_name)
        _make_dialogue_db(sub_dir)
        # The database stores timings in seconds; give the second request some, and token counts.
        conn = sqlite3.connect(os.path.join(sub_dir, 'benchmark_data.db'))
        try:
            conn.execute(
                'UPDATE result SET first_chunk_latency = 0.5, time_per_output_token = 0.02, inter_token_latencies = ?, '
                'prompt_tokens = 10, completion_tokens = 20 WHERE rowid = 2',
                (json.dumps([0.01, 0.03]),),
            )
            conn.commit()
        finally:
            conn.close()
        base = {'root_path': self.tmp, 'path': rel, 'run': sub_name}

        res = self.client.get('/api/v1/perf/request-metrics', query_string=base)
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body['run'], sub_name)
        # Requests started one after another, so sent order and storage order agree here.
        self.assertEqual([(m['index'], m['row_id']) for m in body['requests']], [(0, 1), (1, 2), (2, 3)])
        second = body['requests'][1]
        # Timings are reported in milliseconds, token counts as stored.
        self.assertEqual((second['ttft_ms'], second['tpot_ms'], second['avg_itl_ms']), (500.0, 20.0, 20.0))
        self.assertEqual((second['prompt_tokens'], second['completion_tokens']), (10, 20))
        self.assertIsNone(second['cached_tokens'])
        self.assertFalse(body['has_cached_tokens'])
        # A request without a timing reports null, never 0.
        self.assertIsNone(body['requests'][0]['ttft_ms'])
        self.assertIsNone(body['requests'][0]['avg_itl_ms'])
        self.assertEqual(self.client.get('/api/v1/perf/request-metrics', query_string={**base, 'run': 'nope'}).status_code, 404)

    def test_metadata_only_load_skips_requests(self):
        from evalscope.perf.utils.report.perf_data import RunLoader
        run_dir = os.path.join(self.tmp, self.cli_rel)
        runs = RunLoader.load_all(run_dir, with_requests=False)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].requests, [])
        sub = os.path.join(run_dir, 'parallel_1_number_2')
        self.assertEqual(RunLoader.count_requests(sub), self.n_total)
        recs, total = RunLoader.query_requests(sub, offset=0, limit=3)
        self.assertEqual(total, self.n_total)
        self.assertEqual(len(recs), 3)
        failed, failed_total = RunLoader.query_requests(sub, status='failed', offset=0, limit=100)
        self.assertEqual(failed_total, self.n_failed)
        self.assertTrue(all(not r.success for r in failed))

    def test_list_includes_token_fields(self):
        res = self.client.get('/api/v1/perf/list', query_string={'root_path': self.tmp})
        self.assertEqual(res.status_code, 200)
        cli_run = next(run for run in res.get_json()['runs'] if run['path'] == self.cli_rel)
        self.assertEqual(cli_run['avg_input_tokens'], 10000.0)
        self.assertEqual(cli_run['avg_output_tokens'], 300.0)

    def test_list_omits_missing_token_fields(self):
        legacy_rel = os.path.join('20260102_120000', 'legacy-model')
        _make_run(os.path.join(self.tmp, legacy_rel), with_html=False, with_tokens=False)

        res = self.client.get('/api/v1/perf/list', query_string={'root_path': self.tmp})
        self.assertEqual(res.status_code, 200)
        legacy_run = next(run for run in res.get_json()['runs'] if run['path'] == legacy_rel)
        self.assertNotIn('avg_input_tokens', legacy_run)
        self.assertNotIn('avg_output_tokens', legacy_run)

    def test_delete_run(self):
        res = self.client.delete('/api/v1/perf/run', query_string={'root_path': self.tmp, 'path': self.svc_rel})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body['success'])
        self.assertEqual(body['path'], self.svc_rel)
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, self.svc_rel)))
        # The now-empty task_id parent directory is pruned as well.
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, 'task_abc')))
        # The outputs root itself is never removed.
        self.assertTrue(os.path.isdir(self.tmp))
        # The deleted run no longer shows up in the list.
        res2 = self.client.get('/api/v1/perf/list', query_string={'root_path': self.tmp})
        paths = {run['path'] for run in res2.get_json()['runs']}
        self.assertNotIn(self.svc_rel, paths)
        self.assertIn(self.cli_rel, paths)

    def test_delete_rejects_traversal_and_non_run_dirs(self):
        # Path traversal outside the root is rejected.
        res = self.client.delete('/api/v1/perf/run', query_string={'root_path': self.tmp, 'path': '../../etc'})
        self.assertEqual(res.status_code, 400)
        # A directory that is not a perf run (the task_id parent) is rejected.
        res2 = self.client.delete('/api/v1/perf/run', query_string={'root_path': self.tmp, 'path': 'task_abc'})
        self.assertEqual(res2.status_code, 400)
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, 'task_abc')))
        # Missing path is rejected.
        res3 = self.client.delete('/api/v1/perf/run', query_string={'root_path': self.tmp})
        self.assertEqual(res3.status_code, 400)

    def test_delete_rejects_running_task(self):
        from unittest import mock
        with mock.patch('evalscope.service.blueprints.perf.active_task_ids', return_value={'task_abc'}):
            res = self.client.delete('/api/v1/perf/run', query_string={'root_path': self.tmp, 'path': self.svc_rel})
        self.assertEqual(res.status_code, 409)
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, self.svc_rel)))

    def test_request_repro_l1_materialize_and_upload(self):
        import io
        from evalscope.perf.arguments import Arguments
        from evalscope.perf.plugin.api.openai_api import OpenaiPlugin
        from evalscope.perf.plugin.datasets.line_by_line import LineByLineDatasetPlugin
        from evalscope.perf.utils.benchmark_util import BenchmarkData
        from evalscope.perf.utils.db_util import create_result_table, insert_benchmark_data

        rel = os.path.join('20260107_100000', 'repro-l1-model')
        sub_name = 'parallel_2_number_2'
        _make_run(
            os.path.join(self.tmp, rel),
            with_html=False,
            sub_name=sub_name,
            dataset='agentic_replay_verified',
        )
        sub_dir = os.path.join(self.tmp, rel, sub_name)
        db_path = os.path.join(sub_dir, 'benchmark_data.db')

        tools = [{'type': 'function', 'function': {'name': 'bash', 'parameters': {'type': 'object'}}}]
        t1_msgs = [{'role': 'system', 'content': 'sys'}, {'role': 'user', 'content': 'turn 1'}]
        t2_msgs = [*t1_msgs, {'role': 'assistant', 'content': 'a1'}, {'role': 'user', 'content': 'turn 2'}]
        t3_msgs = [*t2_msgs, {'role': 'assistant', 'content': 'a2'}, {'role': 'user', 'content': 'turn 3'}]
        other_msgs = [{'role': 'user', 'content': 'unrelated trace'}]

        def make_req(msgs, max_tokens, rid):
            return {
                'model': 'old-model-v1',
                'messages': msgs,
                'tools': tools,
                'max_tokens': max_tokens,
                'temperature': 0.0,
                'stream': True,
                'rid': rid,
            }

        with sqlite3.connect(db_path) as conn:
            cur = conn.cursor()
            create_result_table(cur)
            def make_resp(content: str, reasoning: str = '', tool_name: str = ''):
                delta = {}
                if content:
                    delta['content'] = content
                if reasoning:
                    delta['reasoning_content'] = reasoning
                if tool_name:
                    delta['tool_calls'] = [
                        {'index': 0, 'id': 'call_m1', 'type': 'function', 'function': {'name': tool_name, 'arguments': '{"cmd":"ls"}'}}
                    ]
                return [{'choices': [{'delta': delta}]}]

            rows = [
                # rowid 1: trace_a turn 1 (actual model output M1 with reasoning + tool_call)
                ('trace_a', 'sympy__1', 1, make_req(t1_msgs, 512, 'r1'), make_resp('M1 text', 'M1 think', 'bash'), 1.0, 2.0),
                # rowid 2: trace_b turn 1 (interleaved, must be excluded from trace_a L1/L2)
                ('trace_b', 'django__2', 1, make_req(other_msgs, 256, 'r2'), make_resp('other M'), 1.2, 2.5),
                # rowid 3: trace_a turn 2 (actual model output M2)
                ('trace_a', 'sympy__1', 2, make_req(t2_msgs, 512, 'r3'), make_resp('M2 actual output'), 3.0, 4.0),
                # rowid 4: trace_a turn 3 (target)
                ('trace_a', 'sympy__1', 3, make_req(t3_msgs, 1024, 'r4'), make_resp('M3 target output'), 5.0, 7.0),
            ]
            for tid, cid, turn, req, resp_chunks, st, et in rows:
                bd = BenchmarkData(
                    request=json.dumps(req),
                    response_messages=resp_chunks,
                    start_time=st,
                    completed_time=et,
                    query_latency=et - st,
                    first_chunk_latency=0.3,
                    prompt_tokens=100 * turn,
                    completion_tokens=20,
                    real_cached_tokens=50 * (turn - 1),
                    success=True,
                    is_stream=True,
                    trace_id=tid,
                    conversation_id=cid,
                    input_num_turns=turn,
                )
                insert_benchmark_data(cur, bd)
            conn.commit()

        base = {'root_path': self.tmp, 'path': rel, 'run': sub_name}

        # L0 on rowid 4 -> 2 lines (prefix up to last assistant + target)
        l0 = self.client.get('/api/v1/perf/request-repro', query_string={**base, 'row_id': 4, 'level': 'l0'}).get_json()
        self.assertEqual(l0['level'], 'l0')
        self.assertEqual(l0['line_count'], 2)
        self.assertEqual(l0['warmup_count'], 1)
        self.assertTrue(l0['has_trace_l1'])
        self.assertEqual(l0['conversation_id'], 'sympy__1')
        self.assertEqual(l0['turn_index'], 3)

        # L1 on rowid 4 -> 3 lines (Turns 1, 2 with max_tokens=1 + Turn 3 with max_tokens=1024; trace_b excluded)
        l1_res = self.client.get('/api/v1/perf/request-repro', query_string={**base, 'row_id': 4, 'level': 'l1'})
        self.assertEqual(l1_res.status_code, 200)
        l1 = l1_res.get_json()
        self.assertEqual(l1['level'], 'l1')
        self.assertEqual(l1['line_count'], 3)
        self.assertEqual(l1['warmup_count'], 2)
        l1_lines = [json.loads(line) for line in l1['jsonl'].splitlines()]
        self.assertEqual([x['messages'] for x in l1_lines], [t1_msgs, t2_msgs, t3_msgs])
        self.assertEqual([x['max_tokens'] for x in l1_lines], [1, 1, 1024])
        self.assertTrue(all('rid' not in x for x in l1_lines))

        # L2 on rowid 4 -> 3 lines: prior turns append recorded M1 / M2 with max_tokens=1; target Turn 3 untouched
        l2_res = self.client.get('/api/v1/perf/request-repro', query_string={**base, 'row_id': 4, 'level': 'l2'})
        self.assertEqual(l2_res.status_code, 200)
        l2 = l2_res.get_json()
        self.assertEqual(l2['level'], 'l2')
        self.assertEqual(l2['line_count'], 3)
        self.assertEqual(l2['warmup_count'], 2)
        self.assertEqual(l2['seeded_reply_count'], 2)
        self.assertTrue(l2['has_trace_l2'])
        l2_lines = [json.loads(line) for line in l2['jsonl'].splitlines()]
        self.assertEqual([x['max_tokens'] for x in l2_lines], [1, 1, 1024])
        self.assertEqual(l2_lines[0]['messages'][:-1], t1_msgs)
        self.assertEqual(l2_lines[0]['messages'][-1]['role'], 'assistant')
        self.assertEqual(l2_lines[0]['messages'][-1]['content'], 'M1 text')
        self.assertEqual(l2_lines[0]['messages'][-1]['reasoning_content'], 'M1 think')
        self.assertEqual(l2_lines[0]['messages'][-1]['tool_calls'][0]['function']['name'], 'bash')
        self.assertEqual(l2_lines[1]['messages'], t2_msgs + [{'role': 'assistant', 'content': 'M2 actual output'}])
        self.assertEqual(l2_lines[2]['messages'], t3_msgs)

        # Materialize L2 to disk with strip_model=True
        mat_l2_res = self.client.post(
            '/api/v1/perf/request-repro/materialize',
            json={**base, 'row_id': 4, 'level': 'l2', 'strip_model': True},
        )
        self.assertEqual(mat_l2_res.status_code, 200)
        mat_l2 = mat_l2_res.get_json()
        self.assertEqual(mat_l2['level'], 'l2')
        self.assertEqual(mat_l2['line_count'], 3)
        self.assertTrue(os.path.isfile(mat_l2['file_path']))

        # Invalid level rejected
        bad = self.client.get('/api/v1/perf/request-repro', query_string={**base, 'row_id': 4, 'level': 'l9'})
        self.assertEqual(bad.status_code, 400)

        # Non-fixed-history dataset (e.g. trie_agentic_coding) must report has_trace_l2=False
        args_path = os.path.join(sub_dir, 'benchmark_args.json')
        with open(args_path, encoding='utf-8') as f:
            args_obj = json.load(f)
        args_obj['dataset'] = 'trie_agentic_coding'
        _write_json(args_path, args_obj)
        trie_l0 = self.client.get('/api/v1/perf/request-repro', query_string={**base, 'row_id': 4, 'level': 'l0'}).get_json()
        self.assertTrue(trie_l0['has_trace_l1'])
        self.assertFalse(trie_l0['has_trace_l2'])

        # Materialize L1 to disk with strip_model=True
        mat_res = self.client.post(
            '/api/v1/perf/request-repro/materialize',
            json={**base, 'row_id': 4, 'level': 'l1', 'strip_model': True},
        )
        self.assertEqual(mat_res.status_code, 200)
        mat = mat_res.get_json()
        self.assertTrue(os.path.isfile(mat['file_path']))
        self.assertIn(os.sep + '_repro' + os.sep, mat['file_path'])
        self.assertEqual(mat['line_count'], 3)
        self.assertEqual(mat['warmup_count'], 2)
        self.assertEqual(mat['source_model'], 'old-model-v1')
        self.assertTrue(mat['model_stripped'])

        # _repro directory is ignored by perf run discovery
        listed = self.client.get('/api/v1/perf/list', query_string={'root_path': self.tmp}).get_json()['runs']
        self.assertTrue(all('_repro' not in r['path'] for r in listed))

        # Feed materialized JSONL into LineByLineDatasetPlugin + OpenaiPlugin with a DIFFERENT model name
        args = Arguments(
            model='new-model-v2',
            url='http://127.0.0.1:8000/v1/chat/completions',
            dataset='line_by_line',
            dataset_path=mat['file_path'],
            parallel=1,
            number=mat['line_count'],
            max_output_tokens=2048,
        )
        plugin = LineByLineDatasetPlugin(args)
        api = OpenaiPlugin(args)
        built = [api.build_request(item) for item in plugin.build_messages()]
        self.assertEqual(len(built), 3)
        self.assertEqual([req['model'] for req in built], ['new-model-v2', 'new-model-v2', 'new-model-v2'])
        self.assertEqual([req['max_tokens'] for req in built], [1, 1, 1024])
        self.assertEqual([req['messages'] for req in built], [t1_msgs, t2_msgs, t3_msgs])

        # Upload endpoint (multipart/form-data) strips model & rid and detects warmup count
        upload_res = self.client.post(
            '/api/v1/perf/repro/upload',
            data={
                'root_path': self.tmp,
                'strip_model': 'true',
                'file': (io.BytesIO(l1['jsonl'].encode('utf-8')), 'colleague_trace.jsonl'),
            },
            content_type='multipart/form-data',
        )
        self.assertEqual(upload_res.status_code, 200)
        up = upload_res.get_json()
        self.assertEqual(up['level'], 'upload')
        self.assertEqual(up['line_count'], 3)
        self.assertEqual(up['warmup_count'], 2)
        self.assertEqual(up['source_model'], 'old-model-v1')
        self.assertTrue(os.path.isfile(up['file_path']))
        with open(up['file_path'], 'r', encoding='utf-8') as f:
            saved_lines = [json.loads(line) for line in f if line.strip()]
        self.assertTrue(all('model' not in x and 'rid' not in x for x in saved_lines))
        self.assertEqual([x['max_tokens'] for x in saved_lines], [1, 1, 1024])

        # Invalid upload rejected with 400
        bad_up = self.client.post(
            '/api/v1/perf/repro/upload',
            json={'root_path': self.tmp, 'filename': 'bad.jsonl', 'content': '{"not_messages": 1}\n'},
        )
        self.assertEqual(bad_up.status_code, 400)


if __name__ == '__main__':
    unittest.main()
