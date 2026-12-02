"""
chart_viz_plotly.py
Dark-themed, interactive Plotly chart library for HTML/dashboard output —
the Plotly counterpart to chart_viz_utils.py (matplotlib, for PDF/PPTX).

Use this module instead of chart_viz_utils.py whenever the deliverable is an
HTML page a person will open in a browser (dashboards, standalone HTML
reports) rather than a printed PDF/PPTX — see viz_orchestrator.md's
"Interactive HTML / Dashboard Output" section for the full decision rule.

Every figure returned is a plain plotly.graph_objects.Figure; call
to_html_div() to get the embeddable <div> string. Load the JS library once in
the page <head> and pass include_plotlyjs=False everywhere else so a page
with many charts doesn't re-download the library per chart.

Two ways to load that library in <head> — pick ONE per page, never both:
  - PLOTLY_JS_CDN: a <script src="https://cdn.plot.ly/..."> tag. Smallest
    page, but the browser/webview must actually fetch that URL at view-time.
  - get_plotly_js_inline(): the library's source embedded directly as a
    <script>...</script> tag (~1.3MB, read from vendor/plotly-cartesian-*.min.js)
    — zero network dependency at view-time. Use this for any file that must
    render in a sandboxed/offline viewer (2026-07-15 fix: OneDrive's mobile
    in-app HTML preview blocks the cdn.plot.ly request PLOTLY_JS_CDN depends
    on, so every chart tile rendered empty — labels/values/borders showed
    since those are plain HTML, but no chart canvas and no interactivity).
    The vendored bundle is Plotly.js's "cartesian" build — covers every trace
    type this module emits (Scatter, Bar, Heatmap) plus frames/sliders, at
    roughly a third the size of the full bundle. If a future chart needs a
    trace type outside 2D cartesian (3D, geo, mapbox), re-vendor from
    https://cdn.plot.ly/plotly-<flavor>-<version>.min.js and update
    _PLOTLY_JS_PATH below.

Palette provenance (2026-07-11): the categorical and status colors below were
derived from the meridian brand theme's hues (brand_themes.py), then
re-validated specifically against the DARK_BG dark surface using the dataviz
skill's six-checks validator (lightness band 0.48-0.67, chroma floor, CVD
separation, contrast) — the light-mode brand palette does NOT pass as-is on a
dark surface (several hues came in too pale), so this is its own validated
dark-mode instance, not an automatic light->dark flip. Re-run the validator
before changing any of these hex values:
    python3 <dataviz skill dir>/scripts/validate_palette.py \
        "#4C8DFF,#1C96B0,#B87A22,#8B6FE0" --mode dark --surface "#051C2C"
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Sequence

import plotly.graph_objects as go
from plotly.subplots import make_subplots

# ── Dark surface + text (matches meridian's "Midnight" primary_dark) ─────────
DARK_BG      = "#051C2C"   # chart/page surface
DARK_CARD_BG = "#0B2536"   # slightly lighter card background
DARK_FONT    = "#E8F0F7"   # primary text on dark surface (theme's "Mist")
DARK_MUTED   = "#8FA6B8"   # secondary text, axis labels
DARK_GRID    = "rgba(255,255,255,0.07)"
DARK_LINE    = "rgba(255,255,255,0.18)"

# ── Validated categorical palette (dark mode, 4 slots — see docstring) ──────
CATEGORICAL = ["#4C8DFF", "#1C96B0", "#B87A22", "#8B6FE0"]

# ── Status colors (validated dark mode) ──────────────────────────────────────
BULLISH = "#1FAE7A"
BEARISH = "#E0554A"
NEUTRAL = DARK_MUTED

# ── Diverging colorscale for correlation/variance matrices — cool/warm poles
# around a neutral gray midpoint, never a hue at the midpoint. ───────────────
DIVERGING_SCALE = [[0.0, "#4C8DFF"], [0.5, "#3A4552"], [1.0, "#E0554A"]]

FONT_FAMILY = "Arial, Helvetica, sans-serif"

PLOTLY_JS_CDN = '<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>'

_PLOTLY_JS_PATH = Path(__file__).parent / "vendor" / "plotly-cartesian-2.35.2.min.js"
_plotly_js_inline_cache: Optional[str] = None


def get_plotly_js_inline() -> str:
    """Self-contained <script> tag with Plotly.js embedded inline — see the
    module docstring for why this exists instead of PLOTLY_JS_CDN. Cached
    in-process since a dashboard build calls this once but the string is ~1.3MB."""
    global _plotly_js_inline_cache
    if _plotly_js_inline_cache is None:
        js = _PLOTLY_JS_PATH.read_text(encoding="utf-8")
        _plotly_js_inline_cache = f"<script>{js}</script>"
    return _plotly_js_inline_cache


_BASE_CONFIG = {"displaylogo": False, "displayModeBar": "hover", "responsive": True}


# Plotly does NOT auto-flow a title and a legend around each other — both are
# independently positioned, so with too little top margin they render on top
# of each other (or the title clips into the plot). These two constants are
# the single source of truth for avoiding that: TITLE_MARGIN reserves enough
# top space for the title text alone; when a title AND a legend are both
# present, the legend moves BELOW the plot (LEGEND_BELOW_MARGIN) instead of
# sharing the cramped top band with the title. Every chart function must pass
# has_title=bool(title) into _finalize — passing the wrong value here is the
# #1 cause of a title overlapping the plot or the legend.
TITLE_MARGIN = 44
LEGEND_ABOVE_MARGIN = 30    # legend above plot, no title to collide with
LEGEND_BELOW_MARGIN = 72    # legend below plot, room for x-axis + legend row


def _finalize(fig: go.Figure, *, height: int, show_legend: bool, ylabel: str = "",
              hovermode: str = "x unified", show_xgrid: bool = False,
              show_ygrid: bool = True, margin: Optional[dict] = None,
              has_title: bool = False, yaxis_range: Optional[Sequence[float]] = None,
              xaxis_range: Optional[Sequence[float]] = None,
              yaxis_reversed: bool = False) -> go.Figure:
    """Apply the shared dark theme — call at the end of every chart function.
    has_title MUST reflect whether the caller set fig.layout.title (pass
    has_title=bool(title)) so the top margin and legend placement are sized
    to actually fit it — see the module-level comment above.

    yaxis_range: pass an explicit [lo, hi] whenever the visible content isn't
    fully captured by the traces Plotly autoranges from — shapes (add_hline
    reference bands) and animation frames beyond the initial one are NOT
    included in autorange, so a chart that draws sigma bands via add_hline or
    steps through frames with a wider range than the first one WILL clip
    without this. Confirmed missing here caused real clipping on the Treasury
    slider and every sigma-band chart (2026-07-14 user report)."""
    legend_below = show_legend and has_title
    if margin is None:
        top = TITLE_MARGIN if has_title else (LEGEND_ABOVE_MARGIN if show_legend else 12)
        bottom = LEGEND_BELOW_MARGIN if legend_below else 36
        margin = dict(l=44, r=16, t=top, b=bottom)
    legend = (dict(orientation="h", yanchor="top", y=-0.22, xanchor="left", x=0,
                   bgcolor="rgba(0,0,0,0)")
              if legend_below else
              dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
                   bgcolor="rgba(0,0,0,0)"))
    yaxis = dict(showgrid=show_ygrid, gridcolor=DARK_GRID, color=DARK_MUTED,
                linecolor=DARK_LINE, zeroline=False, title=ylabel)
    if yaxis_range is not None:
        yaxis["range"] = list(yaxis_range)
        yaxis["autorange"] = False
    elif yaxis_reversed:
        yaxis["autorange"] = "reversed"
    xaxis = dict(showgrid=show_xgrid, gridcolor=DARK_GRID, color=DARK_MUTED,
                linecolor=DARK_LINE, zeroline=False)
    if xaxis_range is not None:
        xaxis["range"] = list(xaxis_range)
        xaxis["autorange"] = False
    fig.update_layout(
        # template=None (NOT "plotly_dark") is deliberate and load-bearing for
        # file size: Python's plotly resolves a named template into its FULL
        # expanded object (every unused trace-type default — barpolar, mesh3d,
        # scatter3d, ...) and embeds that whole thing in EVERY chart's JSON —
        # measured at ~7.5KB of pure waste on a 3-point sparkline (88% of its
        # total output). We already set every visual property this workspace's
        # charts actually use explicitly below (backgrounds, font, colorway,
        # axis styling, hoverlabel) — template=None asks Plotly not to also
        # attach its own default (which is otherwise auto-attached even when
        # this line is omitted entirely, it just becomes the undesired
        # non-dark "plotly" default instead of "plotly_dark"). Removing this
        # cut the 2026-07-14 commodities-heavy dashboard from ~17.7MB to
        # target <5MB with no visual difference (verified via kaleido renders
        # across every chart type). Do not re-add a template= string here.
        template=None,
        paper_bgcolor=DARK_BG,
        plot_bgcolor=DARK_BG,
        font=dict(family=FONT_FAMILY, color=DARK_FONT, size=11),
        colorway=CATEGORICAL,
        height=height,
        showlegend=show_legend,
        legend=legend,
        hovermode=hovermode,
        margin=margin,
        hoverlabel=dict(bgcolor=DARK_CARD_BG, bordercolor=DARK_LINE,
                        font=dict(color=DARK_FONT, family=FONT_FAMILY, size=11)),
        xaxis=xaxis,
        yaxis=yaxis,
    )
    # title.x defaults to 0.5 (centered) once template=None removes the
    # "plotly_dark" template's x=0.05 (near-left) default — set explicitly
    # via the flattened kwarg so it merges into the existing title dict
    # instead of risking clobbering title.text with a fresh dict.
    fig.update_layout(title_x=0.02, title_xanchor="left")
    return fig


def _padded_range(lo: float, hi: float, pad_frac: float = 0.06) -> list:
    if hi <= lo:
        return [lo - 1, lo + 1]
    pad = (hi - lo) * pad_frac
    return [lo - pad, hi + pad]


def _hex_to_rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def _round_seq(values, decimals: int = 4) -> list:
    """Round a sequence of floats before it goes into a trace's y-array.
    yfinance/pandas float32->float64 conversion routinely produces noise like
    297.6000061035156 for what is really 297.6 — 3-4x the JSON bytes of the
    rounded value for zero visual or analytical benefit at these magnitudes.
    Confirmed as a major (not cosmetic) contributor to dashboard file size
    2026-07-14. None/NaN pass through as None (a real gap, not a value)."""
    out = []
    for v in values:
        if v is None or v != v:
            out.append(None)
        else:
            out.append(round(float(v), decimals))
    return out


def to_html_div(fig: go.Figure, div_id: Optional[str] = None) -> str:
    """Embeddable <div> for a figure — assumes PLOTLY_JS_CDN is already loaded
    once in the page <head> (include_plotlyjs=False)."""
    return fig.to_html(full_html=False, include_plotlyjs=False, config=_BASE_CONFIG,
                       div_id=div_id)


# ── Chart functions ───────────────────────────────────────────────────────────

def sparkline(dates: Sequence, values: Sequence[float], name: str, *,
              color: Optional[str] = None, height: int = 150) -> go.Figure:
    """Minimal single-series trend line for a KPI tile — thin line, filled area,
    no axis titles, hover shows date + value. `color` defaults to CATEGORICAL[0]
    but pass BULLISH/BEARISH/NEUTRAL to color by the metric's own trend."""
    c = color or CATEGORICAL[0]
    fig = go.Figure(go.Scatter(
        x=list(dates), y=_round_seq(values), mode="lines", name=name,
        line=dict(width=2, color=c), fill="tozeroy", fillcolor=_hex_to_rgba(c, 0.13),
        hovertemplate="%{x|%b %d, %Y}<br>%{y:,.2f}<extra></extra>",
    ))
    fig = _finalize(fig, height=height, show_legend=False, show_ygrid=False,
                    margin=dict(l=4, r=4, t=4, b=20))
    fig.update_yaxes(showticklabels=False)
    fig.update_xaxes(showticklabels=True, tickfont=dict(size=9))
    return fig


