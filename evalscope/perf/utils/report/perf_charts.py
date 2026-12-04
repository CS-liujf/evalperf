"""Plotly-based chart builders for perf benchmark HTML reports.

All public ``build_*`` functions accept ``RunData`` objects (from perf_data)
and return an HTML ``<div>`` string ready for Jinja2 template injection.

Design choices:
  - Every chart uses the ``plotly_dark`` template with transparent backgrounds
    so it blends seamlessly with the dark CSS theme.
  - Bar charts are replaced by line charts (with optional fill) to show trends
    more clearly, as requested.
  - ``ChartBuilder`` is a low-level helper; the public ``build_*`` functions
    are the stable API consumed by generate_report.py.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

if TYPE_CHECKING:
    from evalscope.perf.utils.perf_models import RunData

# ── Design tokens (must match report.css :root variables) ─────────────────────
ACCENT = '#63b3ed'
PURPLE = '#a78bfa'
GREEN = '#34d399'
YELLOW = '#fbbf24'
RED = '#f87171'

# Hide the modebar and Plotly logo so embedded charts read as clean cards.
PLOTLY_CONFIG: Dict[str, Any] = {'responsive': True, 'displayModeBar': False, 'displaylogo': False}
# 3D charts need the mode bar visible: it carries the drag-mode icon buttons
# (rotate vs pan vs zoom) that have no keyboard/pointer alternative.
PLOTLY_CONFIG_3D: Dict[str, Any] = {'responsive': True, 'displayModeBar': True, 'displaylogo': False}

_GRID = dict(
    gridcolor='rgba(99,179,237,0.08)',
    zerolinecolor='rgba(99,179,237,0.12)',
)

_LAYOUT_BASE = dict(
    template='plotly_dark',
    paper_bgcolor='rgba(0,0,0,0)',
    plot_bgcolor='rgba(0,0,0,0)',
    hovermode='x unified',
    font=dict(
        family='-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif',
        size=13,
    ),
    margin=dict(l=60, r=30, t=40, b=50),
    legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='right', x=1),
    xaxis=dict(**_GRID),
    yaxis=dict(**_GRID),
)

# ---------------------------------------------------------------------------
# ChartBuilder — low-level Plotly helper
# ---------------------------------------------------------------------------


def _is_fully_transparent(color: Any) -> bool:
    """Return True when *color* renders fully transparent (alpha 0) in plotly.

    Covers the ``rgba(r,g,b,0)`` family (spaces and float alpha allowed), the
    ``transparent`` keyword, and 8-digit hex with a zero alpha channel.
    """
    if not isinstance(color, str):
        return False
    text = color.strip().lower()
    if text == 'transparent':
        return True
    if text.startswith('rgba') and text.endswith(')'):
        parts = [p.strip() for p in text[text.find('(') + 1 : text.rfind(')')].split(',')]
        if len(parts) == 4:
            try:
                return float(parts[3]) == 0.0
            except ValueError:
                return False
    if text.startswith('#') and len(text) == 9:
        try:
            return int(text[7:9], 16) == 0
        except ValueError:
            return False
    return False


# Request-local serialization keeps existing offline consumers independent.
FIGURE_JSON: ContextVar[bool] = ContextVar('perf_figure_json', default=False)


class ChartBuilder:
    """Generic Plotly chart factory shared by all perf chart builders."""

    @staticmethod
    def to_div(fig, div_id: str = '', config: Optional[Dict[str, Any]] = None) -> str:
        """Serialise *fig* to an HTML ``<div>`` string (no full page, no CDN)."""
        if FIGURE_JSON.get():
            return fig.to_json()
        kwargs: Dict[str, Any] = dict(
            full_html=False,
            include_plotlyjs=False,
            config=config or PLOTLY_CONFIG,
        )
        if div_id:
            kwargs['div_id'] = div_id
        return fig.to_html(**kwargs)

    @staticmethod
    def layout(theme: str = 'dark', **overrides: Any) -> dict:
        """Return a layout dict by merging *_LAYOUT_BASE* with *overrides*.

        *theme* selects the Plotly template ('plotly_white' for light, else
        'plotly_dark'); backgrounds stay transparent so charts blend into the
        host surface on both themes. An explicit ``template`` in *overrides*
        takes precedence.
        """
        import plotly.io as pio

        merged = dict(_LAYOUT_BASE)
        # An explicit `template` override wins over the theme pick, and the
        # hoverlabel colors below must follow the *effective* template so a
        # dark template never gets a light tooltip box (or vice versa).
        template_name = overrides.get('template') or ('plotly_white' if theme == 'light' else 'plotly_dark')
        merged['template'] = template_name
        # Opaque unified-hover tooltip box. plotly.js defaults an unset
        # hoverlabel.bgcolor to paper_bgcolor for legend-less charts, which is
        # transparent here -> see-through tooltip. Resolve the colors
        # dynamically from the effective chart background (explicit override
        # > template > per-theme fallback) so future background changes are
        # picked up automatically. Border follows the template's legend border
        # (the plotly.js default for unified hover on charts with a legend),
        # falling back to plotly.js's own default border color '#444'.
        tpl_layout = pio.templates[template_name].layout
        paper = overrides.get('paper_bgcolor') or getattr(tpl_layout, 'paper_bgcolor', None)
        if not paper or _is_fully_transparent(paper):  # unset or fully transparent
            paper = '#ffffff' if theme == 'light' else 'rgb(17,17,17)'
        border = getattr(getattr(tpl_layout, 'legend', None), 'bordercolor', None) or '#444444'
        merged['hoverlabel'] = dict(bgcolor=paper, bordercolor=border)
        if 'hoverlabel' in overrides:
            # Merge a partial caller override into the computed hoverlabel
            # instead of letting it replace the dict wholesale (which would
            # drop bgcolor/bordercolor and reintroduce the see-through
            # tooltip). Explicit caller keys still win per-key.
            merged['hoverlabel'].update(overrides['hoverlabel'])
            overrides = {key: value for key, value in overrides.items() if key != 'hoverlabel'}
        merged.update(overrides)
        return merged

    @classmethod
    def line(
        cls,
        traces: list,
        x_title: str,
        y_title: str,
        div_id: str = '',
        extra_layout: Optional[dict] = None,
        theme: str = 'dark',
    ) -> str:
        """Build a multi-trace ``Scatter`` (line) chart and return an HTML div."""
        import plotly.graph_objects as go

        fig = go.Figure()
        for trace in traces:
            fig.add_trace(go.Scatter(**trace))

        layout_kwargs = dict(
            xaxis_title=x_title,
            yaxis_title=y_title,
            xaxis=dict(dtick=1, **_GRID),
            yaxis=dict(**_GRID),
        )
        if extra_layout:
            layout_kwargs.update(extra_layout)

        fig.update_layout(**cls.layout(theme=theme, **layout_kwargs))
        return cls.to_div(fig, div_id)

    @classmethod
    def scatter(
        cls,
        traces: list,
        x_title: str,
        y_title: str,
        div_id: str = '',
        theme: str = 'dark',
    ) -> str:
        """Build a ``Scatter`` (marker-only) chart and return an HTML div."""
        import plotly.graph_objects as go

        fig = go.Figure()
        for trace in traces:
            fig.add_trace(go.Scatter(**trace))

        fig.update_layout(
            **cls.layout(
                theme=theme,
                xaxis_title=x_title,
                yaxis_title=y_title,
                xaxis=dict(**_GRID),
                yaxis=dict(**_GRID),
                showlegend=False,
            )
        )
        return cls.to_div(fig, div_id)

    @classmethod
    def histogram(
        cls,
        x_data: list,
        x_title: str,
        y_title: str,
        div_id: str = '',
        theme: str = 'dark',
    ) -> str:
        """Build a ``Histogram`` chart and return an HTML div."""
        import plotly.graph_objects as go

        fig = go.Figure()
        fig.add_trace(
            go.Histogram(
                x=x_data,
                name='Distribution',
                marker=dict(color=ACCENT, line=dict(color=ACCENT, width=0.5)),
                opacity=0.8,
                nbinsx=50,
            )
        )
        fig.update_layout(
            **cls.layout(
                theme=theme,
                xaxis_title=x_title,
                yaxis_title=y_title,
                xaxis=dict(**_GRID),
                yaxis=dict(**_GRID),
                bargap=0.05,
            )
        )
        return cls.to_div(fig, div_id)

    @classmethod
    def scatter3d(
        cls,
        traces: list,
        x_title: str,
        y_title: str,
        z_title: str,
        div_id: str = '',
        theme: str = 'dark',
        y_range: Optional[list] = None,
        aspectratio: Optional[Dict[str, float]] = None,
    ) -> str:
        """Build a 3D ``Scatter3d`` (line+marker) chart and return an HTML div.

        *aspectratio* freezes the axis-length ratios via ``aspectmode:
        'manual'``: gl3d's ``aspectmode='data'`` derives the ratios from the
        extents of **visible** traces, so hiding the trace carrying the large
        values (e.g. TTFT next to TPOT) visually collapses the axis. With the
        ratios frozen the y axis can safely auto-range to the visible traces,
        matching how the 2D per-request charts rescale on legend toggles.
        The 3D mode bar stays visible for its drag-mode buttons (pan etc.).
        """
        import plotly.graph_objects as go

        fig = go.Figure()
        for trace in traces:
            fig.add_trace(go.Scatter3d(**trace))

        y_axis: Dict[str, Any] = dict(title=y_title, tickfont=dict(size=10))
        if y_range is not None:
            y_axis['range'] = y_range

        aspect: Dict[str, Any] = (
            dict(aspectmode='manual', aspectratio=aspectratio) if aspectratio is not None else dict(aspectmode='data')
        )

        fig.update_layout(
            **cls.layout(
                theme=theme,
                # Tight margins: 3D scenes auto-center inside the layout box,
                # so generous margins shrink the drawable height twice over.
                # Reserve a right band for the legend so the 3D scene and
                # the legend never overlap: the scene is confined to the
                # plotting area (margins excluded), and an overlaid legend
                # would also have its clicks swallowed by the scene drag layer.
                margin=dict(l=0, r=120, t=20, b=0),
                # Vertical legend inside the reserved right band.
                legend=dict(orientation='v', x=1.02, xanchor='left', y=1, yanchor='top'),
                # Axis ranges differ by orders of magnitude (tokens vs ms),
                # so scale each axis to its own data span instead of a cube.
                scene=dict(
                    xaxis=dict(title=x_title, tickfont=dict(size=10)),
                    yaxis=y_axis,
                    zaxis=dict(title=z_title, tickfont=dict(size=10)),
                    **aspect,
                ),
            )
        )
        return cls.to_div(fig, div_id, config=PLOTLY_CONFIG_3D)


# ---------------------------------------------------------------------------
# X-axis helper: adapts to open-loop (rate) vs closed-loop (concurrency)
# ---------------------------------------------------------------------------


def _x_axis(runs: 'List[RunData]'):
    """Return *(xs, x_title)* appropriate for the run mode.

    * open-loop  (``rate_*_number_*`` dirs) → xs = request_rate floats,
      x_title = ``'Rate (req/s)'``
    * closed-loop (``parallel_*_number_*`` dirs) → xs = concurrency integers,
      x_title = ``'Concurrency'``
    """
    is_open = any(r.is_open_loop for r in runs)
    if is_open:
        return [r.summary.request_rate for r in runs], 'Rate (req/s)'
    return [r.parallel for r in runs], 'Concurrency'


def _request_x_axis(count: int) -> Dict[str, Any]:
    """Return the x axis of the per-request charts (one point per request).

    The axis starts at 0, the index of the first request, instead of the padded
    range plotly picks by default. Ticks sit every *step* requests, where *step*
    is the smallest round number (1, 2, 5, 10, 20, 50, ...) that keeps at most
    ten labelled intervals: a tick on every request is readable for a few dozen
    points and unusable beyond that.
    """
    top = max(count - 1, 1)
    target = -(-top // 10)
    magnitude = 10 ** (len(str(target)) - 1)
    step = next(candidate * magnitude for candidate in (1, 2, 5, 10) if candidate * magnitude >= target)
    return dict(range=[0, top], tick0=0, dtick=step, **_GRID)


# ---------------------------------------------------------------------------
# Per-sweep charts (one data point per run)
# ---------------------------------------------------------------------------


def build_latency_chart(runs: List[RunData], theme: str = 'dark') -> str:
    """Line chart: Avg + P99 end-to-end latency vs concurrency / rate."""
    xs, x_title = _x_axis(runs)
    traces = [
        dict(
            x=xs,
            y=[r.summary.avg_latency for r in runs],
            mode='lines+markers',
            name='Avg Latency',
            line=dict(color=ACCENT, width=2),
            marker=dict(size=8),
        ),
        dict(
            x=xs,
            y=[r.get_p99('latency') for r in runs],
            mode='lines+markers',
            name='P99 Latency',
            line=dict(color=PURPLE, width=2, dash='dash'),
            marker=dict(size=8),
        ),
    ]
    return ChartBuilder.line(traces, x_title=x_title, y_title='Latency (s)', div_id='chart-latency', theme=theme)


def build_ttft_chart(runs: List[RunData], theme: str = 'dark') -> str:
    """Line chart: Avg + P99 Time-To-First-Token vs concurrency / rate (LLM only)."""
    xs, x_title = _x_axis(runs)
    traces = [
        dict(
            x=xs,
            y=[r.summary.avg_ttft for r in runs],
            mode='lines+markers',
            name='Avg TTFT',
            line=dict(color=GREEN, width=2),
            marker=dict(size=8),
        ),
        dict(
            x=xs,
            y=[r.get_p99('ttft') for r in runs],
            mode='lines+markers',
            name='P99 TTFT',
            line=dict(color=YELLOW, width=2, dash='dash'),
            marker=dict(size=8),
        ),
    ]
    return ChartBuilder.line(traces, x_title=x_title, y_title='TTFT (ms)', div_id='chart-ttft', theme=theme)


def build_tpot_chart(runs: List[RunData], theme: str = 'dark') -> str:
    """Line chart: Avg + P99 Time-Per-Output-Token vs concurrency / rate (LLM only)."""
    xs, x_title = _x_axis(runs)
    traces = [
        dict(
            x=xs,
            y=[r.summary.avg_tpot for r in runs],
            mode='lines+markers',
            name='Avg TPOT',
            line=dict(color=ACCENT, width=2),
            marker=dict(size=8),
        ),
        dict(
            x=xs,
            y=[r.get_p99('tpot') for r in runs],
            mode='lines+markers',
            name='P99 TPOT',
            line=dict(color=RED, width=2, dash='dash'),
            marker=dict(size=8),
        ),
    ]
    return ChartBuilder.line(traces, x_title=x_title, y_title='TPOT (ms)', div_id='chart-tpot', theme=theme)


def build_rps_chart(runs: List[RunData], theme: str = 'dark') -> str:
    """Line chart: request throughput (RPS) vs concurrency / rate."""
    xs, x_title = _x_axis(runs)
    traces = [
        dict(
            x=xs,
            y=[r.summary.request_throughput for r in runs],
            mode='lines+markers',
            name='RPS',
            line=dict(color=ACCENT, width=2),
            marker=dict(size=8),
            fill='tozeroy',
            fillcolor='rgba(99,179,237,0.08)',
        ),
    ]
    return ChartBuilder.line(traces, x_title=x_title, y_title='Requests/sec', div_id='chart-rps', theme=theme)


def build_throughput_chart(runs: List[RunData], is_embedding: bool, theme: str = 'dark') -> str:
    """Line chart: token throughput vs concurrency / rate."""
    xs, x_title = _x_axis(runs)

    if is_embedding:
        traces = [
            dict(
                x=xs,
                y=[r.summary.input_token_throughput for r in runs],
                mode='lines+markers',
                name='Input tok/s',
                line=dict(color=GREEN, width=2),
                marker=dict(size=8),
                fill='tozeroy',
                fillcolor='rgba(52,211,153,0.08)',
            )
        ]
    else:
        traces = [
            dict(
                x=xs,
                y=[r.summary.output_token_throughput for r in runs],
                mode='lines+markers',
                name='Output tok/s',
                line=dict(color=GREEN, width=2),
                marker=dict(size=8),
                fill='tozeroy',
                fillcolor='rgba(52,211,153,0.08)',
            ),
            dict(
                x=xs,
                y=[r.summary.total_token_throughput for r in runs],
                mode='lines+markers',
                name='Total tok/s',
                line=dict(color=PURPLE, width=2, dash='dash'),
                marker=dict(size=8),
            ),
        ]

    return ChartBuilder.line(
        traces,
        x_title=x_title,
        y_title='Tokens/sec',
        div_id='chart-throughput',
        theme=theme,
    )


def build_success_chart(runs: List[RunData], theme: str = 'dark') -> str:
    """Line chart: success rate (%) vs concurrency / rate."""
    xs, x_title = _x_axis(runs)
    traces = [
        dict(
            x=xs,
            y=[r.success_rate for r in runs],
            mode='lines+markers',
            name='Success Rate (%)',
            line=dict(color=GREEN, width=2),
            marker=dict(size=8),
            fill='tozeroy',
            fillcolor='rgba(52,211,153,0.08)',
        ),
    ]
    return ChartBuilder.line(
        traces,
        x_title=x_title,
        y_title='Success Rate (%)',
        div_id='chart-success',
        extra_layout=dict(yaxis=dict(range=[0, 105], **_GRID)),
        theme=theme,
    )


# ---------------------------------------------------------------------------
# Cross-run comparison chart (one line per selected run directory)
# ---------------------------------------------------------------------------

_COMPARE_PALETTE = [ACCENT, GREEN, PURPLE, YELLOW, RED, '#f472b6', '#22d3ee', '#a3e635']

_COMPARE_Y_TITLE = {
    'latency': 'Latency (s)',
    'ttft': 'TTFT (ms)',
    'tpot': 'TPOT (ms)',
    'rps': 'Requests/sec',
    'throughput': 'Tokens/sec',
    'success': 'Success Rate (%)',
}


def _compare_y(metric: str, r: 'RunData', is_embedding: bool) -> float:
    """Return the y-value of *metric* for a single sweep sub-run."""
    s = r.summary
    if metric == 'latency':
        return s.avg_latency
    if metric == 'ttft':
        return s.avg_ttft
    if metric == 'tpot':
        return s.avg_tpot
    if metric == 'rps':
        return s.request_throughput
    if metric == 'success':
        return r.success_rate
    if metric == 'throughput':
        return s.input_token_throughput if is_embedding else s.output_token_throughput
    return 0.0


def build_compare_chart(
    series: 'List[Tuple[str, List[RunData]]]',
    metric: str,
    is_embedding: bool = False,
    theme: str = 'dark',
) -> str:
    """Overlay one line per run directory for a single sweep *metric*.

    Args:
        series: list of ``(label, runs)`` where ``runs`` is the sweep sub-runs
            of one perf-run directory.
        metric: one of ``latency|ttft|tpot|rps|throughput|success``.
        is_embedding: affects the ``throughput`` metric only.
        theme: ``'dark'`` (default) or ``'light'``.
    """
    y_title = _COMPARE_Y_TITLE.get(metric, metric)
    x_title = 'Concurrency'
    traces = []
    sparse = sum(len(runs) for _, runs in series if runs) <= 2
    for i, (label, runs) in enumerate(series):
        if not runs:
            continue
        xs, x_title = _x_axis(runs)
        ys = [_compare_y(metric, r, is_embedding) for r in runs]
        color = _COMPARE_PALETTE[i % len(_COMPARE_PALETTE)]
        traces.append(
            dict(
                x=xs,
                y=ys,
                mode='markers' if sparse else 'lines+markers',
                name=label,
                line=dict(color=color, width=2),
                marker=dict(size=8),
            )
        )
    return ChartBuilder.line(traces, x_title=x_title, y_title=y_title, div_id=f'chart-compare-{metric}', theme=theme)


# ---------------------------------------------------------------------------
# Per-run detail charts
# ---------------------------------------------------------------------------


def build_request_detail_tabs(run: 'RunData', is_embedding: bool, theme: str = 'dark') -> list:
    """Build per-request line charts (sorted by start_time) organised as tabs.

    Tabs returned:
      - Latency      : End-to-end latency in seconds (LLM & embedding)
      - TTFT / TPOT  : TTFT and TPOT in milliseconds (LLM only)
      - Tokens       : Prompt + Completion tokens
      - ITL          : avg inter-token latency per request (LLM only)
      - Success      : per-request success/failure markers
    """
    if not run.requests:
        return []

    sorted_reqs = sorted(run.requests, key=lambda r: r.start_time)
    xs = list(range(len(sorted_reqs)))
    safe = re.sub(r'[^a-zA-Z0-9_]', '_', run.dir_name)

    tabs = []

    # ── Tab 1: Latency (seconds) ──────────────────────────────────────────
    lat_traces = [
        dict(
            x=xs,
            y=[r.latency for r in sorted_reqs],
            mode='lines+markers',
            name='Latency',
            line=dict(color=ACCENT, width=1.5),
            marker=dict(size=4),
        )
    ]
    tabs.append(
        {
            'label': 'Latency',
            'chart': ChartBuilder.line(
                lat_traces,
                x_title='Request Index',
                y_title='Latency (s)',
                div_id=f'req-latency-{safe}',
                extra_layout=dict(xaxis=_request_x_axis(len(sorted_reqs))),
                theme=theme,
            ),
        }
    )

    # ── Tab 2: TTFT / TPOT / ITL (milliseconds, LLM only) ───────────────────
    if not is_embedding:
        itl_y = [
            (sum(r.inter_token_latencies) / len(r.inter_token_latencies)) if r.inter_token_latencies else 0
            for r in sorted_reqs
        ]
        ttft_tpot_itl_traces = [
            dict(
                x=xs,
                y=[r.first_chunk_latency if r.first_chunk_latency is not None else 0 for r in sorted_reqs],
                mode='lines+markers',
                name='TTFT',
                line=dict(color=GREEN, width=1.5),
                marker=dict(size=4),
            ),
            dict(
                x=xs,
                y=[r.time_per_output_token if r.time_per_output_token is not None else 0 for r in sorted_reqs],
                mode='lines+markers',
                name='TPOT',
                line=dict(color=YELLOW, width=1.5),
                marker=dict(size=4),
            ),
            dict(
                x=xs,
                y=itl_y,
                mode='lines+markers',
                name='Avg ITL',
                line=dict(color=PURPLE, width=1.5),
                marker=dict(size=4),
            ),
        ]
        tabs.append(
            {
                'label': 'TTFT / TPOT / ITL',
                'chart': ChartBuilder.line(
                    ttft_tpot_itl_traces,
                    x_title='Request Index',
                    y_title='Time (ms)',
                    div_id=f'req-ttft-tpot-itl-{safe}',
                    extra_layout=dict(xaxis=_request_x_axis(len(sorted_reqs))),
                    theme=theme,
                ),
            }
        )

    # ── Tab 3: Tokens ─────────────────────────────────────────────────────
    tok_traces = [
        dict(
            x=xs,
            y=[r.prompt_tokens for r in sorted_reqs],
            mode='lines+markers',
            name='Prompt Tokens',
            line=dict(color=PURPLE, width=1.5),
            marker=dict(size=4),
        ),
    ]
    if not is_embedding:
        tok_traces.append(
            dict(
                x=xs,
                y=[r.completion_tokens for r in sorted_reqs],
                mode='lines+markers',
                name='Completion Tokens',
                line=dict(color=GREEN, width=1.5),
                marker=dict(size=4),
            )
        )
    tabs.append(
        {
            'label': 'Tokens',
            'chart': ChartBuilder.line(
                tok_traces,
                x_title='Request Index',
                y_title='Token Count',
                div_id=f'req-tokens-{safe}',
                extra_layout=dict(xaxis=_request_x_axis(len(sorted_reqs))),
                theme=theme,
            ),
        }
    )

    # ── Tab 4: Success ────────────────────────────────────────────────────
    tabs.append(
        {
            'label': 'Success',
            'chart': ChartBuilder.line(
                [
                    dict(
                        x=xs,
                        y=[1 if r.success else 0 for r in sorted_reqs],
                        mode='lines+markers',
                        name='Success',
                        line=dict(color=GREEN, width=1.5),
                        marker=dict(
                            color=[GREEN if r.success else RED for r in sorted_reqs],
                            size=6,
                            symbol=['circle' if r.success else 'x' for r in sorted_reqs],
                        ),
                        hovertemplate='Request %{x}<br>%{customdata}<extra></extra>',
                        customdata=['OK' if r.success else 'FAIL' for r in sorted_reqs],
                    )
                ],
                x_title='Request Index',
                y_title='Success (1 = OK, 0 = Fail)',
                div_id=f'req-success-{safe}',
                extra_layout=dict(
                    xaxis=_request_x_axis(len(sorted_reqs)),
                    yaxis=dict(range=[-0.2, 1.4], tickvals=[0, 1], ticktext=['Fail', 'OK'], **_GRID),
                ),
                theme=theme,
            ),
        }
    )

    return tabs


def build_percentile_chart(run: 'RunData', is_embedding: bool, theme: str = 'dark') -> 'Tuple[str, str]':
    """Line charts: metric values across percentile levels (P10-P99).

    Returns a tuple ``(latency_chart_html, token_latency_chart_html)`` where:
      - ``latency_chart_html``       : Latency in seconds.
      - ``token_latency_chart_html`` : TTFT / TPOT / ITL in milliseconds
                                       (empty string for embedding models).
    """
    if not run.percentiles.rows:
        return '', ''

    xs = [row.percentile for row in run.percentiles.rows]
    safe = re.sub(r'[^a-zA-Z0-9_]', '_', run.dir_name)

    # Chart 1: Latency (s)
    latency_traces = [
        dict(
            x=xs,
            y=[row.latency or 0 for row in run.percentiles.rows],
            mode='lines+markers',
            name='Latency',
            line=dict(color=ACCENT, width=2),
            marker=dict(size=6),
        )
    ]
    latency_chart = ChartBuilder.line(
        latency_traces,
        x_title='Percentile',
        y_title='Latency (s)',
        div_id=f'chart-percentile-latency-{safe}',
        theme=theme,
    )

    # Chart 2: TTFT / TPOT / ITL (ms) — LLM only
    token_lat_chart = ''
    if not is_embedding:
        token_lat_traces = [
            dict(
                x=xs,
                y=[(row.ttft or 0) for row in run.percentiles.rows],
                mode='lines+markers',
                name='TTFT',
                line=dict(color=GREEN, width=2),
                marker=dict(size=6),
            ),
            dict(
                x=xs,
                y=[(row.tpot or 0) for row in run.percentiles.rows],
                mode='lines+markers',
                name='TPOT',
                line=dict(color=YELLOW, width=2),
                marker=dict(size=6),
            ),
            dict(
                x=xs,
                y=[(row.itl or 0) for row in run.percentiles.rows],
                mode='lines+markers',
                name='ITL',
                line=dict(color=PURPLE, width=2),
                marker=dict(size=6),
            ),
        ]
        token_lat_chart = ChartBuilder.line(
            token_lat_traces,
            x_title='Percentile',
            y_title='Time (ms)',
            div_id=f'chart-percentile-token-lat-{safe}',
            theme=theme,
        )

    return latency_chart, token_lat_chart


def _context_tokens(sorted_reqs: List[Any]) -> Tuple[List[int], List[int]]:
    """Return *(history, new)*: the input tokens each request carries and adds.

    The history of a request is the part of its input that earlier requests of the
    conversation already sent, the model's replies included: what its KV cache holds
    from before. Requests are taken in order, so the result is only meaningful for a
    run that holds a single conversation.
    """
    history: List[int] = []
    new_tokens: List[int] = []
    prev_total = 0  # prompt + completion token count of the previous request
    for r in sorted_reqs:
        prompt = r.prompt_tokens or 0
        history.append(min(prev_total, prompt))
        new_tokens.append(max(prompt - prev_total, 0))
        prev_total = prompt + (r.completion_tokens or 0)
    return history, new_tokens


def build_request_3d_chart(run: 'RunData', theme: str = 'dark') -> str:
    """3D line chart: TTFT / TPOT / avg ITL per request across token space.

    Axes (following the multi-turn replay shape):

    * x — history context tokens carried into the request (previous prompt +
      completion, i.e. the prefix that could be served from cache)
    * y — the metric value in milliseconds
    * z — new context tokens added by this request

    Points follow request order (sorted by start_time), so each trace lines
    out the conversation's growth path through (history, time, new-token)
    space. Trace colors match the 2D TTFT / TPOT / ITL request chart.
    """
    if not run.requests:
        return ''

    sorted_reqs = sorted(run.requests, key=lambda r: r.start_time)
    safe = re.sub(r'[^a-zA-Z0-9_]', '_', run.dir_name)

    history, new_tokens = _context_tokens(sorted_reqs)

    ttft_y = [r.first_chunk_latency if r.first_chunk_latency is not None else 0 for r in sorted_reqs]
    tpot_y = [r.time_per_output_token if r.time_per_output_token is not None else 0 for r in sorted_reqs]
    itl_y = [
        (sum(r.inter_token_latencies) / len(r.inter_token_latencies)) if r.inter_token_latencies else 0
        for r in sorted_reqs
    ]

    request_idx = list(range(1, len(sorted_reqs) + 1))
    hovertemplate = 'Request %{customdata}<br>History: %{x} tokens<br>New: %{z} tokens<br>Time: %{y:.1f} ms<extra>%{fullData.name}</extra>'
    traces = [
        dict(
            x=history,
            y=ttft_y,
            z=new_tokens,
            customdata=request_idx,
            hovertemplate=hovertemplate,
            mode='lines+markers',
            name='TTFT',
            line=dict(color=GREEN, width=2),
            marker=dict(size=3, color=GREEN),
        ),
        dict(
            x=history,
            y=tpot_y,
            z=new_tokens,
            customdata=request_idx,
            hovertemplate=hovertemplate,
            mode='lines+markers',
            name='TPOT',
            line=dict(color=YELLOW, width=2),
            marker=dict(size=3, color=YELLOW),
        ),
        dict(
            x=history,
            y=itl_y,
            z=new_tokens,
            customdata=request_idx,
            hovertemplate=hovertemplate,
            mode='lines+markers',
            name='Avg ITL',
            line=dict(color=PURPLE, width=2),
            marker=dict(size=3, color=PURPLE),
        ),
    ]
    # Freeze the axis-length ratios to the full span of all three metrics so
    # hiding TTFT (orders of magnitude above TPOT / ITL) cannot shrink the
    # rendered axis length, while the y axis auto-ranges to the visible
    # traces exactly like the 2D per-request chart does.
    spans = [
        (max(history) - min(history)) or 1,
        (max(ttft_y + tpot_y + itl_y) - min(ttft_y + tpot_y + itl_y)) or 1,
        (max(new_tokens) - min(new_tokens)) or 1,
    ]
    scale = max(spans)
    aspectratio = dict(x=spans[0] / scale, y=spans[1] / scale, z=spans[2] / scale)
    return ChartBuilder.scatter3d(
        traces,
        x_title='History Tokens',
        y_title='Time (ms)',
        z_title='New Tokens',
        div_id=f'req-3d-{safe}',
        theme=theme,
        aspectratio=aspectratio,
    )


def build_request_context_chart(run: 'RunData', theme: str = 'dark') -> str:
    """Three stacked 2D charts over the requests of one conversation, sharing one x axis.

    From top to bottom: TPOT and TTFT, each on a y axis of its own because TTFT is
    far larger; the input tokens each request adds (bars); the history tokens it
    carries, i.e. what its KV cache holds (area). A request sits at the same position
    in all three and zooming one panel zooms the others, so a change in timing can be
    read against what that request sent.
    """
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    if not run.requests:
        return ''

    sorted_reqs = sorted(run.requests, key=lambda r: r.start_time)
    safe = re.sub(r'[^a-zA-Z0-9_]', '_', run.dir_name)
    xs = list(range(len(sorted_reqs)))
    history, new_tokens = _context_tokens(sorted_reqs)
    ttft_y = [r.first_chunk_latency if r.first_chunk_latency is not None else 0 for r in sorted_reqs]
    tpot_y = [r.time_per_output_token if r.time_per_output_token is not None else 0 for r in sorted_reqs]
    time_hover = 'Request %{x}<br>%{y:,.0f} ms<extra>%{fullData.name}</extra>'
    token_hover = 'Request %{x}<br>%{y:,} tokens<extra>%{fullData.name}</extra>'

    fig = make_subplots(rows=3, shared_xaxes=True, vertical_spacing=0.08, row_heights=[0.5, 0.25, 0.25])
    fig.add_trace(
        go.Scatter(
            x=xs,
            y=tpot_y,
            name='TPOT',
            mode='lines+markers',
            line=dict(color=YELLOW, width=1.5),
            marker=dict(size=4),
            hovertemplate=time_hover,
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=xs,
            y=ttft_y,
            name='TTFT',
            mode='lines+markers',
            line=dict(color=GREEN, width=1.5),
            marker=dict(size=4),
            hovertemplate=time_hover,
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Bar(x=xs, y=new_tokens, name='New tokens', marker=dict(color=PURPLE), hovertemplate=token_hover),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=xs,
            y=history,
            name='History tokens',
            mode='lines',
            line=dict(color=ACCENT, width=1.5),
            fill='tozeroy',
            fillcolor='rgba(99,179,237,0.12)',
            hovertemplate=token_hover,
        ),
        row=3,
        col=1,
    )

    # make_subplots binds every trace it places to the axes of its panel, so TTFT is
    # moved to the second axis of the top panel only afterwards.
    fig.update_traces(yaxis='y4', selector=dict(name='TTFT'))

    # An overlaying axis has to be told which panel it belongs to.
    top_panel = list(fig.layout.yaxis.domain)
    fig.update_layout(
        **ChartBuilder.layout(
            theme=theme,
            bargap=0.2,
            xaxis=_request_x_axis(len(sorted_reqs)),
            yaxis=dict(title='TPOT (ms)', **_GRID),
            yaxis4=dict(overlaying='y', side='right', domain=top_panel, title='TTFT (ms)', showgrid=False),
            yaxis2=dict(title='New tokens', rangemode='tozero', **_GRID),
            yaxis3=dict(title='History tokens', rangemode='tozero', **_GRID),
            # make_subplots already makes the upper x axes follow the bottom one.
            xaxis2=dict(**_GRID),
            xaxis3=dict(title='Request Index', **_request_x_axis(len(sorted_reqs))),
        )
    )
    return ChartBuilder.to_div(fig, f'req-context-{safe}')
