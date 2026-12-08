"""MCP server for agents (stdlib only, JSON-RPC 2.0 by hand: no SDK). Mounted by server.py at POST /mcp
("streamable HTTP" with plain JSON answers; no streaming needed). Auth = the user's API key
(`Authorization: Bearer iv_…`, from `python3 manage.py key add <name> <label>`): every tool acts on that user,
and the key's label is the agent's name (drawings tagged `agent:<label>`, history actor `agent:<label>`, via `mcp`).

v2 (2026-12-08, from the first real use): watchlist editing (add/remove/order in one call), daily prices for many
symbols, the 4 drawing recipes (docs/drawing-recipes.md, code in recipes.py) incl. many pins per call, delete by id.
Answers carry `structuredContent` (data) + the same as JSON text. `initialize` sends a short summary as `instructions`.
"""
import datetime as dt
import json
import os

import db
import pool
import recipes

NAME, VERSION = "investingview", "2.0.0"
GUIDE = os.path.join(pool.ROOT, "docs", "drawing-recipes.md")
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")   # we use only the stable base methods
WHO = lambda u: {"actor": f"agent:{u['label']}", "via": "mcp"}

INSTRUCTIONS = """Investing View = the person's own chart app; every tool acts on THEIR account, as you (your key's name).
1. Watchlist: list_watchlist, search_symbols, add_symbols, remove_symbols (hidden, restorable by adding again), set_watchlist_order.
2. Data: get_candles (1m, 1h, 1D, 1W, 1M), get_daily_closes (several symbols at once, also ones not on the list).
3. Draw ONLY with the recipe tools: draw_risk_zones, draw_discount_lines, draw_average_line, draw_trade_pin / draw_trade_pins.
   They compute levels, colors and label layout; re-running updates instead of duplicating. A pin's hover = exactly your text (e.g. "5% → 8%").
4. Check with list_drawings (ids, colors, points); remove with delete_drawings(ids) or clear_drawings(what). Every change is logged.
Colors: red = buy / expensive / −10%, blue = sell / average price, green = cheaper. Full rules: get_drawing_guide."""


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


# ---------------------------------------------------------------- tool handlers: (user, args) -> dict
def t_guide(u, a):
    return {"guide": _guide()}


def t_watchlist(u, a):
    q = {x["id"]: x for x in pool.fetch_all_quotes()}
    r = lambda v, n=2: None if v is None else round(v, n)
    out = [{"symbol": s["id"], "name": s.get("name"), "yahoo": s.get("yahoo"), "last": q.get(s["id"], {}).get("last"),
            "chg_pct": r(q.get(s["id"], {}).get("chg")), "session": q.get(s["id"], {}).get("session"),
            "ext_pct": r(q.get(s["id"], {}).get("ext_chg"))} for s in db.watchlist(u["id"])]
    return {"watchlist": out, "note": "chg_pct = regular-session day change; ext_pct = pre/post-market move only"}


def t_search(u, a):
    q = str(a.get("query", "")).strip()[:60]
    if not q:
        raise ValueError("'query' is required, e.g. \"nvidia\" or \"SAP.DE\"")
    mine = {s["yahoo"]: s["id"] for s in db.watchlist(u["id"])}
    return {"results": [dict(r, on_watchlist=r["yahoo"] in mine, symbol=mine.get(r["yahoo"])) for r in pool.search(q)]}


def t_add(u, a):
    def one(s):
        d = _resolve(s)
        before = {x["id"] for x in db.watchlist(u["id"])}
        db.add_to_watchlist(u["id"], d, WHO(u))
        return {"symbol": d["id"], "yahoo": d.get("yahoo"), "name": d.get("name"), "status": "already" if d["id"] in before else "added"}
    ok, failed = _each(_list(a, "symbols"), one)
    if ok:
        pool._quote_cache["t"] = 0                               # next quotes include the new symbols
    return {"added": [x for x in ok if x["status"] == "added"], "already_listed": [x["symbol"] for x in ok if x["status"] == "already"],
            "failed": failed, "watchlist": [s["id"] for s in db.watchlist(u["id"])]}


def t_remove(u, a):
    def one(s):
        d = db.symbol(str(s)) or db.symbol(str(s).upper()) or db.symbol_by_yahoo(str(s))
        if not d:
            raise ValueError(f"unknown symbol {s!r}")
        db.remove_from_watchlist(u["id"], d["id"], WHO(u))
        return d["id"]
    ok, failed = _each(_list(a, "symbols"), one)
    return {"removed": ok, "failed": failed, "watchlist": [s["id"] for s in db.watchlist(u["id"])],
            "note": "removed = hidden; drawings are kept and come back when the symbol is added again"}


def t_order(u, a):
    order = db.reorder_watchlist(u["id"], [str(x) for x in _list(a, "symbols")], WHO(u))
    return {"watchlist": order}


def t_candles(u, a):
    sid, tf = _sid(a), a.get("timeframe", "1W")
    sym = _resolve(sid)
    n = max(1, min(int(a.get("limit", 200)), 1000))
    if tf == "1D":
        bars = pool.fetch_daily(sym, n * 1.5 + 10)["bars"][-n:]
        return {"symbol": sym["id"], "timeframe": tf, "bars": bars}
    if tf not in pool.TIMEFRAMES:
        raise ValueError(f"timeframe must be one of 1m, 1h, 1D, 1W, 1M")
    bars = pool.fetch_candles(sym, tf)["bars"][-n:]
    return {"symbol": sym["id"], "timeframe": tf, "bars": [dict(b, date=_iso(b["time"])) for b in bars]}


