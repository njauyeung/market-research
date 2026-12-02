"""
pdf_brand_utils.py
Central brand library for all PDF generation in .claude/tools.

Single source of truth for: colors, fonts, page constants, paragraph styles,
page template (cover + header/footer), and table builder.

IMPORT THIS instead of redefining brand elements in each script:
    from pdf_brand_utils import (
        DEEP_SPACE, STEEL_BLUE, FLAG_RED, ...,
        PAGE_W, PAGE_H, MARGIN,
        get_brand_styles, BrandPage, build_brand_table,
    )

Any brand change now requires editing exactly one file.
"""

import sys as _sys
from pathlib import Path as _Path

from reportlab.lib.pagesizes import letter
from reportlab.lib.colors import HexColor, white, black
from reportlab.platypus import Table, TableStyle, Paragraph, HRFlowable
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.pdfmetrics import stringWidth

_sys.path.insert(0, str(_Path(__file__).parent))
from brand_themes import get_active_theme, get_active_theme_name  # noqa: E402

_THEME = get_active_theme()
_ROLES = _THEME["roles"]
ACTIVE_THEME_NAME = get_active_theme_name()

# ── Font Registration (theme-driven — must run before any style is built) ─────
try:
    _pdf_fonts = _THEME["fonts"]["pdf"]
    for _key in ("body", "bold", "italic", "bold_italic"):
        _name, _path = _pdf_fonts[_key]
        pdfmetrics.registerFont(TTFont(_name, _path))
    pdfmetrics.registerFontFamily(
        _pdf_fonts["body"][0],
        normal=_pdf_fonts["body"][0],
        bold=_pdf_fonts["bold"][0],
        italic=_pdf_fonts["italic"][0],
        boldItalic=_pdf_fonts["bold_italic"][0],
    )
    _FONT        = _pdf_fonts["body"][0]
    _FONT_BOLD   = _pdf_fonts["bold"][0]
    _FONT_ITALIC = _pdf_fonts["italic"][0]
    # Optional headline font (e.g. Georgia in the meridian theme)
    if "headline" in _pdf_fonts:
        _hname, _hpath = _pdf_fonts["headline"]
        pdfmetrics.registerFont(TTFont(_hname, _hpath))
        _FONT_HEADLINE = _hname
    else:
        _FONT_HEADLINE = _FONT_BOLD
except Exception:
    # Fallback to Helvetica if TTF paths are unavailable
    _FONT          = "Helvetica"
    _FONT_BOLD     = "Helvetica-Bold"
    _FONT_ITALIC   = "Helvetica-Oblique"
    _FONT_HEADLINE = "Helvetica-Bold"


# ── Brand Colours (theme-driven — see brand_themes.py) ────────────────────────
# The constant NAMES below are stable across themes; their VALUES come from the
# active theme's semantic roles. DO NOT hardcode hex values elsewhere.
#
#   DEEP_SPACE   primary_dark      — cover bg, header bars, dark fills
#   STEEL_BLUE   secondary_accent  — secondary accents, sub-headers
#   PAPAYA_WHIP  light_bg          — light panels, alt fills
#   FLAG_RED     signal            — primary accent (use on <10% of a page)
#   MOLTEN_LAVA  signal_dark       — secondary accent / dark signal
#   CARMINE      bearish           — negative / miss / deteriorating
#   SEA_GREEN    bullish           — positive / beat / improving
#   CHARCOAL     body_text         — body copy (never pure black)
#   EGGNOG       alt_row           — alternating table rows
#   OFF_WHITE    page_bg           — page backgrounds

DEEP_SPACE   = HexColor(_ROLES["primary_dark"])
STEEL_BLUE   = HexColor(_ROLES["secondary_accent"])
PAPAYA_WHIP  = HexColor(_ROLES["light_bg"])
FLAG_RED     = HexColor(_ROLES["signal"])
MOLTEN_LAVA  = HexColor(_ROLES["signal_dark"])
CARMINE      = HexColor(_ROLES["bearish"])
SEA_GREEN    = HexColor(_ROLES["bullish"])
CHARCOAL     = HexColor(_ROLES["body_text"])
EGGNOG       = HexColor(_ROLES["alt_row"])
OFF_WHITE    = HexColor(_ROLES["page_bg"])

