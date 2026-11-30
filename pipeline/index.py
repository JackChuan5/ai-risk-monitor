"""Signals -> segment stress scores -> composite AI Risk Index.

Method
------
1. Each AI segment is an equal-weight basket (daily rebalanced) of its tickers.
2. For each segment we compute market signals (drawdown, realised vol,
   relative strength vs SPY, breadth, average pairwise correlation).
   The Funding segment uses credit spreads, real yields and the tech vol premium.
   The Capex segment uses hyperscaler capex / operating cash flow and debt growth.
3. Every raw signal is z-scored against its own trailing ~3-year window
   (rolling, so no future data leaks in), signed so that + means stress, clipped at +-3.
4. Segment z = mean of its signal z's; segment score = 100 * Phi(segment z).
5. Composite z = weighted mean of segment z's; AI Risk Index = 100 * Phi(composite z).
   A reading of 50 means "average stress for the trailing 3 years", 84 is ~+1 sigma.
"""
from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd
from scipy.stats import norm

from . import config


def rolling_z(s: pd.Series, direction: int = 1) -> pd.Series:
    m = s.rolling(config.Z_WINDOW, min_periods=config.Z_MIN_PERIODS).mean()
    sd = s.rolling(config.Z_WINDOW, min_periods=config.Z_MIN_PERIODS).std()
    z = direction * (s - m) / sd.replace(0, np.nan)
    return z.clip(-config.Z_CLIP, config.Z_CLIP)


def basket(prices: pd.DataFrame, tickers: list[str]) -> pd.Series:
    rets = prices[tickers].pct_change(fill_method=None)
    ew = rets.mean(axis=1, skipna=True)  # equal weight across names trading that day
    return (1 + ew.fillna(0)).cumprod()


def equity_signals(prices: pd.DataFrame, tickers: list[str]) -> pd.DataFrame:
    px = prices[tickers]
    b = basket(prices, tickers).ffill()
    rets = px.pct_change(fill_method=None)
    bench = prices[config.BENCHMARK]

    sig = pd.DataFrame(index=prices.index)
    sig["drawdown"] = b / b.rolling(252, min_periods=60).max() - 1
    sig["realized_vol"] = b.pct_change().rolling(21, min_periods=15).std() * np.sqrt(252)
    sig["rel_strength"] = b.pct_change(63) - bench.pct_change(63)
    ma50 = px.rolling(50, min_periods=40).mean()
    below = (px < ma50).where(ma50.notna())
    sig["breadth"] = below.sum(axis=1) / below.notna().sum(axis=1).replace(0, np.nan)
    pair_corrs = [rets[a].rolling(63, min_periods=40).corr(rets[c]) for a, c in combinations(tickers, 2)]
    sig["correlation"] = pd.concat(pair_corrs, axis=1).mean(axis=1) if pair_corrs else np.nan
    return sig


def align_daily(df: pd.DataFrame | None, idx: pd.DatetimeIndex) -> pd.DataFrame:
    """Forward-fill a (possibly lower-frequency or holiday-gapped) frame onto trading days."""
    if df is None or df.empty:
        return pd.DataFrame(index=idx)
    df = df.copy()
    df.index = pd.to_datetime(df.index)
    return df.reindex(idx.union(df.index)).sort_index().ffill().reindex(idx)


def funding_signals(fred: pd.DataFrame, idx: pd.DatetimeIndex) -> pd.DataFrame:
    """FRED series aligned to trading days (forward-filled). A missing series gives NaN, not a crash."""
    # Lag by config.FRED_LAG_DAYS trading days: only use values that were published by that evening.
    f = align_daily(fred, idx).shift(config.FRED_LAG_DAYS)
    col = lambda c: f[c] if c in f else pd.Series(np.nan, index=idx)
    sig = pd.DataFrame(index=idx)
    sig["ig_oas"] = col("BAMLC0A0CM")
    sig["hy_oas"] = col("BAMLH0A0HYM2")
    sig["hy_ig_gap"] = col("BAMLH0A0HYM2") - col("BAMLC0A0CM")
    sig["baa_spread"] = col("BAA10Y")
    sig["real_yield"] = col("DFII10").diff(63)
    sig["vxn_premium"] = col("VXNCLS") - col("VIXCLS")
    return sig


FILING_LAG_DAYS = config.FILING_LAG_DAYS
CAPEX_SIGNALS = config.CAPEX_SIGNALS
AGG_COLS = ["capex_ttm", "ocf_ttm", "debt", "n", "fcf_ttm", "capex_to_ocf", "debt_yoy"]


