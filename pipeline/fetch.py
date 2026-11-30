"""Data fetchers: Yahoo Finance (prices, option chains), FRED, SEC EDGAR.

Every fetcher reads/writes a CSV cache in data/. If a source fails on a given
day (rate limit, outage), the pipeline falls back to the cache so the site
still builds and simply shows the last good data.
"""
from __future__ import annotations

import io
import logging
import math
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from . import config

log = logging.getLogger(__name__)
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(exist_ok=True)


def _sec_ua() -> str:
    # The SEC asks automated clients to identify themselves. Set SEC_USER_AGENT
    # (a GitHub Actions variable) to "Your Name your-email@example.com".
    return os.environ.get("SEC_USER_AGENT") or "ai-risk-monitor research project"


def _retry(fn, tries=3, wait=5):
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("attempt %d failed: %s", i + 1, e)
            if i < tries - 1:
                time.sleep(wait * (i + 1))
    raise last


def all_equity_tickers() -> list[str]:
    tickers = {config.BENCHMARK}
    for seg in config.SEGMENTS.values():
        tickers.update(seg["tickers"])
    return sorted(tickers)


def _read_cache(path: Path, **kw) -> pd.DataFrame | None:
    if not path.exists():
        return None
    try:
        return pd.read_csv(path, **kw)
    except Exception as e:  # noqa: BLE001
        log.error("could not read cache %s: %s", path.name, e)
        return None


# --------------------------------------------------------------------- prices
def _drop_incomplete_tail(px: pd.DataFrame) -> pd.DataFrame:
    """Drop trailing rows where the benchmark or most names have no price yet
    (Yahoo sometimes returns a half-filled row for the current session)."""
    while len(px) > 1:
        row, prev = px.iloc[-1], px.iloc[-2]
        if pd.isna(row.get(config.BENCHMARK)) or row.notna().sum() < 0.8 * prev.notna().sum():
            px = px.iloc[:-1]
        else:
            break
    return px


def rebase_cache(cached: pd.DataFrame, fresh: pd.DataFrame, tol: float = 0.001) -> pd.DataFrame:
    """Scale each cached ticker so it agrees with the fresh download on overlapping days."""
    cached = cached.copy()
    overlap = cached.index.intersection(fresh.index)
    for t in cached.columns.intersection(fresh.columns):
        ratio = (fresh.loc[overlap, t] / cached.loc[overlap, t]).replace([np.inf, -np.inf], np.nan).dropna()
        if len(ratio) and abs(ratio.median() - 1) > tol:
            log.info("re-basing cached %s history by %.4f (split/dividend adjustment)", t, ratio.median())
            cached[t] = cached[t] * ratio.median()
    return cached


def fetch_prices() -> pd.DataFrame:
    """Adjusted close for every equity ticker, wide frame indexed by date."""
    import yfinance as yf

    cache = DATA_DIR / "prices.csv"
    cached = _read_cache(cache, index_col=0, parse_dates=True)
    tickers = all_equity_tickers()

    start = config.HISTORY_START
    incremental = cached is not None and set(tickers) <= set(cached.columns) and len(cached) > 300
    if incremental:
        start = (cached.index.max() - timedelta(days=10)).strftime("%Y-%m-%d")

    if hasattr(yf, "set_tz_cache_location"):  # avoid sqlite "database is locked" races in threaded downloads
        tz_dir = Path(os.environ.get("TMPDIR", "/tmp")) / "ai-risk-monitor-yf"
        tz_dir.mkdir(parents=True, exist_ok=True)
        yf.set_tz_cache_location(str(tz_dir))

    def _close(tks, threads):
        df = yf.download(tks, start=start, auto_adjust=True, progress=False, threads=threads)
        if df is None or df.empty:
            return pd.DataFrame()
        if isinstance(df.columns, pd.MultiIndex):
            return df["Close"]
        return df[["Close"]].rename(columns={"Close": tks[0]})

    def _dl():
        px = _close(tickers, True)
        if px.dropna(how="all").empty:
            raise RuntimeError("empty price download")
        # Yahoo often drops a name or two in a batch request; retry those one at a time
        missing = [t for t in tickers if t not in px or px[t].isna().all()]
        for t in missing:
            try:
                one = _close([t], False)
                if t in one and one[t].notna().any():
                    px = px.drop(columns=[t], errors="ignore").join(one[[t]], how="outer")
            except Exception as e:  # noqa: BLE001
                log.warning("price retry %s failed: %s", t, e)
        return px

    try:
        fresh = _retry(_dl)
        fresh.index = pd.to_datetime(fresh.index).tz_localize(None).normalize()
        fresh = fresh.dropna(how="all")
        if incremental:
            # Yahoo's adjusted closes are back-adjusted: after a split or dividend every
            # earlier price changes. Re-base the cached history on the overlap so the
            # splice doesn't create a fake return (e.g. -90% on a 10:1 split).
            cached = rebase_cache(cached, fresh)
            px = fresh.combine_first(cached)  # fresh values win; a ticker that failed today keeps its cache
        else:
            px = fresh
        px = _drop_incomplete_tail(px.sort_index()[[t for t in tickers if t in px.columns]])
        px.to_csv(cache)
        return px
    except Exception as e:  # noqa: BLE001
        if cached is None:
            raise
        log.error("price fetch failed, using cache: %s", e)
        return cached


