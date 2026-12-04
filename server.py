"""Tiny local server (stdlib only). Browsers can't call Yahoo/Tradegate directly (CORS),
so this proxies them and serves the page.

    python3 server.py        -> http://localhost:8765
"""
import json
import os
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pool

PORT = int(os.environ.get("PORT", 8765))
STATIC = os.path.join(pool.ROOT, "static")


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

    def log_message(self, fmt, *args):  # quieter console
        if "/api/quotes" not in (args[0] if args else ""):
            super().log_message(fmt, *args)


if __name__ == "__main__":
    print(f"investingview on http://localhost:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