def t_closes(u, a):
    syms = _list(a, "symbols")
    if len(syms) > 25:
        raise ValueError("at most 25 symbols per call")
    days = max(1, min(int(a.get("days", 30)), 3650))
    def one(s):
        sym = _resolve(s)
        bars = pool.fetch_daily(sym, days * 1.5 + 10)["bars"][-days:]
        return {"symbol": sym["id"], "yahoo": sym.get("yahoo"), "closes": [{"date": b["date"], "close": b["close"]} for b in bars]}
    ok, failed = _each(syms, one)
    return {"days": days, "symbols": ok, "failed": failed}


def t_zones(u, a):
    return recipes.risk_zones(u["id"], _sid(a), u["label"], float(a.get("years", 2)), via="mcp")


def t_discount(u, a):
    return recipes.discount_lines(u["id"], _sid(a), u["label"], a.get("levels") or (10, 25, 50), via="mcp")


def t_avg(u, a):
    if "price" not in a:
        raise ValueError("'price' (the average buy price) is required")
    return recipes.average_line(u["id"], _sid(a), u["label"], float(a["price"]), str(a.get("note", "")), via="mcp")


def t_pin(u, a):
    for k in ("side", "date", "price"):
        if k not in a:
            raise ValueError(f"'{k}' is required")
    return recipes.trade_pin(u["id"], _sid(a), u["label"], str(a["side"]), str(a["date"]), float(a["price"]),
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
TOOLS = [
    ("get_drawing_guide", "The full drawing rules (colors, ids, label layout). Only needed for details beyond the instructions.",
     {}, [], t_guide),
    ("list_watchlist", "The person's watchlist in order, with last price, day change % and pre/post-market move %.",
     {}, [], t_watchlist),
    ("search_symbols", "Find Yahoo tickers by name or ticker (e.g. \"nvidia\", \"SAP\"); marks the ones already on the watchlist.",
     {"query": {"type": "string"}}, ["query"], t_search),
    ("add_symbols", "Add symbols to the end of the watchlist (catalog ids or Yahoo tickers). Re-adding a removed one brings back its drawings.",
     {"symbols": SYMS}, ["symbols"], t_add),
    ("remove_symbols", "Remove symbols from the watchlist (hidden, never deleted; drawings kept).",
     {"symbols": SYMS}, ["symbols"], t_remove),
    ("set_watchlist_order", "Set the watchlist order in one call: the listed symbols first in this order, any unlisted ones keep their order after them.",
     {"symbols": {"type": "array", "items": {"type": "string"}, "description": "symbol ids in the wanted order"}}, ["symbols"], t_order),
    ("get_candles", "Price history (OHLCV) for one symbol, newest last, with dates. 1D = daily candles.",
     {"symbol": SYM, "timeframe": {"type": "string", "enum": ["1m", "1h", "1D", "1W", "1M"], "description": "default 1W"},
      "limit": {"type": "integer", "description": "last N bars (default 200, max 1000)"}}, ["symbol"], t_candles),
    ("get_daily_closes", "Daily closing prices for up to 25 symbols in one call (also symbols not on the watchlist).",
     {"symbols": SYMS, "days": {"type": "integer", "description": "last N trading days (default 30, max 3650)"}}, ["symbols"], t_closes),
    ("draw_risk_zones", "Recipe: red (expensive) and green (cheaper) halves of the last N years' high–low range. "
     "Returns the high, low and middle with dates.",
     {"symbol": SYM, "years": {"type": "number", "description": "window in years (default 2)"}}, ["symbol"], t_zones),
    ("draw_discount_lines", "Recipe: lines at −10% (red), −25% and −50% (green) below the 2-year high; label = the %, exact price on hover.",
     {"symbol": SYM, "levels": {"type": "array", "items": {"type": "integer"}, "description": "percentages, default [10, 25, 50]"}},
     ["symbol"], t_discount),
    ("draw_average_line", "Recipe: blue line at the person's average buy price, label \"Avg <price>\".",
     {"symbol": SYM, "price": {"type": "number"}, "note": {"type": "string", "description": "optional extra hover text"}},
     ["symbol", "price"], t_avg),
    ("draw_trade_pin", "Recipe: one buy (red) or sell (blue) pin on a trading day; hover = exactly `text` (e.g. \"5% → 8%\"). "
     "Same side + day again = update. For many pins use draw_trade_pins.",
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


def tool_list():
    return [{"name": n, "description": d,
             "inputSchema": {"type": "object", "properties": p, "required": r, "additionalProperties": False}}
            for n, d, p, r, _ in TOOLS]


def call(user, name, args):
    """-> MCP tool result: `structuredContent` (the data, ready to use) + the same as text for older clients.
    Errors become isError + one plain sentence the LLM can act on."""
    t = BY_NAME.get(name)
    if not t:
        return {"content": [{"type": "text", "text": f"unknown tool {name!r}"}], "isError": True}
    try:
        res = t[4](user, args or {})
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
