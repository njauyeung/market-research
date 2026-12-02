"""
brand_themes.py
Central theme registry for ALL branded output (PDF, PPTX, Excel, charts).

This is the single source of truth for colors and fonts. Two named themes are
available; the active theme is resolved (in priority order) from:
    1. The BRAND_THEME environment variable        (per-run override)
    2. .claude/memory/active_theme.json            (persistent user choice)
    3. The default: "meridian"

Every downstream brand module (pdf_brand_utils.py, chart_viz_utils.py,
pptx_brand_template.py, apply_brand_formatting.py) reads its colors from here
at import time. To change the look of every deliverable, switch the theme —
never edit hex values in the downstream files.

Switch themes:
    python3 .claude/tools/brand_themes.py set obsidian
    python3 .claude/tools/brand_themes.py list
    python3 .claude/tools/brand_themes.py show

Or per-run without persisting:
    BRAND_THEME=obsidian python3 my_report_script.py

Default: "meridian" resolves when no choice is persisted.

Theme design notes (July 2026, consulting-firm + brand-color research):
    meridian — "Midnight / Sapphire". McKinsey-inspired: near-black navy, deep
               sapphire blue signal (PayPal/Visa/IBM trust-blue lineage) used
               sparingly as the highlight, cool neutrals. Sans-serif only.
    obsidian — "Graphite / Tangerine". EY-Parthenon-inspired: dark warm
               graphite, vivid tangerine signal (Hermès/SoundCloud energy),
               slate secondary, warm stone neutrals.

    (Retired 2026-07-04: "flagship" Deep Space / Flag Red — user dropped it
    after theme review; see .claude/memory/brand_style.md Rejected Styles.)

All fonts are Arial — sans-serif only, no serif headlines (user directive).

Semantic color roles (identical keys across all themes):
    primary_dark      Covers, header bars, primary chart series
    secondary_accent  Sub-headers, secondary chart series, muted labels
    light_bg          Light panels, cover sub-bands, table header alt
    signal            THE accent — key data highlight; use on <10% of a page
    signal_dark       Dark counterpart of signal (secondary emphasis)
    bullish           Positive / beat / improving          (color-coded tables)
    bearish           Negative / miss / deteriorating      (color-coded tables)
    body_text         Body copy (near-black, never pure black)
    alt_row           Alternating table row fill
    page_bg           Page / slide background (warm or cool off-white)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

# ── Paths ─────────────────────────────────────────────────────────────────────
_MEMORY_DIR  = Path(__file__).parent.parent / "memory"
_ACTIVE_FILE = _MEMORY_DIR / "active_theme.json"

DEFAULT_THEME = "meridian"

# ── Font stacks (Arial only — sans-serif everywhere, per user directive) ─────
_FONT_ROOT = "/System/Library/Fonts/Supplemental"

ARIAL_STACK = {
    "body":        ("Arial",            f"{_FONT_ROOT}/Arial.ttf"),
    "bold":        ("Arial-Bold",       f"{_FONT_ROOT}/Arial Bold.ttf"),
    "italic":      ("Arial-Italic",     f"{_FONT_ROOT}/Arial Italic.ttf"),
    "bold_italic": ("Arial-BoldItalic", f"{_FONT_ROOT}/Arial Bold Italic.ttf"),
}

# ── Theme Registry ────────────────────────────────────────────────────────────

THEMES: dict = {

    # ── Theme 1: MERIDIAN — Midnight / Sapphire (McKinsey-inspired) ─────────
    # Signal darkened 2026-07-04 (was Electric Blue #2251FF) — deeper royal
    # blue in the PayPal/Visa/IBM trust-blue lineage; still pops on white.
    "meridian": {
        "display_name": "Meridian — Midnight / Sapphire",
        "inspiration":  "McKinsey's modern identity: near-black navy, deep sapphire signal used sparingly, cool neutrals. Sans-serif only.",
        "roles": {
            "primary_dark":     "#051C2C",  # Midnight
            "secondary_accent": "#0E6BA8",  # Cerulean
            "light_bg":         "#E8F0F7",  # Mist
            "signal":           "#1D4ED8",  # Sapphire
            "signal_dark":      "#10239E",  # Indigo Ink
            "bullish":          "#077D55",  # Pine
            "bearish":          "#B42318",  # Brick
            "body_text":        "#212B36",  # Ink
            "alt_row":          "#F1F6FA",  # Cloud
            "page_bg":          "#FBFCFD",  # Frost
        },
        "color_names": {
            "primary_dark": "Midnight",    "secondary_accent": "Cerulean",
            "light_bg": "Mist",            "signal": "Sapphire",
            "signal_dark": "Indigo Ink",   "bullish": "Pine",
            "bearish": "Brick",            "body_text": "Ink",
            "alt_row": "Cloud",            "page_bg": "Frost",
        },
        "chart_palette": ["#051C2C", "#1D4ED8", "#0E6BA8", "#A5C8E4",
                          "#10239E", "#077D55"],
        "fonts": {
            "family": "Arial", "headline_family": "Arial",
            "pdf": {**ARIAL_STACK},
        },
    },

    # ── Theme 2: OBSIDIAN — Graphite / Tangerine (EY-Parthenon-inspired) ────
    # Signal brightened 2026-07-04 (was Amber #E8A000 / Burnt Orange #B34700)
    # — vivid tangerine + ember, Hermès/SoundCloud energy, same hue family.
    "obsidian": {
        "display_name": "Obsidian — Graphite / Tangerine",
        "inspiration":  "EY-Parthenon: dark warm graphite anchor, vivid tangerine signal, slate secondary, warm stone neutrals.",
        "roles": {
            "primary_dark":     "#2E2E38",  # Graphite
            "secondary_accent": "#5C6B7A",  # Slate
            "light_bg":         "#F0EDE6",  # Stone
            "signal":           "#F97316",  # Tangerine
            "signal_dark":      "#C2410C",  # Ember
            "bullish":          "#1E7A46",  # Verdant
            "bearish":          "#B3261E",  # Cinnabar
            "body_text":        "#26262E",  # Ink Slate
            "alt_row":          "#F6F4EF",  # Parchment
            "page_bg":          "#FBFAF7",  # Bone
        },
        "color_names": {
            "primary_dark": "Graphite",    "secondary_accent": "Slate",
            "light_bg": "Stone",           "signal": "Tangerine",
            "signal_dark": "Ember",        "bullish": "Verdant",
            "bearish": "Cinnabar",         "body_text": "Ink Slate",
            "alt_row": "Parchment",        "page_bg": "Bone",
        },
        "chart_palette": ["#2E2E38", "#F97316", "#5C6B7A", "#C2410C",
                          "#1E7A46", "#C8C4B8"],
        "fonts": {
            "family": "Arial", "headline_family": "Arial",
            "pdf": {**ARIAL_STACK},
        },
    },
}

# ── Excel financial-model conventions (theme-INDEPENDENT — IB standard) ──────
# These are universal Wall Street conventions and never change with the theme:
#   blue = hardcoded input, black = same-sheet formula, green = cross-sheet
#   link, purple = external file link, red = negative / error.
EXCEL_MODEL_COLORS = {
    "input":     "FF0070C0",   # blue      — hardcoded inputs / assumptions
    "formula":   "FF000000",   # black     — same-sheet formulas
    "link":      "FF008000",   # green     — links to other sheets
    "external":  "FF7030A0",   # purple    — links to other files
    "negative":  "FFC00000",   # red       — negative / error values
}


# ── Resolution ────────────────────────────────────────────────────────────────

def get_active_theme_name() -> str:
    """Resolve the active theme name: env var > memory file > default."""
    env = os.environ.get("BRAND_THEME", "").strip().lower()
    if env in THEMES:
        return env
    try:
        data = json.loads(_ACTIVE_FILE.read_text())
        name = str(data.get("active", "")).strip().lower()
        if name in THEMES:
            return name
    except Exception:
        pass
    return DEFAULT_THEME


def get_active_theme() -> dict:
    """Return the full active theme dict (roles, chart_palette, fonts, names)."""
    return THEMES[get_active_theme_name()]


def set_active_theme(name: str) -> str:
    """Persist the active theme choice to .claude/memory/active_theme.json."""
    name = name.strip().lower()
    if name not in THEMES:
        raise ValueError(f"Unknown theme '{name}'. Available: {', '.join(THEMES)}")
    _MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    _ACTIVE_FILE.write_text(json.dumps({"active": name}, indent=2))
    return name


def list_themes() -> list:
    """Return [(key, display_name, is_active), ...] for all themes."""
    active = get_active_theme_name()
    return [(k, v["display_name"], k == active) for k, v in THEMES.items()]


# ── Color helpers ─────────────────────────────────────────────────────────────

def relative_luminance(hex_color: str) -> float:
    """WCAG relative luminance of a hex color (0=black, 1=white)."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    def lin(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def is_dark(hex_color: str, threshold: float = 0.30) -> bool:
    """True if white text is the right label color on this fill."""
    return relative_luminance(hex_color) < threshold


