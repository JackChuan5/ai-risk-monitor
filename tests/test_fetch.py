"""Parsing logic of every fetcher, against fake HTTP / yfinance responses (no network)."""
import math
import sys
import types
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from pipeline import config, fetch
from pipeline.fetch import _ttm_from_facts


class FakeResponse:
    def __init__(self, payload=None, text="", status=200):
        self._payload, self.text, self.status_code = payload, text, status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _flow(start, end, val, form="10-Q", filed=None):
    return {"start": start, "end": end, "val": val, "form": form, "filed": filed or end}


def _stock(end, val, form="10-Q", filed=None):
    return {"end": end, "val": val, "form": form, "filed": filed or end}


# ------------------------------------------------------------------ SEC TTM
def test_ttm_june_fiscal_year_like_microsoft():
    facts = [
        _flow("2022-07-01", "2023-06-30", 40, "10-K"),
        _flow("2023-07-01", "2024-06-30", 44, "10-K"),
        _flow("2023-07-01", "2023-09-30", 10), _flow("2023-07-01", "2023-12-31", 21),
        _flow("2024-07-01", "2024-09-30", 15), _flow("2024-07-01", "2024-12-31", 32),
        _flow("2024-10-01", "2024-12-31", 17),  # stand-alone quarter: must not create a bogus TTM
    ]
    ttm = _ttm_from_facts(facts, flow=True)
    assert ttm[pd.Timestamp("2024-06-30")] == 44
    assert ttm[pd.Timestamp("2024-09-30")] == 15 + 44 - 10
    assert ttm[pd.Timestamp("2024-12-31")] == 32 + 44 - 21


def test_ttm_may_fiscal_year_like_oracle_and_restatement():
    facts = [
        _flow("2023-06-01", "2024-05-31", 40, "10-K"),
        _flow("2023-06-01", "2023-08-31", 8, filed="2023-09-12"),
        _flow("2023-06-01", "2023-08-31", 9, "10-Q", filed="2024-09-10"),  # restated in the next year's 10-Q
        _flow("2024-06-01", "2024-08-31", 12, filed="2024-09-10"),
        _flow("2023-06-01", "2023-11-30", 18), _flow("2024-06-01", "2024-11-30", 27),
    ]
    ttm = _ttm_from_facts(facts, flow=True)
    assert ttm[pd.Timestamp("2024-08-31")] == 12 + 40 - 9  # the later-filed value wins
    assert ttm[pd.Timestamp("2024-11-30")] == 27 + 40 - 18


def test_debt_zero_kept_unless_another_tag_disagrees():
    usd = lambda facts: {"units": {"USD": facts}}
    js = {"facts": {"us-gaap": {
        "PaymentsToAcquirePropertyPlantAndEquipment": usd([_flow("2021-01-01", "2021-12-31", 1.0, "10-K")]),
        "NetCashProvidedByUsedInOperatingActivities": usd([_flow("2021-01-01", "2021-12-31", 2.0, "10-K")]),
        # Meta-style: a genuine zero before the first bond issue
        "LongTermDebtNoncurrent": usd([_stock("2021-12-31", 0.0, "10-K"), _stock("2022-12-31", 9.9, "10-K")]),
        # Oracle-style: a stray zero in the first tag while a later tag has the real balance
        "LongTermDebt": usd([_stock("2022-12-31", 0.0, "10-K")]),
    }}}
    f = fetch._company_frame(js)
    assert f.loc["2021-12-31", "debt"] == 0.0
    assert f.loc["2022-12-31", "debt"] == 9.9


