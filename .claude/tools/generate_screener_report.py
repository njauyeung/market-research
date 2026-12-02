"""
generate_screener_report.py
Generates a branded PDF screener report from daily screener CSV data.
Uses brand_template.pdf styling: colours, typography, layout zones.
"""

import pandas as pd
import os
import json
from datetime import datetime
from xml.sax.saxutils import escape as _xml_escape
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch, mm
from reportlab.lib.colors import HexColor, white, black
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    PageBreak, KeepTogether, HRFlowable, Flowable
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.pdfgen import canvas

# ── Brand Colours (theme-driven — sourced from pdf_brand_utils aliases) ──────
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).parent))
from pdf_brand_utils import (  # noqa: E402
    GRAPE_SODA, GRAPHITE, TURF_GREEN, ASH_GREY, EVERGREEN, DUSK_BLUE,
    INK_BLACK, SOFT_LINEN, DARK_SPRUCE, BRONZE, WATERMELON, SUNFLOWER,
    TOMATO_JAM, TAUPE_GREY, NAV_H as _BRAND_NAV_H, draw_nav_bar, slugify_dest,
)
from company_reference import get_company_reference  # noqa: E402
from theme_mapper import get_theme  # noqa: E402
from reportlab.pdfbase.pdfmetrics import stringWidth  # noqa: E402

# ── Page dimensions ──────────────────────────────────────────────────────────
PAGE_W, PAGE_H = letter  # 612 x 792 points
MARGIN = 36  # 36pt = ~12.7mm
NAV_H = _BRAND_NAV_H  # nav-bar strip height, shared constant (2026-07-16)
HEADER_H = 30 + NAV_H
FOOTER_Y = 20
CONTENT_W = PAGE_W - 2 * MARGIN

# ── Styles ───────────────────────────────────────────────────────────────────
def get_styles():
    styles = getSampleStyleSheet()

    styles.add(ParagraphStyle(
        'BrandHeadline', fontName='Helvetica', fontSize=30,
        leading=36, textColor=INK_BLACK, spaceAfter=6
    ))
    styles.add(ParagraphStyle(
        'BrandTitle', fontName='Helvetica', fontSize=24,
        leading=28, textColor=INK_BLACK, spaceAfter=4
    ))
    styles.add(ParagraphStyle(
        'BrandSectionHead', fontName='Helvetica-Bold', fontSize=10,
        leading=14, textColor=INK_BLACK, spaceAfter=4, spaceBefore=12
    ))
    styles.add(ParagraphStyle(
        'BrandDescription', fontName='Helvetica-Oblique', fontSize=9.5,
        leading=13, textColor=GRAPHITE, spaceAfter=6
    ))
    styles.add(ParagraphStyle(
        'BrandBody', fontName='Helvetica', fontSize=9,
        leading=12.5, textColor=INK_BLACK, spaceAfter=4
    ))
    styles.add(ParagraphStyle(
        'BrandBodyBold', fontName='Helvetica-Bold', fontSize=9,
        leading=12.5, textColor=INK_BLACK, spaceAfter=4
    ))
    styles.add(ParagraphStyle(
        'BrandSource', fontName='Helvetica-Oblique', fontSize=7.5,
        leading=10, textColor=TAUPE_GREY, spaceAfter=2
    ))
    styles.add(ParagraphStyle(
        'BrandFootnote', fontName='Helvetica-Oblique', fontSize=6.5,
        leading=9, textColor=TAUPE_GREY, spaceAfter=2, leftIndent=12
    ))
    styles.add(ParagraphStyle(
        'BrandLegend', fontName='Helvetica', fontSize=8,
        leading=11, textColor=GRAPHITE, spaceAfter=2
    ))
    styles.add(ParagraphStyle(
        'CoverTitle', fontName='Helvetica', fontSize=36,
        leading=42, textColor=white, spaceAfter=8
    ))
    styles.add(ParagraphStyle(
        'CoverSubtitle', fontName='Helvetica', fontSize=14,
        leading=18, textColor=ASH_GREY, spaceAfter=4
    ))
    styles.add(ParagraphStyle(
        'TableCell', fontName='Helvetica', fontSize=7.5,
        leading=9.5, textColor=INK_BLACK
        # No wordWrap='CJK' here (that was the bug): CJK mode treats every
        # character as a valid break point, so numeric cells like "390.87"
        # or "3701964" would wrap mid-token ("390.8" / "7") whenever a
        # column ran even slightly narrow. Default wrap only breaks on
        # whitespace, which is what every numeric/ticker cell needs.
    ))
    styles.add(ParagraphStyle(
        'TableHeader', fontName='Helvetica-Bold', fontSize=7.5,
        leading=9.5, textColor=white
    ))
    styles.add(ParagraphStyle(
        'TableCellLink', fontName='Helvetica', fontSize=7.5,
        leading=9.5, textColor=DUSK_BLUE
        # Link cells carry pre-built <link href="..."> markup (see
        # run_screener.py _format_cell's 'link' key) — never passed through
        # _fit_text/escaping since the markup itself must stay literal.
    ))
    styles.add(ParagraphStyle(
        'BrandThemeHead', fontName='Helvetica-Bold', fontSize=9,
        leading=12.5, textColor=INK_BLACK, spaceAfter=2, spaceBefore=6
    ))
    return styles


