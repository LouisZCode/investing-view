"""SQLite store (stdlib only): accounts, sessions, API keys, the shared symbol catalog, and per-user
watchlist / settings / drawings. One file: data/iv.db (gitignored, personal).

Users are created on the command line:  python3 manage.py user add <name>
"""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("IV_DB", os.path.join(ROOT, "data", "iv.db"))
SESSION_DAYS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE, pw_hash TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (           -- browser logins; only the sha256 of the cookie is stored
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys (           -- for agents / MCP (MCP-001); only the sha256 of the key is stored
  key_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, created INTEGER NOT NULL, last_used INTEGER);
CREATE TABLE IF NOT EXISTS symbols (            -- shared catalog: one row per tradable symbol, any user can watch it
  id TEXT PRIMARY KEY, def TEXT NOT NULL);       -- def = {"id","name","group","yahoo","decimals","live"?}
CREATE TABLE IF NOT EXISTS watchlist (            -- rows are never deleted: removed = status 'removed' (hidden)
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, symbol_id TEXT NOT NULL REFERENCES symbols(id),
  pos REAL NOT NULL, status TEXT NOT NULL DEFAULT 'active', added_at INTEGER, added_by TEXT,
  removed_at INTEGER, removed_by TEXT, PRIMARY KEY (user_id, symbol_id));
CREATE TABLE IF NOT EXISTS settings (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drawings (           -- whole plugin array per user + symbol + layer ('user' | 'agent')
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, symbol_id TEXT NOT NULL, layer TEXT NOT NULL DEFAULT 'user',
  data TEXT NOT NULL, updated INTEGER NOT NULL, PRIMARY KEY (user_id, symbol_id, layer));
CREATE TABLE IF NOT EXISTS events (              -- append-only history: never UPDATEd or DELETEd (HIST-001)
  id INTEGER PRIMARY KEY AUTOINCREMENT, time INTEGER NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  actor TEXT NOT NULL,                           -- 'user' | 'agent:<api key label>'
  via TEXT NOT NULL,                             -- 'web' | 'api' | 'mcp' | 'cli'
  action TEXT NOT NULL,                          -- watchlist.add/remove/move/import, drawing.add/edit/delete
  symbol TEXT, details TEXT);                    -- details = JSON (positions, full drawing snapshots)
CREATE INDEX IF NOT EXISTS events_user_symbol ON events (user_id, symbol, time);
"""
CLI = {"actor": "user", "via": "cli"}             # who = {"actor", "via"} of the change; manage.py = Luis on the terminal

# columns added after a table first shipped (additive migrations, run on every start)
MIGRATIONS = [("watchlist", "status", "TEXT NOT NULL DEFAULT 'active'"), ("watchlist", "added_at", "INTEGER"),
              ("watchlist", "added_by", "TEXT"), ("watchlist", "removed_at", "INTEGER"), ("watchlist", "removed_by", "TEXT")]


def connect():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    con = sqlite3.connect(DB, timeout=10, isolation_level=None)   # autocommit; `with tx(con)` for multi-statement writes
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")      # browser + scheduler + agents read while one writes
    return con


def init():
    with connect() as con:
        con.executescript(SCHEMA)
        for table, col, ddl in MIGRATIONS:
            if col not in {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def log_event(con, uid, who, action, symbol=None, details=None):
    con.execute("INSERT INTO events (time, user_id, actor, via, action, symbol, details) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (int(time.time()), uid, who["actor"], who["via"], action, symbol,
                 json.dumps(details, separators=(",", ":")) if details is not None else None))


def history(uid, symbol=None, limit=100):
    """Newest first: [{time, actor, via, action, symbol, details}]."""
    q, args = "SELECT time, actor, via, action, symbol, details FROM events WHERE user_id = ?", [uid]
    if symbol:
        q += " AND symbol = ?"; args.append(symbol)
    with connect() as con:
        return [dict(r, details=json.loads(r["details"]) if r["details"] else None)
                for r in con.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit))]


class tx:
    """BEGIN IMMEDIATE ... COMMIT / ROLLBACK."""
    def __init__(self, con): self.con = con
    def __enter__(self): self.con.execute("BEGIN IMMEDIATE"); return self.con
    def __exit__(self, et, *_): self.con.execute("ROLLBACK" if et else "COMMIT")


def _sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


# ---------- users + passwords (scrypt, salted)
def _hash_pw(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, maxmem=64 * 2 ** 20)
    return f"scrypt${salt.hex()}${h.hex()}"


def _check_pw(pw, stored):
    _, salt, _h = stored.split("$")
    return hmac.compare_digest(_hash_pw(pw, bytes.fromhex(salt)), stored)


def add_user(username, password):
    with connect() as con:
        cur = con.execute("INSERT INTO users (username, pw_hash, created) VALUES (?, ?, ?)",
                          (username, _hash_pw(password), int(time.time())))
        return cur.lastrowid


def set_password(username, password):
    with connect() as con:
        uid = user_id(username, con)
        con.execute("UPDATE users SET pw_hash = ? WHERE id = ?", (_hash_pw(password), uid))
        con.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))   # log out everywhere


def delete_user(username):
    with connect() as con:
        con.execute("DELETE FROM users WHERE id = ?", (user_id(username, con),))


def user_id(username, con=None):
    con = con or connect()
    row = con.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if not row:
        raise ValueError(f"no user {username!r}")
    return row["id"]


def list_users():
    with connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT u.id, u.username, (SELECT COUNT(*) FROM watchlist w WHERE w.user_id = u.id) AS symbols FROM users u ORDER BY u.id")]


def login(username, password):
    """-> session token (for the cookie) or None."""
    with connect() as con:
        row = con.execute("SELECT id, pw_hash FROM users WHERE username = ?", (username,)).fetchone()
        if not row or not _check_pw(password, row["pw_hash"]):
            return None
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        con.execute("DELETE FROM sessions WHERE expires < ?", (now,))
        con.execute("INSERT INTO sessions VALUES (?, ?, ?)", (_sha(token), row["id"], now + SESSION_DAYS * 86400))
        return token


def logout(token):
    with connect() as con:
        con.execute("DELETE FROM sessions WHERE token_hash = ?", (_sha(token),))


def session_user(token):
    """-> {"id", "username"} or None."""
    if not token:
        return None
    with connect() as con:
        row = con.execute("SELECT u.id, u.username FROM sessions s JOIN users u ON u.id = s.user_id "
                          "WHERE s.token_hash = ? AND s.expires > ?", (_sha(token), int(time.time()))).fetchone()
        return dict(row) if row else None


# ---------- API keys (agents / MCP)
def add_api_key(username, name):
    key = "iv_" + secrets.token_urlsafe(32)
    with connect() as con:
        con.execute("INSERT INTO api_keys VALUES (?, ?, ?, ?, NULL)", (_sha(key), user_id(username, con), name, int(time.time())))
    return key


def key_user(key):
    if not key:
        return None
    with connect() as con:
        row = con.execute("SELECT u.id, u.username, k.name AS key_name FROM api_keys k JOIN users u ON u.id = k.user_id WHERE k.key_hash = ?",
                          (_sha(key),)).fetchone()
        if row:
            con.execute("UPDATE api_keys SET last_used = ? WHERE key_hash = ?", (int(time.time()), _sha(key)))
        return dict(row) if row else None


# ---------- symbols + watchlist
def upsert_symbol(d, con=None):
    (con or connect()).execute("INSERT INTO symbols VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET def = excluded.def",
                               (d["id"], json.dumps(d)))


def symbol(sid):
    with connect() as con:
        row = con.execute("SELECT def FROM symbols WHERE id = ?", (sid,)).fetchone()
        return json.loads(row["def"]) if row else None


def symbol_by_yahoo(ticker):
    with connect() as con:
        row = con.execute("SELECT def FROM symbols WHERE json_extract(def, '$.yahoo') = ?", (ticker,)).fetchone()
        return json.loads(row["def"]) if row else None


def add_to_watchlist(uid, d, who=CLI):
    """Append symbol `d` at the end of the user's list (catalog entry created if new). A removed row becomes active
    again (its drawings were never touched). Already active -> unchanged, no event."""
    with connect() as con, tx(con):
        if not con.execute("SELECT 1 FROM symbols WHERE id = ?", (d["id"],)).fetchone():
            upsert_symbol(d, con)
        row = con.execute("SELECT status FROM watchlist WHERE user_id = ? AND symbol_id = ?", (uid, d["id"])).fetchone()
        if row and row["status"] == "active":
            return
        last = con.execute("SELECT MAX(pos) FROM watchlist WHERE user_id = ? AND status = 'active'", (uid,)).fetchone()[0]
        pos, now = (last if last is not None else -1) + 1, int(time.time())
        con.execute("INSERT INTO watchlist (user_id, symbol_id, pos, status, added_at, added_by) VALUES (?, ?, ?, 'active', ?, ?) "
                    "ON CONFLICT(user_id, symbol_id) DO UPDATE SET pos = excluded.pos, status = 'active', "
                    "added_at = excluded.added_at, added_by = excluded.added_by, removed_at = NULL, removed_by = NULL",
                    (uid, d["id"], pos, now, who["actor"]))
        log_event(con, uid, who, "watchlist.add", d["id"], {"readded": bool(row), "yahoo": d.get("yahoo")})


def move_in_watchlist(uid, sid, before=None, who=CLI):
    """Move `sid` right before `before` (None = to the end). Only that row's `pos` changes (midpoint between its
    new neighbours); the whole list is renumbered only when the gap gets too small. Returns the new id order."""
    with connect() as con, tx(con):
        pos = {r["symbol_id"]: r["pos"] for r in con.execute(
            "SELECT symbol_id, pos FROM watchlist WHERE user_id = ? AND status = 'active' ORDER BY pos", (uid,))}
        order = list(pos)
        if sid not in pos or before == sid or (before is not None and before not in pos):
            raise ValueError("unknown symbol in this watchlist")
        old_i = order.index(sid)
        order.remove(sid)
        i = order.index(before) if before is not None else len(order)
        order.insert(i, sid)
        prev = pos[order[i - 1]] if i > 0 else None
        nxt = pos[order[i + 1]] if i + 1 < len(order) else None
        if prev is not None and nxt is not None and nxt - prev < 1e-6:
            con.executemany("UPDATE watchlist SET pos = ? WHERE user_id = ? AND symbol_id = ?",
                            [(float(k), uid, s) for k, s in enumerate(order)])
        else:
            new = (prev + nxt) / 2 if prev is not None and nxt is not None else \
                  prev + 1 if prev is not None else nxt - 1 if nxt is not None else 0.0
            con.execute("UPDATE watchlist SET pos = ? WHERE user_id = ? AND symbol_id = ?", (new, uid, sid))
        if i != old_i:
            log_event(con, uid, who, "watchlist.move", sid, {"from": old_i + 1, "to": i + 1, "before": before})
        return order


def remove_from_watchlist(uid, sid, who=CLI):
    """Hide `sid` from the user's list (status 'removed'). The row, the drawings (both layers) and the catalog
    entry stay forever, so re-adding brings everything back."""
    with connect() as con, tx(con):
        row = con.execute("SELECT pos FROM watchlist WHERE user_id = ? AND symbol_id = ? AND status = 'active'", (uid, sid)).fetchone()
        if not row:
            raise ValueError(f"{sid} is not on this watchlist")
        place = con.execute("SELECT COUNT(*) FROM watchlist WHERE user_id = ? AND status = 'active' AND pos < ?", (uid, row["pos"])).fetchone()[0]
        con.execute("UPDATE watchlist SET status = 'removed', removed_at = ?, removed_by = ? WHERE user_id = ? AND symbol_id = ?",
                    (int(time.time()), who["actor"], uid, sid))
        log_event(con, uid, who, "watchlist.remove", sid, {"place": place + 1})


def watched_symbols():
    """Every symbol on at least one active watchlist (what the quote poller + scheduler fetch)."""
    with connect() as con:
        return [json.loads(r["def"]) for r in con.execute(
            "SELECT def FROM symbols WHERE id IN (SELECT DISTINCT symbol_id FROM watchlist WHERE status = 'active') ORDER BY id")]


def watchlist(uid, status="active"):
    """The user's symbols with this status ('active' = the visible list, 'removed' = hidden ones), in order."""
    with connect() as con:
        return [json.loads(r["def"]) for r in con.execute(
            "SELECT s.def FROM watchlist w JOIN symbols s ON s.id = w.symbol_id WHERE w.user_id = ? AND w.status = ? "
            "ORDER BY w.pos", (uid, status))]


def set_watchlist(uid, defs, who=CLI):
    """Make `defs` (symbol definitions, in display order) the user's active list. Symbols not in `defs` are marked
    removed (never deleted)."""
    now, ids = int(time.time()), [d["id"] for d in defs]
    with connect() as con, tx(con):
        con.execute(f"UPDATE watchlist SET status = 'removed', removed_at = ?, removed_by = ? WHERE user_id = ? "
                    f"AND status = 'active' AND symbol_id NOT IN ({','.join('?' * len(ids)) or 'NULL'})",
                    (now, who["actor"], uid, *ids))
        for i, d in enumerate(defs):
            upsert_symbol(d, con)
            con.execute("INSERT INTO watchlist (user_id, symbol_id, pos, status, added_at, added_by) VALUES (?, ?, ?, 'active', ?, ?) "
                        "ON CONFLICT(user_id, symbol_id) DO UPDATE SET pos = excluded.pos, status = 'active', "
                        "removed_at = NULL, removed_by = NULL, added_at = COALESCE(watchlist.added_at, excluded.added_at), "
                        "added_by = COALESCE(watchlist.added_by, excluded.added_by)", (uid, d["id"], float(i), now, who["actor"]))
        log_event(con, uid, who, "watchlist.import", None, {"symbols": ids})


# ---------- settings + drawings
def get_settings(uid):
    with connect() as con:
        row = con.execute("SELECT data FROM settings WHERE user_id = ?", (uid,)).fetchone()
        return json.loads(row["data"]) if row else {}


def put_settings(uid, data):
    with connect() as con:
        con.execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET data = excluded.data",
                    (uid, json.dumps(data)))


