import asyncio
import os
import sqlite3
import tempfile
import unittest

from evalscope.perf.arguments import Arguments
from evalscope.perf.core.http_client import AioHttpClient
from evalscope.perf.core.pipeline import run_benchmark_pipeline
from evalscope.perf.utils.benchmark_util import BenchmarkData


class _DummyApiPlugin:
    def parse_responses(self, responses, request=None, **kwargs):
        return 10, 5


class TestPerfTimeoutAbort(unittest.TestCase):
    def test_defaults_and_zero_disables_read_timeout(self) -> None:
        args = Arguments(model='demo', url='http://127.0.0.1:8000/v1/chat/completions')
        self.assertEqual(args.read_timeout, 300)
        self.assertEqual(args.max_consecutive_timeouts, 3)

        args_disabled = Arguments(
            model='demo',
            url='http://127.0.0.1:8000/v1/chat/completions',
            read_timeout=0,
            max_consecutive_timeouts=0,
        )
        args_disabled.parallel = 1
        async def _check() -> None:
            client = AioHttpClient(args_disabled, _DummyApiPlugin())
            async with client:
                self.assertIsNone(client.read_timeout)

        asyncio.run(_check())

    def test_pipeline_aborts_on_consecutive_timeouts_and_preserves_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = Arguments(
                model='demo',
                url='http://127.0.0.1:8000/v1/chat/completions',
                outputs_dir=tmp,
                no_timestamp=True,
                parallel=1,
                number=10,
                read_timeout=5,
                max_consecutive_timeouts=3,
            )
            args.parallel = 1
            args.number = 10
            args.rate = -1
            os.makedirs(args.outputs_dir, exist_ok=True)
            queue: asyncio.Queue = asyncio.Queue()
            producer_cancelled = False
            produced_count = 0

            async def producer() -> None:
                nonlocal producer_cancelled, produced_count
                try:
                    # 1 success, then 3 consecutive timeouts, then hang forever if not cancelled
                    items = [
                        BenchmarkData(success=True, prompt_tokens=100, completion_tokens=20, query_latency=0.5, start_time=1.0, completed_time=1.5),
                        BenchmarkData(success=False, is_timeout=True, error='TimeoutError: read_timeout=5s', start_time=2.0, completed_time=7.0),
                        BenchmarkData(success=False, is_timeout=True, error='TimeoutError: read_timeout=5s', start_time=7.0, completed_time=12.0),
                        BenchmarkData(success=False, is_timeout=True, error='TimeoutError: read_timeout=5s', start_time=12.0, completed_time=17.0),
                    ]
                    for item in items:
                        produced_count += 1
                        await queue.put(item)
                    # Wait until cancelled by the circuit breaker
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    producer_cancelled = True
                    raise

            result, _, db_path = asyncio.run(
                run_benchmark_pipeline(producer(), queue, args, _DummyApiPlugin())
            )
            self.assertTrue(producer_cancelled)
            self.assertEqual(produced_count, 4)
            self.assertEqual(int(result.succeed_requests), 1)
            self.assertEqual(int(result.failed_requests), 3)
            with sqlite3.connect(db_path) as conn:
                rows = conn.execute('SELECT count(*) FROM result').fetchone()[0]
            self.assertEqual(rows, 4)

    def test_non_timeout_resets_consecutive_timeout_counter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = Arguments(
                model='demo',
                url='http://127.0.0.1:8000/v1/chat/completions',
                outputs_dir=tmp,
                no_timestamp=True,
                parallel=1,
                number=5,
                read_timeout=5,
                max_consecutive_timeouts=3,
            )
            args.parallel = 1
            args.number = 5
            args.rate = -1
            os.makedirs(args.outputs_dir, exist_ok=True)
            queue: asyncio.Queue = asyncio.Queue()

            async def producer() -> None:
                # 2 timeouts, 1 success (resets counter), 2 timeouts -> should finish all 5 without abort
                items = [
                    BenchmarkData(success=False, is_timeout=True, error='TimeoutError', start_time=1.0, completed_time=6.0),
                    BenchmarkData(success=False, is_timeout=True, error='TimeoutError', start_time=6.0, completed_time=11.0),
                    BenchmarkData(success=True, prompt_tokens=100, completion_tokens=20, query_latency=0.5, start_time=11.0, completed_time=11.5),
                    BenchmarkData(success=False, is_timeout=True, error='TimeoutError', start_time=12.0, completed_time=17.0),
                    BenchmarkData(success=False, is_timeout=True, error='TimeoutError', start_time=17.0, completed_time=22.0),
                ]
                for item in items:
                    await queue.put(item)

            result, _, _ = asyncio.run(
                run_benchmark_pipeline(producer(), queue, args, _DummyApiPlugin())
            )
            self.assertEqual(int(result.succeed_requests), 1)
            self.assertEqual(int(result.failed_requests), 4)


if __name__ == '__main__':
    unittest.main()