def line_chart(categories: Sequence, series: Dict[str, Sequence[float]], *,
               title: str = "", ylabel: str = "", height: int = 380,
               markers: bool = False) -> go.Figure:
    """Multi-series line chart — one or more named series, legend shown when
    len(series) > 1 (single series is titled, so no legend box needed)."""
    fig = go.Figure()
    for i, (name, vals) in enumerate(series.items()):
        color = CATEGORICAL[i % len(CATEGORICAL)]
        fig.add_trace(go.Scatter(
            x=list(categories), y=_round_seq(vals), mode="lines+markers" if markers else "lines",
            name=name, line=dict(width=2.5, color=color),
            marker=dict(size=5, color=color),
            hovertemplate=f"{name}<br>%{{x}}<br>%{{y:,.2f}}<extra></extra>",
        ))
    fig.update_layout(title=dict(text=title, font=dict(size=14, color=DARK_FONT)) if title else None)
    return _finalize(fig, height=height, show_legend=len(series) > 1, ylabel=ylabel,
                     has_title=bool(title))


def bar_chart(categories: Sequence[str], values: Sequence[float], *, title: str = "",
              ylabel: str = "", color_by_value: bool = False, height: int = 380,
              fmt: str = "{:.2f}") -> go.Figure:
    """Single-series bar chart. color_by_value=True → BULLISH for positive
    values, BEARISH for negative (contribution/attribution charts)."""
    colors = ([BULLISH if v >= 0 else BEARISH for v in values]
              if color_by_value else [CATEGORICAL[0]] * len(values))
    fig = go.Figure(go.Bar(
        x=list(categories), y=_round_seq(values), marker_color=colors,
        text=[fmt.format(v) for v in values], textposition="outside",
        textfont=dict(color=DARK_FONT, size=11),
        hovertemplate="%{x}<br>%{y:,.2f}<extra></extra>",
    ))
    fig.update_layout(title=dict(text=title, font=dict(size=14, color=DARK_FONT)) if title else None)
    fig = _finalize(fig, height=height, show_legend=False, ylabel=ylabel, show_ygrid=False,
                    has_title=bool(title))
    fig.add_hline(y=0, line_width=1, line_color=DARK_LINE)
    return fig


