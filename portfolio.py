"""Positions and the one-symbol overview (stdlib only): the numbers behind the position panel and the MCP tools.

Cost basis = FIFO (the oldest shares are sold first), like the owner's broker. When the broker's own numbers are known
(`positions` table: shares + cost basis at the end of a day) they are the starting point and only later trades are
added on top, so small gaps in the trade list (dividends, rounding, fees) never distort the position.
"""
import datetime as dt
import math
from concurrent.futures import ThreadPoolExecutor

import db
import pool


def fifo(trades, lots=()):
    """trades (oldest first) on top of `lots` [[qty, cost per share]] -> (lots left, realized profit, unmatched shares sold)."""
    lots, realized, unmatched = [list(x) for x in lots], 0.0, 0.0
    for t in trades:
        q, fee = t["qty"], t.get("fees") or 0
        if t["side"] == "buy":
            lots.append([q, t["price"] + fee / q])
            continue
        realized -= fee
        while q > 1e-9 and lots:
            take = min(q, lots[0][0])
            realized += take * (t["price"] - lots[0][1])
            lots[0][0] -= take
            q -= take
            if lots[0][0] <= 1e-9:
                lots.pop(0)
        unmatched += max(q, 0)
    return lots, realized, unmatched


def _position(trades, broker):
    if not trades and not broker:
        return None
    late = [t for t in trades if t["date"] > broker["as_of"]] if broker else trades
    start = [[broker["shares"], broker["avg"]]] if broker and broker["shares"] > 0 else []
    lots, _, over = fifo(late, start)
    shares = sum(q for q, _ in lots)
    _, realized, unmatched = fifo(trades)
    return {"shares": round(shares, 4), "avg": round(sum(q * p for q, p in lots) / shares, 4) if shares > 1e-9 else None,
            "as_of": max(([broker["as_of"]] if broker else []) + [t["date"] for t in trades[-1:]]),
            "source": (broker["source"] or "broker") if broker else "trades",
            "realized": round(realized, 2) if any(t["side"] == "sell" for t in trades) else None,
            "trades": len(trades), "incomplete": over > 0.02 or (not broker and unmatched > 0.02)}


def positions(uid):
    """{symbol: position} for every symbol with trades or a broker position."""
    by, broker = {}, db.broker_positions(uid)
    for t in db.trades(uid):
        by.setdefault(t["symbol"], []).append(t)
    return {s: _position(by.get(s, []), broker.get(s)) for s in sorted({*by, *broker})}


def check_trades(sym, rows):
    """Validate + normalize agent/CLI input. The price must fit that day's candle: the usual mistakes are EUR instead of
    USD and prices from before a split. ValueError names the row; nothing is saved then."""
    if not isinstance(rows, (list, tuple)) or not rows:
        raise ValueError("'trades' must be a non-empty list of {side, date, qty, price}")
    out = []
    for k, t in enumerate(rows, 1):
        if not isinstance(t, dict) or any(f not in t for f in ("side", "date", "qty", "price")):
            raise ValueError(f"trade {k}: needs side, date, qty and price")
        side = str(t["side"]).lower()
        if side not in ("buy", "sell"):
            raise ValueError(f"trade {k}: side must be 'buy' or 'sell'")
        try:
            day = dt.date.fromisoformat(str(t["date"]))
        except ValueError:
            raise ValueError(f"trade {k}: date must be YYYY-MM-DD, got {t['date']!r}") from None
        if day > dt.date.today():
            raise ValueError(f"trade {k}: {day} is in the future")
        out.append({"side": side, "date": day.isoformat(), "qty": number(t["qty"], f"trade {k}: qty"),
                    "price": number(t["price"], f"trade {k}: price"), "note": str(t.get("note") or "")[:300],
                    "fees": number(t.get("fees") or 0, f"trade {k}: fees", zero=True)})
    first = min(t["date"] for t in out)
    d = pool.fetch_daily(sym, max(730, (dt.date.today() - dt.date.fromisoformat(first)).days + 10))
    check_prices(sym, d, [(t["date"], t["price"]) for t in out], "trade")
    return sorted(out, key=lambda t: t["date"])