# ----------------------------------------------------------------------- FRED
def _fred_one(series_id: str, key: str | None) -> pd.Series:
    if key:
        url = "https://api.stlouisfed.org/fred/series/observations"
        r = requests.get(url, params={"series_id": series_id, "api_key": key, "file_type": "json",
                                      "observation_start": config.HISTORY_START}, timeout=30)
        r.raise_for_status()
        obs = r.json()["observations"]
        s = pd.Series({o["date"]: o["value"] for o in obs}, dtype=object)
    else:  # public CSV endpoint, no key required
        r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv",
                         params={"id": series_id, "cosd": config.HISTORY_START}, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text), dtype=str)
        s = pd.Series(df.iloc[:, 1].values, index=df.iloc[:, 0].values)
    if s.empty:
        raise RuntimeError(f"FRED returned no observations for {series_id}")
    s.index = pd.to_datetime(s.index)
    return pd.to_numeric(s.replace(".", np.nan), errors="coerce").rename(series_id)


def fetch_fred() -> pd.DataFrame:
    cache = DATA_DIR / "fred.csv"
    cached = _read_cache(cache, index_col=0, parse_dates=True)
    key = os.environ.get("FRED_API_KEY") or None
    out = {}
    for sid in config.FRED_SERIES:
        try:
            out[sid] = _retry(lambda sid=sid: _fred_one(sid, key))
        except Exception as e:  # noqa: BLE001
            log.error("FRED %s failed: %s", sid, e)
    df = pd.DataFrame(out).sort_index()
    if cached is not None:
        # Keep older history the API may no longer serve (the ICE BofA series are
        # limited to roughly the last 3 years on FRED); fresh values win on overlap.
        df = df.combine_first(cached)
    if df.empty:
        raise RuntimeError("no FRED data and no cache")
    df.index.name = "date"
    df.to_csv(cache)
    return df


# ------------------------------------------------------------------------ SEC
FORMS = ("10-K", "10-Q", "10-K/A", "10-Q/A")


def _ttm_from_facts(facts: list[dict], flow: bool) -> pd.Series:
    """Turn XBRL facts into a trailing-twelve-month (flow) or point-in-time (stock) series.

    Cash-flow facts are year-to-date. For a YTD fact ending in quarter q:
        TTM = YTD(this year) + FY(previous year) - YTD(previous year, same length)
    Annual facts are used as-is. When the same (start, end) was reported more than
    once (e.g. restated in a later filing), the most recently filed value wins.
    """
    rows = [f for f in facts if f.get("form") in FORMS and f.get("val") is not None]
    if not rows:
        return pd.Series(dtype=float)
    df = pd.DataFrame(rows)
    df["end"] = pd.to_datetime(df["end"])
    keys = ["start", "end"] if flow and "start" in df else ["end"]
    df = df.sort_values("filed").drop_duplicates(subset=keys, keep="last")
    if not flow:
        return df.set_index("end")["val"].astype(float).sort_index()

    df = df.dropna(subset=["start"]).copy()
    df["start"] = pd.to_datetime(df["start"])
    df["days"] = (df["end"] - df["start"]).dt.days
    annual = df[df["days"].between(350, 380)]
    out = {r.end: float(r.val) for r in annual.itertuples()}
    ytd = df[df["days"].between(80, 290)]
    for r in ytd.itertuples():
        prev_fy = annual[(annual["end"] - (r.start - pd.Timedelta(days=1))).abs().dt.days <= 7]
        if prev_fy.empty:
            continue  # a stand-alone quarter (not YTD), or no prior fiscal year on file
        fy = prev_fy.iloc[-1]
        prev = df[((df["start"] - fy.start).abs().dt.days <= 7)
                  & ((df["end"] - (r.end - pd.DateOffset(years=1))).abs().dt.days <= 7)
                  & ((df["days"] - r.days).abs() <= 7)]
        if prev.empty:
            continue
        out[r.end] = float(r.val) + float(fy.val) - float(prev.iloc[-1].val)
    return pd.Series(out, dtype=float).sort_index()


