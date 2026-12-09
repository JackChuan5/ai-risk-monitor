"""Entry point: fetch -> compute -> write site/data/*.json.

    python -m pipeline.build            # live data (used by GitHub Actions)
    python -m pipeline.build --offline  # synthetic data, no network
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import backtest, config, index, narrative

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data"
log = logging.getLogger("build")


def _clean(o):
    """JSON-safe: NaN -> None, numpy -> python, rounded floats."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if math.isnan(o) or math.isinf(o) else round(float(o), 4)
    if isinstance(o, np.integer):
        return int(o)
    return o


def _write(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(_clean(obj), separators=(",", ":")))


def _series(s: pd.Series, nd=2):
    return [None if pd.isna(v) else round(float(v), nd) for v in s]


def _chg(s: pd.Series, n: int) -> float:
    s = s.dropna()
    return float(s.iloc[-1] - s.iloc[-1 - n]) if len(s) > n else float("nan")


def latest_block(res: dict) -> dict:
    comp = res["composite"].dropna()
    as_of = comp.index[-1]
    specs = index.signal_specs()
    segs = []
    for seg in config.WEIGHTS:
        zdf = res["z"][seg].loc[:as_of]
        rdf = res["raw"][seg].loc[:as_of]
        sc = res["seg_score"][seg].loc[:as_of]
        zrow, rrow = zdf.iloc[-1], rdf.iloc[-1]
        sigs = [{"key": k, "label": v["label"], "short": v.get("short", v["label"]),
                 "z": float(zrow[k]) if pd.notna(zrow[k]) else None,
                 "raw": float(rrow[k]) if pd.notna(rrow[k]) else None, "value": narrative.fmt(k, rrow[k])}
                for k, v in specs[seg].items()]
        valid = [s for s in sigs if s["z"] is not None]
        drv = max(valid, key=lambda s: s["z"]) if valid else None
        segs.append({
            "key": seg, "label": config.SEGMENT_LABELS[seg], "zh": config.SEGMENT_ZH[seg],
            "weight": config.WEIGHTS[seg],
            "score": float(sc.iloc[-1]) if pd.notna(sc.iloc[-1]) else None,
            "chg_1w": _chg(sc, 5), "chg_1m": _chg(sc, 21),
            "contribution": float(res["contrib"][seg].loc[as_of]) if pd.notna(res["seg_z"][seg].loc[as_of]) else None,
            "driver_label": drv["label"] if drv else "", "driver_short": drv["short"] if drv else "",
            "driver_value": drv["value"] if drv else "",
            "driver_z": drv["z"] if drv else None,
            "signals": sigs,
            "tickers": config.SEGMENTS.get(seg, {}).get("tickers", []),
        })
    name, key = config.regime(float(comp.iloc[-1]))
    out = {
        "as_of": as_of.date().isoformat(),
        "composite": {"score": float(comp.iloc[-1]), "regime": name, "regime_key": key,
                      "chg_1w": _chg(comp, 5), "chg_1m": _chg(comp, 21),
                      "pct_rank": float((comp.iloc[:-1] < comp.iloc[-1]).mean()),  # share of earlier readings below today
                      "is_max": bool(comp.iloc[-1] >= comp.max())},
        "segments": segs,
    }
    out["narrative"] = narrative.build(out)
    return out


def history_block(res: dict, fred: pd.DataFrame) -> dict:
    comp = res["composite"]
    idx = comp.index
    f = index.align_daily(fred, idx)
    col = lambda c: f[c] if c in f else pd.Series(np.nan, index=idx)
    ai = res["ai_basket"].reindex(idx)
    return {
        "dates": [d.date().isoformat() for d in idx],
        "composite": _series(comp, 2),
        "segments": {k: _series(res["seg_score"][k], 2) for k in config.WEIGHTS},
        "contrib": {k: _series(res["contrib"][k], 3) for k in config.WEIGHTS},
        "baskets": {k: _series(res["baskets"][k] / res["baskets"][k].dropna().iloc[0] * 100, 2)
                    for k in res["baskets"]},
        "ai_drawdown": _series(ai / ai.cummax() - 1, 4),
        "ig_oas": _series(col("BAMLC0A0CM") * 100, 0),
        "hy_oas": _series(col("BAMLH0A0HYM2") * 100, 0),
        "baa_spread": _series(col("BAA10Y") * 100, 0),
        "bbb_oas": _series(col("BAMLC0A4CBBB") * 100, 0),
        "real_yield": _series(col("DFII10"), 2),
        "dgs10": _series(col("DGS10"), 2),
        "dgs2": _series(col("DGS2"), 2),
        "vix": _series(col("VIXCLS"), 1),
        "vxn": _series(col("VXNCLS"), 1),
        "events": [{"date": d, "label": l} for d, l in config.EVENTS],
    }


