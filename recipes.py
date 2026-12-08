"""Drawing recipes (stdlib only): the agreed agent drawings from docs/drawing-recipes.md, built server-side.

The caller passes only numbers/text; this module computes the 2-year window, high/low/middle, prices,
ids, colors and label positions, and writes to the user's `agent` layer through db.patch_agent_drawings.
Used by `manage.py draw` (local testing) and by the MCP server (MCP-001), so both draw exactly the same.

Ids are `<label>:<recipe id>` (e.g. `pi:zone-cheap`): unique per agent, and re-drawing replaces instead of
duplicating. Every function returns {"symbol", "drew": [ids], "deleted": [ids], "summary": str, "rev"}.
"""
import datetime as dt

import db
import pool

RED, BLUE, GREEN = "#ef5350", "#2962ff", "#26a69a"
MINUS = "\u2212"                                   # true minus sign for labels: −25%


# ---------------------------------------------------------------- helpers
def _who(label, via):
    return {"actor": f"agent:{label}", "via": via}


def _sym(sid):
    sym = db.symbol(sid.upper()) or db.symbol(sid)
    if not sym:
        raise ValueError(f"unknown symbol {sid!r}: add it to the watchlist first")
    return sym


def _fmt(sym, p):
    d = sym.get("decimals")
    return f"{p:,.{d if isinstance(d, int) else (2 if p >= 10 else 4)}f}"


def _day(t, off):
    return dt.datetime.fromtimestamp(t + off, dt.timezone.utc)


def _daily(sym, years=2):
    """Daily candles of the last `years` years: (bars, utc offset of the exchange). Times = market open (UTC)."""
    r = pool._yahoo_chart(sym["yahoo"], "1d", int(years * 365.25) + 1)
    q, off = r["indicators"]["quote"][0], r["meta"].get("gmtoffset", 0)
    bars = [{"time": t, "high": q["high"][i], "low": q["low"][i]}
            for i, t in enumerate(r.get("timestamp") or []) if q["high"][i] is not None and q["low"][i] is not None]
    if len(bars) < 2:
        raise ValueError(f"no daily candles for {sym['id']}")
    return bars, off


def window(sid, years=2):
    """The recipe window: start/end bar times and the highest high / lowest low with their dates."""
    sym = _sym(sid)
    bars, off = _daily(sym, years)
    hi = max(bars, key=lambda b: b["high"])
    lo = min(bars, key=lambda b: b["low"])
    return {"sym": sym, "off": off, "t0": bars[0]["time"], "t1": bars[-1]["time"], "bars": bars,
            "high": hi["high"], "high_t": hi["time"], "low": lo["low"], "low_t": lo["time"]}


def _date(w, t):
    return _day(t, w["off"]).strftime("%-d %b %Y")


def _mine(uid, sid, label, prefix=""):
    return [d for d in db.get_drawings(uid, sid, "agent")
            if d.get("group") == f"agent:{label}" and d.get("id", "").startswith(f"{label}:{prefix}")]


def _save(uid, sid, label, via, upsert, delete=(), summary=""):
    res = db.patch_agent_drawings(uid, sid, upsert, list(delete), _who(label, via))
    return {"symbol": sid, "drew": [d["id"] for d in upsert], "deleted": list(delete), "summary": summary, "rev": res["rev"]}


# ---------------------------------------------------------------- recipes
def risk_zones(uid, sid, label, years=2, via="cli"):
    """Recipe 3: red half (high → middle) and green half (middle → low) of the `years` range, see-through, no text,
    extended to both chart edges (the price band, not the time window, is what matters)."""
    w = window(sid, years)
    sym, mid = w["sym"], round((w["high"] + w["low"]) / 2, 4)
    hi, lo = round(w["high"], 4), round(w["low"], 4)
    zone = lambda rid, top, bottom, color: {
        "id": f"{label}:{rid}", "kind": "rectangle",
        "points": [{"time": w["t0"], "price": top}, {"time": w["t1"], "price": bottom}],
        "style": {"color": color, "width": 0, "fillBackground": True, "backgroundColor": color,
                  "transparency": 85, "extendLeft": True, "extendRight": True}}
    up = [zone("zone-expensive", hi, mid, RED), zone("zone-cheap", mid, lo, GREEN)]
    s = (f"{sym['id']} {years:g}-year range: high {_fmt(sym, hi)} ({_date(w, w['high_t'])}), "
         f"low {_fmt(sym, lo)} ({_date(w, w['low_t'])}), middle {_fmt(sym, mid)}")
    return _save(uid, sym["id"], label, via, up, summary=s)