# ── Semantic Aliases (backward-compatible) ────────────────────────────────────
GRAPE_SODA    = DEEP_SPACE    # Primary header accent
GRAPHITE      = DEEP_SPACE    # Cover background, dark fills
TURF_GREEN    = SEA_GREEN     # Bullish / positive signals
ASH_GREY      = PAPAYA_WHIP   # Light accents, cover subtitle
EVERGREEN     = SEA_GREEN     # Deep green accents
DUSK_BLUE     = STEEL_BLUE    # Input font, memo labels
INK_BLACK     = CHARCOAL      # Body text
SOFT_LINEN    = PAPAYA_WHIP   # Alternating row fill
DARK_SPRUCE   = DEEP_SPACE    # Secondary dark fill
BRONZE        = FLAG_RED      # Neutral / hold signals
WATERMELON    = CARMINE       # Brand red
SUNFLOWER     = FLAG_RED      # Highlight cells
TOMATO_JAM    = CARMINE       # Bearish / negative
TAUPE_GREY    = STEEL_BLUE    # Muted text, source lines

# Legacy earthy-name aliases
EGG_NOG       = EGGNOG
MUSTARD       = FLAG_RED
DUST          = STEEL_BLUE
COPPER        = FLAG_RED
GARNET        = CARMINE
VELVET_FOREST = DEEP_SPACE
BALTIC_BLUE   = DEEP_SPACE
ALICE_BLUE    = PAPAYA_WHIP
SAGE_GREEN    = SEA_GREEN
LIME_MOSS     = FLAG_RED


# ── Page Dimensions ───────────────────────────────────────────────────────────
# Letter size (8.5 × 11 in = 612 × 792 pt). All values in points.

PAGE_W, PAGE_H = letter   # 612 × 792
MARGIN    = 36             # 12.7 mm — left / right / top / bottom margin
NAV_H     = 15             # Height of the clickable nav-bar strip (2026-07-16, new)
HEADER_H  = 30 + NAV_H     # Section-color bar (30) + nav-bar strip (15) stacked on top
FOOTER_Y  = 20             # Y-position of footer accent line
CONTENT_W = PAGE_W - 2 * MARGIN   # Usable content width (540 pt)


# ── Clickable Single-Line Nav Bar (2026-07-16) ────────────────────────────────
# Shared by both PDF generators (screener report + investment thesis) so every
# multi-section PDF going forward gets the same "jump to a section" pattern
# used in the HTML dashboard. Internal navigation in reportlab works via named
# destinations: canvas.bookmarkPage(dest_name) registers a page as a jump
# target (call this from a render-time Flowable at the point that section's
# content actually starts — see generate_screener_report.py's SectionMarker /
# pdf_thesis_generator.py's _SectionMarker, both extended to accept a
# dest_name), and canvas.linkRect(..., dest_name, ...) makes a rectangular
# hot-zone on any page jump there. Destinations resolve globally at PDF-save
# time, so a nav bar drawn on page 2 can safely link to a destination not
# bookmarked until page 9 — order of drawing doesn't matter, verified via
# PyMuPDF page.get_links() against a real multi-section test render.

NAV_SEPARATOR = "  |  "


def slugify_dest(text: str) -> str:
    """Deterministic named-destination key from a section title/ticker —
    'High IV, Range-Bound (IV/ATR)' -> 'dest_high_iv_range_bound_iv_atr'.
    Prefixed so a destination name is never a bare number/symbol (reportlab
    dest names are more reliable as valid PDF name objects that way)."""
    import re
    slug = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return f"dest_{slug}"


def fit_nav_items(items, max_width, font_name=None, font_size=7.0, min_font_size=5.5):
    """Compute a font size + possibly-abbreviated labels so the WHOLE nav row
    (every item's label + separators) fits max_width on one line — a nav bar
    must never wrap (2026-07-16 requirement). Shrinks font first (down to
    min_font_size), then abbreviates the longest label(s) one at a time
    (trailing ellipsis) if even the floor font size doesn't fit.

    Args:
        items (list[tuple]): (label, dest_name) pairs, in display order.
        max_width (float):   points available for the whole row.

    Returns:
        (font_size, labels): labels is a list aligned 1:1 with `items`,
        each possibly shortened from its original.
    """
    font = font_name or _FONT_BOLD
    labels = [str(lbl) for lbl, _ in items]

    def _row_width(labs, size):
        sep_w = stringWidth(NAV_SEPARATOR, font, size)
        return sum(stringWidth(l, font, size) for l in labs) + sep_w * max(0, len(labs) - 1)

    size = font_size
    while size >= min_font_size:
        if _row_width(labels, size) <= max_width:
            return size, labels
        size -= 0.5
    size = min_font_size

    # Floor font size still doesn't fit — trim the longest label(s) down to a
    # shrinking character budget until the row fits or every label is a bare
    # 3-4 char stub (never truncate below that; a nav item should stay
    # recognizable).
    labels = list(labels)
    while _row_width(labels, size) > max_width:
        idx = max(range(len(labels)), key=lambda i: len(labels[i]))
        if len(labels[idx]) <= 4:
            break
        labels[idx] = labels[idx][:-2].rstrip() + "…"
    return size, labels