# ── Page decorators ──────────────────────────────────────────────────────────

class SectionMarker(Flowable):
    """
    Zero-size flowable dropped at the start of each section's element list.
    reportlab's onLaterPages callback fires at page-BEGIN, before that page's
    flowables are drawn — so a plain `brand.current_section = label` set while
    assembling the story (as this used to work) is always stale: by the time
    doc.build() actually paginates, every section has already been appended
    and current_section holds whatever the LAST section in the document was,
    for every single page. Tracking it via afterFlowable() (below) instead
    means the header updates as of the page where a section's content actually
    starts, at the cost of a one-page lag on the exact page a new section
    begins (unavoidable without look-ahead — the header for that page is
    drawn before this marker is reached).
    """

    def __init__(self, label, dest_name=None, outline_title=None):
        super().__init__()
        self.section_label = label
        self.dest_name = dest_name
        self.outline_title = outline_title or label
        self.width = 0
        self.height = 0

    def wrap(self, availWidth, availHeight):
        return (0, 0)

    def draw(self):
        # 2026-07-16: registers this page as the nav bar's jump target for
        # this section — same render-time timing as the header-label update
        # in BrandDocTemplate.afterFlowable, so the destination lands on the
        # actual page the section starts on.
        if self.dest_name:
            self.canv.bookmarkPage(self.dest_name)
            # 2026-07-18: bookmarkPage alone only registers a named jump
            # target for the in-page nav bar's own linkRect clicks — it does
            # NOT populate the PDF reader's native navigation/bookmarks side
            # panel (verified: 0 outline entries in every report to date via
            # pypdf's PdfReader.outline). addOutlineEntry is the separate
            # call that builds that panel; it resolves against the same
            # bookmarkPage key at save time, so call order relative to other
            # pages doesn't matter, same as linkRect above.
            self.canv.addOutlineEntry(self.outline_title, self.dest_name,
                                       level=0, closed=False)


class BrandDocTemplate(SimpleDocTemplate):
    """SimpleDocTemplate that updates brand.current_section as SectionMarkers
    are drawn, and paints the header/footer in afterPage (2026-07-16 fix —
    see below), not onPage.

    2026-07-16 root-cause fix for the "nav bar highlights the previous tab"
    bug: onFirstPage/onLaterPages callbacks fire at page-BEGIN, before that
    page's flowables (including SectionMarker) have been drawn — so even
    with afterFlowable() keeping current_section render-accurate, the header
    itself was already painted one step too early, using whatever section
    was current at the START of the page (i.e., off by one page). The fix,
    already used correctly in pdf_thesis_generator.py's _ThesisDoc: paint
    the header/footer in afterPage() instead, which runs AFTER every
    flowable on that page (including this page's own SectionMarker) has
    been drawn — current_section is now guaranteed accurate for the page
    being finished, not the page before it.
    """

    def __init__(self, *args, brand, **kwargs):
        super().__init__(*args, **kwargs)
        self.brand = brand

    def afterFlowable(self, flowable):
        if isinstance(flowable, SectionMarker):
            self.brand.current_section = flowable.section_label

    def afterPage(self):
        if self.page > 1:
            self.brand.draw_furniture(self.canv, self.page)


