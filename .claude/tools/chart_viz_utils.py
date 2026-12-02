"""
chart_viz_utils.py
Branded chart generation library for all PDF, PPTX, and report outputs.

Single source of truth for chart creation. All charts apply the brand palette
that mirrors pdf_brand_utils.py. Returns PNG images as BytesIO for PDF
embedding via ReportLab Image(), or saves to a file path for PPTX insertion.

Rendering engine: Plotly, rasterized to static PNG via kaleido (2026-07-18 —
migrated off matplotlib; see .claude/docs/CHANGELOG.md for the direction
review that preceded this). The chart is ALWAYS a flat image here — never an
interactive figure — so every function still returns io.BytesIO exactly as
before and every call site (ReportLab Image(), pptx add_picture()) needs zero
changes. This module is the print/static counterpart to chart_viz_plotly.py,
which stays interactive/dark-themed for HTML dashboards — the two are not
interchangeable, see viz_orchestrator.md's Medium Fork.

Both the plot area and the page are rendered pure white (not the theme's
page_bg/"Frost" off-white matplotlib used) so a chart PNG drops onto a
ReportLab PDF page with zero visible seam — PDF page backgrounds are plain
white in this workspace (pdf_brand_utils.py never fills a body background),
so the chart's own canvas has to match exactly, not approximately.

Supported chart types:
    bar_chart                  Vertical bar, single series
    horizontal_bar_chart       Horizontal bar (rankings, peer comparisons)
    line_chart                 Line chart (time series, trends) — one or more series
    price_history_events_chart Price line with dated event/catalyst markers
    clustered_bar_chart        Multi-series grouped vertical bars
    stacked_bar_chart          Composition over time / across categories
    clustered_stacked_bar_chart  Two group dimensions at once (cluster x stack)
    pie_chart                  Pie / donut (composition, allocation)
    area_chart                 Stacked or filled area
    waterfall_chart             Bridge / build analysis (FCF walk, earnings bridge)
    dual_axis_chart            Two Y-axes (e.g., price + volume, rate + metric)
    scatter_chart               Two-variable correlation with optional trendline
    auto_chart                  Auto-selects chart type from data shape and context

Audit integration (REQUIRED when citing charts in reports):
    Every chart is registered in a ChartRegistry with per-data-point source
    citations. The council_audit Chart Audit step reads registry.audit_summary()
    to flag any uncited data points before report delivery.

PDF embedding:
    from chart_viz_utils import bar_chart, ChartRegistry
    from reportlab.platypus import Image

    registry = ChartRegistry()
    img_buf  = bar_chart(
        categories=["2024A", "2025E", "2026E", "2027E"],
        values=[4.2, 5.1, 6.3, 7.8],
        title="Revenue Projections ($B)",
        ylabel="Revenue ($B)",
        sources={0: "[1]", 1: "[2]", 2: "[2]", 3: "[2]"},
        source_note="[1] Company FY2024 10-K. [2] Bloomberg consensus estimates.",
        registry=registry,
        chart_id="CHART-1",
    )
    elements.append(Image(img_buf, width=400, height=220))

PPTX embedding (save to file, then use add_picture):
    bar_chart(..., output_path=".claude/00. Intermediate/rev_chart.png")
    slide.shapes.add_picture(".claude/00. Intermediate/rev_chart.png", x, y, w, h)
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import plotly.graph_objects as go

# ── Brand Palette (theme-driven — see brand_themes.py) ───────────────────────
# Colors resolve from the ACTIVE THEME at import time. Never hardcode hex here.
import sys as _sys
_sys.path.insert(0, str(Path(__file__).parent))
from brand_themes import get_active_theme, is_dark  # noqa: E402

_THEME = get_active_theme()
_ROLES = _THEME["roles"]

_DEEP_SPACE  = _ROLES["primary_dark"]
_STEEL_BLUE  = _ROLES["secondary_accent"]
_FLAG_RED    = _ROLES["signal"]
_CARMINE     = _ROLES["bearish"]
_SEA_GREEN   = _ROLES["bullish"]
_CHARCOAL    = _ROLES["body_text"]
_WHITE       = "#FFFFFF"

# Ordered series palette for multi-series charts
CHART_PALETTE = list(_THEME["chart_palette"]) + [_CARMINE, _CHARCOAL]

BULLISH_COLOR = _SEA_GREEN
BEARISH_COLOR = _CARMINE
NEUTRAL_COLOR = _STEEL_BLUE
SIGNAL_COLOR  = _FLAG_RED

FONT_FAMILY = _THEME["fonts"]["family"] + ", Arial, Helvetica, sans-serif"

_DEFAULT_W = 7.5    # figure width in inches — same convention as before, so
_DEFAULT_H = 3.5    # existing width=/height= call sites in PDF/PPTX embedding don't change
_PX_PER_IN = 150    # matches the old matplotlib DPI baseline
_SCALE     = 2      # kaleido supersample factor for print crispness


def _label_color(hex_fill: str) -> str:
    return _WHITE if is_dark(hex_fill) else _CHARCOAL


def _px(figsize: Tuple[float, float]) -> Tuple[int, int]:
    return (round(figsize[0] * _PX_PER_IN), round(figsize[1] * _PX_PER_IN))


# ── Chart Registry (Audit Integration) ───────────────────────────────────────

@dataclass
class ChartEntry:
    """Metadata record for one generated chart."""
    chart_id:    str
    chart_type:  str
    title:       str
    categories:  List[str]
    series:      Dict[str, List]
    sources:     Dict           # {int index or str label: "[N]" citation}
    output_path: Optional[str] = None


@dataclass
class ChartRegistry:
    """
    Accumulates all charts generated in a single document run.

    Pass one shared instance to every chart call in the document. After
    generation is complete, call audit_summary() and pass the result to
    the council_audit Chart Audit step (Step 7) so it can flag uncited
    data points before the report is delivered.
    """
    entries: List[ChartEntry] = field(default_factory=list)

    def register(self, entry: ChartEntry):
        self.entries.append(entry)

    def audit_summary(self) -> str:
        """
        Returns a structured string listing every chart and flagging any
        data points that lack a source citation. Consumed by council_audit.
        """
        lines = ["CHART AUDIT REGISTRY", "─" * 52]
        if not self.entries:
            lines.append("No charts registered in this document run.")
            return "\n".join(lines)

        all_pass = True
        for e in self.entries:
            lines.append(f"\n[{e.chart_id}]  {e.title}  ({e.chart_type})")
            cats = e.categories or []
            for i, label in enumerate(cats):
                src = e.sources.get(i) or e.sources.get(label)
                if src:
                    lines.append(f"  [{i}] {label}: ✓ {src}")
                else:
                    lines.append(f"  [{i}] {label}: ⚠ CHART-UNCITED — no source citation")
                    all_pass = False

        lines.append("\n" + "─" * 52)
        lines.append("CHART AUDIT: " + ("PASS — all data points cited" if all_pass
                                         else "FAIL — see ⚠ CHART-UNCITED flags above"))
        return "\n".join(lines)


# ── Internal Helpers ──────────────────────────────────────────────────────────

def _finalize(
    fig: go.Figure, *, figsize: Tuple[float, float], title: str = "",
    source_note: str = "", show_legend: bool = False, legend_rows: int = 1,
    yaxis_visible: bool = False, ylabel: str = "", xaxis_tickangle: int = 0,
) -> go.Figure:
    """
    Shared print-theme chrome, applied at the end of every chart function —
    the Plotly analogue of the old module's _apply_brand_axes + _brand_fig +
    _source_footnote combined into one call (Plotly styles the whole figure
    in one update_layout rather than per-Axes).

    Both paper and plot background are pure white (not the theme's page_bg
    "Frost" off-white) — see the module docstring for why: it has to be flush
    with the ReportLab PDF page these charts are embedded into, not merely close.
    No gridlines, no y-axis by default (bar-family charts carry values via
    in-bar labels), consistent with this workspace's established chart style.
    """
    bottom_margin = 34 if not source_note else 50
    if show_legend:
        bottom_margin += 24 * legend_rows
    legend_y = -0.16 - (0.14 * (legend_rows - 1))

    fig.update_layout(
        template=None,
        paper_bgcolor=_WHITE,
        plot_bgcolor=_WHITE,
        font=dict(family=FONT_FAMILY, color=_CHARCOAL, size=13),
        title=(dict(text=f"<b>{title}</b>", font=dict(size=15, color=_DEEP_SPACE),
                    x=0.01, xanchor="left")
               if title else None),
        showlegend=show_legend,
        legend=dict(orientation="h", yanchor="top", y=legend_y, xanchor="center", x=0.5,
                    bgcolor="rgba(0,0,0,0)", font=dict(size=11)),
        margin=dict(l=48 if yaxis_visible else 20, r=20, t=(46 if title else 14), b=bottom_margin),
        xaxis=dict(showgrid=False, zeroline=False, linecolor="#CCCCCC",
                   tickfont=dict(size=11, color=_CHARCOAL, family=FONT_FAMILY),
                   tickangle=xaxis_tickangle),
        yaxis=dict(showgrid=False, zeroline=False, visible=yaxis_visible,
                   title=ylabel if (yaxis_visible and ylabel) else None,
                   linecolor="#CCCCCC", tickfont=dict(size=10.5, color=_CHARCOAL)),
    )
    if source_note:
        fig.add_annotation(
            text=source_note, xref="paper", yref="paper", x=0.0,
            y=-(0.09 + (0.16 * legend_rows if show_legend else 0)),
            xanchor="left", yanchor="top", showarrow=False,
            font=dict(size=9, color=_STEEL_BLUE, family=FONT_FAMILY),
        )
    return fig


def _finalise(fig: go.Figure, output_path: Optional[str],
              figsize: Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H)) -> io.BytesIO:
    """Rasterize the finished figure to PNG bytes (kaleido) — same return
    contract as the old matplotlib module: io.BytesIO, optionally also
    written to output_path for PPTX add_picture()."""
    w, h = _px(figsize)
    png_bytes = fig.to_image(format="png", width=w, height=h, scale=_SCALE)
    buf = io.BytesIO(png_bytes)
    if output_path:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(png_bytes)
    buf.seek(0)
    return buf


def _nearest_date_index(dates: Sequence[str], target: str) -> Optional[int]:
    """Index of the `dates` entry closest to `target` (both 'YYYY-MM-DD').
    Linear scan — fine for the ~130-260 point series this chart is built
    for. Returns None if `dates` is empty or `target` doesn't parse."""
    import datetime as _dt
    try:
        t = _dt.date.fromisoformat(str(target)[:10])
    except ValueError:
        return None
    best_i, best_diff = None, None
    for i, d in enumerate(dates):
        try:
            dd = _dt.date.fromisoformat(str(d)[:10])
        except ValueError:
            continue
        diff = abs((dd - t).days)
        if best_diff is None or diff < best_diff:
            best_i, best_diff = i, diff
    return best_i