def draw_nav_bar(canvas_obj, items, y_bottom, bar_height, max_width,
                  x_left=None, font_name=None, bg_color=None,
                  text_color=None, active_color=None, active_dest=None):
    """Draw a single-line, clickable navigation strip.

    Args:
        canvas_obj: the reportlab Canvas (from an onPage/afterPage callback).
        items (list[tuple]): (label, dest_name) pairs — dest_name must be
                              bookmarked somewhere in the document.
        y_bottom (float):    bottom y-coordinate of the nav strip.
        bar_height (float):  strip height (background fill + text baseline
                              are derived from this).
        max_width (float):   points available for the row (guarantees the
                              single-line requirement via fit_nav_items).
        active_dest (str):   if given, the item whose dest_name matches
                              renders in active_color instead of text_color
                              (highlights the current page's tab). Matched on
                              dest_name, not the visible label (2026-07-16
                              fix — a short/abbreviated nav_label no longer
                              equals the full section label used elsewhere,
                              so label-text matching silently never fired;
                              dest_name is always derived the same way on
                              both the nav item and the page's own section
                              marker, so it's the stable join key).
    """
    if not items:
        return
    x_left = MARGIN if x_left is None else x_left
    font = font_name or _FONT_BOLD
    bg = bg_color if bg_color is not None else DEEP_SPACE
    fg = text_color if text_color is not None else white
    hi = active_color if active_color is not None else FLAG_RED

    canvas_obj.setFillColor(bg)
    canvas_obj.rect(0, y_bottom, PAGE_W, bar_height, fill=1, stroke=0)

    size, labels = fit_nav_items(items, max_width, font_name=font)
    canvas_obj.setFont(font, size)
    baseline = y_bottom + (bar_height - size) * 0.5 + size * 0.18
    x = x_left
    sep_w = stringWidth(NAV_SEPARATOR, font, size)
    for i, ((orig_label, dest), label) in enumerate(zip(items, labels)):
        color = hi if dest == active_dest else fg
        canvas_obj.setFillColor(color)
        canvas_obj.drawString(x, baseline, label)
        w = stringWidth(label, font, size)
        canvas_obj.linkRect("", dest, (x, y_bottom, x + w, y_bottom + bar_height), relative=0)
        x += w
        if i < len(items) - 1:
            canvas_obj.setFillColor(fg)
            canvas_obj.drawString(x, baseline, NAV_SEPARATOR)
            x += sep_w


# ── Brand Styles ──────────────────────────────────────────────────────────────

