"""Universe, signals and weights for the AI Risk Index.

Everything that defines the index lives here, so the methodology can be
changed in one place and the website's methodology section stays in sync
(build.py exports this config to site/data/meta.json).
"""

HISTORY_START = "2019-01-01"   # first date we download
INDEX_START = "2021-01-01"     # first date the index is published (needs a warm-up window)

BENCHMARK = "SPY"

# Equity segments of the AI value chain. Each segment is an equal-weight basket.
SEGMENTS = {
    "hyperscalers": {
        "label": "Hyperscalers",
        "zh": "云厂商",
        "tickers": ["MSFT", "GOOGL", "AMZN", "META", "ORCL"],
        "blurb": "The buyers of AI compute. They fund the build-out from cash flow and, increasingly, bonds.",
    },
    "compute": {
        "label": "Compute & Semis",
        "zh": "算力芯片",
        "tickers": ["NVDA", "AMD", "AVGO", "TSM", "MU"],
        "blurb": "GPUs, custom accelerators, foundry and memory. Revenue here is hyperscaler capex.",
    },
    "neocloud": {
        "label": "Neocloud & Data Centers",
        "zh": "新云/数据中心",
        "tickers": ["CRWV", "NBIS", "EQIX", "DLR"],
        "blurb": "Leveraged GPU clouds and data-center landlords: the most debt-financed link in the chain.",
    },
    "power": {
        "label": "Power & Grid",
        "zh": "电力/电网",
        "tickers": ["VST", "CEG", "GEV", "VRT", "ETN"],
        "blurb": "Generators and electrical equipment priced for AI-driven load growth.",
    },
}

# Market-based signals computed for every equity segment.
# direction = +1 means a higher raw value is more stress.
# "short" is used where space is tight (heatmap rows, small screens).
EQUITY_SIGNALS = {
    "drawdown":     {"label": "Drawdown from 1y high",          "short": "Drawdown",      "direction": -1},
    "realized_vol": {"label": "21d realized volatility",        "short": "Realized vol",  "direction": +1},
    "rel_strength": {"label": "3m return vs S&P 500",           "short": "3m vs SPY",     "direction": -1},
    "breadth":      {"label": "Share of names below 50d MA",    "short": "Below 50d MA",  "direction": +1},
    "correlation":  {"label": "Avg pairwise correlation (63d)", "short": "Correlation",   "direction": +1},
}

# Funding & macro segment, from FRED (ICE BofA OAS series, Treasury yields, vol indices).
FRED_SERIES = {
    "BAMLC0A0CM":   "US investment-grade OAS",
    "BAMLH0A0HYM2": "US high-yield OAS",
    "BAMLC0A4CBBB": "US BBB OAS",
    "BAA10Y":       "Moody's Baa corporate yield minus 10y Treasury",
    "DFII10":       "10y real Treasury yield (TIPS)",
    "DGS10":        "10y Treasury yield",
    "DGS2":         "2y Treasury yield",
    "VIXCLS":       "VIX",
    "VXNCLS":       "Nasdaq-100 volatility index (VXN)",
}

# FRED only serves the ICE BofA OAS series from late 2023 onward, so ig_oas, hy_oas
# and hy_ig_gap have no z-score before ~Dec 2024 (they need 252 observations).
# baa_spread (Moody's, full history on FRED) is a *fallback*: it only counts on days
# when ig_oas has no z-score, so it fills 2021-2024 and drops out once the ICE data
# is long enough. Its level tracks the ICE spreads loosely (it is a long-maturity
# yield, so curve shape moves it too), which is why it is not used alongside them.
FUNDING_SIGNALS = {
    "ig_oas":      {"label": "IG credit spread",               "short": "IG OAS",       "direction": +1},
    "hy_oas":      {"label": "HY credit spread",               "short": "HY OAS",       "direction": +1},
    "hy_ig_gap":   {"label": "HY minus IG spread",             "short": "HY − IG",      "direction": +1},
    "baa_spread":  {"label": "Baa corporate spread (Moody's)", "short": "Baa spread",   "direction": +1,
                    "fallback_for": "ig_oas"},
    "real_yield":  {"label": "10y real yield (3m change)",     "short": "Real yield Δ3m", "direction": +1},
    "vxn_premium": {"label": "Tech vol premium (VXN - VIX)",   "short": "VXN − VIX",    "direction": +1},
}

