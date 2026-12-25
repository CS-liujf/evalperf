"""CLI command ``evalperf analyze`` for agent-friendly performance report diagnosis."""

from __future__ import annotations

import argparse
import json
import os
import sys

from evalscope.cli.base import ArgumentParserWithSubParsers, CLICommand
from evalscope.constants import DEFAULT_WORK_DIR


def subparser_func(args):
    return AnalyzeCMD(args)


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        '--outputs',
        type=str,
        default=DEFAULT_WORK_DIR,
        help=f'Root directory containing performance outputs (default: {DEFAULT_WORK_DIR})',
    )
    parser.add_argument(
        '--format',
        choices=('auto', 'rich', 'md', 'json'),
        default='auto',
        help='Output format: auto (rich on TTY, md when piped/non-TTY), rich, md, or json (default: auto)',
    )


def _resolve_output_format(requested: str, is_rich_available_fn) -> str:
    if requested in ('md', 'json', 'rich'):
        return requested
    # auto: render rich only on interactive color-capable TTYs; otherwise zero-ANSI Markdown
    is_tty = bool(getattr(sys.stdout, 'isatty', lambda: False)())
    no_color = bool(os.environ.get('NO_COLOR'))
    dumb_term = os.environ.get('TERM', '').strip().lower() == 'dumb'
    if is_tty and not no_color and not dumb_term and is_rich_available_fn():
        return 'rich'
    return 'md'