def get_brand_styles():
    """
    Return a complete StyleSheet with all standard brand ParagraphStyles.

    Call once per document and pass the result to all content builders.
    Adding new styles here makes them available to every PDF tool immediately.

    Returns:
        reportlab.lib.styles.StyleSheet1
    """
    styles = getSampleStyleSheet()

    # Schema: (name, font, size, color, spaceAfter, spaceBefore, extra_kwargs)
    # Leading is computed as size × 1.38 to match the original scripts.
    defs = [
        ("BrandHeadline",    _FONT_HEADLINE,  30,   INK_BLACK,   6,   0,  {}),
        ("BrandTitle",       _FONT_HEADLINE,  24,   INK_BLACK,   4,   0,  {}),
        ("BrandSectionHead", _FONT_BOLD,      11,   GRAPE_SODA,  6,  14,  {}),
        # Action title — a full-sentence takeaway that leads a section/exhibit.
        # Consulting standard: state the conclusion, not the topic.
        ("ActionTitle",      _FONT_BOLD,      12,   INK_BLACK,   6,  12,  {}),
        # So-what callout — one bold line stating the implication of the data.
        ("SoWhat",           _FONT_BOLD,       9,   MOLTEN_LAVA, 6,   4,  {"leftIndent": 12}),
        ("BrandSubHead",     _FONT_BOLD,       9.5, INK_BLACK,   3,   8,  {}),
        ("BrandDescription", _FONT_ITALIC,     9.5, GRAPHITE,    6,   0,  {}),
        ("BrandBody",        _FONT,            9,   INK_BLACK,   4,   0,  {}),
        ("BrandBodyBold",    _FONT_BOLD,       9,   INK_BLACK,   4,   0,  {}),
        ("BrandBodyIndent",  _FONT,            9,   INK_BLACK,   3,   0,  {"leftIndent": 12}),
        ("BrandSource",      _FONT_ITALIC,     7.5, TAUPE_GREY,  2,   0,  {}),
        ("BrandLegend",      _FONT,            8,   GRAPHITE,    2,   0,  {}),
        ("CoverTitle",       _FONT_HEADLINE,  36,   white,       8,   0,  {}),
        ("CoverSubtitle",    _FONT,           14,   ASH_GREY,    4,   0,  {}),
        # Table styles — wordWrap="CJK" prevents text overflow in narrow columns
        ("TableHeader",      _FONT_BOLD,       8,   white,       0,   0,  {"alignment": TA_CENTER, "wordWrap": "CJK"}),
        ("TableCell",        _FONT,            8,   INK_BLACK,   0,   0,  {"wordWrap": "CJK"}),
        ("TableCellBold",    _FONT_BOLD,       8,   INK_BLACK,   0,   0,  {}),
        ("ThemeItem",        _FONT,            9,   INK_BLACK,   6,   0,  {"leftIndent": 12}),
        # Memo styles — used by pdf_ic_memo_generator
        ("MemoPoint",        _FONT_BOLD,       9.5, DUSK_BLUE,   2,  10,  {}),
        ("RiskLabel",        _FONT_BOLD,       8.5, TOMATO_JAM,  2,   0,  {"leftIndent": 12}),
        ("SupportLabel",     _FONT_BOLD,       8.5, TURF_GREEN,  2,   0,  {"leftIndent": 12}),
        ("BulletItem",       _FONT,            9,   INK_BLACK,   3,   0,  {"leftIndent": 18, "bulletIndent": 6}),
        # Footnote style — numbered in-page citations rendered above footer line
        ("BrandFootnote",    _FONT_ITALIC,     6.5, TAUPE_GREY,  2,   0,  {"leftIndent": 12}),
    ]

    for name, font, size, color, after, before, extras in defs:
        styles.add(ParagraphStyle(
            name,
            fontName=font,
            fontSize=size,
            leading=round(size * 1.38, 1),
            textColor=color,
            spaceAfter=after,
            spaceBefore=before,
            **extras,
        ))

    return styles


# ── Brand Page Decorator ──────────────────────────────────────────────────────

