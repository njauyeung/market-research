"""
theme_mapper.py
Deterministic sector/industry -> short investment-theme tag, used to give
every row in a screener report table (not just the top-5 write-ups) a
scannable 2-4 word theme instead of the raw GICS-style industry string.

Why this exists (2026-07-15): the screener report already carries Sector and
Industry as columns, but industry strings are numerous (140+ distinct values
in company_reference_cache.csv), granular, and often too long to render on
one line ("Semiconductor Equipment & Materials", "Drug Manufacturers -
Specialty & Generic"). Scanning 25 rows of raw industry text doesn't surface
the handful of narratives actually driving a screener's names that day. This
module buckets every industry into one of ~35 broader, business-framed theme
tags so the pattern (e.g. "AI Infrastructure" appearing 6 times in a 25-row
table) is visible at a glance.

This is a static classification, not researched catalyst text — it will not
know that a specific ticker is a merger target or a clinical-trial catalyst
(that's what the top-5 write-ups are for). Don't extend this module to encode
per-ticker facts; extend the theme_top5 write-up dict for that instead.

Usage:
    from theme_mapper import get_theme
    get_theme(sector="Technology", industry="Semiconductors")  # "Semiconductors & AI Hardware"
    get_theme(sector="", industry="", quote_type="ETF")         # "ETF / Fund"
"""