class BrandPageTemplate:
    """Draws header bar and footer accent on every page."""

    def __init__(self, doc_title, nav_items=None):
        self.doc_title = doc_title
        self.page_count = 0
        self.current_section = ""
        self.nav_items = nav_items or []  # [(label, dest_name), ...], 2026-07-16

    def on_page_cover_only(self, canvas_obj, doc):
        """pageBegin callback: paints only the page-1 cover background (must
        be under the cover text) — content-page header/footer are painted
        in BrandDocTemplate.afterPage instead (see its docstring)."""
        if doc.page == 1:
            self.page_count = 1
            self._draw_cover(canvas_obj, PAGE_W, PAGE_H)

    def draw_furniture(self, canvas_obj, page_no: int):
        self.page_count = page_no
        self._draw_header(canvas_obj, PAGE_W, PAGE_H)
        self._draw_footer(canvas_obj, PAGE_W, PAGE_H)

    def _draw_cover(self, c, w, h):
        # Graphite background
        c.setFillColor(GRAPHITE)
        c.rect(0, 0, w, h, fill=1, stroke=0)
        # Grape Soda left stripe
        c.setFillColor(GRAPE_SODA)
        c.rect(0, 0, 8, h, fill=1, stroke=0)
        # 2026-07-16: removed the two horizontal accent bands that used to
        # sit at h*0.52 — they visually struck through the cover title text
        # (CoverTitle's two lines land in that same vertical band for a
        # two-line title like "Daily Screener<br/>Report"). User wants a
        # clean cover with no decorative lines crossing the text, not a
        # repositioning — just the dark background, left stripe, and footer
        # bar remain.
        # Footer text
        c.setFillColor(GRAPE_SODA)
        c.rect(0, 0, w * 0.55, 28, fill=1, stroke=0)
        c.setFillColor(white)
        c.setFont("Helvetica", 8)
        c.drawString(MARGIN, 10, f"{self.doc_title}  |  v1.0")

    def _draw_header(self, c, w, h):
        # Nav strip (2026-07-16) — single-line clickable jump list, stacked
        # above the section bar. Matched by dest_name (derived from
        # current_section the same way each nav item's own dest_name was
        # built) — not label text, since nav_label is a short abbreviation
        # distinct from the full section_label (2026-07-16 bug: label-text
        # matching silently never fired once nav_label stopped equaling
        # section_label — first real-render check with the new short labels
        # caught it).
        if self.nav_items:
            draw_nav_bar(
                c, self.nav_items, y_bottom=h - NAV_H, bar_height=NAV_H,
                max_width=CONTENT_W, active_dest=slugify_dest(self.current_section),
            )
        # 2026-07-16: header bar is now a single flat dark color for every
        # section (was per-section TURF_GREEN/TOMATO_JAM/etc.) — matches the
        # nav strip's own dark background so the two strips read as one
        # consistent dark block, per user request ("keep it at the dark
        # colour we're seeing on the nav bar").
        bar_h = HEADER_H - NAV_H
        c.setFillColor(GRAPHITE)
        c.rect(0, h - HEADER_H, w, bar_h, fill=1, stroke=0)
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(MARGIN, h - HEADER_H + bar_h * 0.33, self.current_section.upper())

    def _draw_footer(self, c, w, h):
        # Grape Soda accent line
        c.setStrokeColor(GRAPE_SODA)
        c.setLineWidth(2.5)
        c.line(MARGIN, FOOTER_Y, w - MARGIN, FOOTER_Y)
        # Doc title left
        c.setFillColor(GRAPHITE)
        c.setFont("Helvetica", 7)
        c.drawString(MARGIN, 8, self.doc_title)
        # Page number right
        c.drawRightString(w - MARGIN, 8, f"{self.page_count:02d}")


# ── Table builders ───────────────────────────────────────────────────────────

CELL_PADDING = 3  # matches LEFTPADDING/RIGHTPADDING below — kept as one
                   # constant so _fit_text's budget always matches what the
                   # table actually renders with.