class BrandPage:
    """
    Draws the branded cover page, header bar, and footer on every page.

    Replaces BrandPageTemplate (screener) and BrandPage (thesis scripts) —
    previously two slightly different implementations of the same class.

    Usage:
        brand = BrandPage(doc_title="SNOW — IC Thesis", section="Bull Case")
        doc.build(elements, onFirstPage=brand.on_page, onLaterPages=brand.on_page)

        # To update the section label mid-document (changes header text):
        brand.section = "Bear Case"

    Args:
        doc_title (str):        Short title shown in footer and cover footer bar.
        section (str):          Section label displayed in header bar (update between sections).
        header_color:           Accepted for backward compatibility but NO LONGER used to fill
                                 the header bar (2026-07-16, permanent) — the bar is always
                                 DEEP_SPACE, matching the nav strip directly above it, so the
                                 two read as one consistent dark block. Don't use this to
                                 color-code sections (e.g. bull/bear green/red) anymore; use an
                                 inline `<font color="...">` in the section's own body text instead.
        cover_accent_color:     Accepted for backward compatibility but NO LONGER used — the
                                 cover's horizontal accent band was removed (2026-07-16, it
                                 visually struck through the cover title text).
    """

    def __init__(
        self,
        doc_title: str,
        section: str = "",
        header_color=None,
        cover_accent_color=None,
        nav_items=None,
    ):
        self.doc_title          = doc_title
        self.section            = section
        self.header_color       = header_color or DEEP_SPACE
        self.cover_accent_color = cover_accent_color or FLAG_RED
        self.nav_items          = nav_items or []  # [(label, dest_name), ...], 2026-07-16
        self._page_no           = 0

    @property
    def header_height(self):
        """Total header bar height for THIS document: the 30pt section-color
        bar, plus the 15pt nav strip only when nav_items is non-empty
        (2026-07-18 — one-off research/thesis PDFs pass nav_items=[] to skip
        the nav bar entirely and reclaim that vertical space; screener/thesis-
        monitor reports keep nav_items populated and get the full HEADER_H,
        unaffected by this change)."""
        return (HEADER_H - NAV_H) + (NAV_H if self.nav_items else 0)

    def on_page(self, canvas_obj, doc):
        """Single callback for both first and later pages."""
        self._page_no += 1
        if self._page_no == 1:
            self._draw_cover(canvas_obj)
        else:
            self._draw_header(canvas_obj)
            self._draw_footer(canvas_obj)

    # ── Deferred-furniture API (for section-accurate headers) ────────────────
    # Use with a DocTemplate that draws header/footer in afterPage() so that
    # section markers (drawn as flowables) update self.section/header_color
    # BEFORE the page's header is painted. Fixes the classic ReportLab bug
    # where every page shows the LAST section's label.

    def on_page_cover_only(self, canvas_obj, doc):
        """pageBegin callback: paints only the page-1 cover background
        (must be under the cover text)."""
        if doc.page == 1:
            self._draw_cover(canvas_obj)

    def draw_furniture(self, canvas_obj, page_no: int):
        """Paint header + footer for a content page (call from afterPage)."""
        self._page_no = page_no
        self._draw_header(canvas_obj)
        self._draw_footer(canvas_obj)

    def _draw_cover(self, c):
        w, h = PAGE_W, PAGE_H
        # Full-page Deep Space background
        c.setFillColor(GRAPHITE)
        c.rect(0, 0, w, h, fill=1, stroke=0)
        # Flag Red left vertical stripe (8 pt wide)
        c.setFillColor(FLAG_RED)
        c.rect(0, 0, 8, h, fill=1, stroke=0)
        # 2026-07-16: removed the two horizontal accent bands that used to
        # sit at h*0.52 — they visually struck through the cover title text
        # (same fix as generate_screener_report.py's BrandPageTemplate._draw_
        # cover). User wants a clean cover, no lines crossing the title.
        # Steel Blue footer bar (left 55% of width)
        c.setFillColor(STEEL_BLUE)
        c.rect(0, 0, w * 0.55, 28, fill=1, stroke=0)
        # Document title in footer bar
        c.setFillColor(white)
        c.setFont(_FONT, 8)
        c.drawString(MARGIN, 10, f"{self.doc_title}  |  v1.0")

    def _draw_header(self, c):
        w, h = PAGE_W, PAGE_H
        # Nav strip (2026-07-16) — single-line clickable jump list, stacked
        # above the existing section-color bar. Matched by dest_name (derived
        # from self.section the same way the nav item's own dest_name was
        # built), not label text — robust even if a caller's nav_label
        # differs from the full section title.
        if self.nav_items:
            draw_nav_bar(
                c, self.nav_items, y_bottom=h - NAV_H, bar_height=NAV_H,
                max_width=CONTENT_W, active_dest=slugify_dest(self.section),
            )
        # Section bar, below the nav strip — ALWAYS the same dark color as
        # the nav strip (2026-07-16, permanent — not a per-document/per-
        # section default). Previously this used self.header_color, which a
        # caller (or a Section.header_color override) could set per section
        # for bull/bear color-coding; now that every page also carries the
        # dark nav strip directly above it, a differently-colored bar right
        # below reads as a visual mismatch, not a useful signal — user
        # confirmed after seeing it on BE/ONDS pages and asked for this to
        # be locked in for every future run, not just fixed on request.
        # self.header_color / cover_accent_color / Section.header_color are
        # still accepted (no signature break for existing callers) but no
        # longer affect the header bar's fill.
        hh = self.header_height
        bar_h = HEADER_H - NAV_H
        c.setFillColor(DEEP_SPACE)
        c.rect(0, h - hh, w, bar_h, fill=1, stroke=0)
        c.setFillColor(white)
        c.setFont(_FONT_BOLD, 8)
        c.drawString(MARGIN, h - hh + bar_h * 0.33, self.section.upper())

    def _draw_footer(self, c):
        w, h = PAGE_W, PAGE_H
        # Deep Space accent line across content width
        c.setStrokeColor(DEEP_SPACE)
        c.setLineWidth(2.5)
        c.line(MARGIN, FOOTER_Y, w - MARGIN, FOOTER_Y)
        # Document title left, page number right
        c.setFillColor(GRAPHITE)
        c.setFont(_FONT, 7)
        c.drawString(MARGIN, 8, self.doc_title)
        c.drawRightString(w - MARGIN, 8, f"{self._page_no:02d}")


