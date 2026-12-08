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
CREATE TABLE IF NOT EXISTS watchlist (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, symbol_id TEXT NOT NULL REFERENCES symbols(id),
  pos REAL NOT NULL, PRIMARY KEY (user_id, symbol_id));
CREATE TABLE IF NOT EXISTS settings (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drawings (           -- whole plugin array per user + symbol + layer ('user' | 'agent')
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, symbol_id TEXT NOT NULL, layer TEXT NOT NULL DEFAULT 'user',
  data TEXT NOT NULL, updated INTEGER NOT NULL, PRIMARY KEY (user_id, symbol_id, layer));
"""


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
        row = con.execute("SELECT u.id, u.username FROM api_keys k JOIN users u ON u.id = k.user_id WHERE k.key_hash = ?",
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


def add_to_watchlist(uid, d):
    """Append symbol `d` at the end of the user's list (catalog entry created if new). Already listed -> unchanged."""
    with connect() as con, tx(con):
        if not con.execute("SELECT 1 FROM symbols WHERE id = ?", (d["id"],)).fetchone():
            upsert_symbol(d, con)
        last = con.execute("SELECT MAX(pos) FROM watchlist WHERE user_id = ?", (uid,)).fetchone()[0]
        con.execute("INSERT OR IGNORE INTO watchlist VALUES (?, ?, ?)", (uid, d["id"], (last if last is not None else -1) + 1))


def move_in_watchlist(uid, sid, before=None):
    """Move `sid` right before `before` (None = to the end). Only that row's `pos` changes (midpoint between its
    new neighbours); the whole list is renumbered only when the gap gets too small. Returns the new id order."""
    with connect() as con, tx(con):
        pos = {r["symbol_id"]: r["pos"] for r in con.execute(
            "SELECT symbol_id, pos FROM watchlist WHERE user_id = ? ORDER BY pos", (uid,))}
        order = list(pos)
        if sid not in pos or before == sid or (before is not None and before not in pos):
            raise ValueError("unknown symbol in this watchlist")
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
        return order


def remove_from_watchlist(uid, sid):
    """Take `sid` off the user's list. Drawings (both layers) and the catalog entry stay, so re-adding restores them."""
    with connect() as con:
        if not con.execute("DELETE FROM watchlist WHERE user_id = ? AND symbol_id = ?", (uid, sid)).rowcount:
            raise ValueError(f"{sid} is not on this watchlist")


def watched_symbols():
    """Every symbol on at least one watchlist (what the quote poller + scheduler fetch)."""
    with connect() as con:
        return [json.loads(r["def"]) for r in con.execute(
            "SELECT def FROM symbols WHERE id IN (SELECT DISTINCT symbol_id FROM watchlist) ORDER BY id")]


def watchlist(uid):
    with connect() as con:
        return [json.loads(r["def"]) for r in con.execute(
            "SELECT s.def FROM watchlist w JOIN symbols s ON s.id = w.symbol_id WHERE w.user_id = ? ORDER BY w.pos", (uid,))]


def set_watchlist(uid, defs):
    """Replace the user's watchlist with `defs` (symbol definitions, in display order)."""
    with connect() as con, tx(con):
        con.execute("DELETE FROM watchlist WHERE user_id = ?", (uid,))
        for i, d in enumerate(defs):
            upsert_symbol(d, con)
            con.execute("INSERT INTO watchlist VALUES (?, ?, ?)", (uid, d["id"], float(i)))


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


def put_drawings(uid, sid, data, layer="user"):
    with connect() as con:
        if not data:
            con.execute("DELETE FROM drawings WHERE user_id = ? AND symbol_id = ? AND layer = ?", (uid, sid, layer))
        else:
            con.execute("INSERT INTO drawings VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, symbol_id, layer) "
                        "DO UPDATE SET data = excluded.data, updated = excluded.updated",
                        (uid, sid, layer, json.dumps(data), int(time.time())))