def _fit_text(text, max_width, font_name="Helvetica", font_size=7.5):
    """Truncate `text` with an ellipsis so it's guaranteed to fit in one line
    at `max_width` points — the fix for rows bleeding onto a second line
    (2026-07-15): column widths are tuned to real data via stringWidth, but
    arbitrary-length fields (company legal names) can still exceed any fixed
    budget, so this is the hard backstop that makes wrapping structurally
    impossible regardless of input length. Measures actual glyph widths
    rather than assuming a fixed chars-per-point ratio, so it doesn't
    over/under-truncate for wide vs. narrow strings.
    """
    text = str(text)
    budget = max_width - 2 * CELL_PADDING
    if stringWidth(text, font_name, font_size) <= budget:
        return text
    ellipsis = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if stringWidth(text[:mid] + ellipsis, font_name, font_size) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ellipsis


def build_screener_table(rows, columns, col_widths, styles, link_col_idx=None):
    """Build a branded table from row data.

    col_widths are scaled to exactly fill CONTENT_W regardless of the raw
    sum passed in — a table always uses the full page width instead of
    leaving a dead margin, and any per-screener width tuning stays relative
    (add/resize one column without having to re-balance every other one).

    Every cell is truncated to its column's actual width via _fit_text
    before being handed to Paragraph — this (not the width tuning alone) is
    what guarantees a row can never wrap onto a second visual line, since no
    column width budget can anticipate every possible company/theme string.
    Truncated text is then XML-escaped (2026-07-16 — the new free-text
    Flavor column can contain "&"/"<"/">" from real research prose, which
    would otherwise break Paragraph's mini-markup parser; escaping AFTER
    truncation, not before, keeps the ellipsis cut point measured against
    real glyph width rather than entity-inflated text).

    link_col_idx: column index (if any) whose cell values are pre-built
    "<link href=...>" markup (see run_screener.py's 'link' key formatting)
    — passed straight to Paragraph with no truncation/escaping, since the
    markup must stay literal and its visible label is already a short fixed
    string that's guaranteed to fit.
    """
    total_w = sum(col_widths)
    if total_w and abs(total_w - CONTENT_W) > 0.5:
        scale = CONTENT_W / total_w
        col_widths = [w * scale for w in col_widths]

    # Header row
    header = [Paragraph(c, styles['TableHeader']) for c in columns]
    table_data = [header]

    for row in rows:
        cells = []
        for idx, (v, w) in enumerate(zip(row, col_widths)):
            if idx == link_col_idx:
                cells.append(Paragraph(str(v), styles['TableCellLink']))
            else:
                cells.append(Paragraph(_xml_escape(_fit_text(v, w)), styles['TableCell']))
        table_data.append(cells)

    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        # Header
        ('BACKGROUND', (0, 0), (-1, 0), GRAPE_SODA),
        ('TEXTCOLOR', (0, 0), (-1, 0), white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 7.5),
        # Body
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 7.5),
        ('TEXTCOLOR', (0, 1), (-1, -1), INK_BLACK),
        # Alternating rows
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [white, SOFT_LINEN]),
        # Grid
        ('LINEBELOW', (0, 0), (-1, 0), 1, GRAPE_SODA),
        ('LINEBELOW', (0, -1), (-1, -1), 0.5, ASH_GREY),
        ('LINEAFTER', (0, 0), (-2, -1), 0.25, ASH_GREY),
        # Padding — kept tight so rows stay single-line wherever the column
        # width allows it (compact table, not wrapped multi-row cells).
        # LEFT/RIGHTPADDING must match CELL_PADDING above — _fit_text's
        # truncation budget assumes this exact value.
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ('LEFTPADDING', (0, 0), (-1, -1), CELL_PADDING),
        ('RIGHTPADDING', (0, 0), (-1, -1), CELL_PADDING),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    return t


# ── Write-up recommendation palette ──────────────────────────────────────────
# 2026-07-16: every write-up ends with a directional call from a fixed
# vocabulary — colored so it reads at a glance, same green/red convention as
# every other comparison in this workspace's reports.
_RECOMMENDATION_COLORS = {
    "BULLISH": TURF_GREEN,
    "FOLLOW THE TREND": TURF_GREEN,
    "BEARISH": TOMATO_JAM,
    "FADE THE MOVE": TOMATO_JAM,
    "WATCH & HOLD": TAUPE_GREY,
}