class AnalyzeCMD(CLICommand):
    name = 'analyze'

    def __init__(self, args):
        self.args = args

    @staticmethod
    def define_args(parsers: ArgumentParserWithSubParsers) -> None:
        parser = parsers.add_parser(
            AnalyzeCMD.name,
            help='Analyze and compare EvalPerf performance reports (Markdown / JSON for CLI & Coding Agents)',
        )
        sub = parser.add_subparsers(dest='analyze_action', help='Analysis action to run')

        # 1. list
        p_list = sub.add_parser('list', help='List available performance reports sorted newest-first')
        _add_common_options(p_list)
        p_list.add_argument('--limit', type=int, default=20, help='Maximum number of reports to show (default: 20)')
        p_list.add_argument('--model', type=str, default=None, help='Filter by model name substring')
        p_list.add_argument('--dataset', type=str, default=None, help='Filter by dataset name substring')
        p_list.add_argument('--query', type=str, default=None, help='Search across alias, description, model, dataset, path')
        p_list.set_defaults(func=subparser_func)

        # 2. report
        p_rep = sub.add_parser('report', help='Run structured bottleneck diagnosis on a single performance report')
        _add_common_options(p_rep)
        p_rep.add_argument('path', type=str, help='Report path, alias, directory, or latest / latest~N')
        p_rep.add_argument('--run', type=str, default=None, help='Optional run subdirectory (e.g. parallel_2_number_3 or p2)')
        p_rep.add_argument('--top-k', type=int, default=5, help='Number of outlier items per table (default: 5)')
        p_rep.set_defaults(func=subparser_func)

        # 3. compare
        p_cmp = sub.add_parser('compare', help='Compare Baseline vs. Candidate performance reports')
        _add_common_options(p_cmp)
        p_cmp.add_argument('baseline', type=str, help='Baseline report ref (path, alias, or latest~1)')
        p_cmp.add_argument('candidate', type=str, help='Candidate report ref (path, alias, or latest)')
        p_cmp.add_argument('--run', type=str, default=None, help='Optional matched run filter (e.g. parallel_2_number_3 or p2)')
        p_cmp.add_argument('--top-k', type=int, default=5, help='Number of matched traces to show (default: 5)')
        p_cmp.set_defaults(func=subparser_func)

        # 4. trace
        p_tr = sub.add_parser('trace', help='Inspect per-turn timings and accuracy for one trace')
        _add_common_options(p_tr)
        p_tr.add_argument('path', type=str, help='Report ref (path, alias, or latest)')
        p_tr.add_argument('--run', type=str, default=None, help='Run subdirectory (optional when report has 1 run)')
        p_tr.add_argument('--trace', required=True, type=str, help='Trace ID, conversation_id, "conv #repeat", or #1-based index')
        p_tr.set_defaults(func=subparser_func)

        # 5. turn
        p_turn = sub.add_parser('turn', help='Inspect expected reference vs. actual model output for one inline-accuracy turn')
        _add_common_options(p_turn)
        p_turn.add_argument('path', type=str, help='Report ref (path, alias, or latest)')
        p_turn.add_argument('--run', type=str, default=None, help='Run subdirectory (optional when report has 1 run)')
        p_turn.add_argument('--index', required=True, type=int, help='0-based turn index in inline_accuracy per_turn')
        p_turn.add_argument('--max-chars', type=int, default=2000, help='Max characters per text field (default: 2000)')
        p_turn.add_argument('--full', action='store_true', default=False, help='Disable text truncation')
        p_turn.set_defaults(func=subparser_func)

        # 6. request
        p_req = sub.add_parser('request', help='Inspect one request conversation and optionally export 2-step KV repro JSONL')
        _add_common_options(p_req)
        p_req.add_argument('path', type=str, help='Report ref (path, alias, or latest)')
        p_req.add_argument('--run', type=str, default=None, help='Run subdirectory (optional when report has 1 run)')
        p_req.add_argument('--row-id', required=True, type=int, help='SQLite row_id of the request')
        p_req.add_argument(
            '--show-content',
            action='store_true',
            default=False,
            help='Show current turn input and model output content (hidden by default)',
        )
        p_req.add_argument('--max-chars', type=int, default=2000, help='Max characters per text field (default: 2000)')
        p_req.add_argument('--full', action='store_true', default=False, help='Disable text truncation')
        p_req.add_argument('--repro', type=str, default=None, help='Write KV-cache reproduction JSONL to this path')
        p_req.add_argument(
            '--repro-level',
            choices=('l0', 'l1', 'l2'),
            default='l0',
            help='KV-cache reproduction level for --repro: l0 (2-step warmup+target), l1 (trace turns 1..k, max_tokens=1 warmup), l2 (trace turns 1..k + recorded model replies M_i seeded via max_tokens=1) (default: l0)',
        )
        p_req.set_defaults(func=subparser_func)

        parser.set_defaults(func=subparser_func, _analyze_parser=parser)

    def execute(self):
        action = getattr(self.args, 'analyze_action', None)
        if not action:
            self.args._analyze_parser.print_help()
            sys.exit(1)

        from evalscope.perf.analysis import (
            PerfAnalysisError,
            compare_reports,
            diagnose_report,
            format_comparison_md,
            format_diagnosis_md,
            format_report_list_md,
            format_request_md,
            format_trace_md,
            format_turn_md,
            inspect_request,
            inspect_trace,
            inspect_turn,
            is_rich_available,
            list_reports,
            render_comparison_rich,
            render_diagnosis_rich,
            render_report_list_rich,
            render_request_rich,
            render_trace_rich,
            render_turn_rich,
        )

        try:
            if action == 'list':
                data = list_reports(
                    self.args.outputs,
                    limit=self.args.limit,
                    model=self.args.model,
                    dataset=self.args.dataset,
                    query=self.args.query,
                )
                md_fn = format_report_list_md
                rich_fn = render_report_list_rich
            elif action == 'report':
                data = diagnose_report(
                    self.args.outputs,
                    self.args.path,
                    run_name=self.args.run,
                    top_k=self.args.top_k,
                )
                md_fn = format_diagnosis_md
                rich_fn = render_diagnosis_rich
            elif action == 'compare':
                data = compare_reports(
                    self.args.outputs,
                    self.args.baseline,
                    self.args.candidate,
                    run_name=self.args.run,
                    top_k=self.args.top_k,
                )
                md_fn = format_comparison_md
                rich_fn = render_comparison_rich
            elif action == 'trace':
                data = inspect_trace(
                    self.args.outputs,
                    self.args.path,
                    self.args.trace,
                    run_name=self.args.run,
                )
                md_fn = format_trace_md
                rich_fn = render_trace_rich
            elif action == 'turn':
                data = inspect_turn(
                    self.args.outputs,
                    self.args.path,
                    self.args.index,
                    run_name=self.args.run,
                    max_chars=0 if self.args.full else self.args.max_chars,
                )
                md_fn = format_turn_md
                rich_fn = render_turn_rich
            elif action == 'request':
                data = inspect_request(
                    self.args.outputs,
                    self.args.path,
                    self.args.row_id,
                    run_name=self.args.run,
                    max_chars=0 if self.args.full else self.args.max_chars,
                    repro_out=self.args.repro,
                    repro_level=self.args.repro_level,
                    show_content=self.args.show_content,
                )
                md_fn = format_request_md
                rich_fn = render_request_rich
            else:
                raise PerfAnalysisError(f'Unknown analyze action: {action}')
        except PerfAnalysisError as exc:
            print(f'Error: {exc}', file=sys.stderr)
            sys.exit(1)

        out_fmt = _resolve_output_format(self.args.format, is_rich_available)
        if out_fmt == 'json':
            print(json.dumps(data, ensure_ascii=False, indent=2))
        elif out_fmt == 'rich':
            try:
                rich_fn(data, force_terminal=(self.args.format == 'rich'))
            except RuntimeError as exc:
                print(f'Error: {exc}', file=sys.stderr)
                sys.exit(1)
        else:
            print(md_fn(data))