def check_prices(sym, daily, rows, what):
    """Every (date, price) must lie on a trading day and within 15% of that day's low-high."""
    by = {b["date"]: b for b in daily["bars"]}
    if not by:
        raise ValueError(f"no daily candles for {sym['id']}")
    for k, (day, price) in enumerate(rows, 1):
        b = by.get(day)
        if not b:
            near = min(by, key=lambda x: abs((dt.date.fromisoformat(x) - dt.date.fromisoformat(day)).days))
            if near == max(by) and day > near:             # today, before the first candle
                b = by[near]
            else:
                raise ValueError(f"{what} {k}: {sym['id']} has no trading day on {day}; nearest: {near} (nothing was saved)")
        if not b["low"] * 0.85 <= price <= b["high"] * 1.15:
            raise ValueError(f"{what} {k}: {price:g} does not fit {sym['id']} on {day} (low {b['low']:.2f}, high {b['high']:.2f} "
                             f"{daily.get('currency') or ''}). Use the chart's currency and split-adjusted numbers (nothing was saved)")


def number(v, name, zero=False):
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {v!r}") from None
    if not math.isfinite(v) or v < 0 or (v == 0 and not zero):
        raise ValueError(f"{name} must be a positive number")
    return v


def price_range(sym, last=None):
    """2-year high/low from daily candles (same window as the drawing recipes) and where the price is in it."""
    d = pool.fetch_daily(sym, 730.5)
    hi, lo = max(d["bars"], key=lambda b: b["high"]), min(d["bars"], key=lambda b: b["low"])
    last = last or d["bars"][-1]["close"]
    return {"high": round(hi["high"], 4), "high_date": hi["date"], "low": round(lo["low"], 4), "low_date": lo["date"],
            "from_high_pct": round((last / hi["high"] - 1) * 100, 1),
            "place_pct": round((last - lo["low"]) / (hi["high"] - lo["low"]) * 100) if hi["high"] > lo["low"] else None}


def overview(sym, position=None):
    """Everything about one symbol in one small answer. A part whose source fails becomes null + a line in `problems`."""
    out, problems = {"symbol": sym["id"], "name": sym.get("name")}, []

    def part(name, fn):
        try:
            return fn()
        except Exception as e:
            problems.append(f"{name}: {e}")
    q = part("price", lambda: pool.fetch_fast_quote(sym)) or {}
    if "backoff" in q:
        problems.append("price: Yahoo is limiting requests, try again in a few minutes")
    r2 = lambda v: None if v is None else round(v, 4)
    last = q.get("last")
    out["price"] = {"last": r2(last), "currency": q.get("cur"), "day_pct": r2(q.get("chg")), "session": q.get("session"),
                    "ext_pct": r2(q.get("ext_chg")), "market_open": q.get("open"), "delay_min": q.get("delay"),
                    "time": q.get("time") and dt.datetime.fromtimestamp(q["time"], dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")} if last else None
    out["range_2y"] = part("2-year range", lambda: price_range(sym, last))
    e = part("P/E", lambda: pool.fetch_eps(sym)) or {}
    out["pe"] = {"pe": round(last / e["eps"], 1) if last and e["eps"] > 0 else None, "eps_ttm": e["eps"], "quarter": e["quarters"][-1]["end"],
                 "from_press_release": bool(e.get("release")),
                 "newer_results_not_included": e.get("pending")} if e.get("eps") else None
    er = part("earnings", lambda: pool.get_earnings(sym)) or {}
    done = [x for x in er.get("past", []) if x.get("eps") is not None]
    out["earnings"] = {"next": er.get("next"), "last": done[-1] if done else None,
                       "last_8": " ".join(x.get("verdict") or "?" for x in done[-8:]) or None} if er.get("past") or er.get("next") else None
    if position:
        out["position"] = {**position, **worth(position, last)}
    else:
        out["position"] = None
    if problems:
        out["problems"] = problems
    return out


def worth(p, last):
    if not last or not p["avg"] or not p["shares"]:
        return {"value": None, "profit": None, "profit_pct": None}
    return {"value": round(p["shares"] * last, 2), "profit": round(p["shares"] * (last - p["avg"]), 2),
            "profit_pct": round((last / p["avg"] - 1) * 100, 1)}


def overviews(uid, syms):
    pos = positions(uid)
    with ThreadPoolExecutor(max_workers=5) as ex:
        return list(ex.map(lambda s: overview(s, pos.get(s["id"])), syms))


def columns(syms):
    """What the list columns need beyond quotes and positions: {id: {high, eps, next, estimated}}; a failing source = None."""
    def one(s):
        def part(fn):
            try:
                return fn() or {}
            except Exception:
                return {}
        nxt = part(lambda: pool.get_earnings(s)).get("next") or {}
        e = part(lambda: pool.fetch_eps(s))
        return s["id"], {"high": part(lambda: price_range(s)).get("high"), "eps": e.get("eps"), "pending": e.get("pending"),
                         "next": nxt.get("date"), "estimated": bool(nxt.get("estimated"))}
    with ThreadPoolExecutor(max_workers=5) as ex:
        return dict(ex.map(one, syms))