def _companyfacts(capex_concept, debt_concept, scale=1.0):
    q = lambda v: v * 1e9 * scale
    capex = [
        _flow("2023-01-01", "2023-12-31", q(40), "10-K", "2024-02-01"),
        _flow("2023-01-01", "2023-09-30", q(30), filed="2023-10-30"),
        _flow("2024-01-01", "2024-09-30", q(45), filed="2024-10-30"),
    ]
    ocf = [
        _flow("2023-01-01", "2023-12-31", q(80), "10-K", "2024-02-01"),
        _flow("2023-01-01", "2023-09-30", q(60), filed="2023-10-30"),
        _flow("2024-01-01", "2024-09-30", q(66), filed="2024-10-30"),
    ]
    debt = [_stock("2023-09-30", q(50)), _stock("2024-09-30", q(60))]
    gaap = {capex_concept: {"units": {"USD": capex}},
            "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": ocf}},
            debt_concept: {"units": {"USD": debt}},
            "LongTermDebt": {"units": {"USD": [_stock("2022-05-31", 0.0, "10-K")]}}}
    return {"facts": {"us-gaap": gaap}}


def test_fetch_sec_parses_companyfacts(tmp_data, monkeypatch):
    seen_headers = []
    by_cik = {cik: t for t, cik in config.SEC_COMPANIES.items()}

    def fake_get(url, headers=None, timeout=None, **kw):
        seen_headers.append(headers)
        tkr = by_cik[url.split("CIK")[1].split(".")[0]]
        if tkr == "AMZN":
            return FakeResponse(_companyfacts("PaymentsToAcquireProductiveAssets", "LongTermDebtNoncurrent", 2))
        if tkr == "ORCL":
            return FakeResponse(_companyfacts("PaymentsToAcquirePropertyPlantAndEquipment", "LongTermNotesAndLoans"))
        return FakeResponse(_companyfacts("PaymentsToAcquirePropertyPlantAndEquipment", "LongTermDebtNoncurrent"))

    monkeypatch.setattr(fetch.requests, "get", fake_get)
    monkeypatch.setenv("SEC_USER_AGENT", "Test Suite test@example.com")
    out = fetch.fetch_sec()
    assert all(h["User-Agent"] == "Test Suite test@example.com" for h in seen_headers)
    assert set(out["ticker"]) == set(config.SEC_COMPANIES)
    q3 = out[out["date"] == "2024-09-30"].set_index("ticker")
    assert q3.loc["MSFT", "capex_ttm"] == pytest.approx((45 + 40 - 30) * 1e9)
    assert q3.loc["MSFT", "ocf_ttm"] == pytest.approx((66 + 80 - 60) * 1e9)
    assert q3.loc["AMZN", "capex_ttm"] == pytest.approx(2 * (45 + 40 - 30) * 1e9)  # fallback concept
    assert q3.loc["ORCL", "debt"] == pytest.approx(60e9)  # third debt concept
    assert (tmp_data / "fundamentals.csv").exists()


def test_fetch_sec_keeps_cached_company_when_one_fails(tmp_data, monkeypatch):
    cached = pd.DataFrame({"date": pd.to_datetime(["2024-09-30"] * 5), "ticker": list(config.SEC_COMPANIES),
                           "capex_ttm": 1e9, "ocf_ttm": 2e9, "debt": 3e9})
    cached.to_csv(tmp_data / "fundamentals.csv", index=False)

    def fake_get(url, **kw):
        if config.SEC_COMPANIES["META"] in url:
            return FakeResponse(status=503)
        return FakeResponse(_companyfacts("PaymentsToAcquirePropertyPlantAndEquipment", "LongTermDebtNoncurrent"))

    monkeypatch.setattr(fetch.requests, "get", fake_get)
    out = fetch.fetch_sec()
    meta = out[out["ticker"] == "META"]
    assert len(meta) == 1 and meta["capex_ttm"].iloc[0] == 1e9
    assert set(out["ticker"]) == set(config.SEC_COMPANIES)


