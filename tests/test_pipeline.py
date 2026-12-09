import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import pandas as pd

from pipeline import index, mock
from pipeline.fetch import _ttm_from_facts

ROOT = Path(__file__).resolve().parent.parent


def test_rolling_z_has_no_lookahead():
    rng = np.random.default_rng(0)
    s = pd.Series(rng.normal(size=1500), index=pd.bdate_range("2020-01-01", periods=1500))
    z1 = index.rolling_z(s)
    s2 = s.copy()
    s2.iloc[1000:] += 50  # change the future only
    z2 = index.rolling_z(s2)
    pd.testing.assert_series_equal(z1.iloc[:1000], z2.iloc[:1000])


def test_rolling_z_direction_and_clip():
    s = pd.Series(np.r_[np.zeros(300) + np.random.default_rng(1).normal(0, 1, 300), [100.0]],
                  index=pd.bdate_range("2020-01-01", periods=301))
    assert index.rolling_z(s, +1).iloc[-1] == 3.0
    assert index.rolling_z(s, -1).iloc[-1] == -3.0


def _fact(start, end, val, form="10-Q", filed=None):
    return {"start": start, "end": end, "val": val, "form": form, "filed": filed or end}


def test_ttm_from_year_to_date_facts():
    # FY = calendar year. Quarterly flows: 2023 = 10/q, 2024 = 20/q
    facts = [
        _fact("2023-01-01", "2023-12-31", 40, "10-K"),
        _fact("2023-01-01", "2023-03-31", 10), _fact("2023-01-01", "2023-06-30", 20), _fact("2023-01-01", "2023-09-30", 30),
        _fact("2024-01-01", "2024-03-31", 20), _fact("2024-01-01", "2024-06-30", 40), _fact("2024-01-01", "2024-09-30", 60),
        _fact("2024-01-01", "2024-12-31", 80, "10-K"),
    ]
    ttm = _ttm_from_facts(facts, flow=True)
    assert ttm[pd.Timestamp("2023-12-31")] == 40
    assert ttm[pd.Timestamp("2024-03-31")] == 50   # 20 + 40 - 10
    assert ttm[pd.Timestamp("2024-06-30")] == 60
    assert ttm[pd.Timestamp("2024-09-30")] == 70
    assert ttm[pd.Timestamp("2024-12-31")] == 80


def test_composite_contributions_sum_to_composite_z():
    res = index.compute(mock.prices(), mock.fred(), mock.fundamentals())
    total = res["contrib"].sum(axis=1)
    ok = res["comp_z"].notna()
    np.testing.assert_allclose(total[ok], res["comp_z"][ok], atol=1e-9)
    assert res["composite"].dropna().between(0, 100).all()


def _offline_build(out):
    """Run the demo build into a temp dir so tests never overwrite the live site/data."""
    subprocess.run([sys.executable, "-m", "pipeline.build", "--offline", "--out", str(out)], cwd=ROOT, check=True)
    return out


def test_offline_build_writes_site_data(tmp_path):
    out = _offline_build(tmp_path)
    latest = json.loads((out / "latest.json").read_text())
    assert 0 <= latest["composite"]["score"] <= 100
    assert len(latest["segments"]) == 6
    assert latest["narrative"]


# ------------------------------------------------------------- capex aggregate
def _fund(rows):
    return pd.DataFrame(rows, columns=["date", "ticker", "capex_ttm", "ocf_ttm", "debt"])


