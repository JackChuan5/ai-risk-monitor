"""Synthetic data with the same shape as the real fetchers.

Used for offline development and tests (`python -m pipeline.build --offline`).
The numbers are made up; the site shows a DEMO DATA banner when they are used.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .fetch import all_equity_tickers

LISTING = {"CRWV": "2025-03-28", "NBIS": "2024-10-21", "GEV": "2024-04-02"}


def _dates():
    return pd.bdate_range(config.HISTORY_START, pd.Timestamp.today().normalize())


def _shock_path(idx: pd.DatetimeIndex) -> pd.Series:
    """A stylised 'AI stress' factor: bear 2022, shock Jan/Apr 2025, wobble late 2026."""
    s = pd.Series(0.0, index=idx)
    for start, end, size in [("2022-01-03", "2022-10-14", -0.0025), ("2025-01-27", "2025-01-31", -0.03),
                             ("2025-04-02", "2025-04-09", -0.025), ("2026-10-15", "2026-11-20", -0.003)]:
        s[(idx >= start) & (idx <= end)] = size
    return s


def prices(seed=7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = _dates()
    n = len(idx)
    shock = _shock_path(idx).values
    vol_regime = 1 + 1.5 * (shock != 0)
    mkt = rng.normal(0.0004, 0.011, n) * vol_regime + shock * 0.5
    ai = rng.normal(0.0004, 0.012, n) * vol_regime + shock
    seg_beta = {"hyperscalers": 0.7, "compute": 1.4, "neocloud": 1.8, "power": 1.0}
    out = {}
    for t in all_equity_tickers():
        if t == config.BENCHMARK:
            r = mkt
        else:
            seg = next(k for k, v in config.SEGMENTS.items() if t in v["tickers"])
            b = seg_beta[seg]
            r = 0.9 * mkt + b * ai * 0.6 + rng.normal(0.0003, 0.012 * b, n)
        px = 100 * np.exp(np.cumsum(r))
        s = pd.Series(px, index=idx)
        if t in LISTING:
            s[s.index < LISTING[t]] = np.nan
        out[t] = s
    return pd.DataFrame(out)


def fred(seed=11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = _dates()
    n = len(idx)
    stress = pd.Series(np.where(_shock_path(idx).values != 0, 1.0, 0.0), index=idx).rolling(40, min_periods=1).mean().values

    def ou(mean, kappa, sigma, x0):
        x = np.empty(n)
        x[0] = x0
        for i in range(1, n):
            x[i] = x[i - 1] + kappa * (mean - x[i - 1]) + sigma * rng.normal()
        return x

    ig = ou(1.1, 0.01, 0.012, 1.1) + 0.5 * stress
    hy = ou(3.6, 0.01, 0.05, 3.8) + 2.0 * stress
    dgs10 = ou(3.6, 0.002, 0.05, 2.7)
    vix = np.clip(ou(17, 0.03, 0.9, 16) + 12 * stress, 9, None)
    return pd.DataFrame({
        "BAMLC0A0CM": ig, "BAMLH0A0HYM2": hy, "BAMLC0A4CBBB": ig * 1.3, "BAA10Y": ig * 1.4 + 0.2,
        "DFII10": dgs10 - 2.2, "DGS10": dgs10, "DGS2": dgs10 - ou(0.2, 0.01, 0.03, 0.3),
        "VIXCLS": vix, "VXNCLS": vix * 1.2 + 2 + 4 * stress,
    }, index=idx)


def fundamentals() -> pd.DataFrame:
    qs = pd.date_range("2017-03-31", pd.Timestamp.today(), freq="QE")
    rows = []
    for i, (t, base) in enumerate({"MSFT": 12, "GOOGL": 10, "AMZN": 14, "META": 6, "ORCL": 2}.items()):
        g = np.linspace(0, 1, len(qs)) ** 3
        capex = base * 1e9 * (1 + 9 * g)
        ocf = base * 1e9 * (3.0 + 4.5 * g) * (1.6 if t == "MSFT" else 1)
        debt = base * 5e9 * (1 + 3 * g * (2.5 if t in ("ORCL", "META") else 1))
        rows += [{"date": d, "ticker": t, "capex_ttm": c, "ocf_ttm": o, "debt": b}
                 for d, c, o, b in zip(qs, capex, ocf, debt)]
    return pd.DataFrame(rows)


def options(seed=3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=12)
    base = {"SPY": .15, "QQQ": .19, "SMH": .32, "NVDA": .45, "AVGO": .42, "MSFT": .24,
            "META": .33, "ORCL": .52, "CRWV": .95, "VST": .55}
    rows = []
    for d in days:
        for t, iv in base.items():
            v = iv * (1 + rng.normal(0, .04))
            rows.append({"date": d.date().isoformat(), "ticker": t, "expiry": "", "days": 30, "spot": 100,
                         "atm_iv": v, "put25_skew": v * rng.uniform(.08, .2),
                         "implied_move": v * np.sqrt(30 / 365) * 0.8, "rv21": v * rng.uniform(.7, 1.1)})
    return pd.DataFrame(rows)