def discount_lines(uid, sid, label, levels=(10, 25, 50), years=2, via="cli"):
    """Recipe 4: lines at high × (1 − p). Under 25% red, 25% and more green. Label = only the % on the right,
    no axis price box, exact price in the hover text. Old levels of this agent that are not in `levels` go."""
    levels = sorted({int(p) for p in levels})
    if not levels or any(not 0 < p < 100 for p in levels):
        raise ValueError("levels must be whole percentages between 1 and 99, e.g. 10,25,50")
    w = window(sid, years)
    sym, hi = w["sym"], w["high"]
    up = []
    for p in levels:
        price, color = round(hi * (1 - p / 100), 4), RED if p < 25 else GREEN
        up.append({"id": f"{label}:discount-{p}", "kind": "horizontal-line",
                   "points": [{"time": w["t1"], "price": price}],
                   "style": {"color": color, "width": 2, "text": f"{MINUS}{p}%", "textColor": color,
                             "horzLabelsAlign": "right", "showPriceLabels": False},
                   "tip": f"{MINUS}{p}% from the high {_fmt(sym, hi)} ({_date(w, w['high_t'])})\n= {_fmt(sym, price)}"})
    keep = {d["id"] for d in up}
    old = [d["id"] for d in _mine(uid, sym["id"], label, "discount-") if d["id"] not in keep]
    s = f"{sym['id']} high {_fmt(sym, hi)} ({_date(w, w['high_t'])}): " + ", ".join(
        f"{MINUS}{p}% = {_fmt(sym, d['points'][0]['price'])}" for p, d in zip(levels, up))
    return _save(uid, sym["id"], label, via, up, old, s)


def average_line(uid, sid, label, price, note="", years=2, via="cli"):
    """Recipe 2: blue line at the average buy price, label "Avg <price>" in the middle of the window, no axis box."""
    w = window(sid, years)
    sym, price = w["sym"], float(price)
    txt = f"Avg {_fmt(sym, price)}"
    up = [{"id": f"{label}:avg", "kind": "trend-line",
           "points": [{"time": w["t0"], "price": price}, {"time": w["t1"], "price": price}],
           "style": {"color": BLUE, "width": 2, "text": txt, "textColor": BLUE, "extendLeft": True, "extendRight": True,
                     "horzLabelsAlign": "center", "vertLabelsAlign": "bottom", "showPriceLabels": False},
           "tip": f"Average buy price {_fmt(sym, price)}" + (f"\n{note}" if note else "")}]
    return _save(uid, sym["id"], label, via, up, summary=f"{sym['id']} {txt}")


def trade_pin(uid, sid, label, side, date, price, note="", via="cli"):
    """Recipe 1: buy (red) / sell (blue) pin on the daily candle of `date` (YYYY-MM-DD, exchange time).
    No label; the hover text = "BUY · 8 Dec 2025 @ 181.49" + the note (e.g. the exposure change).
    Same side + day again = update (id buy-YYYY-MM-DD)."""
    side = side.lower()
    if side not in ("buy", "sell"):
        raise ValueError("side must be 'buy' or 'sell'")
    day = dt.date.fromisoformat(date)
    years = max(2, (dt.date.today() - day).days / 365.25 + 0.1)
    w = window(sid, years)
    sym, price = w["sym"], float(price)
    hit = [b for b in w["bars"] if _day(b["time"], w["off"]).date() == day]
    if not hit:
        near = min(w["bars"], key=lambda b: abs((_day(b["time"], w["off"]).date() - day).days))
        raise ValueError(f"{sym['id']} has no trading day on {date}; nearest: {_day(near['time'], w['off']).date()}")
    head = f"{side.upper()} · {_date(w, hit[0]['time'])} @ {_fmt(sym, price)}"
    up = [{"id": f"{label}:{side}-{date}", "kind": "pin", "points": [{"time": hit[0]["time"], "price": price}],
           "style": {"color": RED if side == "buy" else BLUE},
           "tip": head + (f"\n{note}" if note else "")}]
    return _save(uid, sym["id"], label, via, up, summary=f"{sym['id']} {head}" + (f" · {note}" if note else ""))


GROUPS = {"zones": "zone-", "discount": "discount-", "avg": "avg", "pins": ("buy-", "sell-"), "all": ""}


def clear(uid, sid, label, what="all", via="cli"):
    """Remove this agent's recipe drawings on a symbol: zones | discount | avg | pins | all | one id.
    Nothing is lost: every deleted drawing stays in the history (restorable)."""
    sym = _sym(sid)
    mine = _mine(uid, sym["id"], label)
    pre = GROUPS.get(what)
    if pre is None:
        ids = [d["id"] for d in mine if d["id"] in (what, f"{label}:{what}")]
    else:
        pre = pre if isinstance(pre, tuple) else (pre,)
        ids = [d["id"] for d in mine if any(d["id"].startswith(f"{label}:{p}") for p in pre)]
    return _save(uid, sym["id"], label, via, [], ids, f"{sym['id']}: removed {len(ids)} drawing(s)")


def listing(uid, sid):
    """All agent drawings on a symbol: [{id, by, kind, label, tip}]."""
    sym = _sym(sid)
    return [{"id": d.get("id"), "by": str(d.get("group", ""))[6:], "kind": d.get("kind"),
             "label": (d.get("style") or {}).get("text") or d.get("text") or "", "tip": d.get("tip", "")}
            for d in db.get_drawings(uid, sym["id"], "agent")]