def capex_aggregate(fund: pd.DataFrame) -> pd.DataFrame:
    """Aggregate hyperscaler TTM capex, OCF, FCF and debt by calendar quarter end.

    A quarter only counts if every company has capex and OCF for it (a missing
    company is never summed as zero). Fiscal quarters are mapped to the calendar
    quarter they end in (Oracle's Aug/Nov/Feb/May, Microsoft's Sep/Dec/Mar/Jun).
    """
    if fund is None or fund.empty:
        return pd.DataFrame(columns=AGG_COLS, index=pd.DatetimeIndex([]))
    f = fund.copy()
    f["date"] = pd.to_datetime(f["date"])
    f = f.sort_values("date")
    f["q"] = f["date"].dt.to_period("Q")
    f["debt"] = f.groupby("ticker")["debt"].ffill()  # some filings omit the debt tag; carry the last value
    g = f.groupby(["q", "ticker"]).last().reset_index()
    n_all = len(config.SEC_COMPANIES)  # a company that failed entirely must not shrink the denominator
    strict_sum = lambda s: s.sum(min_count=n_all)  # NaN unless every company is present
    agg = g.groupby("q").agg(capex_ttm=("capex_ttm", strict_sum), ocf_ttm=("ocf_ttm", strict_sum),
                             debt=("debt", strict_sum), n=("ticker", "nunique"))
    agg = agg[(agg["n"] == n_all) & agg["capex_ttm"].notna() & agg["ocf_ttm"].notna()]
    if agg.empty:
        return pd.DataFrame(columns=AGG_COLS, index=pd.DatetimeIndex([]))
    # put on a complete quarterly calendar so "4 quarters ago" really is a year ago
    agg = agg.reindex(pd.period_range(agg.index.min(), agg.index.max(), freq="Q"))
    agg["fcf_ttm"] = agg["ocf_ttm"] - agg["capex_ttm"]
    agg["capex_to_ocf"] = agg["capex_ttm"] / agg["ocf_ttm"]
    agg["debt_yoy"] = agg["debt"] / agg["debt"].shift(4) - 1
    agg = agg.dropna(subset=["capex_ttm"])
    agg.index = agg.index.to_timestamp(how="end").normalize()
    return agg


def capex_signals(fund: pd.DataFrame, idx: pd.DatetimeIndex) -> pd.DataFrame:
    agg = capex_aggregate(fund)
    sig = pd.DataFrame(index=idx, columns=list(CAPEX_SIGNALS), dtype=float)
    if agg.empty:
        return sig
    known = agg[list(CAPEX_SIGNALS)].astype(float)
    known.index = known.index + pd.Timedelta(days=FILING_LAG_DAYS)  # no look-ahead: wait for the filing
    k = known.reindex(idx.union(known.index)).sort_index().ffill().reindex(idx)
    return k[list(CAPEX_SIGNALS)]


def signal_specs() -> dict[str, dict]:
    specs = {seg: config.EQUITY_SIGNALS for seg in config.SEGMENTS}
    specs["funding"] = config.FUNDING_SIGNALS
    specs["capex"] = CAPEX_SIGNALS
    return specs


def compute(prices: pd.DataFrame, fred: pd.DataFrame, fund: pd.DataFrame) -> dict:
    prices = prices.sort_index()
    idx = prices.index
    raw: dict[str, pd.DataFrame] = {}
    for seg, spec in config.SEGMENTS.items():
        raw[seg] = equity_signals(prices, [t for t in spec["tickers"] if t in prices])
    raw["funding"] = funding_signals(fred, idx)
    raw["capex"] = capex_signals(fund, idx)

    specs = signal_specs()
    z = {seg: pd.DataFrame({k: rolling_z(raw[seg][k], v["direction"]) for k, v in specs[seg].items()})
         for seg in raw}
    for seg, spec in specs.items():  # fallback signals only count when their primary has no z-score
        for k, v in spec.items():
            if v.get("fallback_for"):
                z[seg][k] = z[seg][k].where(z[seg][v["fallback_for"]].isna())
    seg_z = pd.DataFrame({seg: z[seg].mean(axis=1, skipna=True) for seg in z})

    w = pd.Series(config.WEIGHTS)
    seg_z = seg_z[list(w.index)].astype(float)
    avail = (seg_z.notna().astype(float) * w).sum(axis=1).replace(0.0, np.nan)
    weighted = seg_z.fillna(0.0) * w
    comp_z = weighted.sum(axis=1) / avail
    contrib = weighted.div(avail, axis=0)  # rows sum to comp_z

    start = config.INDEX_START
    keep = comp_z.index >= start
    return {
        "raw": {k: v[keep] for k, v in raw.items()},
        "z": {k: v[keep] for k, v in z.items()},
        "seg_z": seg_z[keep],
        "seg_score": (100 * pd.DataFrame(norm.cdf(seg_z), index=seg_z.index, columns=seg_z.columns))[keep].where(seg_z[keep].notna()),
        "comp_z": comp_z[keep],
        "composite": pd.Series(100 * norm.cdf(comp_z), index=comp_z.index)[keep].where(comp_z[keep].notna()),
        "contrib": contrib[keep],
        "baskets": pd.DataFrame({seg: basket(prices, [t for t in spec["tickers"] if t in prices]).ffill()
                                 for seg, spec in config.SEGMENTS.items()} | {"SPY": prices[config.BENCHMARK] / prices[config.BENCHMARK].iloc[0]})[keep],
        "ai_basket": basket(prices, sorted({t for s in config.SEGMENTS.values() for t in s["tickers"] if t in prices})).ffill(),
        "capex_agg": capex_aggregate(fund),
    }
