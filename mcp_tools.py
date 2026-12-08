"""MCP server for agents (stdlib only, JSON-RPC 2.0 by hand: no SDK). Mounted by server.py at POST /mcp
("streamable HTTP" with plain JSON answers; no streaming needed). Auth = the user's API key
(`Authorization: Bearer iv_…`, from `python3 manage.py key add <name> <label>`): every tool acts on that user,
and the key's label is the agent's name (drawings tagged `agent:<label>`, history actor `agent:<label>`, via `mcp`).

v1 (local, 2026-12-08) = simple on purpose: read the watchlist + candles, and draw the 4 agreed recipes
(docs/drawing-recipes.md, code in recipes.py). Watchlist editing and free-form drawing come later (MCP-001).
"""
import datetime as dt
import json
import os

import db
import pool
import recipes

NAME, VERSION = "investingview", "1.0.0"
GUIDE = os.path.join(pool.ROOT, "docs", "drawing-recipes.md")
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")   # we use only the stable base methods

PREFACE = """Investing View: the person's own stock chart app. You act on THEIR account.
- Read: list_watchlist (prices), get_candles (history).
- Draw: ALWAYS use the recipe tools (draw_risk_zones, draw_discount_lines, draw_average_line, draw_trade_pin).
  They compute the window, highs/lows, prices, colors and label positions; you pass only symbol + numbers/text.
  Re-running a recipe updates it (never duplicates). Drawings appear on the person's open chart within ~2 s.
- Your drawings live on your own layer; the person can move/edit/delete them. Every change is logged with your name.
The full drawing guide follows (also via get_drawing_guide).

"""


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


# ---------------------------------------------------------------- tool handlers: (user, args) -> text or obj
def t_guide(u, a):
    return _guide()


def t_watchlist(u, a):
    q = {x["id"]: x for x in pool.fetch_all_quotes()}
    out = []
    for s in db.watchlist(u["id"]):
        x = q.get(s["id"], {})
        r = lambda v, n=2: None if v is None else round(v, n)
        out.append({"symbol": s["id"], "name": s.get("name"), "last": x.get("last"),
                    "chg_pct": r(x.get("chg")), "session": x.get("session"), "ext_pct": r(x.get("ext_chg"))})
    return {"watchlist": out, "note": "chg_pct = regular-session day change; ext_pct = pre/post-market move only"}


def t_candles(u, a):
    sid, tf = _sid(a), a.get("timeframe", "1W")
    sym = pool.symbol_by_id(sid)
    if not sym:
        raise ValueError(f"unknown symbol {sid!r}: it must be on the watchlist")
    if tf not in pool.TIMEFRAMES:
        raise ValueError(f"timeframe must be one of {', '.join(pool.TIMEFRAMES)}")
    n = max(1, min(int(a.get("limit", 200)), 1000))
    bars = pool.fetch_candles(sym, tf)["bars"][-n:]
    return {"symbol": sid, "timeframe": tf, "bars": [dict(b, date=_iso(b["time"])) for b in bars]}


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
                             str(a.get("note", "")), via="mcp")


def t_list(u, a):
    return {"symbol": _sid(a), "drawings": recipes.listing(u["id"], _sid(a))}


def t_clear(u, a):
    return recipes.clear(u["id"], _sid(a), u["label"], str(a.get("what", "all")), via="mcp")


SYM = {"type": "string", "description": "Symbol id as in list_watchlist, e.g. \"PLTR\""}
TOOLS = [
    ("get_drawing_guide", "The drawing recipes and rules (colors, ids, label layout). Read before drawing anything.",
     {}, [], t_guide),
    ("list_watchlist", "The person's watchlist in order, with last price, day change % and pre/post-market move %.",
     {}, [], t_watchlist),
    ("get_candles", "Price history (OHLCV) for one symbol, newest last, with dates.",
     {"symbol": SYM, "timeframe": {"type": "string", "enum": list(pool.TIMEFRAMES), "description": "1m, 1h, 1W (default) or 1M"},
      "limit": {"type": "integer", "description": "last N bars (default 200, max 1000)"}}, ["symbol"], t_candles),
    ("draw_risk_zones", "Recipe: red (expensive) and green (cheaper) halves of the last N years' high–low range. "
     "Returns the high, low and middle with dates.",
     {"symbol": SYM, "years": {"type": "number", "description": "window in years (default 2)"}}, ["symbol"], t_zones),
    ("draw_discount_lines", "Recipe: lines at −10% (red), −25% and −50% (green) below the 2-year high; label = the %, exact price on hover.",
     {"symbol": SYM, "levels": {"type": "array", "items": {"type": "integer"}, "description": "percentages, default [10, 25, 50]"}},
     ["symbol"], t_discount),
    ("draw_average_line", "Recipe: blue line at the person's average buy price, label \"Avg <price>\".",
     {"symbol": SYM, "price": {"type": "number"}, "note": {"type": "string", "description": "optional extra hover text"}},
     ["symbol", "price"], t_avg),
    ("draw_trade_pin", "Recipe: buy (red) or sell (blue) pin on a trading day; the hover text shows side, date, price + note "
     "(e.g. \"Increasing my position from 0% to 5%\"). Same side + day again = update.",
     {"symbol": SYM, "side": {"type": "string", "enum": ["buy", "sell"]},
      "date": {"type": "string", "description": "YYYY-MM-DD (exchange date)"}, "price": {"type": "number"},
      "note": {"type": "string", "description": "the exposure change, e.g. \"Reduced my position from 10% to 3%\""}},
     ["symbol", "side", "date", "price"], t_pin),
    ("list_drawings", "All agent drawings on a symbol (id, which agent, kind, label, hover text).",
     {"symbol": SYM}, ["symbol"], t_list),
    ("clear_drawings", "Remove YOUR recipe drawings on a symbol (they stay restorable in the history).",
     {"symbol": SYM, "what": {"type": "string", "description": "zones | discount | avg | pins | all (default) | one drawing id"}},
     ["symbol"], t_clear),
]
BY_NAME = {t[0]: t for t in TOOLS}


def tool_list():
    return [{"name": n, "description": d,
             "inputSchema": {"type": "object", "properties": p, "required": r, "additionalProperties": False}}
            for n, d, p, r, _ in TOOLS]


def call(user, name, args):
    """-> MCP tool result. Errors become isError + one plain sentence the LLM can act on."""
    t = BY_NAME.get(name)
    if not t:
        return {"content": [{"type": "text", "text": f"unknown tool {name!r}"}], "isError": True}
    try:
        res = t[4](user, args or {})
    except (ValueError, LookupError, TypeError) as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except Exception as e:                                   # network etc.
        return {"content": [{"type": "text", "text": f"data source error: {e}"}], "isError": True}
    if isinstance(res, dict) and "summary" in res:         # recipe result: the sentence first, then the ids
        text = res["summary"] + "\n" + json.dumps({k: res[k] for k in ("drew", "deleted")})
    else:
        text = res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}], "isError": False}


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
               "instructions": PREFACE + _guide()}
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