# --------------------------------------------------------------------- FRED
def test_fetch_fred_csv_fallback_and_cache_history(tmp_data, monkeypatch):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    pd.DataFrame({"BAMLC0A0CM": [1.5]}, index=pd.to_datetime(["2019-06-03"])).rename_axis("date") \
        .to_csv(tmp_data / "fred.csv")
    calls = []

    def fake_get(url, params=None, timeout=None, **kw):
        calls.append((url, params))
        sid = params["id"]
        return FakeResponse(text=f"observation_date,{sid}\n2024-01-02,1.10\n2024-01-03,.\n2024-01-04,1.20\n")

    monkeypatch.setattr(fetch.requests, "get", fake_get)
    df = fetch.fetch_fred()
    assert all("fredgraph.csv" in u for u, _ in calls)
    assert set(config.FRED_SERIES) <= set(df.columns)
    assert df.loc["2024-01-02", "DGS10"] == 1.10
    assert math.isnan(df.loc["2024-01-03", "DGS10"])  # "." means missing
    assert df.loc["2019-06-03", "BAMLC0A0CM"] == 1.5  # older cached history survives


def test_fetch_fred_api_path(tmp_data, monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "dummy")

    def fake_get(url, params=None, timeout=None, **kw):
        assert "api.stlouisfed.org" in url and params["api_key"] == "dummy"
        return FakeResponse({"observations": [{"date": "2024-01-02", "value": "4.0"},
                                              {"date": "2024-01-03", "value": "."}]})

    monkeypatch.setattr(fetch.requests, "get", fake_get)
    df = fetch.fetch_fred()
    assert df.loc["2024-01-02", "VIXCLS"] == 4.0
    assert math.isnan(df.loc["2024-01-03", "VIXCLS"])


def test_fetch_fred_one_series_failing_is_not_fatal(tmp_data, monkeypatch):
    monkeypatch.delenv("FRED_API_KEY", raising=False)

    def fake_get(url, params=None, **kw):
        if params["id"] == "VXNCLS":
            return FakeResponse(status=500)
        return FakeResponse(text=f"observation_date,{params['id']}\n2024-01-02,1.0\n")

    monkeypatch.setattr(fetch.requests, "get", fake_get)
    df = fetch.fetch_fred()
    assert "VXNCLS" not in df and "VIXCLS" in df


# ------------------------------------------------------------------- prices
def _fake_yf(download=None, ticker=None):
    mod = types.ModuleType("yfinance")
    if download:
        mod.download = download
    if ticker:
        mod.Ticker = ticker
    return mod


def _wide(tickers, idx, fn):
    cols = pd.MultiIndex.from_product([["Close", "Open"], tickers], names=["Price", "Ticker"])
    data = np.column_stack([[fn(t, i) for i in range(len(idx))] for _ in ("Close", "Open") for t in tickers])
    return pd.DataFrame(data, index=idx, columns=cols)


def test_fetch_prices_full_then_incremental(tmp_data, monkeypatch):
    tickers = fetch.all_equity_tickers()
    starts = []

    def dl_full(tk, start=None, **kw):
        starts.append(start)
        idx = pd.bdate_range("2019-01-02", periods=400)
        return _wide(tk, idx, lambda t, i: 100.0 + i)

    monkeypatch.setitem(sys.modules, "yfinance", _fake_yf(download=dl_full))
    px = fetch.fetch_prices()
    assert starts == [config.HISTORY_START]
    assert list(px.columns) == tickers and len(px) == 400

    last = px.index.max()

    def dl_inc(tk, start=None, **kw):
        starts.append(start)
        idx = pd.bdate_range(start, last + timedelta(days=3))
        df = _wide(tk, idx, lambda t, i: 500.0)
        df[("Close", "NVDA")] = np.nan  # NVDA failed today: keep its cached history
        return df

    monkeypatch.setitem(sys.modules, "yfinance", _fake_yf(download=dl_inc))
    px2 = fetch.fetch_prices()
    assert pd.Timestamp(starts[-1]) == last - timedelta(days=10)
    assert px2.index.max() > last
    assert px2.loc[last, "SPY"] == 500.0
    assert px2.loc[last, "NVDA"] == px.loc[last, "NVDA"]


def test_fetch_prices_falls_back_to_cache(tmp_data, monkeypatch):
    idx = pd.bdate_range("2019-01-02", periods=400)
    pd.DataFrame(1.0, index=idx, columns=fetch.all_equity_tickers()).to_csv(tmp_data / "prices.csv")

    def boom(*a, **k):
        raise ConnectionError("rate limited")

    monkeypatch.setitem(sys.modules, "yfinance", _fake_yf(download=boom))
    px = fetch.fetch_prices()
    assert len(px) == 400