def dual_axis_line_chart(categories: Sequence, primary_name: str, primary_values: Sequence[float],
                         secondary_name: str, secondary_values: Sequence[float], *,
                         title: str = "", primary_ylabel: str = "", secondary_ylabel: str = "",
                         height: int = 380) -> go.Figure:
    """Two differently-scaled series on primary/secondary y-axes sharing one x-axis
    — for relationship charts (a ratio vs. an index, an index vs. its own vol-of-vol)
    where indexing both to 100 would flatten the very divergence being watched."""
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Scatter(
        x=list(categories), y=_round_seq(primary_values), mode="lines", name=primary_name,
        line=dict(width=2.5, color=CATEGORICAL[0]),
        hovertemplate=f"{primary_name}<br>%{{x}}<br>%{{y:,.3f}}<extra></extra>",
    ), secondary_y=False)
    fig.add_trace(go.Scatter(
        x=list(categories), y=_round_seq(secondary_values), mode="lines", name=secondary_name,
        line=dict(width=2.5, color=CATEGORICAL[1]),
        hovertemplate=f"{secondary_name}<br>%{{x}}<br>%{{y:,.2f}}<extra></extra>",
    ), secondary_y=True)
    fig.update_layout(title=dict(text=title, font=dict(size=14, color=DARK_FONT)) if title else None)
    fig = _finalize(fig, height=height, show_legend=True, has_title=bool(title))
    fig.update_yaxes(title_text=primary_ylabel, secondary_y=False, showgrid=True,
                     gridcolor=DARK_GRID, color=DARK_MUTED, linecolor=DARK_LINE, zeroline=False)
    fig.update_yaxes(title_text=secondary_ylabel, secondary_y=True, showgrid=False,
                     color=DARK_MUTED, linecolor=DARK_LINE, zeroline=False)
    return fig