def _recommendation_color(rec: str):
    return _RECOMMENDATION_COLORS.get(str(rec).strip().upper(), TAUPE_GREY)


WRITEUP_MISSING = "[!] Detailed write-up not yet completed for this ticker."

# 2026-07-18: distinct from WRITEUP_MISSING — rows ranked 6-10 in a section
# (table shows top 10, only the top 5 are REQUIRED to get a full write-up,
# see run_screener.py's WRITEUP_ROW_CAP) render this instead when no research
# happens to exist for them. Deliberately unstyled as a failure (no "[!]",
# BrandDescription italic instead of BrandBody) — this is expected, not a gap.
WRITEUP_OUTSIDE_CAP = "Outside today's top 5 for this section — table row only, no detailed write-up."


# ── Section builder ──────────────────────────────────────────────────────────

def build_section(section_data, styles):
    """Build a complete section: table + sources page, then a write-ups
    page (2026-07-16 rework — full per-ticker deep dive for every row,
    table forced onto its own page). 2026-07-16 revision #2: the big
    on-page title is dropped (the header bar already names the section —
    see BrandPageTemplate._draw_header — so repeating it as a 24pt heading
    just costs vertical space); footnotes/sources move to the table page
    instead of trailing the write-ups, so all of a section's citations
    live next to its 10-row table, one page, rather than after however
    many write-up pages it takes."""
    elements = []

    # ── Page 1: subtitle/criteria, table, sources ────────────────────────
    elements.append(Paragraph(section_data['subtitle'], styles['BrandDescription']))

    criteria = section_data.get('criteria')
    if criteria:
        elements.append(Spacer(1, 4))
        elements.append(Paragraph(f"<b>Criteria:</b> {criteria}", styles['BrandBody']))

    elements.append(Spacer(1, 8))

    table = build_screener_table(
        section_data['table_rows'],
        section_data['columns'],
        section_data['col_widths'],
        styles,
        link_col_idx=section_data.get('link_col_idx'),
    )
    elements.append(table)
    elements.append(Spacer(1, 8))
    elements.append(Paragraph(
        f"Source: {section_data.get('source_file', 'Internal screener data')} as at {section_data['date']}. "
        "Raw screener columns shown as-is — see the write-up below for company/catalyst detail.",
        styles['BrandSource']
    ))

    # Footnotes/sources for this section's write-ups — rendered here on the
    # table page (2026-07-16 move), not trailing the write-ups themselves,
    # so the citation list is always on a fixed, easy-to-find page (page 1
    # of the section) regardless of how many write-up pages follow.
    footnotes = section_data.get('footnotes', [])
    if footnotes:
        elements.append(Spacer(1, 10))
        elements.append(Paragraph("Sources", styles['BrandSectionHead']))
        elements.append(HRFlowable(
            width="100%", thickness=0.5, color=TAUPE_GREY, spaceAfter=3, spaceBefore=2
        ))
        for i, fn in enumerate(footnotes, 1):
            elements.append(Paragraph(f"[{i}]  {fn}", styles['BrandFootnote']))

    elements.append(PageBreak())

    # ── Page 2+: per-ticker write-ups ─────────────────────────────────────
    elements.append(Paragraph("Write-Ups", styles['BrandSectionHead']))
    elements.append(Spacer(1, 4))

    for wu in section_data.get('writeups', []):
        ticker = _xml_escape(str(wu.get('ticker', '')))
        company = _xml_escape(str(wu.get('company') or '—'))
        catalyst = _xml_escape(str(wu.get('catalyst') or ''))
        deep_dive = _xml_escape(str(wu.get('deep_dive') or ''))
        rec = str(wu.get('recommendation') or '').strip()
        anchor = wu.get('anchor', '')

        header_text = f'<a name="{anchor}"/><b>{ticker}</b> — {company}' if anchor else f'<b>{ticker}</b> — {company}'
        elements.append(Paragraph(header_text, styles['BrandBodyBold']))
        if not catalyst and not deep_dive:
            if wu.get('required', True):
                elements.append(Paragraph(_xml_escape(WRITEUP_MISSING), styles['BrandBody']))
            else:
                elements.append(Paragraph(_xml_escape(WRITEUP_OUTSIDE_CAP), styles['BrandDescription']))
        else:
            if catalyst:
                elements.append(Paragraph(f"<b>Catalyst:</b> {catalyst}", styles['BrandBody']))
            if deep_dive:
                elements.append(Paragraph(deep_dive, styles['BrandBody']))
        if rec:
            color = _recommendation_color(rec)
            elements.append(Paragraph(
                f'<font color="{color.hexval()}"><b>Recommendation: {_xml_escape(rec)}</b></font>',
                styles['BrandBody']
            ))
        elements.append(Spacer(1, 6))

    # Cross-references note (optional)
    if section_data.get('cross_refs'):
        elements.append(Spacer(1, 6))
        elements.append(Paragraph(
            f"<b>Cross-References:</b> {section_data['cross_refs']}",
            styles['BrandSource']
        ))

    elements.append(PageBreak())
    return elements


