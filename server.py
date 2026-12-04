"""Tiny local server (stdlib only). Browsers can't call Yahoo/Tradegate directly (CORS),
so this proxies them and serves the page.

    python3 server.py        -> http://localhost:8765
"""
import json
import os
import threading
import time
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pool

PORT = int(os.environ.get("PORT", 8765))
STATIC = os.path.join(pool.ROOT, "static")
SETTINGS = os.path.join(pool.ROOT, "settings.json")   # personal chart look, gitignored
DRAWINGS = os.path.join(pool.ROOT, "drawings")        # personal drawings, one file per symbol, gitignored


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"                                   # write-then-rename: never a half-written file
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def drawings_path(sid):
    """Only watchlist ids get a file (also blocks ../ paths)."""
    if not pool.symbol_by_id(sid):
        raise ValueError("unknown symbol")
    return os.path.join(DRAWINGS, sid + ".json")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=STATIC, **kw)

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        try:
            if url.path == "/api/symbols":
                return self._json(pool.load_symbols())
            if url.path == "/api/settings":
                return self._json(read_json(SETTINGS, {}))
            if url.path == "/api/drawings":
                return self._json(read_json(drawings_path(q.get("id", "")), []))
            if url.path == "/api/fundamentals":
                sym = pool.symbol_by_id(q.get("id", ""))
                if not sym:
                    return self._json({"error": "unknown symbol"}, 400)
                return self._json(pool.fetch_eps(sym))
            if url.path == "/api/earnings":
                sym = pool.symbol_by_id(q.get("id", ""))
                if not sym:
                    return self._json({"error": "unknown symbol"}, 400)
                return self._json(pool.fetch_earnings(sym))
            if url.path == "/api/quotes":
                return self._json(pool.fetch_all_quotes())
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
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            if url.path == "/api/settings":
                if not isinstance(data, dict):
                    raise ValueError("settings must be a JSON object")
                write_json(SETTINGS, data)
            elif url.path == "/api/drawings":
                if not isinstance(data, list):
                    raise ValueError("drawings must be a JSON array")
                write_json(drawings_path(q.get("id", "")), data)
            else:
                return self._json({"error": "not found"}, 404)
            return self._json({"ok": True})
        except Exception as e:
            return self._json({"error": str(e)}, 400)

    def log_message(self, fmt, *args):  # quieter console
        if not any(p in str(args[0] if args else "") for p in ("/api/quotes", "/api/settings", "/api/drawings")):
            super().log_message(fmt, *args)


def scheduler():
    """Earnings calendar + EPS refresh: 10 s after start, then hourly. Each pass only hits the network for
    what is due: calendar older than 24 h, a passed earnings date (result), or a pending 10-Q (every 6 h)."""
    time.sleep(10)
    while True:
        pool.refresh_all(log=lambda m: print(time.strftime("%H:%M ") + m, flush=True))
        time.sleep(3600)


if __name__ == "__main__":
    print(f"investingview on http://localhost:{PORT}")
    threading.Thread(target=scheduler, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