def _company_frame(js: dict) -> pd.DataFrame:
    gaap = js["facts"]["us-gaap"]
    cols = {}
    for name, concepts in config.SEC_CONCEPTS.items():
        series = []
        for c in concepts:  # tried in order; later concepts fill gaps in earlier ones
            if c in gaap and "USD" in gaap[c]["units"]:
                series.append(_ttm_from_facts(gaap[c]["units"]["USD"], flow=(name != "debt")))
        series = [s for s in series if not s.empty]
        if not series:
            cols[name] = pd.Series(dtype=float)
            continue
        both = pd.concat(series, axis=1, sort=True)
        merged = both.bfill(axis=1).iloc[:, 0]
        if name == "debt":
            # A 0 in one tag while another tag shows a positive balance on the same date is a
            # tagging artefact (Oracle's stray LongTermDebt=0); a 0 on its own is a real "no debt".
            positive = both.where(both > 0).bfill(axis=1).iloc[:, 0]
            merged = positive.fillna(merged)
        cols[name] = merged
    f = pd.DataFrame(cols).dropna(how="all")
    f = f[f.index >= "2017-01-01"]
    return f.rename(columns={"capex": "capex_ttm", "ocf": "ocf_ttm"})


def fetch_sec() -> pd.DataFrame:
    """Long frame: date, ticker, capex_ttm, ocf_ttm, debt (USD)."""
    cache = DATA_DIR / "fundamentals.csv"
    cached = _read_cache(cache, parse_dates=["date"])
    frames = []
    for tkr, cik in config.SEC_COMPANIES.items():
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

        def _get(url=url):
            r = requests.get(url, headers={"User-Agent": _sec_ua(), "Accept-Encoding": "gzip, deflate"}, timeout=60)
            r.raise_for_status()
            return r.json()

        try:
            f = _company_frame(_retry(_get))
            if f.empty:
                raise RuntimeError("no usable facts")
            f["ticker"] = tkr
            frames.append(f.rename_axis("date").reset_index())
        except Exception as e:  # noqa: BLE001
            log.error("SEC %s failed: %s", tkr, e)
            if cached is not None and (cached["ticker"] == tkr).any():
                frames.append(cached[cached["ticker"] == tkr])  # keep that company's last good data
        time.sleep(0.35)  # SEC fair-access limit is 10 requests/second
    if not frames:
        if cached is not None:
            return cached
        raise RuntimeError("no fundamentals available")
    out = pd.concat(frames, ignore_index=True)[["date", "ticker", "capex_ttm", "ocf_ttm", "debt"]]
    out["date"] = pd.to_datetime(out["date"])
    out = out.sort_values(["ticker", "date"]).reset_index(drop=True)
    out.to_csv(cache, index=False)
    return out


# -------------------------------------------------------------------- options
def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _bs_d1(S, K, T, r, vol):
    return (np.log(S / K) + (r + 0.5 * vol ** 2) * T) / (vol * np.sqrt(T))


def bs_price(S, K, T, r, vol, kind: str) -> float:
    d1 = _bs_d1(S, K, T, r, vol)
    d2 = d1 - vol * math.sqrt(T)
    if kind == "call":
        return S * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
    return K * math.exp(-r * T) * _norm_cdf(-d2) - S * _norm_cdf(-d1)


def bs_put_delta(S, K, T, r, vol) -> float:
    return _norm_cdf(_bs_d1(S, K, T, r, vol)) - 1


def implied_vol(price, S, K, T, r, kind: str) -> float:
    """Black-Scholes implied vol by bisection (robust, no derivatives). NaN if no solution."""
    intrinsic = max(S - K * math.exp(-r * T), 0) if kind == "call" else max(K * math.exp(-r * T) - S, 0)
    if not np.isfinite(price) or price <= intrinsic + 1e-6:
        return float("nan")
    lo, hi = 1e-3, 5.0
    if bs_price(S, K, T, r, hi, kind) < price:
        return float("nan")
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if bs_price(S, K, T, r, mid, kind) > price:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def _quote(row) -> float:
    """Mid if there is a two-sided market, else the last trade."""
    bid, ask = float(row.get("bid") or 0), float(row.get("ask") or 0)
    if bid > 0 and ask > 0 and ask >= bid:
        return 0.5 * (bid + ask)
    return float(row.get("lastPrice") or float("nan"))