# ── Main generation function ─────────────────────────────────────────────────

def generate_report(sections, output_path, report_date, doc_title="Screener Report",
                     cover_title="Daily Screener<br/>Report", cover_subtitle=None):
    """Generate a branded PDF report.

    doc_title/cover_title/cover_subtitle default to the original single
    combined-report text; per-group callers (run_screener.py's
    run_screener_reports()) override them so each split PDF (Momentum,
    IV ATR, etc.) gets its own cover instead of the generic one.
    """
    styles = get_styles()

    brand = BrandPageTemplate(doc_title)

    doc = BrandDocTemplate(
        output_path,
        brand=brand,
        pagesize=letter,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN + HEADER_H,
        bottomMargin=MARGIN + 10,
    )

    elements = []

    # ── Cover page ───────────────────────────────────────────────────────
    # We use spacers to position text on the cover (drawn by on_page)
    if cover_subtitle is None:
        cover_subtitle = f"Gainers, Losers &amp; Momentum Breakouts  |  {report_date}"

    elements.append(Spacer(1, PAGE_H * 0.35))
    elements.append(Paragraph(
        cover_title,
        styles['CoverTitle']
    ))
    elements.append(Spacer(1, 6))
    elements.append(Paragraph(
        cover_subtitle,
        styles['CoverSubtitle']
    ))
    elements.append(PageBreak())

    # ── Content sections ─────────────────────────────────────────────────
    # 2026-07-16: header bar color is now uniform GRAPHITE for every section
    # (see BrandPageTemplate._draw_header) — no more per-section color dict.

    # Nav bar: one short tab per section, in document order (2026-07-16 rev
    # #2 — nav_label is a condensed abbreviation distinct from the full
    # section_label, e.g. "52W HB" for "52-WEEK HIGH BREAKOUTS"; falls back
    # to section_label if a caller doesn't supply one). The destination key
    # is always derived from the full section_label so it stays stable even
    # if the short label is tweaked later.
    brand.nav_items = [
        (s.get('nav_label', s['section_label']), slugify_dest(s['section_label']))
        for s in sections
    ]

    for section in sections:
        elements.append(SectionMarker(
            section['section_label'],
            dest_name=slugify_dest(section['section_label']),
            # Mixed-case title for the PDF bookmarks panel (2026-07-18) —
            # section_label itself is ALL CAPS for the in-page header bar,
            # which reads as shouting in a reader's outline sidebar.
            outline_title=section.get('title', section['section_label']),
        ))
        elements.extend(build_section(section, styles))

    # 2026-07-16 fix: header/footer now paint in afterPage (see
    # BrandDocTemplate.afterPage) — onLaterPages is a no-op, and
    # onFirstPage only paints the cover (on_page_cover_only).
    doc.build(elements, onFirstPage=brand.on_page_cover_only, onLaterPages=lambda c, d: None)
    print(f"Report generated: {output_path}")
    return output_path