def signals_block(res: dict) -> dict:
    specs = index.signal_specs()
    z = {seg: {k: _series(res["z"][seg][k], 2) for k in specs[seg]} for seg in specs}
    return {"dates": [d.date().isoformat() for d in res["composite"].index], "z": z,
            "labels": {seg: {k: v["label"] for k, v in specs[seg].items()} for seg in specs},
            "short": {seg: {k: v.get("short", v["label"]) for k, v in specs[seg].items()} for seg in specs}}


def company_table(fund: pd.DataFrame) -> list[dict]:
    """Latest quarter per company: TTM capex, OCF, ratio, debt and debt growth vs. a year earlier."""
    rows = []
    f = fund.copy()
    f["date"] = pd.to_datetime(f["date"])
    for t, g in f.sort_values("date").groupby("ticker"):
        g = g.dropna(subset=["capex_ttm", "ocf_ttm"])
        if g.empty:
            continue
        last = g.iloc[-1]
        debt = f[(f["ticker"] == t) & f["debt"].notna()].sort_values("date")
        d_now = debt[debt["date"] <= last["date"]].iloc[-1] if not debt[debt["date"] <= last["date"]].empty else None
        d_yoy = None
        if d_now is not None:
            target = d_now["date"] - pd.DateOffset(years=1)
            near = debt[(debt["date"] - target).abs() <= pd.Timedelta(days=20)]
            if not near.empty:
                d_yoy = float(d_now["debt"] / near.iloc[-1]["debt"] - 1)
        rows.append({"ticker": t, "quarter_end": last["date"].date().isoformat(),
                     "capex": last["capex_ttm"] / 1e9, "ocf": last["ocf_ttm"] / 1e9,
                     "capex_to_ocf": last["capex_ttm"] / last["ocf_ttm"] if last["ocf_ttm"] else None,
                     "debt": float(d_now["debt"]) / 1e9 if d_now is not None else None, "debt_yoy": d_yoy})
    return sorted(rows, key=lambda r: -(r["capex_to_ocf"] or 0))


def fundamentals_block(fund: pd.DataFrame, agg: pd.DataFrame) -> dict:
    per = {}
    f = fund.copy()
    f["date"] = pd.to_datetime(f["date"])
    for t, g in f.sort_values("date").groupby("ticker"):
        g = g[g["date"] >= "2019-01-01"]
        per[t] = {"dates": [d.date().isoformat() for d in g["date"]],
                  "capex": _series(g["capex_ttm"] / 1e9, 1), "ocf": _series(g["ocf_ttm"] / 1e9, 1),
                  "debt": _series(g["debt"] / 1e9, 1)}
    a = agg[agg.index >= "2019-01-01"]
    return {"per_company": per, "companies": company_table(fund), "filing_lag_days": config.FILING_LAG_DAYS,
            "aggregate": {"dates": [d.date().isoformat() for d in a.index],
                          "capex": _series(a["capex_ttm"] / 1e9, 1), "ocf": _series(a["ocf_ttm"] / 1e9, 1),
                          "fcf": _series(a["fcf_ttm"] / 1e9, 1), "debt": _series(a["debt"] / 1e9, 1),
                          "capex_to_ocf": _series(a["capex_to_ocf"], 4)}}


def options_block(opt: pd.DataFrame, prices: pd.DataFrame) -> dict:
    if opt is None or opt.empty:
        return {"latest": [], "history": {}, "days_of_history": 0}
    opt = opt.copy()
    opt["date"] = opt["date"].astype(str)
    last = opt["date"].max()
    snap = opt[opt["date"] == last].copy()
    if "rv21" not in snap:
        snap["rv21"] = np.nan
    for i, t in snap["ticker"].items():  # fill realised vol from our own price history if the snapshot lacks it
        if pd.isna(snap.at[i, "rv21"]) and t in prices:
            r = prices[t].pct_change(fill_method=None).dropna()
            snap.at[i, "rv21"] = float(r.iloc[-21:].std() * np.sqrt(252)) if len(r) > 21 else np.nan
    snap["iv_rv"] = snap["atm_iv"] - snap["rv21"]
    hist = {t: {"dates": g["date"].tolist(), "atm_iv": _series(g["atm_iv"], 4)}
            for t, g in opt.sort_values("date").groupby("ticker")}
    if "quotes" not in snap:
        snap["quotes"] = None
    cols = ["ticker", "expiry", "days", "atm_iv", "rv21", "iv_rv", "put25_skew", "implied_move", "quotes"]
    return {"as_of": last, "days_of_history": int(opt["date"].nunique()), "first_date": opt["date"].min(),
            "latest": snap[cols].to_dict(orient="records"), "history": hist}


def _repo_url() -> str:
    if config.REPO_URL:
        return config.REPO_URL
    repo = os.environ.get("GITHUB_REPOSITORY")  # set automatically inside GitHub Actions
    return f"https://github.com/{repo}" if repo else ""


