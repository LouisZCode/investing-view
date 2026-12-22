"""Tiny local server (stdlib only). Browsers can't call Yahoo/Tradegate directly (CORS),
so this proxies them and serves the page. Accounts: every /api route except /api/login needs a
session cookie (browser) or an API key (agents, header "Authorization: Bearer iv_..."). See db.py.
Agents connect through the MCP endpoint POST /mcp (API key only, tools in mcp_tools.py).

    python3 manage.py user add <name>   (once)
    python3 server.py                   -> http://localhost:8790
"""
import http.cookies
import json
import os
import threading
import time
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import db
import mcp_tools
import pool
import portfolio

PORT = int(os.environ.get("PORT", 8790))
STATIC = os.path.join(pool.ROOT, "static")
COOKIE = "iv_session"


def list_id(q):
    """The list a request is about (?list= or body.list); none = the main list."""
    return int(q["list"]) if q and q.get("list") else None


def known_symbol(sid):
    if not pool.symbol_by_id(sid):
        raise ValueError("unknown symbol")
    return sid


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=STATIC, **kw)

    def end_headers(self):
        # pages + vendored JS: the browser must re-check (cheap 304) so a new index.html is never served stale
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _json(self, obj, code=200, cookie=None):
        try:
            body = json.dumps(obj, allow_nan=False).encode()
        except ValueError:                                # NaN / Infinity is not JSON: send null instead of breaking the page
            body = json.dumps(json.loads(json.dumps(obj), parse_constant=lambda _: None)).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _token(self):
        c = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return c[COOKIE].value if COOKIE in c else None

    def _user(self):
        """Logged-in browser (cookie) or agent (API key) -> {"id", "username", "who"} or None.
        who = {"actor", "via"} is written into the history (`events`) with every change."""
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            u = db.key_user(auth[7:].strip())
            return u and dict(u, who={"actor": f"agent:{u['key_name']}", "via": "api"})
        u = db.session_user(self._token())
        return u and dict(u, who={"actor": "user", "via": "web"})

    def _redirect(self, to):
        self.send_response(302)
        self.send_header("Location", to)
        self.end_headers()

    def _mcp(self):
        """POST /mcp: MCP over streamable HTTP, JSON answers. API key only (no cookie: a web page can't drive it),
        and a browser Origin must be this server (DNS-rebinding guard from the MCP spec)."""
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).hostname not in ("localhost", "127.0.0.1"):
            return self._json({"error": "forbidden origin"}, 403)
        auth = self.headers.get("Authorization", "")
        u = db.key_user(auth[7:].strip()) if auth.startswith("Bearer ") else None
        if not u:
            return self._json({"jsonrpc": "2.0", "id": None, "error": {"code": -32001,
                               "message": "API key required: Authorization: Bearer iv_… (python3 manage.py key add <name> <label>)"}}, 401)
        user = {"id": u["id"], "username": u["username"], "label": u["key_name"]}
        try:
            msg = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null")
        except ValueError:
            return self._json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}, 400)
        out = [r for r in (mcp_tools.handle(user, m) for m in msg) if r] if isinstance(msg, list) else mcp_tools.handle(user, msg)
        if not out:                                       # only notifications -> 202, no body
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return self._json(out)

    def _health(self):
        """Can this process still read its files and its database? (2026-12-16: a running server had lost both for 16 h)"""
        problem = None
        try:
            with open(os.path.join(STATIC, "index.html")) as f:
                f.read(1)
            db.list_users()
        except Exception as e:
            problem = str(e)
        return self._json({"app": "investingview", "ok": not problem, "problem": problem}, 503 if problem else 200)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/mcp":                           # no server-to-client stream (spec: 405 is allowed)
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        q = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/api/health":                    # no login: the menu bar app checks files + database with it
            return self._health()
        try:
            user = self._user()
        except Exception as e:
            return self._json({"error": f"database not readable: {e}"}, 503)
        if url.path in ("/", "/index.html") and not user:
            return self._redirect("/login.html")
        if url.path.startswith("/api/") and not user:
            return self._json({"error": "login required"}, 401)
        try:
            if url.path == "/api/me":
                return self._json({"username": user["username"]})
            if url.path == "/api/symbols":
                return self._json(db.watchlist(user["id"]))
            if url.path == "/api/lists":                   # all lists with their symbols, columns and chart elements (WL-004)
                return self._json({"lists": db.lists(user["id"]), "rev": db.lists_rev(user["id"])})
            if url.path == "/api/columns":                 # ?list= : 2-year high, EPS, next earnings per symbol (slow-moving)
                return self._json(portfolio.columns(db.watchlist(user["id"], lid=list_id(q))))
            if url.path == "/api/history":                 # newest first; ?id= for one symbol, ?limit= (max 500)
                return self._json(db.history(user["id"], q.get("id") or None, min(int(q.get("limit", 100)), 500)))
            if url.path == "/api/watchlist/removed":       # hidden (removed) symbols, for a later "show removed" view
                return self._json(db.watchlist(user["id"], "removed"))
            if url.path == "/api/search":                  # Yahoo search, marked when already on this user's list
                mine = {s["yahoo"]: s["id"] for s in db.watchlist(user["id"], lid=list_id(q))}
                res = pool.search(q.get("q", "").strip()[:60]) if q.get("q", "").strip() else []
                return self._json([dict(r, id=mine.get(r["yahoo"])) for r in res])
            if url.path == "/api/settings":
                return self._json(db.get_settings(user["id"]))
            if url.path == "/api/drawings":                # ?id=&layer=user|agent (agent = all agents' drawings)
                layer = q.get("layer", "user")
                if layer not in ("user", "agent"):
                    raise ValueError("layer must be 'user' or 'agent'")
                sid = known_symbol(q.get("id", ""))
                if layer == "agent":
                    return self._json({"drawings": db.get_drawings(user["id"], sid, "agent"), "rev": db.agent_rev(user["id"], sid)})
                return self._json(db.get_drawings(user["id"], sid))
            if url.path == "/api/drawings/rev":            # live refresh: the chart polls this every 2 s
                return self._json({"rev": db.agent_rev(user["id"], known_symbol(q.get("id", ""))), "trades": db.trade_rev(user["id"]), "earnings": pool.earnings_rev(q.get("id", "")),
                                   "lists": db.lists_rev(user["id"])})
            if url.path == "/api/positions":               # all positions; with ?id= also that symbol's trades
                sid = known_symbol(q["id"]) if q.get("id") else None
                return self._json({"positions": portfolio.positions(user["id"]), "rev": db.trade_rev(user["id"]),
                                   "trades": db.trades(user["id"], sid) if sid else []})
            if url.path == "/api/range":                   # 2-year high / low for the position panel
                sym = pool.symbol_by_id(known_symbol(q.get("id", "")))
                return self._json(portfolio.price_range(sym))
            if url.path == "/api/fundamentals":
                sym = pool.symbol_by_id(q.get("id", ""))
                if not sym:
                    return self._json({"error": "unknown symbol"}, 400)
                return self._json(pool.fetch_eps(sym))
            if url.path == "/api/earnings":
                sym = pool.symbol_by_id(q.get("id", ""))
                if not sym:
                    return self._json({"error": "unknown symbol"}, 400)
                return self._json(pool.get_earnings(sym))   # at once; refreshes in the background
            if url.path == "/api/quotes":                  # all symbols of this user's lists; those of ?list= at most 10 s old
                mine = {s["id"] for x in db.lists(user["id"]) for s in x["symbols"]}
                hot = {s["id"] for s in db.watchlist(user["id"], lid=list_id(q))}
                return self._json([x for x in pool.fetch_all_quotes(hot) if x["id"] in mine])
            if url.path == "/api/quote":                   # fast lane (UI-006): the chart's symbol, shared 1 s cache
                sym = pool.symbol_by_id(q.get("id", ""))
                if not sym:
                    return self._json({"error": "unknown symbol"}, 400)
                return self._json(pool.fetch_fast_quote(sym))
            if url.path == "/api/candles":
                sym = pool.symbol_by_id(q.get("id", ""))
                tf = q.get("tf", "1h")
                if not sym or tf not in pool.TIMEFRAMES:
                    return self._json({"error": "unknown symbol or timeframe"}, 400)
                return self._json(pool.fetch_candles(sym, tf))
        except Exception as e:
            return self._json({"error": str(e)}, 502)
        return super().do_GET()

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/mcp":
            return self._mcp()
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null")
            if url.path == "/api/login":
                token = db.login(str(data.get("username", "")), str(data.get("password", "")))
                if not token:
                    time.sleep(1)                             # slows down password guessing
                    return self._json({"error": "wrong username or password"}, 401)
                return self._json({"ok": True}, cookie=f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={db.SESSION_DAYS * 86400}")
            if url.path == "/api/logout":
                if self._token():
                    db.logout(self._token())
                return self._json({"ok": True}, cookie=f"{COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
            user = self._user()
            if not user:
                return self._json({"error": "login required"}, 401)
            if url.path == "/api/watchlist/add":          # body {"yahoo": "<ticker>"} -> the symbol definition
                d = pool.symbol_from_yahoo(str((data or {}).get("yahoo", "")).strip())
                db.add_to_watchlist(user["id"], d, user["who"], list_id(data))
                return self._json(d)
            if url.path == "/api/watchlist/remove":       # body {"id": "<sid>"}; drawings are kept
                db.remove_from_watchlist(user["id"], str(data.get("id", "")), user["who"], list_id(data))
                return self._json({"ok": True})
            if url.path == "/api/watchlist/move":         # body {"id": "<sid>", "before": "<sid>" | null (= end)}
                return self._json(db.move_in_watchlist(user["id"], str(data.get("id", "")), data.get("before"), user["who"], list_id(data)))
            if url.path == "/api/lists/add":              # body {name, config?} -> {id}
                return self._json({"id": db.add_list(user["id"], data.get("name"), data.get("config"), user["who"])})
            if url.path == "/api/lists/update":           # body {list, name?, config?, place?}
                db.update_list(user["id"], list_id(data), data.get("name"), data.get("config"), data.get("place"), user["who"])
                return self._json({"ok": True})
            if url.path in ("/api/lists/remove", "/api/lists/restore"):   # body {list}; hidden, never deleted
                db.remove_list(user["id"], list_id(data), user["who"], restore=url.path.endswith("restore"))
                return self._json({"ok": True})
            if url.path == "/api/settings":
                if not isinstance(data, dict):
                    raise ValueError("settings must be a JSON object")
                db.put_settings(user["id"], data)
            elif url.path == "/api/drawings":             # body = whole array. Browser -> its `user` layer;
                if not isinstance(data, list):            # agent key -> that agent's own set in the `agent` layer
                    raise ValueError("drawings must be a JSON array")
                sid = known_symbol(q.get("id", ""))
                if user["who"]["actor"].startswith("agent:"):
                    if q.get("layer", "agent") != "agent":
                        raise ValueError("agents can only draw on the agent layer")
                    return self._json(db.replace_agent_drawings(user["id"], sid, data, user["who"]))
                if q.get("layer", "user") != "user":
                    raise ValueError("the browser changes agent drawings through /api/drawings/patch")
                db.put_drawings(user["id"], sid, data, who=user["who"])
            elif url.path == "/api/drawings/patch":       # body {upsert: [drawings], delete: [ids], rev}: agent layer only
                if not isinstance(data, dict):
                    raise ValueError("patch must be a JSON object {upsert, delete, rev}")
                return self._json(db.patch_agent_drawings(user["id"], known_symbol(q.get("id", "")), data.get("upsert") or [],
                                                          data.get("delete") or [], user["who"], data.get("rev")))
            else:
                return self._json({"error": "not found"}, 404)
            return self._json({"ok": True})
        except Exception as e:
            return self._json({"error": str(e)}, 400)

    def log_message(self, fmt, *args):  # quieter console
        if not any(p in str(args[0] if args else "") for p in ("/api/quote", "/api/settings", "/api/drawings", "/api/health", "/api/positions", "/api/lists", "/login.html")):
            super().log_message(fmt, *args)


def scheduler():
    """Daily database backup + earnings and EPS: 10 s after start, then every 5 min. Each pass only hits the network
    for what is due (`pool._check_every`: 5 min around a report date, 6 h in quiet weeks)."""
    time.sleep(10)
    log = lambda m: print(time.strftime("%H:%M ") + m, flush=True)
    while True:
        for job in (lambda: (p := db.backup()) and log(f"[backup] {p}"), lambda: pool.refresh_all(log=log)):
            try:
                job()
            except Exception as e:                        # one failed pass must not end the scheduler for good
                log(f"[schedule] failed, next try in 5 min: {e}")
        time.sleep(300)


if __name__ == "__main__":
    db.init()
    if not db.list_users():
        print("no account yet: python3 manage.py user add <name>")
    print(f"investingview on http://localhost:{PORT}")
    threading.Thread(target=scheduler, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