# ------------------------------------------------------------------ options
def _chain(spot, T, r, vol_fn, strikes):
    rows_c, rows_p = [], []
    for k in strikes:
        v = vol_fn(k)
        c, p = fetch.bs_price(spot, k, T, r, v, "call"), fetch.bs_price(spot, k, T, r, v, "put")
        rows_c.append({"strike": k, "bid": c * 0.99, "ask": c * 1.01, "lastPrice": c, "impliedVolatility": 0.00001, "openInterest": 10})
        rows_p.append({"strike": k, "bid": p * 0.99, "ask": p * 1.01, "lastPrice": p, "impliedVolatility": 0.00001, "openInterest": 10})
    return types.SimpleNamespace(calls=pd.DataFrame(rows_c), puts=pd.DataFrame(rows_p))


def test_fetch_options_snapshot(tmp_data, monkeypatch):
    today = datetime.now(timezone.utc).date()
    spot, r = 100.0, 0.04
    exps = [(today + timedelta(days=d)).isoformat() for d in (3, 10, 31, 59, 120)]
    vol_fn = lambda k: 0.30 + 0.6 * max(0.0, (spot - k) / spot)  # flat calls, skewed puts

    class Ticker:
        def __init__(self, sym):
            self.options = tuple(exps)

        def history(self, period=None):
            return pd.DataFrame({"Close": np.r_[spot * (1 + 0.01 * np.sin(np.arange(62))), spot]})

        def option_chain(self, exp):
            T = (date.fromisoformat(exp) - today).days / 365
            return _chain(spot, T, r, vol_fn, np.arange(60, 141, 2.5))

    monkeypatch.setitem(sys.modules, "yfinance", _fake_yf(ticker=Ticker))
    monkeypatch.setattr(config, "OPTIONS_TICKERS", ["SPY", "QQQ"])
    hist = fetch.fetch_options_snapshot(rate=r)
    snap = hist[hist["date"] == today.isoformat()].set_index("ticker")
    assert set(snap.index) == {"SPY", "QQQ"}
    row = snap.loc["SPY"]
    assert row["expiry"] == exps[2] and row["days"] == 31  # closest to 30d inside 14-75d
    assert row["atm_iv"] == pytest.approx(0.30, abs=0.03)  # our own inversion, not Yahoo's junk 0.00001
    assert 0.02 < row["put25_skew"] < 0.25  # downside puts priced richer
    expected_move = 0.8 * 0.30 * math.sqrt(31 / 365)  # ATM straddle ~ 0.8 sigma sqrt(T)
    assert row["implied_move"] == pytest.approx(expected_move, rel=0.15)
    assert row["rv21"] > 0

    # running again the same day replaces that day's rows instead of duplicating them
    hist2 = fetch.fetch_options_snapshot(rate=r)
    assert len(hist2) == 2
    assert (tmp_data / "options_history.csv").exists()


def test_implied_vol_roundtrip():
    for kind in ("call", "put"):
        p = fetch.bs_price(100, 95, 0.1, 0.04, 0.42, kind)
        assert fetch.implied_vol(p, 100, 95, 0.1, 0.04, kind) == pytest.approx(0.42, abs=1e-4)


def test_rebase_cache_handles_split():
    idx = pd.bdate_range("2024-06-03", periods=30)
    cached = pd.DataFrame({"NVDA": 1000.0, "SPY": 500.0}, index=idx[:20])
    # Yahoo now reports NVDA split-adjusted (10:1); SPY unchanged
    fresh = pd.DataFrame({"NVDA": 100.0, "SPY": 500.0}, index=idx[10:])
    out = fresh.combine_first(fetch.rebase_cache(cached, fresh))
    r = out["NVDA"].pct_change().dropna()
    assert r.abs().max() < 1e-9  # no fake -90% return at the splice
    assert out["SPY"].eq(500.0).all()