def meta_block(mode: str, sources: dict) -> dict:
    return {
        "sources": sources,
        "repo_url": _repo_url(),
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "mode": mode,
        "weights": config.WEIGHTS,
        "segment_labels": config.SEGMENT_LABELS,
        "segment_zh": config.SEGMENT_ZH,
        "segments": {k: {"tickers": v["tickers"], "blurb": v["blurb"]} for k, v in config.SEGMENTS.items()},
        "regimes": [{"upper": u, "name": n, "key": k} for u, n, k in config.REGIMES],
        "z_window": config.Z_WINDOW,
        "fred_series": config.FRED_SERIES,
        "z_min_periods": config.Z_MIN_PERIODS,
        "filing_lag_days": config.FILING_LAG_DAYS,
        "index_start": config.INDEX_START,
    }


def content_block() -> dict:
    import markdown
    out = {}
    for p in sorted((ROOT / "content").glob("*.md")):
        out[p.stem] = markdown.markdown(p.read_text(), extensions=["tables"])
    return out


def _last_date(df: pd.DataFrame | None, col: str | None = None) -> str | None:
    if df is None or len(df) == 0:
        return None
    if col:
        v = pd.to_datetime(df[col]).max()
    else:
        v = df.dropna(how="all").index.max()
    return None if pd.isna(v) else pd.Timestamp(v).date().isoformat()


def load_live(skip_options: bool = False):
    """Fetch every source. A failing source falls back to its cache, then to an empty frame,
    so one outage never stops the build (prices are the exception: no prices, no index)."""
    from . import fetch
    status = {}

    def attempt(name, fn, empty):
        try:
            out = fn()
            status[name] = "ok"
            return out
        except Exception as e:  # noqa: BLE001
            log.error("%s unavailable: %s", name, e)
            status[name] = f"failed: {e}"
            return empty

    prices = fetch.fetch_prices()  # falls back to cache internally; raises only with no cache at all
    status["prices"] = "ok"
    fred = attempt("fred", fetch.fetch_fred, pd.DataFrame())
    fund = attempt("sec", fetch.fetch_sec, pd.DataFrame(columns=["date", "ticker", "capex_ttm", "ocf_ttm", "debt"]))
    if skip_options:
        opt = fetch.load_options_history()
        status["options"] = "skipped (cached history)"
    else:
        rate = 0.04
        if "DGS2" in fred and fred["DGS2"].notna().any():
            rate = float(fred["DGS2"].dropna().iloc[-1]) / 100  # short-ish risk-free rate for Black-Scholes
        opt = attempt("options", lambda: fetch.fetch_options_snapshot(rate=rate), None)
        if opt is None or opt.empty:
            opt = fetch.load_options_history()
    return prices, fred, fund, opt, status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="use synthetic data (no network)")
    ap.add_argument("--skip-options", action="store_true")
    ap.add_argument("--out", type=Path, help="write the JSON here instead of site/data (used by tests)")
    args = ap.parse_args()
    if args.out:
        global OUT
        OUT = args.out
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if args.offline:
        from . import mock
        prices, fred, fund, opt = mock.prices(), mock.fred(), mock.fundamentals(), mock.options()
        status = {k: "demo" for k in ("prices", "fred", "sec", "options")}
        mode = "demo"
    else:
        prices, fred, fund, opt, status = load_live(args.skip_options)
        mode = "live"

    log.info("prices %s, fred %s, fundamentals %s", prices.shape, fred.shape, fund.shape)
    res = index.compute(prices, fred, fund)
    latest = latest_block(res)
    bt = backtest.run(res["composite"], res["ai_basket"])
    agg = res["capex_agg"]
    sources = {
        "prices": {"through": _last_date(prices), "status": status.get("prices")},
        "fred": {"through": _last_date(fred[["BAMLC0A0CM"]] if "BAMLC0A0CM" in fred else fred), "status": status.get("fred")},
        "sec": {"through": agg.index.max().date().isoformat() if len(agg) else None, "status": status.get("sec")},
        "options": {"through": None if opt is None or opt.empty else str(opt["date"].max()), "status": status.get("options", "skipped")},
    }

    _write("meta.json", meta_block(mode, sources))
    _write("latest.json", latest)
    _write("history.json", history_block(res, fred))
    _write("signals.json", signals_block(res))
    _write("fundamentals.json", fundamentals_block(fund, agg))
    _write("options.json", options_block(opt, prices))
    _write("backtest.json", bt)
    _write("content.json", content_block())
    log.info("AI Risk Index %.1f (%s) as of %s", latest["composite"]["score"], latest["composite"]["regime"], latest["as_of"])
    for k, v in sources.items():
        log.info("source %-8s through %s (%s)", k, v["through"], v["status"])


if __name__ == "__main__":
    main()