# Quarterly fundamentals from SEC XBRL company facts.
SEC_COMPANIES = {
    "MSFT":  "0000789019",
    "GOOGL": "0001652044",
    "AMZN":  "0001018724",
    "META":  "0001326801",
    "ORCL":  "0001341439",
}
SEC_CONCEPTS = {
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "ocf":   ["NetCashProvidedByUsedInOperatingActivities"],
    # Oracle only tags its bonds as LongTermNotesAndLoans, hence the third fallback.
    "debt":  ["LongTermDebt", "LongTermDebtNoncurrent", "LongTermNotesAndLoans"],
}
FRED_LAG_DAYS = 1     # FRED posts day t's spreads on t+1, so day t uses the previous trading day's values
FILING_LAG_DAYS = 45  # a quarter's numbers enter the index 45 days after quarter end

CAPEX_SIGNALS = {
    "capex_to_ocf": {"label": "Hyperscaler capex / operating cash flow", "short": "Capex / OCF", "direction": +1},
    "debt_yoy":     {"label": "Hyperscaler debt growth (YoY)",           "short": "Debt YoY",    "direction": +1},
}

# Composite weights (must sum to 1). The capex-strain component is slow-moving
# and quarterly, so it gets a smaller weight.
WEIGHTS = {
    "hyperscalers": 0.20,
    "compute":      0.20,
    "neocloud":     0.15,
    "power":        0.10,
    "funding":      0.25,
    "capex":        0.10,
}

SEGMENT_LABELS = {
    **{k: v["label"] for k, v in SEGMENTS.items()},
    "funding": "Funding & Credit",
    "capex": "Capex Strain",
}
SEGMENT_ZH = {
    **{k: v["zh"] for k, v in SEGMENTS.items()},
    "funding": "融资/信用",
    "capex": "资本开支压力",
}

# Normalisation: each raw signal is z-scored against its own trailing window
# (no look-ahead), clipped, averaged, then mapped to 0-100 with the normal CDF.
Z_WINDOW = 756        # ~3 trading years
Z_MIN_PERIODS = 252   # need at least 1 year before a signal counts
Z_CLIP = 3.0

REGIMES = [  # (upper bound, name, colour key)
    (40, "Calm", "calm"),
    (60, "Normal", "normal"),
    (75, "Elevated", "elevated"),
    (101, "Stress", "stress"),
]

# Options snapshot universe (current-day implied vol; history accumulates in data/options_history.csv).
OPTIONS_TICKERS = ["SPY", "QQQ", "SMH", "NVDA", "AVGO", "MSFT", "META", "ORCL", "CRWV", "VST"]
OPTIONS_TARGET_DAYS = 30
OPTIONS_MIN_DAYS, OPTIONS_MAX_DAYS = 14, 75
OPTIONS_PUT_DELTA = -0.25

# Validation ("Does the index see trouble coming?")
BACKTEST_HORIZON = 63        # trading days ahead
BACKTEST_DD_THRESHOLD = 0.15  # "trouble" = max drawdown worse than 15% within the horizon

# Optional: public repo URL for the footer. In GitHub Actions it is inferred from GITHUB_REPOSITORY.
REPO_URL = ""

# Episodes annotated on the history chart.
EVENTS = [
    ("2022-01-03", "2022 rate shock begins"),
    ("2022-11-30", "ChatGPT launch"),
    ("2025-01-27", "DeepSeek shock"),
    ("2025-04-02", "Tariff announcement"),
]


def regime(score: float) -> tuple[str, str]:
    for upper, name, key in REGIMES:
        if score < upper:
            return name, key
    return REGIMES[-1][1], REGIMES[-1][2]
