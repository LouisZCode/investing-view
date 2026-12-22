"""MCP server for agents (stdlib only, JSON-RPC 2.0 by hand: no SDK). Mounted by server.py at POST /mcp
("streamable HTTP" with plain JSON answers; no streaming needed). Auth = the user's API key
(`Authorization: Bearer iv_…`, from `python3 manage.py key add <name> <label>`): every tool acts on that user,
and the key's label is the agent's name (drawings tagged `agent:<label>`, history actor `agent:<label>`, via `mcp`).

v3 (2026-12-22): get_symbol_overview, trades + positions, compact price tables, strict input checks, tool annotations.
v2 (2026-12-08, from the first real use): watchlist editing (add/remove/order in one call), daily prices for many
symbols, the 4 drawing recipes (docs/drawing-recipes.md, code in recipes.py) incl. many pins per call, delete by id.
Answers carry `structuredContent` (data) + the same as JSON text. `initialize` sends a short summary as `instructions`.
"""
import datetime as dt
import json
import os
from concurrent.futures import ThreadPoolExecutor

import db
import pool
import portfolio
import recipes

NAME, VERSION = "investingview", "3.1.0"
GUIDE = os.path.join(pool.ROOT, "docs", "drawing-recipes.md")
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")   # we use only the stable base methods
WHO = lambda u: {"actor": f"agent:{u['label']}", "via": "mcp"}

INSTRUCTIONS = """Investing View = the person's own chart app; every tool acts on THEIR account, as you (your key's name).
1. Lists: the main one (Portfolio) = what the person owns + market indicators; other lists = stocks they only watch. list_watchlist
   shows all list names; add_symbols, remove_symbols, set_watchlist_order take `list` (default: the main list). Put ideas in another
   list, not in the main one. create_list, update_list (columns, chart elements), remove_list.
2. Start with get_symbol_overview (price, 2-year range, P/E, earnings, position). Raw prices: get_candles, get_daily_closes.
3. Trades: record EVERY buy/sell with record_trades (safe to repeat) and, when you have the broker's numbers, set_position.
   The chart then shows trade marks, average line and profit by itself: no pins or average line needed.
4. Draw ONLY with the recipe tools: draw_risk_zones, draw_discount_lines (re-running updates instead of duplicating).
   draw_average_line / draw_trade_pins are only for symbols without recorded trades.
5. Check with list_drawings; remove with delete_drawings(ids) or clear_drawings(what). Every change is logged.
Prices are always in the chart's currency (see `currency`). Full drawing rules: get_drawing_guide."""


def _guide():
    with open(GUIDE) as f:
        return f.read()


def _iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _sid(a):
    s = str(a.get("symbol", "")).strip()
    if not s:
        raise ValueError("'symbol' is required, e.g. \"PLTR\" (ids as in list_watchlist)")
    return s


def _list(a, key):
    v = a.get(key)
    if not isinstance(v, list) or not v:
        raise ValueError(f"'{key}' must be a non-empty list")
    return v