# ── Chart Functions ───────────────────────────────────────────────────────────

def bar_chart(
    categories:     Sequence[str],
    values:         Sequence[float],
    title:          str,
    ylabel:         str = "",
    sources:        Optional[Dict] = None,
    registry:       Optional[ChartRegistry] = None,
    chart_id:       str = "CHART-1",
    color:          Optional[str] = None,
    color_by_value: bool = False,
    fmt:            str = "{:.1f}",
    output_path:    Optional[str] = None,
    figsize:        Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note:    str = "",
) -> io.BytesIO:
    """
    Vertical bar chart — single series.

    color_by_value=True → positive bars Sea Green, negative Carmine.
    sources: {int index: "[N]"} maps each bar to its inline citation.
    fmt: value label format string (e.g. "{:.1f}%" for percentages).
    Data labels are centered inside bars (bold, contrast-aware); y-axis hidden.
    """
    sources   = sources or {}
    bar_color = color or _DEEP_SPACE
    colors    = ([BULLISH_COLOR if v >= 0 else BEARISH_COLOR for v in values]
                 if color_by_value else [bar_color] * len(values))
    text_colors = [_label_color(c) for c in colors]

    fig = go.Figure(go.Bar(
        x=list(categories), y=list(values), marker_color=colors,
        text=[fmt.format(v) for v in values], textposition="inside",
        insidetextanchor="middle", constraintext="none",
        textfont=dict(color=text_colors, size=13, family=FONT_FAMILY),
        hovertemplate="%{x}<br>%{y}<extra></extra>",
    ))
    fig.add_hline(y=0, line_width=1, line_color=_CHARCOAL)
    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note)

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="bar", title=title,
            categories=list(categories), series={"values": list(values)},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def horizontal_bar_chart(
    categories:     Sequence[str],
    values:         Sequence[float],
    title:          str,
    xlabel:         str = "",
    sources:        Optional[Dict] = None,
    registry:       Optional[ChartRegistry] = None,
    chart_id:       str = "CHART-1",
    color:          Optional[str] = None,
    color_by_value: bool = False,
    fmt:            str = "{:.1f}",
    output_path:    Optional[str] = None,
    figsize:        Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note:    str = "",
) -> io.BytesIO:
    """Horizontal bar chart — rankings, peer comparisons. First category
    plots at the bottom, matching the prior matplotlib default ordering."""
    sources = sources or {}
    colors  = ([BULLISH_COLOR if v >= 0 else BEARISH_COLOR for v in values]
               if color_by_value else [color or _STEEL_BLUE] * len(values))
    text_colors = [_label_color(c) for c in colors]

    fig = go.Figure(go.Bar(
        x=list(values), y=list(categories), orientation="h", marker_color=colors,
        text=[fmt.format(v) for v in values], textposition="inside",
        insidetextanchor="middle", constraintext="none",
        textfont=dict(color=text_colors, size=13, family=FONT_FAMILY),
        hovertemplate="%{y}<br>%{x}<extra></extra>",
    ))
    fig.update_yaxes(showticklabels=True)
    fig.add_vline(x=0, line_width=1, line_color=_CHARCOAL)
    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    yaxis_visible=True)

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="horizontal_bar", title=title,
            categories=list(categories), series={"values": list(values)},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def line_chart(
    categories:       Sequence[str],
    series:           Dict[str, Sequence[float]],
    title:            str,
    ylabel:           str = "",
    sources:          Optional[Dict] = None,
    registry:         Optional[ChartRegistry] = None,
    chart_id:         str = "CHART-1",
    markers:          bool = True,
    show_data_labels: bool = True,
    output_path:      Optional[str] = None,
    figsize:          Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note:      str = "",
) -> io.BytesIO:
    """
    Line chart — one or more named series.

    series: {"Series Name": [v1, v2, ...], ...}
    show_data_labels: True → annotate each marker; labels thin out automatically
    when > 12 points (shows every Nth to avoid overlap).
    """
    sources = sources or {}
    n_cats  = len(categories)
    label_step = max(1, math.ceil(n_cats / 12))

    fig = go.Figure()
    for i, (name, vals) in enumerate(series.items()):
        color = CHART_PALETTE[i % len(CHART_PALETTE)]
        vals_list = list(vals)
        fig.add_trace(go.Scatter(
            x=list(categories), y=vals_list, mode="lines+markers" if markers else "lines",
            name=name, line=dict(width=2.8, color=color), marker=dict(size=6.5, color=color),
            hovertemplate=f"{name}<br>%{{x}}<br>%{{y}}<extra></extra>",
        ))
        if show_data_labels:
            for xi, val in enumerate(vals_list):
                if xi % label_step == 0 or xi == len(vals_list) - 1:
                    fig.add_annotation(
                        x=categories[xi], y=val, text=f"{val:,.1f}",
                        showarrow=False, yshift=14,
                        font=dict(size=11, color=color, family=FONT_FAMILY),
                    )
    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    show_legend=len(series) > 1)

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="line", title=title,
            categories=list(categories),
            series={k: list(v) for k, v in series.items()},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def price_history_events_chart(
    dates:            Sequence[str],
    prices:           Sequence[float],
    events:           List[Dict],
    title:            str,
    ylabel:           str = "Price ($)",
    sources:          Optional[Dict] = None,
    registry:         Optional[ChartRegistry] = None,
    chart_id:         str = "CHART-1",
    output_path:      Optional[str] = None,
    figsize:          Tuple[float, float] = (9.5, 4.3),
    source_note:      str = "",
) -> io.BytesIO:
    """
    Price history line chart with dated event/catalyst markers — built for
    the investment-thesis-monitor's "what happened and when" chart (2026-07-16).

    Args:
        dates:  ascending 'YYYY-MM-DD' strings, one per trading day.
        prices: matching close prices.
        events: [{"date": "YYYY-MM-DD", "label": "short catalyst text",
                  "kind": "confirming"|"weakening"|"neutral"}, ...]
                Each event is matched to its nearest available trading day
                (handles weekends/holidays and dates slightly off-calendar)
                and drawn as a colored vertical dashed line + marker dot on
                the price line, with a short rotated label along the top.
                kind controls color using the same semantics as this
                workspace's Recommendation coloring elsewhere: confirming =
                bullish/green, weakening = bearish/red, neutral = steel blue.

    Deliberately does NOT fetch price data itself — pass in whatever window
    (e.g. trailing 6-12 months) the caller has already pulled from
    `02. Inputs/A. Bars/18. 1-Day Bars/{ticker}.csv`, consistent with every
    other chart function in this module taking plain data, not doing I/O.
    """
    sources = sources or {}
    n = len(dates)
    x = list(range(n))
    kind_color = {"confirming": BULLISH_COLOR, "weakening": BEARISH_COLOR, "neutral": NEUTRAL_COLOR}

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=x, y=list(prices), mode="lines", name="Price",
        line=dict(width=2, color=_DEEP_SPACE),
        fill="tozeroy", fillcolor="rgba(5,28,44,0.05)",
        hovertemplate="%{y}<extra></extra>",
    ))

    price_span = (max(prices) - min(prices)) if prices else 1
    top = (max(prices) + price_span * 0.32) if prices else 1

    # Stagger label height in cycling levels; force an extra level whenever
    # two consecutive events (chronological) land within a few trading days
    # of each other so clustered-week events don't overlap at the base —
    # same declutter rule as the prior matplotlib version.
    resolved = [(i, _nearest_date_index(dates, ev.get("date", "")), ev) for i, ev in enumerate(events)]
    resolved = [(i, idx, ev) for i, idx, ev in resolved if idx is not None]
    resolved.sort(key=lambda t: t[1])

    level = 0
    prev_idx = None
    close_gap = max(2, n // 20)
    for i, idx, ev in resolved:
        if prev_idx is not None and (idx - prev_idx) < close_gap:
            level = (level + 1) % 4
        else:
            level = 0
        prev_idx = idx

        color = kind_color.get(ev.get("kind", "neutral"), NEUTRAL_COLOR)
        fig.add_vline(x=idx, line_width=1, line_dash="dash", line_color=color, opacity=0.7)
        fig.add_trace(go.Scatter(
            x=[idx], y=[prices[idx]], mode="markers", showlegend=False,
            marker=dict(size=8, color=color, line=dict(width=1, color=_WHITE)),
            hoverinfo="skip",
        ))
        stagger = level * 0.16 * price_span
        fig.add_annotation(
            x=idx, y=top - stagger, text=ev.get("label", ""),
            textangle=-55, showarrow=False, xanchor="left", yanchor="bottom",
            font=dict(size=10, color=color, family=FONT_FAMILY),
        )

    n_ticks = min(8, n) if n else 0
    tickvals, ticktext = [], []
    if n_ticks:
        tick_idx = sorted(set(round(i * (n - 1) / max(1, n_ticks - 1)) for i in range(n_ticks)))
        tickvals = tick_idx
        ticktext = [dates[i] for i in tick_idx]

    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    yaxis_visible=True, ylabel=ylabel, xaxis_tickangle=-30)
    fig.update_xaxes(tickmode="array", tickvals=tickvals, ticktext=ticktext)
    fig.update_yaxes(range=[0, top + price_span * 0.05])

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="price_history_events", title=title,
            categories=list(dates), series={"price": list(prices)},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def clustered_bar_chart(
    categories:  Sequence[str],
    series:      Dict[str, Sequence[float]],
    title:       str,
    ylabel:      str = "",
    sources:     Optional[Dict] = None,
    registry:    Optional[ChartRegistry] = None,
    chart_id:    str = "CHART-1",
    fmt:         str = "{:.1f}",
    output_path: Optional[str] = None,
    figsize:     Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note: str = "",
) -> io.BytesIO:
    """Multi-series clustered vertical bar chart."""
    sources = sources or {}
    fig = go.Figure()
    for i, (name, vals) in enumerate(series.items()):
        color = CHART_PALETTE[i % len(CHART_PALETTE)]
        fig.add_trace(go.Bar(
            x=list(categories), y=list(vals), name=name, marker_color=color,
            text=[fmt.format(v) for v in vals], textposition="outside",
            textfont=dict(size=10.5, color=_CHARCOAL, family=FONT_FAMILY),
            hovertemplate=f"{name}<br>%{{x}}<br>%{{y}}<extra></extra>",
        ))
    fig.update_layout(barmode="group")
    if any(v < 0 for vals in series.values() for v in vals):
        fig.add_hline(y=0, line_width=1, line_color=_CHARCOAL)
    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    show_legend=True)

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="clustered_bar", title=title,
            categories=list(categories),
            series={k: list(v) for k, v in series.items()},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def stacked_bar_chart(
    categories:   Sequence[str],
    series:       Dict[str, Sequence[float]],
    title:        str,
    ylabel:       str = "",
    show_total:   bool = True,
    fmt:          str = "{:.1f}",
    sources:      Optional[Dict] = None,
    registry:     Optional[ChartRegistry] = None,
    chart_id:     str = "CHART-1",
    output_path:  Optional[str] = None,
    figsize:      Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note:  str = "",
) -> io.BytesIO:
    """
    Stacked vertical bar chart — composition over time / across categories
    ("what makes up the whole, and how does the mix shift?").

    series: {"Segment": [v per category], ...} — stacked bottom-to-top in order.
    Segment labels are centered inside each block (hidden when too thin);
    show_total=True prints the column total above each bar.
    """
    sources = sources or {}
    names  = list(series.keys())
    data   = [list(v) for v in series.values()]
    n_cats = len(categories)
    totals = [sum(data[s][c] for s in range(len(names))) for c in range(n_cats)]
    span   = max(totals) if totals else 1

    fig = go.Figure()
    for si, name in enumerate(names):
        color = CHART_PALETTE[si % len(CHART_PALETTE)]
        vals  = data[si]
        text  = [fmt.format(v) if v >= span * 0.06 else "" for v in vals]
        fig.add_trace(go.Bar(
            x=list(categories), y=vals, name=name, marker_color=color,
            marker_line=dict(color=_WHITE, width=1),
            text=text, textposition="inside", insidetextanchor="middle",
            textfont=dict(color=_label_color(color), size=11, family=FONT_FAMILY),
            hovertemplate=f"{name}<br>%{{x}}<br>%{{y}}<extra></extra>",
        ))
    fig.update_layout(barmode="stack")
    fig.add_hline(y=0, line_width=1, line_color=_CHARCOAL)

    if show_total:
        for ci, t in enumerate(totals):
            fig.add_annotation(
                x=categories[ci], y=t, text=fmt.format(t), yshift=12,
                showarrow=False, font=dict(size=11, color=_DEEP_SPACE, family=FONT_FAMILY),
            )

    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    show_legend=True)

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="stacked_bar", title=title,
            categories=list(categories),
            series={k: list(v) for k, v in series.items()},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def clustered_stacked_bar_chart(
    categories:   Sequence[str],
    cluster_data: Dict[str, Dict[str, Sequence[float]]],
    title:        str,
    ylabel:       str = "",
    show_total:   bool = True,
    fmt:          str = "{:.0f}",
    sources:      Optional[Dict] = None,
    registry:     Optional[ChartRegistry] = None,
    chart_id:     str = "CHART-1",
    output_path:  Optional[str] = None,
    figsize:      Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note:  str = "",
) -> io.BytesIO:
    """
    Clustered + stacked bar chart — two group dimensions at once
    (e.g. Actual vs Budget side-by-side, each split by segment).

    cluster_data: {"Cluster": {"Segment": [v per category], ...}, ...}
        Outer key  → the side-by-side cluster (short label under each bar).
        Inner keys → the stacked components (shared color + legend order).
    Uses Plotly's native multi-category x-axis (x=[categories_repeated,
    cluster_repeated]) so the cluster sub-labels and grouping are handled by
    Plotly itself, rather than the manual per-cluster x-offset bookkeeping
    the matplotlib version needed.
    """
    sources    = sources or {}
    clusters   = list(cluster_data.keys())
    components = list(next(iter(cluster_data.values())).keys())
    n_cats     = len(categories)

    all_totals = [sum(cluster_data[cl][comp][c] for comp in components)
                  for cl in clusters for c in range(n_cats)]
    span = max(all_totals) if all_totals else 1

    x_cats = []
    x_clusters = []
    for c in categories:
        for cl in clusters:
            x_cats.append(c)
            x_clusters.append(cl)

    fig = go.Figure()
    for si, comp in enumerate(components):
        color = CHART_PALETTE[si % len(CHART_PALETTE)]
        y_vals, text = [], []
        for c in categories:
            for cl in clusters:
                v = cluster_data[cl][comp][list(categories).index(c)]
                y_vals.append(v)
                text.append(fmt.format(v) if v >= span * 0.06 else "")
        fig.add_trace(go.Bar(
            x=[x_cats, x_clusters], y=y_vals, name=comp, marker_color=color,
            marker_line=dict(color=_WHITE, width=1),
            text=text, textposition="inside", insidetextanchor="middle",
            textfont=dict(color=_label_color(color), size=10, family=FONT_FAMILY),
            hovertemplate=f"{comp}<br>%{{y}}<extra></extra>",
        ))
    fig.update_layout(barmode="stack")
    fig.add_hline(y=0, line_width=1, line_color=_CHARCOAL)

    if show_total:
        totals_by_x = {}
        for xi, (c, cl) in enumerate(zip(x_cats, x_clusters)):
            totals_by_x[(c, cl)] = sum(cluster_data[cl][comp][list(categories).index(c)]
                                       for comp in components)
        for (c, cl), t in totals_by_x.items():
            fig.add_annotation(
                x=[c, cl], y=t, text=fmt.format(t), yshift=10,
                showarrow=False, font=dict(size=9.5, color=_DEEP_SPACE, family=FONT_FAMILY),
            )

    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    show_legend=True)

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="clustered_stacked_bar", title=title,
            categories=list(categories),
            series={f"{cl}|{comp}": list(cluster_data[cl][comp])
                    for cl in clusters for comp in components},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def pie_chart(
    labels:      Sequence[str],
    values:      Sequence[float],
    title:       str,
    donut:       bool = True,
    sources:     Optional[Dict] = None,
    registry:    Optional[ChartRegistry] = None,
    chart_id:    str = "CHART-1",
    output_path: Optional[str] = None,
    figsize:     Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note: str = "",
) -> io.BytesIO:
    """Pie or donut chart — composition, allocation breakdowns. Legend
    carries the category names; the % lives on the slices (never printed twice)."""
    sources = sources or {}
    colors  = [CHART_PALETTE[i % len(CHART_PALETTE)] for i in range(len(labels))]
    text_colors = [_label_color(c) for c in colors]

    fig = go.Figure(go.Pie(
        labels=list(labels), values=list(values), hole=0.55 if donut else 0.0,
        marker=dict(colors=colors, line=dict(color=_WHITE, width=2)),
        textinfo="percent", textfont=dict(size=12, family=FONT_FAMILY),
        hovertemplate="%{label}<br>%{percent}<extra></extra>",
    ))
    fig.update_traces(textfont_color=text_colors)
    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    show_legend=True, legend_rows=max(1, math.ceil(len(labels) / 3)))

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="donut" if donut else "pie",
            title=title, categories=list(labels),
            series={"values": list(values)}, sources=sources,
            output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def area_chart(
    categories:  Sequence[str],
    series:      Dict[str, Sequence[float]],
    title:       str,
    ylabel:      str = "",
    stacked:     bool = False,
    sources:     Optional[Dict] = None,
    registry:    Optional[ChartRegistry] = None,
    chart_id:    str = "CHART-1",
    output_path: Optional[str] = None,
    figsize:     Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note: str = "",
) -> io.BytesIO:
    """Filled or stacked area chart — cumulative growth, portfolio attribution."""
    sources = sources or {}
    fig = go.Figure()
    for i, (name, vals) in enumerate(series.items()):
        color = CHART_PALETTE[i % len(CHART_PALETTE)]
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        fig.add_trace(go.Scatter(
            x=list(categories), y=list(vals), name=name, mode="lines",
            line=dict(width=2.5, color=color),
            stackgroup="one" if stacked else None,
            fill="tonexty" if stacked else "tozeroy",
            fillcolor=f"rgba({r},{g},{b},{0.75 if stacked else 0.22})",
            hovertemplate=f"{name}<br>%{{x}}<br>%{{y}}<extra></extra>",
        ))
    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    show_legend=True)

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="area",
            title=title, categories=list(categories),
            series={k: list(v) for k, v in series.items()},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def waterfall_chart(
    categories:    Sequence[str],
    values:        Sequence[float],
    title:         str,
    ylabel:        str = "",
    total_indices: Optional[Sequence[int]] = None,
    sources:       Optional[Dict] = None,
    registry:      Optional[ChartRegistry] = None,
    chart_id:      str = "CHART-1",
    fmt:           str = "{:+.1f}",
    output_path:   Optional[str] = None,
    figsize:       Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note:   str = "",
) -> io.BytesIO:
    """
    Waterfall / bridge chart for FCF walks, earnings bridges, attribution.

    total_indices: set of bar indices treated as totals (reset baseline to zero).
                   Defaults to the last bar only.
    fmt: label format string — use "{:+.1f}" for signed values, "{:.1f}" for totals.
    Uses Plotly's native go.Waterfall trace, replacing the manual running-total
    bookkeeping the matplotlib version needed. Total bars use measure="absolute"
    (not "total") — Plotly's "total" measure recomputes the bar from the
    PRECEDING relative bars and ignores the y-value passed for that row, which
    renders as a zero-height bar for a total at index 0 (no preceding bars to
    sum). "absolute" is the one that resets the baseline to the value actually
    passed in `values`, which is what a bridge chart's start/end anchors need.
    """
    sources   = sources or {}
    total_set = set(total_indices if total_indices is not None else [len(values) - 1])
    measure   = ["absolute" if i in total_set else "relative" for i in range(len(values))]
    # Totals show the unsigned level they reach ("4.0"), not the signed delta
    # fmt used for relative bars ("+2.0") — matches the matplotlib convention.
    text = [("{:.1f}".format(v) if i in total_set else fmt.format(v))
            for i, v in enumerate(values)]

    fig = go.Figure(go.Waterfall(
        x=list(categories), y=list(values), measure=measure,
        text=text, textposition="inside",
        textfont=dict(size=12, color=_WHITE, family=FONT_FAMILY),
        increasing=dict(marker=dict(color=BULLISH_COLOR)),
        decreasing=dict(marker=dict(color=BEARISH_COLOR)),
        totals=dict(marker=dict(color=_DEEP_SPACE)),
        connector=dict(line=dict(color=_CHARCOAL, width=0.75, dash="dot")),
        hovertemplate="%{x}<br>%{y}<extra></extra>",
    ))
    fig.add_hline(y=0, line_width=0.6, line_color=_CHARCOAL)
    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note)

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="waterfall", title=title,
            categories=list(categories), series={"values": list(values)},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def dual_axis_chart(
    categories:   Sequence[str],
    left_series:  Dict[str, Sequence[float]],
    right_series: Dict[str, Sequence[float]],
    title:        str,
    left_ylabel:  str = "",
    right_ylabel: str = "",
    sources:      Optional[Dict] = None,
    registry:     Optional[ChartRegistry] = None,
    chart_id:     str = "CHART-1",
    output_path:  Optional[str] = None,
    figsize:      Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note:  str = "",
) -> io.BytesIO:
    """
    Dual Y-axis chart.

    left_series  → lines on the left Y-axis (price, rate, etc.)
    right_series → bars on the right Y-axis (volume, count, etc.)
    """
    sources = sources or {}
    fig = go.Figure()
    for i, (name, vals) in enumerate(right_series.items()):
        color = CHART_PALETTE[(i + 3) % len(CHART_PALETTE)]
        fig.add_trace(go.Bar(
            x=list(categories), y=list(vals), name=name, marker_color=color,
            opacity=0.35, yaxis="y2",
            hovertemplate=f"{name}<br>%{{x}}<br>%{{y}}<extra></extra>",
        ))
    for i, (name, vals) in enumerate(left_series.items()):
        color = CHART_PALETTE[i % len(CHART_PALETTE)]
        fig.add_trace(go.Scatter(
            x=list(categories), y=list(vals), name=name, mode="lines+markers",
            line=dict(width=2.5, color=color), marker=dict(size=6, color=color),
            hovertemplate=f"{name}<br>%{{x}}<br>%{{y}}<extra></extra>",
        ))
    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    show_legend=True, yaxis_visible=True, ylabel=left_ylabel)
    fig.update_layout(
        yaxis2=dict(title=right_ylabel, overlaying="y", side="right",
                   showgrid=False, zeroline=False, linecolor="#CCCCCC",
                   tickfont=dict(size=10.5, color=_CHARCOAL)),
    )

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="dual_axis", title=title,
            categories=list(categories),
            series={**{k: list(v) for k, v in left_series.items()},
                   **{k: list(v) for k, v in right_series.items()}},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