# industry (exact match, as it appears in company_reference_cache.csv) -> theme tag.
# Grouped by rough narrative area in comments for maintainability; add new
# industries here as they show up unmapped (see _FALLBACK_BY_SECTOR below for
# what an unmapped industry renders as in the meantime).
_INDUSTRY_THEME = {
    # ── AI / semiconductors / hardware infrastructure ──────────────────────
    "Semiconductors": "Semiconductors & AI Hardware",
    "Semiconductor Equipment & Materials": "Semiconductors & AI Hardware",
    "Computer Hardware": "AI Infrastructure Hardware",
    "Communication Equipment": "AI Infrastructure Hardware",
    "Electronic Components": "AI Infrastructure Hardware",
    "Electronics & Computer Distribution": "AI Infrastructure Hardware",
    "Scientific & Technical Instruments": "AI Infrastructure Hardware",
    "Information Technology Services": "Enterprise Software & Cloud",
    "Software - Infrastructure": "Enterprise Software & Cloud",
    "Software - Application": "Enterprise Software & Cloud",
    "Internet Content & Information": "Internet & Digital Platforms",
    "Internet Retail": "Internet & Digital Platforms",
    "Electronic Gaming & Multimedia": "Internet & Digital Platforms",
    "Consumer Electronics": "Consumer Tech Hardware",

    # ── Energy — oil/gas/coal/uranium ───────────────────────────────────────
    "Oil & Gas Drilling": "Energy — Oil & Gas",
    "Oil & Gas E&P": "Energy — Oil & Gas",
    "Oil & Gas Equipment & Services": "Energy — Oil & Gas",
    "Oil & Gas Integrated": "Energy — Oil & Gas",
    "Oil & Gas Midstream": "Energy — Oil & Gas",
    "Oil & Gas Refining & Marketing": "Energy — Oil & Gas",
    "Thermal Coal": "Energy — Oil & Gas",
    "Uranium": "Energy — Nuclear/Uranium",

    # ── Energy transition / renewables ──────────────────────────────────────
    "Solar": "Energy Transition",
    "Utilities - Renewable": "Energy Transition",

    # ── Utilities (rate-sensitive, regulated) ───────────────────────────────
    "Utilities - Diversified": "Regulated Utilities",
    "Utilities - Independent Power Producers": "Regulated Utilities",
    "Utilities - Regulated Electric": "Regulated Utilities",
    "Utilities - Regulated Gas": "Regulated Utilities",
    "Utilities - Regulated Water": "Regulated Utilities",

    # ── Financials — banks/capital markets/insurance (rate-sensitive) ──────
    "Banks - Diversified": "Rate-Sensitive Financials",
    "Banks - Regional": "Rate-Sensitive Financials",
    "Credit Services": "Rate-Sensitive Financials",
    "Mortgage Finance": "Rate-Sensitive Financials",
    "Capital Markets": "Rate-Sensitive Financials",
    "Asset Management": "Rate-Sensitive Financials",
    "Financial Data & Stock Exchanges": "Rate-Sensitive Financials",
    "Financial Conglomerates": "Rate-Sensitive Financials",
    "Insurance - Diversified": "Insurance",
    "Insurance - Life": "Insurance",
    "Insurance - Property & Casualty": "Insurance",
    "Insurance - Reinsurance": "Insurance",
    "Insurance - Specialty": "Insurance",
    "Insurance Brokers": "Insurance",

    # ── Real estate (rate-sensitive) ────────────────────────────────────────
    "REIT - Diversified": "REIT / Real Estate",
    "REIT - Healthcare Facilities": "REIT / Real Estate",
    "REIT - Hotel & Motel": "REIT / Real Estate",
    "REIT - Industrial": "REIT / Real Estate",
    "REIT - Mortgage": "REIT / Real Estate",
    "REIT - Office": "REIT / Real Estate",
    "REIT - Residential": "REIT / Real Estate",
    "REIT - Retail": "REIT / Real Estate",
    "REIT - Specialty": "REIT / Real Estate",
    "Real Estate - Development": "REIT / Real Estate",
    "Real Estate - Diversified": "REIT / Real Estate",
    "Real Estate Services": "REIT / Real Estate",

    # ── Healthcare / biotech / pharma ───────────────────────────────────────
    "Biotechnology": "Biotech / Clinical-Stage",
    "Drug Manufacturers - General": "Pharma",
    "Drug Manufacturers - Specialty & Generic": "Pharma",
    "Diagnostics & Research": "Healthcare Services",
    "Health Information Services": "Healthcare Services",
    "Healthcare Plans": "Healthcare Services",
    "Medical Care Facilities": "Healthcare Services",
    "Medical Devices": "Medical Devices & Supplies",
    "Medical Distribution": "Medical Devices & Supplies",
    "Medical Instruments & Supplies": "Medical Devices & Supplies",
    "Pharmaceutical Retailers": "Healthcare Services",

    # ── Industrials / defense / machinery ───────────────────────────────────
    "Aerospace & Defense": "Defense / Aerospace",
    "Engineering & Construction": "Industrials & Machinery",
    "Farm & Heavy Construction Machinery": "Industrials & Machinery",
    "Specialty Industrial Machinery": "Industrials & Machinery",
    "Electrical Equipment & Parts": "Industrials & Machinery",
    "Metal Fabrication": "Industrials & Machinery",
    "Conglomerates": "Industrials & Machinery",
    "Building Products & Equipment": "Building Products",
    "Residential Construction": "Building Products",
    "Industrial Distribution": "Industrials & Machinery",
    "Pollution & Treatment Controls": "Industrials & Machinery",
    "Waste Management": "Industrials & Machinery",
    "Security & Protection Services": "Industrials & Machinery",
    "Rental & Leasing Services": "Industrials & Machinery",
    "Specialty Business Services": "Business & Staffing Services",
    "Staffing & Employment Services": "Business & Staffing Services",
    "Consulting Services": "Business & Staffing Services",

    # ── Transportation / logistics ──────────────────────────────────────────
    "Airlines": "Transportation & Logistics",
    "Airports & Air Services": "Transportation & Logistics",
    "Integrated Freight & Logistics": "Transportation & Logistics",
    "Marine Shipping": "Transportation & Logistics",
    "Railroads": "Transportation & Logistics",
    "Trucking": "Transportation & Logistics",

    # ── Autos ────────────────────────────────────────────────────────────────
    "Auto & Truck Dealerships": "Autos",
    "Auto Manufacturers": "Autos",
    "Auto Parts": "Autos",
    "Recreational Vehicles": "Autos",

    # ── Materials / mining / metals ─────────────────────────────────────────
    "Chemicals": "Materials & Mining",
    "Specialty Chemicals": "Materials & Mining",
    "Agricultural Inputs": "Materials & Mining",
    "Copper": "Materials & Mining",
    "Gold": "Precious Metals",
    "Silver": "Precious Metals",
    "Other Precious Metals & Mining": "Precious Metals",
    "Other Industrial Metals & Mining": "Materials & Mining",
    "Steel": "Materials & Mining",
    "Lumber & Wood Production": "Materials & Mining",
    "Packaging & Containers": "Materials & Mining",

    # ── Consumer cyclical ────────────────────────────────────────────────────
    "Apparel Manufacturing": "Consumer Discretionary",
    "Apparel Retail": "Consumer Discretionary",
    "Footwear & Accessories": "Consumer Discretionary",
    "Luxury Goods": "Consumer Discretionary",
    "Specialty Retail": "Consumer Discretionary",
    "Home Improvement Retail": "Consumer Discretionary",
    "Discount Stores": "Consumer Discretionary",
    "Furnishings Fixtures & Appliances": "Consumer Discretionary",
    "Furnishings, Fixtures & Appliances": "Consumer Discretionary",
    "Leisure": "Travel & Leisure",
    "Lodging": "Travel & Leisure",
    "Resorts & Casinos": "Travel & Leisure",
    "Gambling": "Travel & Leisure",
    "Travel Services": "Travel & Leisure",
    "Restaurants": "Travel & Leisure",
    "Entertainment": "Media & Entertainment",
    "Broadcasting": "Media & Entertainment",
    "Publishing": "Media & Entertainment",
    "Advertising Agencies": "Media & Entertainment",
    "Personal Services": "Consumer Discretionary",
    "Education & Training Services": "Consumer Discretionary",

    # ── Consumer defensive ───────────────────────────────────────────────────
    "Beverages - Brewers": "Consumer Staples",
    "Beverages - Non-Alcoholic": "Consumer Staples",
    "Beverages - Wineries & Distilleries": "Consumer Staples",
    "Packaged Foods": "Consumer Staples",
    "Food Distribution": "Consumer Staples",
    "Grocery Stores": "Consumer Staples",
    "Household & Personal Products": "Consumer Staples",
    "Tobacco": "Consumer Staples",
    "Farm Products": "Consumer Staples",

    # ── Telecom ──────────────────────────────────────────────────────────────
    "Telecom Services": "Telecom",

    # ── Textiles / tools (small industrial/consumer overlap) ───────────────
    "Textile Manufacturing": "Consumer Discretionary",
    "Tools & Accessories": "Industrials & Machinery",
    "Business Equipment & Supplies": "Industrials & Machinery",

    # ── Shell / special situations ──────────────────────────────────────────
    "Shell Companies": "Special Situation / Shell",
}