def _chain_iv(df: pd.DataFrame, S, T, r, kind) -> pd.DataFrame:
    df = df.copy()
    df["px"] = [_quote(row) for _, row in df.iterrows()]
    df["two_sided"] = (df.get("bid", 0) > 0) & (df.get("ask", 0) > 0)
    df["iv"] = [implied_vol(p, S, k, T, r, kind) for p, k in zip(df["px"], df["strike"])]
    # fall back to Yahoo's own IV only where our inversion failed and Yahoo's looks sane
    yiv = df.get("impliedVolatility")
    if yiv is not None:
        df["iv"] = df["iv"].where(df["iv"].notna(), yiv.where(yiv.between(0.02, 4)))
    return df.dropna(subset=["iv"])


def snapshot_one(t, today: date, rate: float) -> dict | None:
    """One ticker's ~30d ATM IV, 25-delta put skew, straddle-implied move and 21d realised vol."""
    hist = t.history(period="3mo")["Close"].dropna()
    if hist.empty:
        return None
    spot = float(hist.iloc[-1])
    rets = hist.pct_change().dropna()
    rv21 = float(rets.iloc[-21:].std() * math.sqrt(252)) if len(rets) >= 21 else float("nan")
    dte = lambda e: (date.fromisoformat(e) - today).days
    exps = [e for e in t.options if config.OPTIONS_MIN_DAYS <= dte(e) <= config.OPTIONS_MAX_DAYS]
    if not exps:
        return None
    exp = min(exps, key=lambda e: abs(dte(e) - config.OPTIONS_TARGET_DAYS))
    T = dte(exp) / 365
    ch = t.option_chain(exp)
    calls = _chain_iv(ch.calls, spot, T, rate, "call")
    puts = _chain_iv(ch.puts, spot, T, rate, "put")
    if calls.empty or puts.empty:
        return None
    # ATM = the strike closest to spot that has both a call and a put
    common = sorted(set(calls["strike"]) & set(puts["strike"]), key=lambda k: abs(k - spot))
    if not common:
        return None
    k_atm = common[0]
    c = calls[calls["strike"] == k_atm].iloc[0]
    p = puts[puts["strike"] == k_atm].iloc[0]
    atm_iv = float((c["iv"] + p["iv"]) / 2)
    straddle = float(c["px"] + p["px"])
    otm = puts[puts["strike"] <= spot].copy()
    live = bool(c["two_sided"] and p["two_sided"])
    if otm["two_sided"].any():
        otm = otm[otm["two_sided"]]  # stale last trades on illiquid strikes distort the skew
    put25_skew = float("nan")
    if not otm.empty:
        otm["delta"] = [bs_put_delta(spot, k, T, rate, v) for k, v in zip(otm["strike"], otm["iv"])]
        near = otm.iloc[(otm["delta"] - config.OPTIONS_PUT_DELTA).abs().argsort()]
        if bool(near["two_sided"].iloc[0]):
            put_iv = float(near["iv"].iloc[0])  # the put whose delta is closest to -0.25
        else:
            put_iv = float(near["iv"].iloc[:3].median())  # last trades only: median of the 3 nearest strikes
        put25_skew = put_iv - atm_iv
    return {"date": today.isoformat(), "ticker": None, "expiry": exp, "days": dte(exp), "spot": spot,
            "atm_strike": float(k_atm), "atm_iv": atm_iv, "put25_skew": put25_skew,
            "implied_move": straddle / spot, "rv21": rv21, "quotes": "mid" if live else "last"}


def load_options_history() -> pd.DataFrame:
    hist = _read_cache(DATA_DIR / "options_history.csv", dtype={"date": str})
    return hist if hist is not None else pd.DataFrame()


def fetch_options_snapshot(rate: float = 0.04) -> pd.DataFrame:
    """Today's option snapshot for config.OPTIONS_TICKERS, appended to data/options_history.csv.

    Free sources don't provide historical option chains, so the history builds up
    one row per ticker per run. Re-running on the same day replaces that day's rows.
    """
    import yfinance as yf

    hist_path = DATA_DIR / "options_history.csv"
    today = datetime.now(timezone.utc).date()
    rows = []
    for tkr in config.OPTIONS_TICKERS:
        try:
            row = _retry(lambda tkr=tkr: snapshot_one(yf.Ticker(tkr), today, rate), tries=2, wait=3)
            if row:
                row["ticker"] = tkr
                rows.append(row)
            else:
                log.warning("options %s: no usable chain", tkr)
        except Exception as e:  # noqa: BLE001
            log.error("options %s failed: %s", tkr, e)
        time.sleep(1)
    snap = pd.DataFrame(rows)
    hist = _read_cache(hist_path, dtype={"date": str})
    if hist is None:
        hist = pd.DataFrame()
    if not snap.empty:
        if not hist.empty:
            hist = hist[hist["date"] != today.isoformat()]
        hist = pd.concat([hist, snap], ignore_index=True).sort_values(["date", "ticker"])
        hist.to_csv(hist_path, index=False)
    return hist