def scatter_chart(
    x_values:    Sequence[float],
    y_values:    Sequence[float],
    labels:      Optional[Sequence[str]] = None,
    title:       str = "",
    xlabel:      str = "",
    ylabel:      str = "",
    sources:     Optional[Dict] = None,
    registry:    Optional[ChartRegistry] = None,
    chart_id:    str = "CHART-1",
    trendline:   bool = False,
    output_path: Optional[str] = None,
    figsize:     Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note: str = "",
) -> io.BytesIO:
    """Scatter plot — correlation analysis, valuation bubble maps."""
    sources = sources or {}
    fig = go.Figure(go.Scatter(
        x=list(x_values), y=list(y_values),
        mode="markers+text" if labels else "markers", showlegend=False,
        text=list(labels) if labels else None, textposition="top center",
        textfont=dict(size=10, color=_CHARCOAL, family=FONT_FAMILY),
        marker=dict(size=11, color=_DEEP_SPACE, opacity=0.85),
        hovertemplate="%{x}, %{y}<extra></extra>",
    ))
    if trendline and len(x_values) > 2:
        import numpy as np
        m, b = np.polyfit(x_values, y_values, 1)
        xs = sorted(x_values)
        fig.add_trace(go.Scatter(
            x=xs, y=[m * xi + b for xi in xs], mode="lines",
            line=dict(color=_FLAG_RED, width=1.5, dash="dash"),
            name=f"Trend: y = {m:.2f}x + {b:.2f}",
        ))
    fig = _finalize(fig, figsize=figsize, title=title, source_note=source_note,
                    show_legend=trendline, yaxis_visible=True, ylabel=ylabel)
    fig.update_xaxes(title=xlabel)

    if registry is not None:
        registry.register(ChartEntry(
            chart_id=chart_id, chart_type="scatter", title=title,
            categories=list(labels or [str(x) for x in x_values]),
            series={"x": list(x_values), "y": list(y_values)},
            sources=sources, output_path=output_path,
        ))
    return _finalise(fig, output_path, figsize)


