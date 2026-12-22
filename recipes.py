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
import portfolio

# Luis's own color code (2026-12-08; other colors tried on 2026-12-22, he asked for these back). NEAR = discount under 25%
EXPENSIVE, CHEAP = "#ef5350", "#26a69a"                 # risk zones; CHEAP also = discount lines from 25%
BUY, SELL, AVG, NEAR = "#ef5350", "#2962ff", "#2962ff", "#ef5350"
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
    d = pool.fetch_daily(sym, years * 365.25)
    if len(d["bars"]) < 2:
        raise ValueError(f"no daily candles for {sym['id']}")
    return d["bars"], d["offset"], d.get("currency")


def window(sid, years=2):
    """The recipe window: start/end bar times and the highest high / lowest low with their dates."""
    sym = _sym(sid)
    bars, off, cur = _daily(sym, years)
    hi = max(bars, key=lambda b: b["high"])
    lo = min(bars, key=lambda b: b["low"])
    return {"sym": sym, "off": off, "currency": cur, "t0": bars[0]["time"], "t1": bars[-1]["time"], "bars": bars,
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
    up = [zone("zone-expensive", hi, mid, EXPENSIVE), zone("zone-cheap", mid, lo, CHEAP)]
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
        price, color = round(hi * (1 - p / 100), 4), NEAR if p < 25 else CHEAP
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


HIDDEN_NOTE = " (note: a position is recorded for this symbol, so the chart shows its own trade marks and average line instead)"


def average_line(uid, sid, label, price, note="", years=2, via="cli"):
    """Recipe 2: blue line at the average buy price, label "Avg <price>" in the middle of the window, no axis box."""
    w = window(sid, years)
    sym, price = w["sym"], portfolio.number(price, "price")
    txt = f"Avg {_fmt(sym, price)}"
    up = [{"id": f"{label}:avg", "kind": "trend-line",
           "points": [{"time": w["t0"], "price": price}, {"time": w["t1"], "price": price}],
           "style": {"color": AVG, "width": 2, "text": txt, "textColor": AVG, "extendLeft": True, "extendRight": True,
                     "horzLabelsAlign": "center", "vertLabelsAlign": "bottom", "showPriceLabels": False},
           "tip": f"Average buy price {_fmt(sym, price)}" + (f"\n{note}" if note else "")}]
    return _save(uid, sym["id"], label, via, up, summary=f"{sym['id']} {txt}" + HIDDEN_NOTE * (sym["id"] in portfolio.positions(uid)))


def trade_pins(uid, sid, label, pins, via="cli"):
    """Recipe 1, many at once: each pin = {side: buy|sell, date: YYYY-MM-DD (exchange day), price, text}.
    Buy = red, sell = blue, placed on that day's daily candle. Hover text = exactly `text` (Luis 2026-12-08: only the
    exposure change, e.g. "5% → 8%"); without text: "BUY · 8 Dec 2025 @ 181.49". Ids `<label>:buy-YYYY-MM-DD`:
    the same side + day + price again = update; another price on the same day = another pin (-2, -3)."""
    if not isinstance(pins, (list, tuple)) or not pins:
        raise ValueError("'pins' must be a non-empty list of {side, date, price, text}")
    rows = []
    for k, p in enumerate(pins):
        if not isinstance(p, dict) or any(f not in p for f in ("side", "date", "price")):
            raise ValueError(f"pin {k + 1}: needs side, date and price")
        side = str(p["side"]).lower()
        if side not in ("buy", "sell"):
            raise ValueError(f"pin {k + 1}: side must be 'buy' or 'sell'")
        try:
            day = dt.date.fromisoformat(str(p["date"]))
        except ValueError:
            raise ValueError(f"pin {k + 1}: date must be YYYY-MM-DD, got {p['date']!r}") from None
        rows.append((side, day, portfolio.number(p["price"], f"pin {k + 1}: price"), str(p.get("text") or p.get("note") or "")))
    years = max(2, (dt.date.today() - min(r[1] for r in rows)).days / 365.25 + 0.1)
    w = window(sid, years)
    sym = w["sym"]
    by_day = {_day(b["time"], w["off"]).date(): b for b in w["bars"]}
    portfolio.check_prices(sym, {"bars": w["bars"], "currency": w["currency"]}, [(r[1].isoformat(), r[2]) for r in rows], "pin")
    taken = {d["id"]: d["points"][0]["price"] for d in _mine(uid, sym["id"], label) if d.get("kind") == "pin"}
    up, used, lines = [], set(), []
    for k, (side, day, price, text) in enumerate(rows):
        bar = by_day.get(day)
        if not bar:
            near = min(by_day, key=lambda d: abs((d - day).days))
            raise ValueError(f"pin {k + 1}: {sym['id']} has no trading day on {day}; nearest: {near} (nothing was drawn)")
        base, n = f"{side}-{day}", 1
        while True:                                     # first free name, or the pin with the same price (= update)
            rid = base + (f"-{n}" if n > 1 else "")
            if rid not in used and taken.get(f"{label}:{rid}", price) == price:
                break
            n += 1
        used.add(rid)
        head = f"{side.upper()} · {_date(w, bar['time'])} @ {_fmt(sym, price)}"
        up.append({"id": f"{label}:{rid}", "kind": "pin", "points": [{"time": bar["time"], "price": price}],
                   "style": {"color": BUY if side == "buy" else SELL}, "tip": text or head})
        lines.append(f"{head}" + (f" · {text}" if text else ""))
    s = f"{sym['id']}: {len(up)} pin(s)" + ("\n" + "\n".join(lines) if len(lines) <= 5 else f", {lines[0]} … {lines[-1]}")
    s += HIDDEN_NOTE * (sym["id"] in portfolio.positions(uid))
    return _save(uid, sym["id"], label, via, up, summary=s)


def trade_pin(uid, sid, label, side, date, price, text="", via="cli"):
    """Recipe 1, one pin (see trade_pins)."""
    return trade_pins(uid, sid, label, [{"side": side, "date": date, "price": price, "text": text}], via)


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
    s = f"{sym['id']}: removed {len(ids)} drawing(s)"
    if not ids:
        own = [d["id"] for d in db.get_drawings(uid, sym["id"], "agent") if d.get("group") == f"agent:{label}"]
        other = [i for i in own if not i.startswith(f"{label}:")]
        s += (f". clear only finds recipe drawings named '{label}:…'" + (f"; yours with other names: {', '.join(other)} "
              f"(remove them with delete_drawings)" if other else "") + (f"; nothing of yours matches {what!r}" if own else
              "; you have no drawings on this symbol"))
    return _save(uid, sym["id"], label, via, [], ids, s)


def delete(uid, sid, label, ids, via="cli"):
    """Delete this agent's drawings by exact id (with or without the '<label>:' prefix). Ids that don't exist or
    belong to someone else -> ValueError naming them (nothing is deleted). Kept in the history (restorable)."""
    sym = _sym(sid)
    if not isinstance(ids, (list, tuple)) or not ids:
        raise ValueError("'ids' must be a non-empty list of drawing ids (see list_drawings)")
    by = {d.get("id"): d for d in db.get_drawings(uid, sym["id"], "agent")}
    found, missing, foreign = [], [], []
    for i in map(str, ids):
        j = i if i in by else f"{label}:{i}" if f"{label}:{i}" in by else None
        if j is None:
            missing.append(i)
        elif by[j].get("group") != f"agent:{label}":
            foreign.append(f"{j} (by {str(by[j].get('group', ''))[6:] or 'you'})")
        else:
            found.append(j)
    if missing or foreign:
        raise ValueError(f"{sym['id']}: nothing deleted. " + "; ".join(
            ([f"not found: {', '.join(missing)}"] if missing else []) + ([f"not yours: {', '.join(foreign)}"] if foreign else [])))
    return _save(uid, sym["id"], label, via, [], found, f"{sym['id']}: deleted {len(found)} drawing(s)")


def listing(uid, sid):
    """All agent drawings on a symbol: [{id, by, kind, color, label, tip, points: [{time, date, price}]}]."""
    sym = _sym(sid)
    iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d")
    return [{"id": d.get("id"), "by": str(d.get("group", ""))[6:], "kind": d.get("kind"),
             "color": (d.get("style") or {}).get("color"),
             "label": (d.get("style") or {}).get("text") or d.get("text") or "", "tip": d.get("tip", ""),
             "points": [{"time": p.get("time"), "date": iso(p["time"]) if isinstance(p.get("time"), (int, float)) else None,
                         "price": p.get("price")} for p in d.get("points") or []]}
            for d in db.get_drawings(uid, sym["id"], "agent")]
