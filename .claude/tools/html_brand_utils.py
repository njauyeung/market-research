"""
html_brand_utils.py
Shared HTML shell for browser-opened report output — the HTML counterpart to
pdf_brand_utils.py. Built 2026-07-18 to explore an HTML alternative to the
daily screener report / investment thesis monitor PDFs (see run_screener.py's
run_screener_reports_html() and pdf_thesis_generator.py's generate_thesis_html()).

Why this exists instead of reusing the PDF engine's output: a PDF's
navigation is either an in-page drawn nav bar (custom link annotations) or
the reader's native bookmarks panel (reportlab addOutlineEntry, added
2026-07-18 — see generate_screener_report.py / pdf_thesis_generator.py). Both
are approximations of what a browser already does natively and perfectly: a
sticky `<nav>` of real `<a href="#section-id">` anchors. There is no
"navigation panel didn't work" failure mode possible in HTML the way there
was in the PDF engines before the addOutlineEntry fix.

Dark theme only (matches this workspace's established HTML/dashboard
convention — see a0_dashboard.py, chart_viz_plotly.py's DARK_* constants,
"Plotly for HTML Dashboards" preference) — deliberately NOT the brand PDF's
light theme; PDF and HTML are different mediums with different established
looks in this workspace, not a mismatch to fix.

Usage:
    from html_brand_utils import (
        render_page, render_table, render_writeup, recommendation_badge,
    )

    sections_html = "".join(
        f'<section id="{slug}">...</section>' for slug, ... in ...
    )
    html = render_page(
        doc_title="Daily Screener Report", subtitle="2026-07-18",
        nav_items=[("52W HB", "high_breakouts"), ...],
        body_html=sections_html,
    )
    Path(output_path).write_text(html, encoding="utf-8")
"""

from __future__ import annotations

import re
from html import escape as _esc
from typing import Dict, List, Optional, Sequence, Tuple

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).parent))

from chart_viz_plotly import (
    DARK_BG, DARK_CARD_BG, DARK_FONT, DARK_MUTED, DARK_LINE, DARK_GRID,
    BULLISH, BEARISH, NEUTRAL, CATEGORICAL, FONT_FAMILY,
    get_plotly_js_inline, to_html_div,
)

# ── Recommendation → color (mirrors pdf_brand_utils._RECOMMENDATION_COLORS,
# green/red/neutral convention used everywhere in this workspace) ───────────
_RECOMMENDATION_COLORS = {
    "BULLISH": BULLISH,
    "FOLLOW THE TREND": BULLISH,
    "BEARISH": BEARISH,
    "FADE THE MOVE": BEARISH,
    "WATCH & HOLD": NEUTRAL,
    "CONFIRMING": BULLISH,
    "WEAKENING": BEARISH,
    "NEUTRAL": NEUTRAL,
}


def slugify(text: str) -> str:
    """Deterministic HTML id/anchor from a section title/ticker — matches
    pdf_brand_utils.slugify_dest's slug body so the same section keys can be
    reused across the PDF and HTML renderers, minus that function's 'dest_'
    PDF-name-object prefix (an HTML id has no such restriction)."""
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")


def recommendation_badge(text: str) -> str:
    """Small colored pill for a Bullish/Bearish/Watch & Hold/etc. call —
    the HTML equivalent of the PDF's colored Recommendation line."""
    if not text:
        return ""
    color = _RECOMMENDATION_COLORS.get(text.strip().upper(), NEUTRAL)
    return (
        f'<span class="badge" style="background:{color}22;color:{color};'
        f'border:1px solid {color}66;">{_esc(text)}</span>'
    )