# Sector-level fallback for any industry not in the table above (keeps the
# theme column populated rather than blank while the table gets extended).
_FALLBACK_BY_SECTOR = {
    "Technology": "Enterprise Software & Cloud",
    "Communication Services": "Media & Entertainment",
    "Consumer Cyclical": "Consumer Discretionary",
    "Consumer Defensive": "Consumer Staples",
    "Energy": "Energy — Oil & Gas",
    "Financial Services": "Rate-Sensitive Financials",
    "Healthcare": "Healthcare Services",
    "Industrials": "Industrials & Machinery",
    "Real Estate": "REIT / Real Estate",
    "Basic Materials": "Materials & Mining",
    "Utilities": "Regulated Utilities",
}

# Non-equity quote types (ETF, FX, futures, etc.) don't have a GICS sector at
# all — company_reference.py leaves sector/industry blank for these by design
# (see its _NON_EQUITY_QUOTE_TYPES). Give them their own theme tags instead of
# falling through to "Uncategorized".
_THEME_BY_QUOTE_TYPE = {
    "ETF": "ETF / Fund",
    "MUTUALFUND": "ETF / Fund",
    "INDEX": "Index",
    "CURRENCY": "FX",
    "FUTURE": "Futures / Commodity",
    "CRYPTOCURRENCY": "Crypto",
}

_UNCATEGORIZED = "Uncategorized"


def get_theme(sector: str = "", industry: str = "", quote_type: str = "") -> str:
    """Return a short (2-4 word) investment-theme tag for a row.

    Lookup order: exact industry match -> sector fallback -> quote_type
    (non-equity) -> "Uncategorized". Never raises — always returns a string
    so the Theme column is never blank.
    """
    industry = (industry or "").strip()
    sector = (sector or "").strip()
    quote_type = (quote_type or "").strip().upper()

    if industry in _INDUSTRY_THEME:
        return _INDUSTRY_THEME[industry]
    if sector in _FALLBACK_BY_SECTOR:
        return _FALLBACK_BY_SECTOR[sector]
    if quote_type in _THEME_BY_QUOTE_TYPE:
        return _THEME_BY_QUOTE_TYPE[quote_type]
    return _UNCATEGORIZED


if __name__ == "__main__":
    # Coverage check against the live cache — run after adding new industries
    # to company_reference_cache.csv to catch anything falling through to the
    # sector fallback silently.
    import sys
    from pathlib import Path
    import pandas as pd

    cache_path = Path(__file__).parent / "company_reference_cache.csv"
    if not cache_path.exists():
        print("No company_reference_cache.csv found — nothing to check.")
        sys.exit(0)

    df = pd.read_csv(cache_path, dtype=str, keep_default_na=False)
    unmapped = sorted(
        i for i in df["industry"].unique() if i and i not in _INDUSTRY_THEME
    )
    if unmapped:
        print(f"{len(unmapped)} industries not explicitly mapped (using sector fallback):")
        for i in unmapped:
            print(f"  - {i}")
    else:
        print("Every industry in the cache has an explicit theme mapping.")
