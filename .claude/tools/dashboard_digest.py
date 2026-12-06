"""
dashboard_digest.py
Parses a0_dashboard.py's daily HTML dashboard output back into structured data —
the read path that complements a0_dashboard.py's write path. Lets an agent turn
the KPI-tile dashboard into a narrative briefing without re-deriving values from
raw CSVs (single source of truth stays a0_dashboard.py's own tile math).

Usage:
    from dashboard_digest import extract_digest, latest_dashboard_path

    path = latest_dashboard_path()          # newest file in 02. Outputs/D. Dashboard/
    digest = extract_digest(path)
    # digest = {
    #   "as_of_file": "2026-07-23",
    #   "sections": {
    #     "gdp": {"title": "GDP", "desc": "...", "tiles": [
    #         {"label": "Manufacturing Orders", "series_id": "AMTMNO", "value": "...",
    #          "delta": "...", "direction": "bullish|bearish|neutral", "meta": "..."},
    #         ...
    #     ]},
    #     ...
    #   }
    # }

Only reads the tile-grid KPI cards (label/value/delta/meta) — chart SVGs/JSON
and screener data tables are not parsed (out of scope for a text briefing).
"""

import glob
import json
import os
import re

from bs4 import BeautifulSoup

DASHBOARD_DIR = os.path.join("02. Outputs", "D. Dashboard")

SECTION_ORDER = ["gdp", "labor", "housing", "liquidity", "interest-rates",
                 "consumer", "equities", "commodities", "energy", "screener-highlights"]


def latest_dashboard_path(root: str = ".") -> str:
    """Newest daily_dashboard.html by filename date (YYYY-MM-DD prefix)."""
    files = glob.glob(os.path.join(root, DASHBOARD_DIR, "*_daily_dashboard.html"))
    if not files:
        raise FileNotFoundError(f"No dashboard HTML found under {DASHBOARD_DIR}")
    files.sort(key=lambda p: os.path.basename(p)[:10])
    return files[-1]


def _parse_tile(tile_div) -> dict:
    label = tile_div.select_one(".tile-label")
    value_div = tile_div.select_one(".tile-value")
    meta = tile_div.select_one(".tile-meta")
    missing = tile_div.select_one(".tile-missing")

    label_text = label.get_text(strip=True) if label else ""
    if missing:
        return {"label": label_text, "series_id": None, "value": None,
                "delta": None, "direction": "neutral", "meta": "No data on disk"}

    delta_span = value_div.select_one(".tile-delta") if value_div else None
    direction = "neutral"
    delta_text = None
    if delta_span:
        classes = delta_span.get("class", [])
        for cls in ("bullish", "bearish", "neutral"):
            if cls in classes:
                direction = cls
        delta_text = delta_span.get_text(strip=True)

    # Value text is everything in .tile-value except the delta span.
    value_text = ""
    if value_div:
        value_text = value_div.contents[0].strip() if value_div.contents else ""
        if not value_text:
            # Fallback: full text minus the delta span's text.
            full = value_div.get_text(strip=True)
            value_text = full.replace(delta_text or "", "").strip()

    meta_text = meta.get_text(strip=True) if meta else ""
    series_id = meta_text.split(" · ")[0] if meta_text else None

    return {
        "label": label_text,
        "series_id": series_id,
        "value": value_text,
        "delta": delta_text,
        "direction": direction,
        "meta": meta_text,
    }


def extract_digest(html_path: str) -> dict:
    with open(html_path, "r", encoding="utf-8") as f:
        soup = BeautifulSoup(f.read(), "html.parser")

    basename = os.path.basename(html_path)
    as_of_file = basename[:10]

    sections = {}
    for section_id in SECTION_ORDER:
        sec = soup.select_one(f"section.section#{section_id}")
        if sec is None:
            continue
        h2 = sec.select_one("h2")
        desc = sec.select_one(".section-desc")
        tiles = []
        # Only direct tile-grid tiles at this section's own level (not nested
        # subsections, which screener-highlights/commodities use for tables).
        for tile_grid in sec.find_all("div", class_="tile-grid", recursive=False):
            for tile in tile_grid.find_all("div", class_="tile", recursive=False):
                tiles.append(_parse_tile(tile))

        subsections = []
        for sub in sec.find_all("div", class_="subsection"):
            sub_h3 = sub.select_one("h3")
            sub_tiles = []
            for tile_grid in sub.find_all("div", class_="tile-grid", recursive=False):
                for tile in tile_grid.find_all("div", class_="tile", recursive=False):
                    sub_tiles.append(_parse_tile(tile))
            table_rows = len(sub.select(".data-table tbody tr"))
            subsections.append({
                "title": sub_h3.get_text(strip=True) if sub_h3 else "",
                "tiles": sub_tiles,
                "table_rows": table_rows,
            })

        sections[section_id] = {
            "title": h2.get_text(strip=True) if h2 else section_id,
            "desc": desc.get_text(strip=True) if desc else "",
            "tiles": tiles,
            "subsections": subsections,
        }

    return {"as_of_file": as_of_file, "source_file": basename, "sections": sections}


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else latest_dashboard_path()
    digest = extract_digest(path)
    print(json.dumps(digest, indent=2))