def _int(a, key, default, top):
    try:
        v = int(a.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(f"'{key}' must be a whole number, got {a[key]!r}") from None
    return max(1, min(v, top))


def _table(bars, cols):
    """Bars as columns + rows with rounded prices: about a third of the size of one object per bar."""
    return {"columns": [c for c, _ in cols], "rows": [[f(b) for _, f in cols] for b in bars]}


_p = lambda k: lambda b: round(b[k], 2 if b[k] >= 10 else 4)
OHLCV = [("open", _p("open")), ("high", _p("high")), ("low", _p("low")), ("close", _p("close")), ("volume", lambda b: b["volume"])]


def _resolve(s):
    """Catalog id (e.g. "SXR8") or Yahoo ticker (e.g. "SXR8.DE", "SAP.DE") -> symbol definition (not saved)."""
    s = str(s).strip()
    if not s:
        raise ValueError("empty symbol")
    return db.symbol(s) or db.symbol(s.upper()) or pool.symbol_from_yahoo(s)


def _each(items, fn):
    """Run fn per item; collect ok results and per-item errors (one bad symbol doesn't stop the rest)."""
    ok, failed = [], []
    for it in items:
        try:
            ok.append(fn(it))
        except (ValueError, LookupError) as e:
            failed.append({"symbol": str(it), "error": str(e)})
    return ok, failed


def _lid(u, a):
    """Argument `list` (a name, any case) -> list id; none = the main list."""
    name = str(a.get("list") or "").strip()
    if not name:
        return None
    all_ = db.lists(u["id"])
    for x in all_:
        if x["name"].lower() == name.lower():
            return x["id"]
    raise ValueError(f"no list called {name!r}; lists: {', '.join(x['name'] for x in all_)}")


def _listed(u, lid):
    return [s["id"] for s in db.watchlist(u["id"], lid=lid)]


# ---------------------------------------------------------------- tool handlers: (user, args) -> dict
def t_guide(u, a):
    return {"guide": _guide()}


def t_watchlist(u, a):
    lid = _lid(u, a)
    syms = db.watchlist(u["id"], lid=lid)
    q = {x["id"]: x for x in pool.fetch_all_quotes({s["id"] for s in syms})}
    r = lambda v, n=2: None if v is None else round(v, n)
    out = [{"symbol": s["id"], "name": s.get("name"), "yahoo": s.get("yahoo"), "last": q.get(s["id"], {}).get("last"),
            "chg_pct": r(q.get(s["id"], {}).get("chg")), "session": q.get(s["id"], {}).get("session"),
            "ext_pct": r(q.get(s["id"], {}).get("ext_chg"))} for s in syms]
    lists = [{"name": x["name"], "main": x["main"], "symbols": len(x["symbols"]), "columns": x["config"]["cols"],
              "chart": x["config"]["show"], **({"shown_below": True} if x["id"] == lid or (lid is None and x["main"]) else {})} for x in db.lists(u["id"])]
    return {"lists": lists, "watchlist": out, "note": "chg_pct = regular-session day change; ext_pct = pre/post-market move only"}


def t_search(u, a):
    q = str(a.get("query", "")).strip()[:60]
    if not q:
        raise ValueError("'query' is required, e.g. \"nvidia\" or \"SAP.DE\"")
    mine = {}                                                   # ticker -> (symbol id, names of the lists it is on)
    for x in db.lists(u["id"]):
        for s in x["symbols"]:
            mine.setdefault(s["yahoo"], (s["id"], []))[1].append(x["name"])
    return {"results": [dict(r, symbol=mine.get(r["yahoo"], (None,))[0], lists=mine.get(r["yahoo"], (None, []))[1]) for r in pool.search(q)]}


def t_add(u, a):
    lid = _lid(u, a)

    def one(s):
        d = _resolve(s)
        before = _listed(u, lid)
        db.add_to_watchlist(u["id"], d, WHO(u), lid)
        return {"symbol": d["id"], "yahoo": d.get("yahoo"), "name": d.get("name"), "status": "already" if d["id"] in before else "added"}
    ok, failed = _each(_list(a, "symbols"), one)
    return {"added": [x for x in ok if x["status"] == "added"], "already_listed": [x["symbol"] for x in ok if x["status"] == "already"],
            "failed": failed, "watchlist": _listed(u, lid)}


def t_remove(u, a):
    lid = _lid(u, a)

    def one(s):
        d = _known(str(s))
        db.remove_from_watchlist(u["id"], d["id"], WHO(u), lid)
        return d["id"]
    ok, failed = _each(_list(a, "symbols"), one)
    return {"removed": ok, "failed": failed, "watchlist": _listed(u, lid),
            "note": "removed = hidden; drawings are kept and come back when the symbol is added again"}


def t_order(u, a):
    order = db.reorder_watchlist(u["id"], [str(x) for x in _list(a, "symbols")], WHO(u), _lid(u, a))
    return {"watchlist": order}


def _look(a):
    """Arguments columns / chart -> list config (only what was given)."""
    return {k: a[arg] for k, arg in (("cols", "columns"), ("show", "chart")) if a.get(arg) is not None}


def _overview(u, lid):
    x = next(x for x in db.lists(u["id"]) if x["id"] == lid)
    return {"list": x["name"], "columns": x["config"]["cols"], "chart": x["config"]["show"], "symbols": [s["id"] for s in x["symbols"]]}


def t_newlist(u, a):
    lid = db.add_list(u["id"], a["name"], _look(a), WHO(u))
    failed = t_add(u, {"symbols": a["symbols"], "list": " ".join(str(a["name"]).split())})["failed"] if a.get("symbols") else []
    return {**_overview(u, lid), "failed": failed}


def t_editlist(u, a):
    lid = _lid(u, a)
    db.update_list(u["id"], lid, a.get("name"), _look(a) or None, a.get("place"), WHO(u))
    return _overview(u, lid)


def t_droplist(u, a):
    db.remove_list(u["id"], _lid(u, a), WHO(u))
    return {"removed": a["list"], "note": "hidden, not deleted", "lists": [x["name"] for x in db.lists(u["id"])]}


def t_candles(u, a):
    sid, tf = _sid(a), a.get("timeframe", "1W")
    sym = _resolve(sid)
    n = _int(a, "limit", 200, 1000)
    if tf == "1D":
        d = pool.fetch_daily(sym, n * 1.5 + 10)
        return {"symbol": sym["id"], "timeframe": tf, "currency": d.get("currency"),
                **_table(d["bars"][-n:], [("date", lambda b: b["date"]), *OHLCV])}
    if tf not in pool.TIMEFRAMES:
        raise ValueError("timeframe must be one of 1m, 1h, 1D, 1W, 1M")
    d = pool.fetch_candles(sym, tf)
    cols = [("time_utc", lambda b: _iso(b["time"])[:16]), *OHLCV]
    if tf in pool.INTRADAY:
        cols.append(("session", lambda b: b.get("s", "regular")))
    return {"symbol": sym["id"], "timeframe": tf, "currency": d.get("currency"), **_table(d["bars"][-n:], cols),
            **({"warning": f"source not answering: data is {d['stale']} s old"} if d.get("stale") else {})}


def _quiet(fn, x):
    try:
        fn(x)
    except Exception:
        pass


def t_overview(u, a):
    syms = _list(a, "symbols")
    if len(syms) > 15:
        raise ValueError("at most 15 symbols per call")
    ok, failed = _each(syms, _resolve)
    return {"symbols": portfolio.overviews(u["id"], ok), "failed": failed,
            "note": "profit in the symbol's currency, without fees not recorded; range_2y.place_pct: 0 = 2-year low, 100 = 2-year high"}


def t_positions(u, a):
    return {"positions": portfolio.positions(u["id"]),
            "note": "avg = cost per share (FIFO). as_of = last broker update or trade; source 'trades' = computed from trades only"}


def t_record(u, a):
    sym = _resolve(_sid(a))
    rows = portfolio.check_trades(sym, _list(a, "trades"))
    ids, dup = db.add_trades(u["id"], sym, rows, WHO(u))
    return {"symbol": sym["id"], "recorded": len(ids), "ids": ids, "already_there": dup,
            "position": portfolio.positions(u["id"]).get(sym["id"])}


def t_trades(u, a):
    d = _known(_sid(a))
    return {"symbol": d["id"], "trades": [{k: t[k] for k in ("id", "side", "date", "qty", "price", "fees", "note")} for t in db.trades(u["id"], d["id"])]}


def t_untrade(u, a):
    ids = _list(a, "ids")
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise ValueError("'ids' must be trade ids (numbers) from list_trades") from None
    db.remove_trades(u["id"], ids, WHO(u))
    return {"removed": ids}


def t_setpos(u, a):
    sym, today = _resolve(_sid(a)), dt.date.today()
    shares = portfolio.number(a.get("shares"), "shares", zero=True)
    avg = portfolio.number(a.get("avg_price") or 0, "avg_price", zero=shares == 0)
    try:
        day = dt.date.fromisoformat(str(a.get("as_of") or today))
    except ValueError:
        raise ValueError("as_of must be YYYY-MM-DD") from None
    if day > today:
        raise ValueError("as_of is in the future")
    db.set_position(u["id"], sym, shares, avg, day.isoformat(), str(a.get("source") or "broker")[:40], WHO(u))
    return {"symbol": sym["id"], "position": portfolio.positions(u["id"]).get(sym["id"])}


def _known(s):
    d = db.symbol(s) or db.symbol(s.upper()) or db.symbol_by_yahoo(s)
    if not d:
        raise ValueError(f"unknown symbol {s!r}")
    return d


def t_closes(u, a):
    syms = _list(a, "symbols")
    if len(syms) > 25:
        raise ValueError("at most 25 symbols per call")
    days = _int(a, "days", 30, 3650)
    def one(s):
        sym = _resolve(s)
        bars = pool.fetch_daily(sym, days * 1.5 + 10)["bars"][-days:]
        return {"symbol": sym["id"], "yahoo": sym.get("yahoo"), "closes": [[b["date"], _p("close")(b)] for b in bars]}
    with ThreadPoolExecutor(max_workers=5) as ex:             # warm the shared cache in parallel, then collect in order
        list(ex.map(lambda s: _quiet(one, s), syms))
    ok, failed = _each(syms, one)
    return {"days": days, "symbols": ok, "failed": failed}


def t_zones(u, a):
    return recipes.risk_zones(u["id"], _sid(a), u["label"], portfolio.number(a.get("years", 2), "years"), via="mcp")


def t_discount(u, a):
    return recipes.discount_lines(u["id"], _sid(a), u["label"], a.get("levels") or (10, 25, 50), via="mcp")


def t_avg(u, a):
    if "price" not in a:
        raise ValueError("'price' (the average buy price) is required")
    return recipes.average_line(u["id"], _sid(a), u["label"], portfolio.number(a["price"], "price"), str(a.get("note", "")), via="mcp")


def t_pin(u, a):
    for k in ("side", "date", "price"):
        if k not in a:
            raise ValueError(f"'{k}' is required")
    return recipes.trade_pin(u["id"], _sid(a), u["label"], str(a["side"]), str(a["date"]), a["price"],
                             str(a.get("text") or a.get("note") or ""), via="mcp")


def t_pins(u, a):
    return recipes.trade_pins(u["id"], _sid(a), u["label"], _list(a, "pins"), via="mcp")


def t_list(u, a):
    return {"symbol": _sid(a), "drawings": recipes.listing(u["id"], _sid(a))}


def t_delete(u, a):
    return recipes.delete(u["id"], _sid(a), u["label"], _list(a, "ids"), via="mcp")


def t_clear(u, a):
    return recipes.clear(u["id"], _sid(a), u["label"], str(a.get("what", "all")), via="mcp")


SYM = {"type": "string", "description": "Symbol id as in list_watchlist, e.g. \"PLTR\""}
SYMS = {"type": "array", "items": {"type": "string"}, "description": "symbol ids (\"PLTR\") or Yahoo tickers (\"SAP.DE\")"}
PIN = {"type": "object", "required": ["side", "date", "price"], "properties": {
    "side": {"type": "string", "enum": ["buy", "sell"]}, "date": {"type": "string", "description": "YYYY-MM-DD (exchange date)"},
    "price": {"type": "number"}, "text": {"type": "string", "description": "the whole hover text, e.g. \"5% → 8%\""}}}
TRADE = {"type": "object", "required": ["side", "date", "qty", "price"], "additionalProperties": False, "properties": {
    "side": {"type": "string", "enum": ["buy", "sell"]}, "date": {"type": "string", "description": "YYYY-MM-DD (exchange date)"},
    "qty": {"type": "number", "description": "shares, fractions allowed"},
    "price": {"type": "number", "description": "per share, in the chart's currency, split-adjusted"},
    "fees": {"type": "number"}, "note": {"type": "string", "description": "optional, e.g. why"}}}
LIST = {"type": "string", "description": "list name; default = the main list (Portfolio)"}
COLUMNS = {"type": "array", "items": {"type": "string", "enum": list(db.COLS)},
           "description": f"up to {db.MAX_COLS}: chg = day %, ext = pre/post %, profit = % vs average cost, high = % from the 2-year high, pe, earn = days to earnings"}
CHART = {"type": "object", "additionalProperties": False, "properties": {k: {"type": "boolean"} for k in db.SHOW},
         "description": "what the chart shows while this list is open; only the keys to change"}
TOOLS = [
    ("get_symbol_overview", "START HERE. Price (with delay/market state), 2-year range, P/E, last earnings (EPS + revenue vs forecast, verdict beat/mixed/miss), next earnings with forecasts and the person's position "
     "with profit, for up to 15 symbols in one call.", {"symbols": SYMS}, ["symbols"], t_overview),
    ("get_positions", "All positions of the person: shares, average cost, realized profit, and how current they are.", {}, [], t_positions),
    ("record_trades", "Save real buys/sells of one symbol (all or nothing). The chart draws marks, average and profit from them. Safe to repeat: "
     "a trade with the same side, date, qty and price is not added twice.",
     {"symbol": SYM, "trades": {"type": "array", "items": TRADE}}, ["symbol", "trades"], t_record),
    ("list_trades", "Recorded trades of one symbol with ids, oldest first.", {"symbol": SYM}, ["symbol"], t_trades),
    ("remove_trades", "Hide wrongly recorded trades by id (kept in the history).",
     {"ids": {"type": "array", "items": {"type": "integer"}}}, ["ids"], t_untrade),
    ("set_position", "Save the broker's own numbers (shares + average cost at the end of a day). They win over the trade list; later trades are "
     "added on top. shares 0 = closed.",
     {"symbol": SYM, "shares": {"type": "number"}, "avg_price": {"type": "number"}, "as_of": {"type": "string", "description": "YYYY-MM-DD, default today"},
      "source": {"type": "string", "description": "e.g. \"IBKR\""}}, ["symbol", "shares"], t_setpos),
    ("get_drawing_guide", "The full drawing rules (colors, ids, label layout). Only needed for details beyond the instructions.",
     {}, [], t_guide),
    ("list_watchlist", "All lists of the person (names, look) and the symbols of one list in order, with last price, day change % and "
     "pre/post-market move %.", {"list": LIST}, [], t_watchlist),
    ("create_list", "New list, optionally with symbols, columns and chart elements.",
     {"name": {"type": "string"}, "symbols": SYMS, "columns": COLUMNS, "chart": CHART}, ["name"], t_newlist),
    ("update_list", "Rename a list, move it or change its look; only what you pass changes.",
     {"list": LIST, "name": {"type": "string", "description": "new name"}, "columns": COLUMNS, "chart": CHART,
      "place": {"type": "integer", "description": "1 = first"}}, ["list"], t_editlist),
    ("remove_list", "Hide a list (its symbols' drawings and trades stay). The main list can't be removed.", {"list": LIST}, ["list"], t_droplist),
    ("search_symbols", "Find Yahoo tickers by name or ticker (e.g. \"nvidia\", \"SAP\"); `lists` = where it already is.",
     {"query": {"type": "string"}}, ["query"], t_search),
    ("add_symbols", "Add symbols to the end of a list (catalog ids or Yahoo tickers). Re-adding a removed one brings back its drawings.",
     {"symbols": SYMS, "list": LIST}, ["symbols"], t_add),
    ("remove_symbols", "Remove symbols from a list (hidden, never deleted; drawings kept).",
     {"symbols": SYMS, "list": LIST}, ["symbols"], t_remove),
    ("set_watchlist_order", "Set the order of a list in one call: the listed symbols first in this order, any unlisted ones keep their order after them.",
     {"symbols": {"type": "array", "items": {"type": "string"}, "description": "symbol ids in the wanted order"}, "list": LIST}, ["symbols"], t_order),
    ("get_candles", "Price history for one symbol as columns + rows, newest last. 1D = daily candles.",
     {"symbol": SYM, "timeframe": {"type": "string", "enum": ["1m", "1h", "1D", "1W", "1M"], "description": "default 1W"},
      "limit": {"type": "integer", "description": "last N bars (default 200, max 1000)"}}, ["symbol"], t_candles),
    ("get_daily_closes", "Daily closing prices for up to 25 symbols in one call, as [date, close] pairs (also symbols not on the watchlist).",
     {"symbols": SYMS, "days": {"type": "integer", "description": "last N trading days (default 30, max 3650)"}}, ["symbols"], t_closes),
    ("draw_risk_zones", "Recipe: red (expensive) and green (cheaper) halves of the last N years' high–low range. "
     "Returns the high, low and middle with dates.",
     {"symbol": SYM, "years": {"type": "number", "description": "window in years (default 2)"}}, ["symbol"], t_zones),
    ("draw_discount_lines", "Recipe: lines at −10% (red), −25% and −50% (green) below the 2-year high; label = the %, exact price on hover.",
     {"symbol": SYM, "levels": {"type": "array", "items": {"type": "integer"}, "description": "percentages, default [10, 25, 50]"}},
     ["symbol"], t_discount),
    ("draw_average_line", "Recipe: blue line at an average buy price. Not needed when trades or a position are recorded.",
     {"symbol": SYM, "price": {"type": "number"}, "note": {"type": "string", "description": "optional extra hover text"}},
     ["symbol", "price"], t_avg),
    ("draw_trade_pin", "Recipe: one buy or sell pin on a trading day (prefer record_trades); hover = exactly `text` (e.g. \"5% → 8%\"). "
     "Same side + day + price again = update. For many pins use draw_trade_pins.",
     {"symbol": SYM, "side": {"type": "string", "enum": ["buy", "sell"]},
      "date": {"type": "string", "description": "YYYY-MM-DD (exchange date)"}, "price": {"type": "number"},
      "text": {"type": "string", "description": "the whole hover text, e.g. \"5% → 8%\""}},
     ["symbol", "side", "date", "price"], t_pin),
    ("draw_trade_pins", "Recipe: many buy/sell pins on one symbol in one call (all or nothing: a bad date stops the call before drawing).",
     {"symbol": SYM, "pins": {"type": "array", "items": PIN}}, ["symbol", "pins"], t_pins),
    ("list_drawings", "All agent drawings on a symbol: id, which agent, kind, color, label, hover text, points (date + price).",
     {"symbol": SYM}, ["symbol"], t_list),
    ("delete_drawings", "Delete YOUR drawings by exact id (as in list_drawings). Unknown or not-yours ids -> error, nothing deleted.",
     {"symbol": SYM, "ids": {"type": "array", "items": {"type": "string"}}}, ["symbol", "ids"], t_delete),
    ("clear_drawings", "Remove YOUR recipe drawings by group (they stay restorable in the history). For exact ids use delete_drawings.",
     {"symbol": SYM, "what": {"type": "string", "description": "zones | discount | avg | pins | all (default) | one drawing id"}},
     ["symbol"], t_clear),
]
BY_NAME = {t[0]: t for t in TOOLS}


READS = {"get_drawing_guide", "list_watchlist", "search_symbols", "get_candles", "get_daily_closes", "get_symbol_overview", "get_positions",
         "list_trades", "list_drawings"}


def _args(name, schema, required, args):
    """Unknown or missing arguments -> one clear sentence (a typo must not silently fall back to a default)."""
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    bad, miss = [k for k in args if k not in schema], [k for k in required if args.get(k) is None]
    if bad:
        raise ValueError(f"{name}: unknown argument {', '.join(map(repr, bad))}; allowed: {', '.join(schema) or 'none'}")
    if miss:
        raise ValueError(f"{name}: missing {', '.join(map(repr, miss))}")
    return args


def tool_list():
    return [{"name": n, "description": d,
             "annotations": {"readOnlyHint": n in READS, "destructiveHint": False, "idempotentHint": True},
             "inputSchema": {"type": "object", "properties": p, "required": r, "additionalProperties": False}}
            for n, d, p, r, _ in TOOLS]


def call(user, name, args):
    """-> MCP tool result: `structuredContent` (the data, ready to use) + the same as text for older clients.
    Errors become isError + one plain sentence the LLM can act on."""
    t = BY_NAME.get(name)
    if not t:
        return {"content": [{"type": "text", "text": f"unknown tool {name!r}"}], "isError": True}
    try:
        res = t[4](user, _args(name, t[2], t[3], args or {}))
    except (ValueError, LookupError, TypeError) as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except Exception as e:                                   # network etc.
        return {"content": [{"type": "text", "text": f"data source error: {e}"}], "isError": True}
    if name == "get_drawing_guide":
        return {"content": [{"type": "text", "text": res["guide"]}], "isError": False}
    if "summary" in res:                                    # recipe result: the sentence first, then the ids
        text = res["summary"] + "\n" + json.dumps({k: res[k] for k in ("drew", "deleted")}, ensure_ascii=False)
    else:
        text = json.dumps(res, ensure_ascii=False, separators=(",", ":"))
    return {"content": [{"type": "text", "text": text}], "structuredContent": res, "isError": False}


def handle(user, msg):
    """One JSON-RPC message -> answer dict, or None for notifications. `user` = {id, username, label}."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "invalid JSON-RPC request"}}
    mid, method, p = msg.get("id"), msg["method"], msg.get("params") or {}
    if mid is None:                                         # notification (e.g. notifications/initialized)
        return None
    if method == "initialize":
        want = p.get("protocolVersion")
        res = {"protocolVersion": want if want in VERSIONS else VERSIONS[0],
               "capabilities": {"tools": {"listChanged": False}},
               "serverInfo": {"name": NAME, "version": VERSION},
               "instructions": INSTRUCTIONS}
    elif method == "ping":
        res = {}
    elif method == "tools/list":
        res = {"tools": tool_list()}
    elif method == "tools/call":
        res = call(user, p.get("name"), p.get("arguments"))
        print(f"[mcp] {user['username']} {user['label']} {p.get('name')} {'error' if res['isError'] else 'ok'}", flush=True)
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": res}