def test_capex_aggregate_skips_incomplete_quarters_and_carries_debt():
    from pipeline import config
    tick = list(config.SEC_COMPANIES)
    rows = []
    for q in pd.date_range("2023-03-31", periods=6, freq="QE"):
        for t in tick:
            if t == "META" and q == pd.Timestamp("2023-09-30"):
                continue  # META missing this quarter -> quarter must be dropped, not summed as 0
            debt = None if (t == "AMZN" and q == pd.Timestamp("2024-03-31")) else 10.0 * (1 + 0.1 * (q.year - 2023))
            rows.append([q, t, 2.0, 4.0, debt])
    agg = index.capex_aggregate(_fund(rows))
    assert pd.Timestamp("2023-09-30") not in agg.index
    assert agg.loc["2023-06-30", "capex_ttm"] == 2.0 * len(tick)
    assert agg.loc["2023-06-30", "capex_to_ocf"] == 0.5
    assert agg.loc["2024-03-31", "debt"] == 11.0 * 4 + 10.0  # AMZN's missing debt carried from last quarter
    assert agg.loc["2024-06-30", "debt_yoy"] == pytest.approx(55.0 / 50.0 - 1)


def test_capex_signal_respects_filing_lag():
    from pipeline import config
    rows = [[pd.Timestamp("2024-03-31"), t, 1.0, 2.0, 1.0] for t in config.SEC_COMPANIES]
    idx = pd.bdate_range("2024-03-01", "2024-06-30")
    sig = index.capex_signals(_fund(rows), idx)
    assert sig.loc[:"2024-05-14", "capex_to_ocf"].isna().all()   # 45 days not yet passed
    assert sig.loc["2024-05-15":, "capex_to_ocf"].eq(0.5).all()


def test_compute_survives_missing_sources():
    prices = mock.prices()
    empty_fund = _fund([])
    res = index.compute(prices, pd.DataFrame(), empty_fund)
    assert res["seg_z"]["funding"].isna().all() and res["seg_z"]["capex"].isna().all()
    ok = res["comp_z"].notna()
    np.testing.assert_allclose(res["contrib"].sum(axis=1)[ok], res["comp_z"][ok], atol=1e-9)
    assert res["composite"].dropna().between(0, 100).all()


def test_backtest_reading_matches_numbers():
    from pipeline import backtest
    res = index.compute(mock.prices(), mock.fred(), mock.fundamentals())
    bt = backtest.run(res["composite"], res["ai_basket"])
    s = bt["stats"]
    assert sum(b["days"] for b in bt["buckets"]) == bt["n"]
    text = " ".join(bt["reading"])
    assert f"{s['spearman_fwd_vol']:+.2f}" in text
    if s["high_days"]:
        word = "above" if s["high_p_dd15"] > s["base_p_dd15"] else "below" if s["high_p_dd15"] < s["base_p_dd15"] else "equal to"
        assert word in text


def test_offline_build_writes_every_json_file(tmp_path):
    out = _offline_build(tmp_path)
    for name in ["meta", "latest", "history", "signals", "fundamentals", "options", "backtest", "content"]:
        d = json.loads((out / f"{name}.json").read_text())
        assert d, name
    meta = json.loads((out / "meta.json").read_text())
    assert meta["mode"] == "demo"
    fund = json.loads((out / "fundamentals.json").read_text())
    assert len(fund["companies"]) == 5
    hist = json.loads((out / "history.json").read_text())
    assert len(hist["dates"]) == len(hist["composite"])


def test_baa_only_counts_before_ice_has_a_z_score():
    fred = mock.fred()
    fred.loc[: "2023-11-27", ["BAMLC0A0CM", "BAMLH0A0HYM2", "BAMLC0A4CBBB"]] = np.nan  # FRED's ICE coverage
    res = index.compute(mock.prices(), fred, mock.fundamentals())
    z = res["z"]["funding"]
    assert z["baa_spread"].notna().any()
    assert z.loc[z["ig_oas"].notna(), "baa_spread"].isna().all()


def test_funding_uses_previous_day_fred_values():
    idx = pd.bdate_range("2024-01-01", periods=5)
    fred = pd.DataFrame({"BAMLC0A0CM": [1.0, 2.0, 3.0, 4.0, 5.0]}, index=idx)
    sig = index.funding_signals(fred, idx)
    assert np.isnan(sig["ig_oas"].iloc[0]) and sig["ig_oas"].iloc[-1] == 4.0