def get_drawings(uid, sid, layer="user"):
    with connect() as con:
        row = con.execute("SELECT data FROM drawings WHERE user_id = ? AND symbol_id = ? AND layer = ?", (uid, sid, layer)).fetchone()
        return json.loads(row["data"]) if row else []


def put_drawings(uid, sid, data, layer="user", who=CLI):
    """Save the whole array for user + symbol + layer and log the difference per drawing id: added, edited
    (before + after), deleted (full copy -> restorable from `events`)."""
    with connect() as con, tx(con):
        row = con.execute("SELECT data FROM drawings WHERE user_id = ? AND symbol_id = ? AND layer = ?", (uid, sid, layer)).fetchone()
        old = {d.get("id"): d for d in (json.loads(row["data"]) if row else [])}
        new = {d.get("id"): d for d in data}
        same = lambda a, b: json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
        for i, d in new.items():
            if i not in old:
                log_event(con, uid, who, "drawing.add", sid, {"layer": layer, "drawing": d})
            elif not same(old[i], d):
                log_event(con, uid, who, "drawing.edit", sid, {"layer": layer, "before": old[i], "after": d})
        for i, d in old.items():
            if i not in new:
                log_event(con, uid, who, "drawing.delete", sid, {"layer": layer, "drawing": d})
        if not data:
            con.execute("DELETE FROM drawings WHERE user_id = ? AND symbol_id = ? AND layer = ?", (uid, sid, layer))
        else:
            con.execute("INSERT INTO drawings VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, symbol_id, layer) "
                        "DO UPDATE SET data = excluded.data, updated = excluded.updated",
                        (uid, sid, layer, json.dumps(data), int(time.time())))
