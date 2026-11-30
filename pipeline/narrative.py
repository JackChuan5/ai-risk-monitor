"""Auto-generated plain-English reading of the latest data ("Today's read")."""
from __future__ import annotations

import math

from . import config

FMT = {
    "drawdown": lambda v: f"{v:+.1%}",
    "realized_vol": lambda v: f"{v:.0%}",
    "rel_strength": lambda v: f"{v:+.1%}",
    "breadth": lambda v: f"{v:.0%}",
    "correlation": lambda v: f"{v:.2f}",
    "ig_oas": lambda v: f"{v * 100:.0f} bp",
    "hy_oas": lambda v: f"{v * 100:.0f} bp",
    "hy_ig_gap": lambda v: f"{v * 100:.0f} bp",
    "baa_spread": lambda v: f"{v * 100:.0f} bp",
    "real_yield": lambda v: f"{v * 100:+.0f} bp",
    "vxn_premium": lambda v: f"{v:.1f} pts",
    "capex_to_ocf": lambda v: f"{v:.0%}",
    "debt_yoy": lambda v: f"{v:+.0%}",
}


def fmt(key: str, v) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "n/a"
    return FMT.get(key, lambda x: f"{x:.2f}")(v)


def _lc(label: str) -> str:
    """Lower-case the first word unless it is an acronym (IG, HY, VXN...)."""
    first = label.split(" ")[0]
    return label if first[:2].isupper() else label[0].lower() + label[1:]


def _move(d: float) -> str:
    if d is None or math.isnan(d):
        return "is unchanged"
    if abs(d) < 1:
        return "is roughly unchanged"
    return f"is {'up' if d > 0 else 'down'} {abs(d):.0f} points"


def _date(iso: str) -> str:
    from datetime import date
    d = date.fromisoformat(iso)
    return f"{d:%B} {d.day}, {d.year}"


def _z(v) -> str:
    return "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:+.1f}σ"


def _sc(v) -> str:
    return "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.0f}"


def build(latest: dict) -> list[str]:
    c = latest["composite"]
    scored = [s for s in latest["segments"] if s["score"] is not None]
    segs = sorted(scored, key=lambda s: s["contribution"] or 0, reverse=True)
    p = []
    p.append(
        f"As of {_date(latest['as_of'])}, the AI Risk Index reads {c['score']:.0f} ({c['regime']}). "
        f"It {_move(c['chg_1w'])} on the week and {_move(c['chg_1m']).replace('is ', '')} over the past month."
    )
    if len(segs) >= 2:
        top, second = segs[0], segs[1]
        calm = min(scored, key=lambda s: s["score"])
        txt = (f"The largest contributors are {top['label']} (score {_sc(top['score'])}) and "
               f"{second['label']} ({_sc(second['score'])}). ")
        if top.get("driver_label"):
            txt += (f"Inside {top['label']}, the strongest signal is {_lc(top['driver_label'])} at "
                    f"{top['driver_value']} ({_z(top['driver_z'])} vs. its 3-year history). ")
        txt += f"The calmest component is {calm['label']} ({_sc(calm['score'])})."
        p.append(txt)
    f = next((s for s in latest["segments"] if s["key"] == "funding"), None)
    if f and f["score"] is not None:
        sig = {x["key"]: x for x in f["signals"]}
        ig, hy = sig.get("ig_oas", {}), sig.get("hy_oas", {})
        if ig.get("raw") is not None and hy.get("raw") is not None:
            lead = (f"In credit, investment-grade spreads are {ig['value']} and high-yield {hy['value']}"
                    + (f" ({_z(ig['z'])} and {_z(hy['z'])})" if ig.get("z") is not None and hy.get("z") is not None else "")
                    + ". ")
        else:
            lead = ""
        p.append(lead + _credit_vs_equity(latest, f["score"]))
    cx = next((s for s in latest["segments"] if s["key"] == "capex"), None)
    if cx and cx["signals"]:
        r = {x["key"]: x for x in cx["signals"]}
        if r.get("capex_to_ocf", {}).get("raw") is not None:
            txt = (f"On fundamentals, the five hyperscalers are spending {r['capex_to_ocf']['value']} of their operating "
                   f"cash flow on capex (trailing twelve months)")
            if r.get("debt_yoy", {}).get("raw") is not None:
                txt += f", with combined debt {r['debt_yoy']['value']} year over year"
            p.append(txt + ".")
    return p


def _credit_vs_equity(latest: dict, funding_score: float) -> str:
    eq = [s for s in latest["segments"] if s["key"] in config.SEGMENTS and s["score"] is not None]
    if not eq:
        return ""
    hot = max(eq, key=lambda s: s["score"])
    gap = hot["score"] - funding_score
    if gap > 15:
        return (f"Equity stress is running ahead of credit: {hot['label']} scores {hot['score']:.0f} against "
                f"{funding_score:.0f} for Funding & Credit, so the market is repricing AI-specific risk rather than "
                "the cost of financing it.")
    if gap < -15:
        return (f"Credit is more stressed than any AI equity component (Funding & Credit {funding_score:.0f}, highest "
                f"equity component {hot['score']:.0f}). That ordering is worth watching, because it suggests financing "
                "conditions are tightening before AI equities react.")
    return (f"Credit and AI equities are telling a similar story: Funding & Credit scores {funding_score:.0f} and the "
            f"most stressed equity component, {hot['label']}, {hot['score']:.0f}.")
