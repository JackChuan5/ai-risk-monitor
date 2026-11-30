"""Does the index carry information? Compare index readings with what the
AI basket did *afterwards* (forward return, forward realised vol, forward max drawdown).

Because every z-score uses only trailing data, each index value was knowable
on its date, so this is a fair (if short) out-of-sample check. Forward windows
overlap, so the statistics are autocorrelated; treat them as descriptive.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from . import config

H = config.BACKTEST_HORIZON
DD = config.BACKTEST_DD_THRESHOLD


def forward_stats(level: pd.Series, h: int = H) -> pd.DataFrame:
    r = level.pct_change()
    fwd_ret = level.shift(-h) / level - 1
    fwd_vol = r.rolling(h, min_periods=h).std().shift(-h) * np.sqrt(252)  # vol of r[t+1 .. t+h]
    vals = level.values
    mdd = np.full(len(vals), np.nan)
    for i in range(len(vals) - h):
        window = vals[i:i + h + 1]  # today's close is the starting peak
        mdd[i] = (window / np.maximum.accumulate(window) - 1).min()
    return pd.DataFrame({"fwd_ret": fwd_ret, "fwd_vol": fwd_vol, "fwd_mdd": mdd}, index=level.index)


def _bucket_names() -> list[str]:
    names, lo = [], 0
    for upper, name, _ in config.REGIMES:
        names.append(f"{name} ({lo}+)" if upper > 100 else (f"{name} (<{upper})" if lo == 0 else f"{name} ({lo}-{upper})"))
        lo = upper
    return names


def run(composite: pd.Series, ai_basket: pd.Series) -> dict:
    fs = forward_stats(ai_basket.reindex(composite.index).ffill())
    df = pd.concat([composite.rename("score"), fs], axis=1).dropna()
    if len(df) < 100:
        return {"n": int(len(df)), "buckets": [], "stats": {}, "reading": []}
    bins = [0] + [u for u, _, _ in config.REGIMES]
    keys = [k for _, _, k in config.REGIMES]
    df["bucket"] = pd.cut(df["score"], bins=bins, labels=_bucket_names(), right=False)
    base_dd = float((df["fwd_mdd"] < -DD).mean())
    rows = []
    for (name, g), key in zip(df.groupby("bucket", observed=False), keys):
        if g.empty:
            rows.append({"bucket": name, "key": key, "days": 0})
            continue
        rows.append({
            "bucket": name, "key": key, "days": int(len(g)),
            "fwd_ret": float(g["fwd_ret"].mean()),
            "fwd_vol": float(g["fwd_vol"].mean()),
            "fwd_mdd": float(g["fwd_mdd"].mean()),
            "p_dd15": float((g["fwd_mdd"] < -DD).mean()),
        })
    hi = df[df["score"] >= config.REGIMES[1][0]]  # Elevated or Stress
    lo = df[df["score"] < config.REGIMES[0][0]]   # Calm
    stats = {
        "spearman_fwd_vol": float(spearmanr(df["score"], df["fwd_vol"]).statistic),
        "spearman_fwd_mdd": float(spearmanr(df["score"], df["fwd_mdd"]).statistic),
        "spearman_fwd_ret": float(spearmanr(df["score"], df["fwd_ret"]).statistic),
        "base_p_dd15": base_dd,
        "high_days": int(len(hi)), "high_p_dd15": float((hi["fwd_mdd"] < -DD).mean()) if len(hi) else None,
        "calm_days": int(len(lo)), "calm_p_dd15": float((lo["fwd_mdd"] < -DD).mean()) if len(lo) else None,
        # rough count of distinct stress episodes: runs of >=60 readings separated by 20+ days below
        "episodes": _episodes(df["score"] >= config.REGIMES[1][0]),
    }
    return {
        "n": int(len(df)), "horizon_days": H, "dd_threshold": DD,
        "start": df.index[0].date().isoformat(), "end": df.index[-1].date().isoformat(),
        "buckets": rows, "stats": stats, "reading": interpret(stats),
        # thinned scatter for an optional chart
        "scatter": [{"score": round(float(s), 1), "fwd_vol": round(float(v), 4)}
                    for s, v in df[["score", "fwd_vol"]].iloc[::5].itertuples(index=False)],
    }


def _episodes(flag: pd.Series, gap: int = 20) -> int:
    """Number of separate spells where the flag is on (spells closer than `gap` days are merged)."""
    on = np.flatnonzero(flag.values)
    if len(on) == 0:
        return 0
    return int(1 + (np.diff(on) > gap).sum())


def _pct(v):
    return "n/a" if v is None else f"{v:.0%}"


def interpret(s: dict) -> list[str]:
    """Plain-English reading generated from the statistics (nothing here is hard-coded)."""
    out = []
    vol, mdd, ret = s["spearman_fwd_vol"], s["spearman_fwd_mdd"], s["spearman_fwd_ret"]
    strength = lambda r: "strong" if abs(r) >= 0.4 else "moderate" if abs(r) >= 0.2 else "weak" if abs(r) >= 0.1 else "negligible"
    vol_ok, dd_ok, ret_weak = vol > 0.1, mdd < -0.1, abs(ret) < 0.1
    if vol_ok and dd_ok:
        lead = (f"Higher readings have been followed by higher volatility ({strength(vol)} rank correlation, {vol:+.2f}) "
                f"and deeper drawdowns ({strength(mdd)}, {mdd:+.2f}) in the AI basket.")
    elif vol_ok:
        lead = (f"Higher readings have been followed by higher volatility ({strength(vol)} rank correlation, {vol:+.2f}), "
                f"but the link with later drawdowns is {strength(mdd)} ({mdd:+.2f}).")
    elif dd_ok:
        lead = (f"Higher readings have been followed by deeper drawdowns ({strength(mdd)} rank correlation, {mdd:+.2f}), "
                f"but the link with later volatility is {strength(vol)} ({vol:+.2f}).")
    else:
        lead = (f"So far the index has said little about what came next: the rank correlation with later volatility is "
                f"{vol:+.2f} and with later drawdowns {mdd:+.2f}. The sample is short, so this is worth revisiting as it grows.")
    out.append(lead)
    if ret_weak:
        out.append(f"It says much less about direction: the correlation with the next three months' return is {ret:+.2f}, "
                   "which fits the usual pattern for stress gauges, since sell-offs are often followed by sharp rebounds.")
    else:
        out.append(f"The correlation with the next three months' return is {ret:+.2f}: "
                   + ("high readings have tended to come before weaker returns." if ret < 0
                      else "high readings have tended to come before stronger returns, consistent with sell-offs being bought."))
    if s.get("high_days"):
        cmp = "above" if s["high_p_dd15"] > s["base_p_dd15"] else "below" if s["high_p_dd15"] < s["base_p_dd15"] else "equal to"
        txt = (f"On the {s['high_days']:,} days the index was Elevated or Stress, the basket fell more than "
               f"{DD:.0%} from its peak within three months {_pct(s['high_p_dd15'])} of the time, {cmp} the "
               f"{_pct(s['base_p_dd15'])} rate across all days")
        if s.get("calm_days"):
            txt += f" (Calm days: {_pct(s['calm_p_dd15'])})"
        out.append(txt + f". Those days come from about {s['episodes']} separate episode{'s' if s['episodes'] != 1 else ''}.")
    else:
        out.append("The index has not yet spent any days in the Elevated or Stress regimes, so there is nothing to test at the top end.")
    return out