def line_chart_with_bands(dates: Sequence, values: Sequence[float], name: str, *,
                          mean: float, std: float, title: str = "", ylabel: str = "",
                          height: int = 420) -> go.Figure:
    """Series line plus FLAT mean and +/-1/2/3 std-dev horizontal reference
    bands (single mean/std for the whole window — use
    line_chart_with_rolling_bands for a Bollinger-style rolling version) — for
    spread/ratio series where the trading question is "how many sigma from
    normal is this today, against one static baseline." mean/std are passed in
    (computed by the caller over whatever history window is meant to define
    "normal") rather than derived from `values`, so callers can plot a
    trailing window against full-history stats. The band lines are drawn as
    add_hline SHAPES, not traces, so the y-axis range is set explicitly to
    cover both the data and the full mean+/-3sigma band — Plotly's autorange
    does not include shapes, which clipped the +/-3sigma lines before this fix."""
    fig = go.Figure(go.Scatter(
        x=list(dates), y=_round_seq(values), mode="lines", name=name,
        line=dict(width=2, color=CATEGORICAL[0]),
        hovertemplate=f"{name}<br>%{{x|%b %d, %Y}}<br>%{{y:,.3f}}<extra></extra>",
    ))
    for k, label in [(-3, "-3σ"), (-2, "-2σ"), (-1, "-1σ"), (0, "Mean"), (1, "+1σ"), (2, "+2σ"), (3, "+3σ")]:
        y = mean + k * std
        dash = "solid" if k == 0 else ("dash" if abs(k) == 1 else "dot")
        color = DARK_MUTED if k == 0 else _hex_to_rgba(BEARISH if k < 0 else BULLISH, 0.6)
        fig.add_hline(y=y, line_width=1, line_dash=dash, line_color=color,
                      annotation_text=f"{label} ({y:,.2f})", annotation_position="right",
                      annotation_font=dict(size=9, color=DARK_MUTED))
    fig.update_layout(title=dict(text=title, font=dict(size=14, color=DARK_FONT)) if title else None)
    finite_vals = [v for v in values if v == v]
    lo = min(min(finite_vals), mean - 3 * std) if finite_vals else mean - 3 * std
    hi = max(max(finite_vals), mean + 3 * std) if finite_vals else mean + 3 * std
    return _finalize(fig, height=height, show_legend=False, ylabel=ylabel, has_title=bool(title),
                     margin=dict(l=44, r=70, t=TITLE_MARGIN if title else 12, b=36),
                     yaxis_range=_padded_range(lo, hi))