# ── Auto-Select ───────────────────────────────────────────────────────────────

def auto_chart(
    categories:  Sequence[str],
    series:      Dict[str, Sequence[float]],
    title:       str,
    sources:     Optional[Dict] = None,
    registry:    Optional[ChartRegistry] = None,
    chart_id:    str = "CHART-1",
    output_path: Optional[str] = None,
    figsize:     Tuple[float, float] = (_DEFAULT_W, _DEFAULT_H),
    source_note: str = "",
) -> io.BytesIO:
    """
    Auto-selects the most appropriate chart type from data shape and context.

    Decision rules (in priority order):
      1. 1 series, name contains allocation/weight/breakdown/share + values ~100 → donut
      2. Categories contain time indicators (Q1/Q2/Jan/Feb/20XX) → line_chart
      3. 1 series, all positive, ≤ 8 cats → bar_chart
      4. 1 series, has negatives → bar_chart(color_by_value=True)
      5. 1 series, ≥ 9 cats → line_chart
      6. 2+ series, time categories → line_chart
      7. 2+ series, non-time categories → clustered_bar_chart
    """
    sources    = sources or {}
    first_name = list(series.keys())[0].lower()
    first_vals = list(list(series.values())[0])

    # Composition heuristic
    if (len(series) == 1 and 90 <= sum(first_vals) <= 110 and
            any(kw in first_name for kw in
                ("alloc", "weight", "share", "breakdown", "composition", "mix"))):
        return pie_chart(categories, first_vals, title, donut=True,
                         sources=sources, registry=registry, chart_id=chart_id,
                         output_path=output_path, figsize=figsize,
                         source_note=source_note)

    # Time-series heuristic
    time_kws = ("q1", "q2", "q3", "q4", "jan", "feb", "mar", "apr", "may",
                "jun", "jul", "aug", "sep", "oct", "nov", "dec",
                "20", "19", "18", "fy", "cy", "h1", "h2")
    is_time = any(any(kw in c.lower() for kw in time_kws) for c in categories)

    if len(series) == 1:
        if len(categories) >= 9 or is_time:
            return line_chart(categories, series, title, sources=sources,
                              registry=registry, chart_id=chart_id,
                              output_path=output_path, figsize=figsize,
                              source_note=source_note)
        has_neg = any(v < 0 for v in first_vals)
        return bar_chart(categories, first_vals, title,
                         color_by_value=has_neg, sources=sources,
                         registry=registry, chart_id=chart_id,
                         output_path=output_path, figsize=figsize,
                         source_note=source_note)

    if is_time:
        return line_chart(categories, series, title, sources=sources,
                          registry=registry, chart_id=chart_id,
                          output_path=output_path, figsize=figsize,
                          source_note=source_note)
    return clustered_bar_chart(categories, series, title, sources=sources,
                               registry=registry, chart_id=chart_id,
                               output_path=output_path, figsize=figsize,
                               source_note=source_note)