# ── Page CSS ──────────────────────────────────────────────────────────────────
# Modeled on a0_dashboard.py's established sticky-nav/card/table conventions
# (same DARK_* constants) so every HTML deliverable in this workspace reads
# as one system, not a one-off style.
_PAGE_CSS = f"""
* {{ box-sizing: border-box; }}
body {{
  margin: 0; font-family: {FONT_FAMILY}; background: {DARK_BG}; color: {DARK_FONT};
  line-height: 1.5;
}}
a {{ color: {CATEGORICAL[0]}; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
header.cover {{
  padding: 48px 40px 28px; border-bottom: 1px solid {DARK_LINE};
}}
header.cover h1 {{ margin: 0 0 6px; font-size: 28px; }}
header.cover .sub {{ color: {DARK_MUTED}; font-size: 14px; }}
nav.toc {{
  position: sticky; top: 0; z-index: 100; display: flex; flex-wrap: wrap;
  gap: 2px; padding: 10px 40px; background: {DARK_CARD_BG};
  border-bottom: 1px solid {DARK_LINE}; font-size: 12px; font-weight: bold;
}}
nav.toc a {{
  padding: 6px 10px; border-radius: 5px; color: {DARK_MUTED}; white-space: nowrap;
}}
nav.toc a:hover, nav.toc a.active {{ background: rgba(255,255,255,0.06); color: {DARK_FONT}; text-decoration: none; }}
main {{ padding: 8px 40px 60px; max-width: 1100px; }}
section {{ padding-top: 28px; scroll-margin-top: 52px; }}
section h2 {{
  font-size: 18px; border-bottom: 2px solid {CATEGORICAL[0]}; padding-bottom: 6px; margin-bottom: 4px;
}}
section .criteria {{ color: {DARK_MUTED}; font-size: 12.5px; font-style: italic; margin-bottom: 14px; }}
table {{ width: 100%; border-collapse: collapse; margin-bottom: 18px; font-size: 13px; }}
th {{
  background: {DARK_CARD_BG}; color: {DARK_FONT}; text-align: center; padding: 8px 10px;
  border-bottom: 2px solid {CATEGORICAL[0]}; position: sticky; top: 41px;
}}
td {{ padding: 7px 10px; border-bottom: 1px solid {DARK_LINE}; }}
tr:nth-child(even) td {{ background: rgba(255,255,255,0.02); }}
tr:hover td {{ background: rgba(255,255,255,0.05); }}
.writeup {{
  background: {DARK_CARD_BG}; border: 1px solid {DARK_LINE}; border-radius: 8px;
  padding: 14px 18px; margin-bottom: 12px;
}}
.writeup h3 {{ margin: 0 0 8px; font-size: 15px; }}
.writeup .catalyst {{ margin: 0 0 8px; }}
.writeup .missing {{ color: {BEARISH}; font-style: italic; }}
.badge {{ display: inline-block; padding: 2px 10px; border-radius: 12px; font-size: 12px; font-weight: bold; }}
.footnotes {{ margin-top: 10px; padding-top: 8px; border-top: 1px solid {DARK_LINE}; color: {DARK_MUTED}; font-size: 11.5px; }}
.chart-wrap {{ margin: 10px 0 20px; }}
footer.page {{ padding: 24px 40px; color: {DARK_MUTED}; font-size: 11px; border-top: 1px solid {DARK_LINE}; }}
.coverage-note {{ color: {DARK_MUTED}; font-size: 12.5px; margin: 4px 0 18px; }}
"""


def render_table(columns: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """Plain data table — same raw-column convention as the PDF's screener
    tables (no derived columns), rows already formatted as display strings."""
    head = "".join(f"<th>{_esc(str(c))}</th>" for c in columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def render_key_value(rows: Sequence[Tuple[str, str]]) -> str:
    """2-column label/value table, no header row — HTML equivalent of
    pdf_thesis_generator's ContentBlock(type="key_value") (position recap,
    risk tables). Values pass through unescaped, matching build_brand_table's
    own behavior (Paragraph(str(val)) with no XML-escape) — this workspace's
    PDF tables already trust these strings, so HTML parity doesn't introduce
    a new risk."""
    body = "".join(
        f'<tr><td style="font-weight:bold;color:{DARK_MUTED};width:32%;">{label}</td>'
        f'<td>{value}</td></tr>'
        for label, value in rows
    )
    return f'<table>{body}</table>'


def render_writeup(ticker: str, company: str, catalyst: str, deep_dive: str,
                   recommendation: str) -> str:
    """One ticker's write-up card — HTML equivalent of the PDF write-ups
    page entry. Missing content renders the same visible WRITEUP_MISSING
    marker as the PDF path (run_screener.py's _build_writeups), never a
    silent gap."""
    if not (catalyst or deep_dive or recommendation):
        body = '<p class="missing">[!] Detailed write-up not yet completed for this ticker.</p>'
    else:
        body = (
            f'<p class="catalyst"><strong>Catalyst:</strong> {_esc(catalyst)}</p>'
            f'<p>{_esc(deep_dive)}</p>'
            f'<p><strong>Recommendation:</strong> {recommendation_badge(recommendation)}</p>'
        )
    header = f"{_esc(ticker)} — {_esc(company)}" if company and company != "—" else _esc(ticker)
    return f'<div class="writeup"><h3>{header}</h3>{body}</div>'


def render_footnotes(footnotes: Sequence[str]) -> str:
    if not footnotes:
        return ""
    items = "".join(f"<div>[{i}] {_esc(fn)}</div>" for i, fn in enumerate(footnotes, 1))
    return f'<div class="footnotes">{items}</div>'


def render_page(doc_title: str, subtitle: str, nav_items: Sequence[Tuple[str, str]],
                body_html: str, footer_text: str = "") -> str:
    """Full self-contained HTML document — sticky real-anchor nav (always
    works, unlike a PDF's drawn nav bar / bookmarks panel), cover header,
    section content, optional footer line. Plotly.js is embedded inline
    (get_plotly_js_inline, ~1.3MB once) only if body_html actually contains a
    plotly div — cheap substring check avoids the weight for reports with no
    charts (the screener report has none; the thesis monitor's per-ticker
    price/events chart does)."""
    needs_plotly = 'class="plotly-graph-div"' in body_html or "Plotly.newPlot" in body_html
    plotly_js = get_plotly_js_inline() if needs_plotly else ""

    nav_html = "".join(
        f'<a href="#{anchor}">{_esc(label)}</a>' for label, anchor in nav_items
    )
    footer_html = f'<footer class="page">{_esc(footer_text)}</footer>' if footer_text else ""

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(doc_title)}</title>
{plotly_js}
<style>{_PAGE_CSS}</style>
</head>
<body>
<header class="cover">
  <h1>{_esc(doc_title)}</h1>
  <div class="sub">{_esc(subtitle)}</div>
</header>
<nav class="toc">{nav_html}</nav>
<main>
{body_html}
</main>
{footer_html}
</body>
</html>
"""