# ── Data processing ──────────────────────────────────────────────────────────
#
# Every process_* function below returns ALL qualifying rows from the source
# CSV (this module has no cap — it's the full, auditable universe). run_screener.py
# is where two further cuts happen before anything reaches the PDF (2026-07-16
# change — fully deterministic, no agent curation step anymore):
#   1. A universal $10/30-session price floor (every row's ticker must have
#      closed above $10 every session in its trailing 30 — see
#      run_screener.py's _passes_price_floor).
#   2. A hard cap to the top 10 survivors by that screener's own defining
#      metric (key_top5 in _SECTION_SPECS — volume/ATR/MA-distance/volume+RS
#      composite depending on screener type). Fewer than 10 qualifying rows
#      after the floor: all of them ship, no padding.
# This replaced the 2026-07-14 "25-row cap + agent-curated row_filters"
# scheme — narrower universe (10, not 25) made a manual curation pass
# unnecessary and the ranking rule fully reproducible.
#
# IMPORTANT (2026-07-15 fix, still true): process_* functions do NOT call
# _merge_company_info() themselves — the caller (run_screener.py's
# _build_section) does, AFTER the floor+cap has trimmed to <=10 rows. Company
# info used to be merged here, on the FULL uncapped universe, before capping —
# fine for the pipeline-capped screeners but on near_high_breakouts (1,000+
# raw rows) / near_low_breakouts (400+) it meant fetching/looking up company
# info for hundreds of tickers that would just get thrown away by the cap two
# steps later. This was hit in production (2026-07-15 scheduled run needed a
# session-scope monkeypatch to work around 400s+ timeouts); fixing the actual
# call order here makes that workaround unnecessary going forward.

def _merge_company_info(rows):
    """Attach company_name/sector/industry/theme to each row dict via the
    cached lookup. `theme` (2026-07-15) is a deterministic sector/industry ->
    short investment-theme bucket (theme_mapper.get_theme) — it replaces
    `industry` as a table column (see run_screener.py _INTRO_*) because raw
    industry strings are the single biggest source of wrapped table rows
    (140+ distinct values, some 35+ characters) while conveying less
    at-a-glance pattern signal than a bucketed theme. `industry` itself stays
    on the row dict for any caller that still wants the granular value."""
    if not rows:
        return rows
    tickers = [r['ticker'] for r in rows]
    ref = get_company_reference(tickers)
    for r in rows:
        info = ref.loc[r['ticker']]
        r['company_name'] = info['company_name']
        r['sector'] = info['sector']
        r['industry'] = info['industry']
        r['quote_type'] = info.get('quote_type', '')  # 2026-07-16: needed for the ETF-exclusion filter
        r['theme'] = get_theme(info['sector'], info['industry'], info.get('quote_type', ''))
    return rows


def process_gainers_losers(csv_path, is_gainer=True):
    """Process a top_gainers/top_losers CSV into table rows (all rows — pipeline
    already caps these at 25 in a6_research_screeners.py)."""
    df = pd.read_csv(csv_path)
    rows = []
    for _, r in df.iterrows():
        rows.append({
            'ticker': r['ticker'],
            'price': r['current_close'],
            'prev_price': r['prev_close'],
            'pct_change': r['pct_change'] * 100,
            'price_move': r['current_close'] - r['prev_close'],
            'volume': int(r['current_volume']),
            'volume_ratio': r['volume_ratio'],
        })
    return rows


def process_momentum(csv_path, breakout_type='high'):
    """Process a momentum_screener CSV (high/low/near_high/near_low breakouts).
    Returns every row passing the filter — no top-N cap."""
    df = pd.read_csv(csv_path)

    # Filter for meaningful securities (ticker is stored in the 'date' column —
    # a known quirk of a6_research_screeners.py's momentum_screener output)
    df = df[df['Price'] > 1.0].copy()
    if '52W_Low' in df.columns:
        df = df[df['52W_Low'] > 0]
    df = df[df['VolRatio'] < 10]
    df = df[df['VolRatio'] > 0.3]

    if breakout_type in ('high', 'near_high'):
        dist_col = 'Distance to High (%)'
        if breakout_type == 'near_high':
            df = df[(df[dist_col] > 0) & (df[dist_col] <= 5)]
        df = df.sort_values([dist_col, 'VolRatio'], ascending=[True, False])
    else:
        dist_col = 'Distance to Low (%)'
        if breakout_type == 'near_low':
            df = df[(df[dist_col] >= 0) & (df[dist_col] <= 5)]
        df = df.sort_values([dist_col, 'VolRatio'], ascending=[True, False])

    rows = []
    for _, r in df.iterrows():
        rows.append({
            'ticker': r['date'],
            'price': r['Price'],
            'high_52w': r['52W_High'],
            'low_52w': r['52W_Low'],
            'volume_ratio': r['VolRatio'],
            'rs': r.get('RS', float('nan')),
            'distance': r[dist_col],
        })
    return rows