def line_chart_with_rolling_bands(dates: Sequence, values: Sequence[float], name: str, *,
                                  window: int = 50, title: str = "", ylabel: str = "",
                                  height: int = 420) -> go.Figure:
    """Bollinger-style bands: rolling mean and +/-1/2/3 rolling std-dev, all
    computed over a trailing `window`-period lookback and plotted as time-
    varying lines (not flat) — for a single series where "normal" itself
    drifts over time (e.g. a specific futures contract's own price regime as
    it approaches expiry). Every band is a real trace, so — unlike
    line_chart_with_bands' add_hline shapes — Plotly's default autorange
    already covers them; no explicit yaxis_range needed here."""
    import pandas as pd
    s = pd.Series(list(values), dtype=float)
    min_p = max(5, window // 5)
    roll_mean = s.rolling(window, min_periods=min_p).mean()
    roll_std = s.rolling(window, min_periods=min_p).std()

    fig = go.Figure(go.Scatter(
        x=list(dates), y=_round_seq(values), mode="lines", name=name,
        line=dict(width=2, color=CATEGORICAL[0]),
        hovertemplate=f"{name}<br>%{{x|%b %d, %Y}}<br>%{{y:,.3f}}<extra></extra>",
    ))
    for k, label in [(-3, "-3σ"), (-2, "-2σ"), (-1, "-1σ"), (0, f"{window}D Mean"),
                     (1, "+1σ"), (2, "+2σ"), (3, "+3σ")]:
        y = (roll_mean + k * roll_std)
        dash = "solid" if k == 0 else ("dash" if abs(k) == 1 else "dot")
        color = DARK_MUTED if k == 0 else _hex_to_rgba(BEARISH if k < 0 else BULLISH, 0.6)
        fig.add_trace(go.Scatter(
            x=list(dates), y=_round_seq(y.tolist()), mode="lines", name=label, showlegend=False,
            line=dict(width=1, color=color, dash=dash),
            hovertemplate=f"{label}<br>%{{x|%b %d, %Y}}<br>%{{y:,.2f}}<extra></extra>",
        ))
    fig.update_layout(title=dict(text=title, font=dict(size=14, color=DARK_FONT)) if title else None)
    return _finalize(fig, height=height, show_legend=False, ylabel=ylabel, has_title=bool(title),
                     margin=dict(l=44, r=16, t=TITLE_MARGIN if title else 12, b=36))


def stacked_area_chart(categories: Sequence, series: Dict[str, Sequence[float]], *,
                       title: str = "", ylabel: str = "", height: int = 380) -> go.Figure:
    """Stacked area chart — each series cumulatively stacked so the top edge
    is the running total (e.g. GDP growth contributions by component summing
    to headline growth each quarter). Order of `series` dict = stack order."""
    fig = go.Figure()
    for i, (name, vals) in enumerate(series.items()):
        color = CATEGORICAL[i % len(CATEGORICAL)]
        fig.add_trace(go.Scatter(
            x=list(categories), y=_round_seq(vals), mode="lines", name=name,
            stackgroup="one", line=dict(width=0.5, color=color),
            fillcolor=_hex_to_rgba(color, 0.75),
            hovertemplate=f"{name}<br>%{{x}}<br>%{{y:,.2f}}<extra></extra>",
        ))
    fig.update_layout(title=dict(text=title, font=dict(size=14, color=DARK_FONT)) if title else None)
    return _finalize(fig, height=height, show_legend=True, ylabel=ylabel, has_title=bool(title))


def line_chart_slider(dates: Sequence[str], categories: Sequence[str],
                      values_matrix: Sequence[Sequence[float]], *, title: str = "",
                      ylabel: str = "", height: int = 460,
                      dynamic_range: bool = True) -> go.Figure:
    """Historical snapshot slider — one frame per date in `dates`, each frame
    a line across `categories` (e.g. Treasury maturities) with values from the
    matching row of `values_matrix`. Defaults to showing the LAST date; drag
    the slider to see how the shape changed over time instead of one static
    snapshot. No play/animate button — this is for manual scrubbing, not
    animation.

    dynamic_range=True (default): each frame carries its OWN y-axis range,
    tightly fit to just that frame's values with generous padding — Plotly
    applies a frame's layout, not just its data, when the slider animates to
    it. This is what makes curve SHAPE (e.g. a forward curve's contango/
    backwardation slope) visible: a single day's curve typically spans a tiny
    fraction of the full multi-year price range, so a fixed axis spanning
    every frame made every individual curve look nearly flat. Set False only
    when comparing absolute LEVEL across frames matters more than each
    frame's own shape (not currently used by any caller, kept as an escape
    hatch)."""
    def _frame_range(row):
        finite = [v for v in row if v is not None and v == v]
        return _padded_range(min(finite), max(finite), pad_frac=0.18) if finite else None

    frames = []
    for i in range(len(dates)):
        row = values_matrix[i]
        frame_kwargs = {}
        if dynamic_range:
            r = _frame_range(row)
            if r is not None:
                frame_kwargs["layout"] = go.Layout(yaxis=dict(range=r, autorange=False))
        frames.append(go.Frame(
            data=[go.Scatter(
                x=list(categories), y=_round_seq(row), mode="lines+markers",
                line=dict(width=2.5, color=CATEGORICAL[0]),
                marker=dict(size=6, color=CATEGORICAL[0]),
                hovertemplate="%{x}<br>%{y:,.2f}<extra></extra>",
            )],
            name=str(dates[i]),
            **frame_kwargs,
        ))
    fig = go.Figure(data=frames[-1].data if frames else [], frames=frames)
    fig.update_layout(
        title=dict(text=f"{title} — {dates[-1]}" if title else "", font=dict(size=14, color=DARK_FONT)),
        sliders=[{
            "active": len(frames) - 1,
            "currentvalue": {"prefix": "As of: ", "font": {"color": DARK_MUTED, "size": 12}},
            "pad": {"t": 30, "b": 6},
            "len": 0.96,
            "steps": [
                {"args": [[f.name], {"frame": {"duration": 0, "redraw": True}, "mode": "immediate"}],
                 "label": f.name, "method": "animate"}
                for f in frames
            ],
            "bgcolor": DARK_CARD_BG, "activebgcolor": CATEGORICAL[0],
            "bordercolor": DARK_LINE, "font": {"color": DARK_MUTED, "size": 9},
        }],
    )
    if dynamic_range:
        # Initial static state (before any slider interaction) must match the
        # LAST frame's own range (it's the active/default one) — Plotly does
        # NOT apply frame.layout to the figure's initial render, only on
        # animate, so this has to be set explicitly or the very first view
        # (before the user touches the slider) would fall back to a plain
        # data autorange instead of the padded dynamic one every other frame gets.
        yaxis_range = _frame_range(values_matrix[-1]) if values_matrix else None
    else:
        all_vals = [v for row in values_matrix for v in row if v is not None and v == v]
        yaxis_range = _padded_range(min(all_vals), max(all_vals)) if all_vals else None
    return _finalize(fig, height=height, show_legend=False, ylabel=ylabel, has_title=bool(title),
                     margin=dict(l=44, r=16, t=TITLE_MARGIN, b=90), yaxis_range=yaxis_range)


def bar_chart_slider(dates: Sequence[str], categories: Sequence[str],
                     values_matrix: Sequence[Sequence[float]], *, title: str = "",
                     ylabel: str = "", orientation: str = "v",
                     colors: Optional[Sequence[str]] = None, height: int = 400,
                     value_range: Optional[Sequence[float]] = None,
                     value_suffix: str = "%") -> go.Figure:
    """Historical snapshot slider for a COMPOSITION bar chart (each frame's
    bars sum to ~100% of something — age cohorts, education buckets) — the
    bar-chart counterpart to line_chart_slider, same native Plotly
    frames+slider control (drag to scrub, no play/animate button), used so a
    dashboard never needs a hand-rolled HTML <input type=range> + Plotly.react
    JS pair to get this interaction.

    Unlike line_chart_slider's per-frame DYNAMIC range (built for curve shape,
    where each frame's own scale is what matters), this uses ONE FIXED range
    across every frame (value_range, or padded from [0, global max] if not
    given) — composition shares are meant to be read level-to-level across
    time (e.g. "has the 65+ share grown"), which a rescaling axis would hide.

    orientation="h": horizontal bars, `categories` on the y-axis (reversed so
    the first category reads top-to-bottom), values on x. orientation="v"
    (default): categories on x, values on y — matches bar_chart()'s layout."""
    colors = list(colors) if colors else CATEGORICAL
    bar_colors = [colors[i % len(colors)] for i in range(len(categories))]

    def _bar(row):
        text = [f"{v:.1f}{value_suffix}" if v is not None and v == v else "" for v in row]
        common = dict(
            text=text, textposition="inside", insidetextanchor="middle",
            textfont=dict(size=12, color="#FFFFFF", family=FONT_FAMILY),
            marker=dict(color=bar_colors), showlegend=False,
        )
        if orientation == "h":
            return go.Bar(x=_round_seq(row), y=list(categories), orientation="h",
                          hovertemplate="<b>%{y}</b><br>%{x:.1f}" + value_suffix + "<extra></extra>",
                          **common)
        return go.Bar(x=list(categories), y=_round_seq(row),
                      hovertemplate="<b>%{x}</b><br>%{y:.1f}" + value_suffix + "<extra></extra>",
                      **common)

    frames = [go.Frame(data=[_bar(values_matrix[i])], name=str(dates[i])) for i in range(len(dates))]
    fig = go.Figure(data=frames[-1].data if frames else [], frames=frames)
    fig.update_layout(
        title=dict(text=f"{title} — {dates[-1]}" if title else "", font=dict(size=14, color=DARK_FONT)),
        sliders=[{
            "active": len(frames) - 1,
            "currentvalue": {"prefix": "As of: ", "font": {"color": DARK_MUTED, "size": 12}},
            "pad": {"t": 30, "b": 6},
            "len": 0.96,
            "steps": [
                {"args": [[f.name], {"frame": {"duration": 0, "redraw": True}, "mode": "immediate"}],
                 "label": f.name, "method": "animate"}
                for f in frames
            ],
            "bgcolor": DARK_CARD_BG, "activebgcolor": CATEGORICAL[0],
            "bordercolor": DARK_LINE, "font": {"color": DARK_MUTED, "size": 9},
        }],
    )
    if value_range is None:
        all_vals = [v for row in values_matrix for v in row if v is not None and v == v]
        value_range = _padded_range(0, max(all_vals), pad_frac=0.1) if all_vals else None
    kwargs = dict(margin=dict(l=44, r=16, t=TITLE_MARGIN, b=90))
    if orientation == "h":
        kwargs.update(xaxis_range=value_range, yaxis_reversed=True)
    else:
        kwargs.update(yaxis_range=value_range, ylabel=ylabel)
    return _finalize(fig, height=height, show_legend=False, has_title=bool(title), **kwargs)


def heatmap(row_labels: Sequence[str], col_labels: Sequence[str],
            values: Sequence[Sequence[float]], *, title: str = "", height: int = 520,
            fmt: str = "{:.2f}") -> go.Figure:
    """Diverging matrix heatmap with in-cell value labels — correlation matrices,
    variance/surprise grids. Centered on zero via DIVERGING_SCALE."""
    z = list(values)
    text = [[fmt.format(v) for v in row] for row in z]
    fig = go.Figure(go.Heatmap(
        z=z, x=list(col_labels), y=list(row_labels), colorscale=DIVERGING_SCALE,
        zmid=0, text=text, texttemplate="%{text}",
        textfont=dict(size=10, color=DARK_FONT),
        hovertemplate="%{y} × %{x}<br>%{z:,.2f}<extra></extra>",
        colorbar=dict(outlinewidth=0, tickfont=dict(color=DARK_MUTED)),
    ))
    fig.update_layout(title=dict(text=title, font=dict(size=14, color=DARK_FONT)) if title else None)
    return _finalize(fig, height=height, show_legend=False, show_xgrid=False, show_ygrid=False,
                     has_title=bool(title),
                     margin=dict(l=80, r=16, t=TITLE_MARGIN if title else 12, b=60))


def price_events_chart(dates: Sequence[str], prices: Sequence[float], events: List[Dict], *,
                       title: str = "", ylabel: str = "Price ($)", height: int = 340) -> go.Figure:
    """Interactive counterpart to chart_viz_utils.price_history_events_chart
    (2026-07-16, matplotlib/static — built for the investment-thesis-monitor
    PDF). Same input contract so a caller builds ONE `events` list and feeds
    both renderers for the PDF vs. HTML versions of the same report
    (2026-07-18) — the point of switching to Plotly here isn't the color
    palette, it's that the event label becomes a real hover tooltip instead
    of a static rotated text annotation, and the whole chart is pan/zoomable.

    Args:
        dates:  ascending 'YYYY-MM-DD' strings, one per trading day.
        prices: matching close prices.
        events: [{"date": "YYYY-MM-DD", "label": "short catalyst text",
                  "kind": "confirming"|"weakening"|"neutral"}, ...]. Each
                event is matched to its nearest available trading day (handles
                weekends/holidays) and drawn as a colored dashed vline + a
                marker dot on the price line — kind controls color using this
                workspace's standard convention: confirming=bullish/green,
                weakening=bearish/red, neutral=steel/muted.

    Deliberately does no I/O itself, same as the matplotlib version — pass in
    whatever window (e.g. trailing 6-12 months) the caller already pulled
    from 02. Inputs/A. Bars/18. 1-Day Bars/{ticker}.csv.
    """
    import datetime as _dt

    kind_color = {"confirming": BULLISH, "weakening": BEARISH, "neutral": NEUTRAL}

    def _nearest_idx(target: str) -> int:
        t = _dt.date.fromisoformat(target)
        best_i, best_diff = 0, None
        for i, d in enumerate(dates):
            diff = abs((_dt.date.fromisoformat(d) - t).days)
            if best_diff is None or diff < best_diff:
                best_i, best_diff = i, diff
        return best_i

    prices_r = _round_seq(prices)
    valid = [v for v in prices_r if v is not None]
    yaxis_range = _padded_range(min(valid), max(valid), pad_frac=0.10) if valid else None

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=list(dates), y=prices_r, mode="lines", name="Price",
        line=dict(width=2.5, color=CATEGORICAL[0]),
        hovertemplate="%{x}<br>$%{y:,.2f}<extra></extra>",
    ))

    ev_x, ev_y, ev_color, ev_text = [], [], [], []
    for ev in events:
        idx = _nearest_idx(ev["date"])
        color = kind_color.get(ev.get("kind", "neutral"), NEUTRAL)
        fig.add_vline(x=dates[idx], line_width=1, line_dash="dash",
                      line_color=color, opacity=0.55)
        ev_x.append(dates[idx])
        ev_y.append(prices_r[idx])
        ev_color.append(color)
        ev_text.append(ev.get("label", ""))

    if ev_x:
        fig.add_trace(go.Scatter(
            x=ev_x, y=ev_y, mode="markers", name="Events",
            marker=dict(size=9, color=ev_color, line=dict(width=1, color=DARK_BG)),
            text=ev_text, hovertemplate="%{text}<br>%{x}<extra></extra>",
        ))

    fig.update_layout(title=dict(text=title, font=dict(size=14, color=DARK_FONT)) if title else None)
    # yaxis_range is explicit (not autorange) because add_vline draws a SHAPE
    # spanning the full y-range at render time — shapes are excluded from
    # Plotly's autorange calculation (same gotcha _finalize's docstring
    # already warns about for add_hline/slider frames), so without this the
    # vlines silently clip to whatever the price trace alone would autorange to.
    return _finalize(fig, height=height, show_legend=bool(ev_x), ylabel=ylabel,
                     has_title=bool(title), yaxis_range=yaxis_range)