def label_color_on(hex_fill: str, dark_text: str = "#2E2E2E") -> str:
    """Return '#FFFFFF' or the theme body color for text placed on hex_fill."""
    return "#FFFFFF" if is_dark(hex_fill) else dark_text


def to_reportlab(hex_color: str):
    """Convert '#RRGGBB' to a reportlab HexColor (lazy import)."""
    from reportlab.lib.colors import HexColor
    return HexColor(hex_color)


def to_rgbcolor(hex_color: str):
    """Convert '#RRGGBB' to a python-pptx RGBColor (lazy import)."""
    from pptx.dml.color import RGBColor
    h = hex_color.lstrip("#")
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def to_argb(hex_color: str) -> str:
    """Convert '#RRGGBB' to openpyxl 'FFRRGGBB'."""
    return "FF" + hex_color.lstrip("#").upper()


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    args = sys.argv[1:]
    cmd = args[0] if args else "show"

    if cmd == "list":
        for key, display, active in list_themes():
            marker = "  ← ACTIVE" if active else ""
            print(f"  {key:<10} {display}{marker}")
    elif cmd == "set" and len(args) > 1:
        chosen = set_active_theme(args[1])
        print(f"Active theme set to: {chosen} ({THEMES[chosen]['display_name']})")
        print("Re-run any generator script — it will pick up the new theme automatically.")
    elif cmd == "show":
        name  = get_active_theme_name()
        theme = THEMES[name]
        print(f"Active theme: {name} — {theme['display_name']}")
        print(f"  {theme['inspiration']}")
        for role, hexv in theme["roles"].items():
            print(f"  {role:<18} {hexv}  {theme['color_names'][role]}")
        print(f"  chart_palette      {', '.join(theme['chart_palette'])}")
        print(f"  fonts              body={theme['fonts']['family']}, headline={theme['fonts']['headline_family']}")
    else:
        print("Usage: brand_themes.py [list | show | set <meridian|obsidian>]")