def process_atr(csv_path):
    """Process an atr_screener CSV (pipeline-capped at top 25 by ATR%)."""
    df = pd.read_csv(csv_path)
    rows = []
    for _, r in df.iterrows():
        rows.append({
            'ticker': r['ticker'],
            'price': r['price'],
            'atr': r['atr'],
            'atr_pct': r['atr_pct'],
            'day_range_pct': r['day_range_pct'],
            'volume': int(r['current_volume']),
            'volume_ratio': r['volume_ratio'],
        })
    return rows


def process_ma_crossover(csv_path, period=200):
    """Process an ma{period}_screener_crossed_{above,below}_ma{period} CSV
    (pipeline-capped at top 25 by volume_ratio)."""
    df = pd.read_csv(csv_path)
    ma_col = f'ma_{period}'
    rows = []
    for _, r in df.iterrows():
        rows.append({
            'ticker': r['ticker'],
            'price': r['price'],
            'ma': r[ma_col],
            'distance_pct': r['distance_pct'],
            'volume': int(r['current_volume']),
            'volume_ratio': r['volume_ratio'],
        })
    return rows


def process_ma_both(csv_path_50, csv_path_200, direction="above"):
    """Intersect the MA50 and MA200 crossover CSVs by ticker — 2026-07-16
    merge of the previously-separate 'Crossed Above/Below MA50' and
    'Crossed Above/Below MA200' sections into one 'crossed both' screener
    per direction, per user request (only names confirming the signal on
    BOTH timeframes the same day, not either one alone).

    direction: 'above' or 'below' — both CSV paths must already be the
    matching direction (caller passes the above/above or below/below pair).
    """
    df50 = pd.read_csv(csv_path_50).set_index("ticker")
    df200 = pd.read_csv(csv_path_200).set_index("ticker")
    common = sorted(set(df50.index) & set(df200.index))
    rows = []
    for t in common:
        r50, r200 = df50.loc[t], df200.loc[t]
        rows.append({
            "ticker": t,
            "price": r50["price"],
            "ma_50": r50["ma_50"],
            "distance_pct_50": r50["distance_pct"],
            "ma_200": r200["ma_200"],
            "distance_pct_200": r200["distance_pct"],
            "volume": int(r50["current_volume"]),
            "volume_ratio": r50["volume_ratio"],
        })
    return rows


def process_iv_atr(csv_path):
    """Process an iv_atr_screener CSV (range-bound-on-high-IV screen).

    Filtered to range_bound_3x == True only (2026-07-14 change) — the pipeline
    CSV carries both range-bound and non-range-bound high-IV names, but this
    section's whole thesis is "high IV despite a contained realized range," so
    a name that failed the range-bound test doesn't belong in the report (it's
    just a High Implied Volatility name, already covered by process_iv_high)."""
    df = pd.read_csv(csv_path)
    df = df[df['range_bound_3x'] == True]  # noqa: E712
    df = df.sort_values('range_atr_ratio', ascending=True)
    rows = []
    for _, r in df.iterrows():
        rows.append({
            'ticker': r['ticker'],
            'price': r['price'],
            'iv_pct': r['iv'],
            'atr_15d': r['atr_15d'],
            'range_atr_ratio': r['range_atr_ratio'],
            'volume': int(r['avg_volume']),
        })
    return rows


def process_iv_high(csv_path):
    """Process an iv_high_screener CSV. Uncapped — saves every ticker over the
    pipeline's ATM IV threshold, sorted by IV descending."""
    df = pd.read_csv(csv_path)
    df = df.sort_values('iv_pct', ascending=False)
    rows = []
    for _, r in df.iterrows():
        rows.append({
            'ticker': r['ticker'],
            'price': r['price'],
            'iv_pct': r['iv_pct'],
            'days_to_expiry': int(r['days_to_expiry']),
            'volume': int(r['avg_volume']),
        })
    return rows


if __name__ == "__main__":
    # This will be called with research data injected
    print("Import this module and call generate_report() with section data.")