# ── Brand Table Builder ───────────────────────────────────────────────────────

def build_brand_table(rows, columns, col_widths, styles,
                      header_color=None, alt_row_color=None):
    """
    Build a branded ReportLab Table from row data.

    Replaces build_screener_table() and build_table() across 6+ scripts —
    previously near-identical implementations with minor color differences.

    Args:
        rows (list[list]):      Data rows — each is a list of cell values (str).
        columns (list[str]):    Column header labels.
        col_widths (list[float]): Column widths in points. Must match len(columns).
        styles (StyleSheet1):   Brand stylesheet from get_brand_styles().
        header_color:           Override header bar fill. Default: GRAPE_SODA.
        alt_row_color:          Override alternating row fill. Default: SOFT_LINEN.

    Returns:
        reportlab.platypus.Table

    Input structure:
        rows        = [["AAPL", "$210.50", "+3.2%"], ["MSFT", "$390.10", "+1.8%"]]
        columns     = ["Ticker", "Price", "% Chg"]
        col_widths  = [80, 80, 80]   # must sum to <= CONTENT_W (540 pt)
    """
    hdr_color = header_color or GRAPE_SODA
    alt_color = alt_row_color or SOFT_LINEN

    # Build header row as Paragraph objects (supports rich text in headers)
    header_row = [Paragraph(str(col), styles["TableHeader"]) for col in columns]
    table_data = [header_row] + [
        [Paragraph(str(val), styles["TableCell"]) for val in row]
        for row in rows
    ]

    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        # Header row styling
        ("BACKGROUND",     (0, 0),  (-1, 0),   hdr_color),
        ("TEXTCOLOR",      (0, 0),  (-1, 0),   white),
        ("FONTNAME",       (0, 0),  (-1, 0),   _FONT_BOLD),
        ("FONTSIZE",       (0, 0),  (-1, 0),   8),
        ("ALIGN",          (0, 0),  (-1, 0),   "CENTER"),   # center all headers
        ("VALIGN",         (0, 0),  (-1, 0),   "MIDDLE"),   # vertically center header text
        # Body row styling
        ("FONTNAME",       (0, 1),  (-1, -1),  _FONT),
        ("FONTSIZE",       (0, 1),  (-1, -1),  8),
        ("TEXTCOLOR",      (0, 1),  (-1, -1),  INK_BLACK),
        # Alternating rows: white / SOFT_LINEN
        ("ROWBACKGROUNDS", (0, 1),  (-1, -1),  [white, alt_color]),
        # Border lines
        ("LINEBELOW",      (0, 0),  (-1, 0),   1,    hdr_color),
        ("LINEBELOW",      (0, -1), (-1, -1),  0.5,  ASH_GREY),
        ("LINEAFTER",      (0, 0),  (-2, -1),  0.25, ASH_GREY),
        # Cell padding — extra right padding on last column to prevent clipping
        ("TOPPADDING",     (0, 0),  (-1, -1),  4),
        ("BOTTOMPADDING",  (0, 0),  (-1, -1),  4),
        ("LEFTPADDING",    (0, 0),  (-1, -1),  6),
        ("RIGHTPADDING",   (0, 0),  (-1, -1),  6),
        ("RIGHTPADDING",   (-1, 0), (-1, -1),  8),  # extra margin on last col
        ("VALIGN",         (0, 1),  (-1, -1),  "MIDDLE"),
    ]))
    return t


# ── Footnote Separator ────────────────────────────────────────────────────────

def brand_hr(color=None, thickness=0.5, space_before=8, space_after=3):
    """
    Return a thin horizontal rule for use as a footnote separator.

    Render this immediately before a block of BrandFootnote paragraphs to
    visually separate per-page citations from the section body.

    Usage:
        from pdf_brand_utils import brand_hr
        elements.append(brand_hr())
        elements.append(Paragraph("[1]  Source: ...", styles["BrandFootnote"]))
    """
    return HRFlowable(
        width="100%",
        thickness=thickness,
        color=color or TAUPE_GREY,
        spaceAfter=space_after,
        spaceBefore=space_before,
    )
