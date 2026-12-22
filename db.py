"""SQLite store (stdlib only): accounts, sessions, API keys, the shared symbol catalog, and per-user
watchlist / settings / drawings. One file: data/iv.db (gitignored, personal).

Users are created on the command line:  python3 manage.py user add <name>
"""
import hashlib
import hmac
import json
import math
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
CREATE TABLE IF NOT EXISTS lists (                -- WL-004: named lists per user; is_main = "Portfolio". Never deleted, only hidden
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, is_main INTEGER NOT NULL DEFAULT 0, pos REAL NOT NULL, config TEXT NOT NULL DEFAULT '{}',   -- {"cols", "show"}
  status TEXT NOT NULL DEFAULT 'active', created INTEGER NOT NULL, created_by TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS list_items (           -- the symbols of a list; removed = status 'removed' (hidden)
  list_id INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE, symbol_id TEXT NOT NULL REFERENCES symbols(id),
  pos REAL NOT NULL, status TEXT NOT NULL DEFAULT 'active', added_at INTEGER, added_by TEXT,
  removed_at INTEGER, removed_by TEXT, PRIMARY KEY (list_id, symbol_id));
CREATE TABLE IF NOT EXISTS watchlist (            -- LEGACY (until 2026-12-22): copied once into lists / list_items, no longer used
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
  action TEXT NOT NULL,                          -- watchlist.*, list.*, drawing.*, trade.*, position.*
  symbol TEXT, details TEXT);                    -- details = JSON (positions, full drawing snapshots)
CREATE TABLE IF NOT EXISTS trades (              -- every buy/sell; never deleted (status 'removed')
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  symbol_id TEXT NOT NULL REFERENCES symbols(id), side TEXT NOT NULL, date TEXT NOT NULL,   -- buy|sell, exchange day
  qty REAL NOT NULL, price REAL NOT NULL, fees REAL NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active', created INTEGER NOT NULL, created_by TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS trades_user_symbol ON trades (user_id, symbol_id, date);
CREATE TABLE IF NOT EXISTS positions (           -- what the broker says (shares + cost basis) at the end of `as_of`
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, symbol_id TEXT NOT NULL REFERENCES symbols(id),
  shares REAL NOT NULL, avg REAL NOT NULL, as_of TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
  updated INTEGER NOT NULL, updated_by TEXT NOT NULL, PRIMARY KEY (user_id, symbol_id));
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
        for r in con.execute("SELECT id FROM users WHERE id NOT IN (SELECT user_id FROM lists WHERE is_main)").fetchall():
            _make_main(con, r["id"])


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
        _make_main(con, cur.lastrowid)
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
            "SELECT u.id, u.username, (SELECT COUNT(DISTINCT i.symbol_id) FROM list_items i JOIN lists l ON l.id = i.list_id "
            "WHERE l.user_id = u.id AND l.status = 'active' AND i.status = 'active') AS symbols FROM users u ORDER BY u.id")]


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


# ---------- lists (WL-004). Every function takes the list id; None = the main list ("Portfolio").
COLS = ("chg", "ext", "profit", "high", "pe", "earn")       # columns a list can show beside Symbol + Last (at most MAX_COLS)
MAX_COLS = 4
SHOW = ("trades", "agent", "zones", "discount", "earnings", "pe", "volume", "sma50", "sma200", "ema20", "ema50")   # on the chart
MAIN_CONFIG = {"cols": ["chg", "ext", "profit"], "show": {k: True for k in SHOW[:7]}}
LIST_CONFIG = {"cols": ["chg", "high", "pe", "earn"], "show": {**{k: True for k in SHOW[:7]}, "trades": False}}


def _make_main(con, uid):
    """The user's main list, once: takes over the old single watchlist and what was switched on in the settings."""
    row = con.execute("SELECT data FROM settings WHERE user_id = ?", (uid,)).fetchone()
    st = json.loads(row["data"]) if row else {}
    show = {k: bool(v["on"]) for k, v in (st.get("mas") or {}).items() if k in SHOW and isinstance(v, dict) and "on" in v}
    show.update({k: bool(st[old]) for k, old in (("trades", "trades"), ("agent", "agentDrawings")) if old in st})
    cur = con.execute("INSERT INTO lists (user_id, name, is_main, pos, config, created, created_by) VALUES (?, 'Portfolio', 1, 0, ?, ?, 'user')",
                      (uid, json.dumps({"show": show}), int(time.time())))
    con.execute("INSERT INTO list_items SELECT ?, symbol_id, pos, status, added_at, added_by, removed_at, removed_by FROM watchlist WHERE user_id = ?",
                (cur.lastrowid, uid))


def _list(con, uid, lid=None, status="active"):
    row = con.execute("SELECT * FROM lists WHERE user_id = ? AND " + ("is_main" if lid is None else "id = ? AND status = ?"),
                      (uid,) if lid is None else (uid, lid, status)).fetchone()
    if not row:
        raise ValueError("unknown list")
    return row


def _config(row):
    c, base = json.loads(row["config"]), MAIN_CONFIG if row["is_main"] else LIST_CONFIG
    return {"cols": c.get("cols", base["cols"]), "show": {**base["show"], **c.get("show", {})}}


def _check_config(c):
    if not isinstance(c, dict) or set(c) - {"cols", "show"}:
        raise ValueError("a list's config has 'cols' (list) and 'show' (object)")
    if "cols" in c:
        if not isinstance(c["cols"], list) or [x for x in c["cols"] if x not in COLS] or len(set(c["cols"])) != len(c["cols"]):
            raise ValueError(f"columns: any of {', '.join(COLS)}, each once")
        if len(c["cols"]) > MAX_COLS:
            raise ValueError(f"at most {MAX_COLS} columns fit")
    if "show" in c and (not isinstance(c["show"], dict) or [1 for k, v in c["show"].items() if k not in SHOW or not isinstance(v, bool)]):
        raise ValueError(f"chart elements: {', '.join(SHOW)}, each true or false")
    return c


def _check_name(con, uid, name, lid=None):
    name = " ".join(str(name or "").split())
    if not 1 <= len(name) <= 30:
        raise ValueError("a list name has 1 to 30 characters")
    if con.execute("SELECT 1 FROM lists WHERE user_id = ? AND status = 'active' AND id IS NOT ? AND lower(name) = lower(?)", (uid, lid, name)).fetchone():
        raise ValueError(f"there is already a list called {name!r}")
    return name


def lists(uid):
    """All visible lists in order: [{id, name, main, config: {cols, show}, symbols: [definitions]}]."""
    with connect() as con:
        out = [{"id": r["id"], "name": r["name"], "main": bool(r["is_main"]), "config": _config(r), "symbols": []}
               for r in con.execute("SELECT * FROM lists WHERE user_id = ? AND status = 'active' ORDER BY pos, id", (uid,))]
        by = {x["id"]: x["symbols"] for x in out}
        for r in con.execute("SELECT i.list_id, s.def FROM list_items i JOIN lists l ON l.id = i.list_id JOIN symbols s ON s.id = i.symbol_id "
                             "WHERE l.user_id = ? AND l.status = 'active' AND i.status = 'active' ORDER BY i.pos", (uid,)):
            by[r["list_id"]].append(json.loads(r["def"]))
        return out


def lists_rev(uid):
    """Changes with every edit of a list or its symbols; the page polls it to pick up what agents change."""
    with connect() as con:
        return con.execute("SELECT COALESCE(MAX(id), 0) FROM events WHERE user_id = ? AND (action LIKE 'list.%' OR action LIKE 'watchlist.%')",
                           (uid,)).fetchone()[0]


def add_list(uid, name, config=None, who=CLI):
    """New empty list at the end; moving averages start as in the main list. -> its id."""
    config = _check_config(config or {})
    with connect() as con, tx(con):
        name = _check_name(con, uid, name)
        mas = {k: v for k, v in _config(_list(con, uid))["show"].items() if k in SHOW[7:]}
        config = {**config, "show": {**mas, **config.get("show", {})}}
        pos = con.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM lists WHERE user_id = ? AND status = 'active'", (uid,)).fetchone()[0]
        lid = con.execute("INSERT INTO lists (user_id, name, pos, config, created, created_by) VALUES (?, ?, ?, ?, ?, ?)",
                          (uid, name, pos, json.dumps(config), int(time.time()), who["actor"])).lastrowid
        log_event(con, uid, who, "list.add", None, {"list": name, "config": config})
        return lid


def update_list(uid, lid, name=None, config=None, place=None, who=CLI):
    """Change only what is given: name, config (columns replaced, chart elements merged), place (1 = first)."""
    with connect() as con, tx(con):
        row = _list(con, uid, lid)
        before, after = {"name": row["name"], "config": json.loads(row["config"])}, {}
        if name is not None:
            after["name"] = _check_name(con, uid, name, row["id"])
        if config is not None:
            c = _check_config(config)
            after["config"] = {**before["config"], **c, "show": {**before["config"].get("show", {}), **c.get("show", {})}}
        change = {k: v for k, v in after.items() if v != before[k]}
        if change:
            con.execute("UPDATE lists SET name = ?, config = ? WHERE id = ?",
                        (after.get("name", before["name"]), json.dumps(after.get("config", before["config"])), row["id"]))
            log_event(con, uid, who, "list.edit", None, {"list": row["name"], "before": {k: before[k] for k in change}, "after": change})
        if place is not None:
            ids = [r["id"] for r in con.execute("SELECT id FROM lists WHERE user_id = ? AND status = 'active' ORDER BY pos, id", (uid,))]
            old = ids.index(row["id"]); ids.pop(old)
            ids.insert(max(0, min(int(place) - 1, len(ids))), row["id"])
            if ids.index(row["id"]) != old:
                con.executemany("UPDATE lists SET pos = ? WHERE id = ?", [(float(k), i) for k, i in enumerate(ids)])
                log_event(con, uid, who, "list.move", None, {"list": row["name"], "from": old + 1, "to": ids.index(row["id"]) + 1})


def remove_list(uid, lid, who=CLI, restore=False):
    """Hide a list (or bring it back) with its symbols and look. The main list always stays."""
    with connect() as con, tx(con):
        row = _list(con, uid, lid, "removed" if restore else "active")
        if row["is_main"]:
            raise ValueError(f"{row['name']} is the main list and can't be removed")
        if restore:
            _check_name(con, uid, row["name"], row["id"])
        con.execute("UPDATE lists SET status = ? WHERE id = ?", ("active" if restore else "removed", row["id"]))
        log_event(con, uid, who, "list.restore" if restore else "list.remove", None, {"list": row["name"], "id": row["id"]})


def add_to_watchlist(uid, d, who=CLI, lid=None):
    """Append symbol `d` at the end of the list (catalog entry created if new). A removed row becomes active
    again (its drawings were never touched). Already active -> unchanged, no event."""
    with connect() as con, tx(con):
        ls = _list(con, uid, lid); lid = ls["id"]
        if not con.execute("SELECT 1 FROM symbols WHERE id = ?", (d["id"],)).fetchone():
            upsert_symbol(d, con)
        row = con.execute("SELECT status FROM list_items WHERE list_id = ? AND symbol_id = ?", (lid, d["id"])).fetchone()
        if row and row["status"] == "active":
            return
        last = con.execute("SELECT MAX(pos) FROM list_items WHERE list_id = ? AND status = 'active'", (lid,)).fetchone()[0]
        pos, now = (last if last is not None else -1) + 1, int(time.time())
        con.execute("INSERT INTO list_items (list_id, symbol_id, pos, status, added_at, added_by) VALUES (?, ?, ?, 'active', ?, ?) "
                    "ON CONFLICT(list_id, symbol_id) DO UPDATE SET pos = excluded.pos, status = 'active', "
                    "added_at = excluded.added_at, added_by = excluded.added_by, removed_at = NULL, removed_by = NULL",
                    (lid, d["id"], pos, now, who["actor"]))
        log_event(con, uid, who, "watchlist.add", d["id"], {"list": ls["name"], "readded": bool(row), "yahoo": d.get("yahoo")})


def move_in_watchlist(uid, sid, before=None, who=CLI, lid=None):
    """Move `sid` right before `before` (None = to the end). Only that row's `pos` changes (midpoint between its
    new neighbours); the whole list is renumbered only when the gap gets too small. Returns the new id order."""
    with connect() as con, tx(con):
        ls = _list(con, uid, lid); lid = ls["id"]
        pos = {r["symbol_id"]: r["pos"] for r in con.execute(
            "SELECT symbol_id, pos FROM list_items WHERE list_id = ? AND status = 'active' ORDER BY pos", (lid,))}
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
            con.executemany("UPDATE list_items SET pos = ? WHERE list_id = ? AND symbol_id = ?",
                            [(float(k), lid, s) for k, s in enumerate(order)])
        else:
            new = (prev + nxt) / 2 if prev is not None and nxt is not None else \
                  prev + 1 if prev is not None else nxt - 1 if nxt is not None else 0.0
            con.execute("UPDATE list_items SET pos = ? WHERE list_id = ? AND symbol_id = ?", (new, lid, sid))
        if i != old_i:
            log_event(con, uid, who, "watchlist.move", sid, {"list": ls["name"], "from": old_i + 1, "to": i + 1, "before": before})
        return order


def reorder_watchlist(uid, ids, who=CLI, lid=None):
    """Put the active symbols in the order of `ids` (one call instead of many moves). Active symbols missing from
    `ids` keep their relative order after the listed ones. Unknown / not-active ids -> ValueError (nothing changes).
    One `watchlist.reorder` event with the old and new order. Returns the new order."""
    with connect() as con, tx(con):
        ls = _list(con, uid, lid); lid = ls["id"]
        old = [r["symbol_id"] for r in con.execute(
            "SELECT symbol_id FROM list_items WHERE list_id = ? AND status = 'active' ORDER BY pos", (lid,))]
        bad = [i for i in ids if i not in old]
        if bad or len(set(ids)) != len(ids):
            raise ValueError(f"not on the active watchlist: {', '.join(bad)}" if bad else "an id is listed twice")
        new = list(ids) + [i for i in old if i not in ids]
        con.executemany("UPDATE list_items SET pos = ? WHERE list_id = ? AND symbol_id = ?",
                        [(float(k), lid, s) for k, s in enumerate(new)])
        if new != old:
            log_event(con, uid, who, "watchlist.reorder", None, {"list": ls["name"], "before": old, "after": new})
        return new


def remove_from_watchlist(uid, sid, who=CLI, lid=None):
    """Hide `sid` from the user's list (status 'removed'). The row, the drawings (both layers) and the catalog
    entry stay forever, so re-adding brings everything back."""
    with connect() as con, tx(con):
        ls = _list(con, uid, lid); lid = ls["id"]
        row = con.execute("SELECT pos FROM list_items WHERE list_id = ? AND symbol_id = ? AND status = 'active'", (lid, sid)).fetchone()
        if not row:
            raise ValueError(f"{sid} is not on this watchlist")
        place = con.execute("SELECT COUNT(*) FROM list_items WHERE list_id = ? AND status = 'active' AND pos < ?", (lid, row["pos"])).fetchone()[0]
        con.execute("UPDATE list_items SET status = 'removed', removed_at = ?, removed_by = ? WHERE list_id = ? AND symbol_id = ?",
                    (int(time.time()), who["actor"], lid, sid))
        log_event(con, uid, who, "watchlist.remove", sid, {"list": ls["name"], "place": place + 1})


def watched_symbols():
    """Every symbol on at least one active watchlist (what the quote poller + scheduler fetch)."""
    with connect() as con:
        return [json.loads(r["def"]) for r in con.execute(
            "SELECT def FROM symbols WHERE id IN (SELECT i.symbol_id FROM list_items i JOIN lists l ON l.id = i.list_id "
            "WHERE i.status = 'active' AND l.status = 'active') ORDER BY id")]


def watchlist(uid, status="active", lid=None):
    """The user's symbols with this status ('active' = the visible list, 'removed' = hidden ones), in order."""
    with connect() as con:
        return [json.loads(r["def"]) for r in con.execute(
            "SELECT s.def FROM list_items w JOIN symbols s ON s.id = w.symbol_id WHERE w.list_id = ? AND w.status = ? "
            "ORDER BY w.pos", (_list(con, uid, lid)["id"], status))]


def user_symbols(uid):
    """Every symbol that is or was in any of the user's lists (drawings stay when a symbol leaves a list)."""
    with connect() as con:
        return [json.loads(r["def"]) for r in con.execute(
            "SELECT def FROM symbols WHERE id IN (SELECT i.symbol_id FROM list_items i JOIN lists l ON l.id = i.list_id WHERE l.user_id = ?) "
            "ORDER BY id", (uid,))]


def set_watchlist(uid, defs, who=CLI):
    """Make `defs` (symbol definitions, in display order) the user's main list. Symbols not in `defs` are marked
    removed (never deleted)."""
    now, ids = int(time.time()), [d["id"] for d in defs]
    with connect() as con, tx(con):
        ls = _list(con, uid); lid = ls["id"]
        con.execute(f"UPDATE list_items SET status = 'removed', removed_at = ?, removed_by = ? WHERE list_id = ? "
                    f"AND status = 'active' AND symbol_id NOT IN ({','.join('?' * len(ids)) or 'NULL'})",
                    (now, who["actor"], lid, *ids))
        for i, d in enumerate(defs):
            upsert_symbol(d, con)
            con.execute("INSERT INTO list_items (list_id, symbol_id, pos, status, added_at, added_by) VALUES (?, ?, ?, 'active', ?, ?) "
                        "ON CONFLICT(list_id, symbol_id) DO UPDATE SET pos = excluded.pos, status = 'active', "
                        "removed_at = NULL, removed_by = NULL, added_at = COALESCE(list_items.added_at, excluded.added_at), "
                        "added_by = COALESCE(list_items.added_by, excluded.added_by)", (lid, d["id"], float(i), now, who["actor"]))
        log_event(con, uid, who, "watchlist.import", None, {"list": ls["name"], "symbols": ids})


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


def _layer(con, uid, sid, layer):
    row = con.execute("SELECT data FROM drawings WHERE user_id = ? AND symbol_id = ? AND layer = ?", (uid, sid, layer)).fetchone()
    return json.loads(row["data"]) if row else []


def _save_layer(con, uid, sid, layer, old, data, who):
    """Write `data` as the whole layer and log the difference to `old` per drawing id: added, edited
    (before + after), deleted (full copy -> restorable from `events`)."""
    old_by = {d.get("id"): d for d in old}
    new_by = {d.get("id"): d for d in data}
    same = lambda a, b: json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    for i, d in new_by.items():
        if i not in old_by:
            log_event(con, uid, who, "drawing.add", sid, {"layer": layer, "drawing": d})
        elif not same(old_by[i], d):
            log_event(con, uid, who, "drawing.edit", sid, {"layer": layer, "before": old_by[i], "after": d})
    for i, d in old_by.items():
        if i not in new_by:
            log_event(con, uid, who, "drawing.delete", sid, {"layer": layer, "drawing": d})
    if not data:
        con.execute("DELETE FROM drawings WHERE user_id = ? AND symbol_id = ? AND layer = ?", (uid, sid, layer))
    else:
        con.execute("INSERT INTO drawings VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, symbol_id, layer) "
                    "DO UPDATE SET data = excluded.data, updated = excluded.updated",
                    (uid, sid, layer, json.dumps(data), int(time.time())))


def put_drawings(uid, sid, data, layer="user", who=CLI):
    """Replace the whole array for user + symbol + layer (the browser's own `user` layer)."""
    if not finite(data):
        raise ValueError("a drawing contains a number that is not finite (NaN or Infinity)")
    with connect() as con, tx(con):
        _save_layer(con, uid, sid, layer, _layer(con, uid, sid, layer), data, who)


def agent_rev(uid, sid, con=None):
    """Revision of the user's `agent` layer for one symbol = id of its newest drawing event (0 = none).
    The open chart polls this to pick up what agents draw (live refresh)."""
    c = con or connect()
    return c.execute("SELECT COALESCE(MAX(id), 0) FROM events WHERE user_id = ? AND symbol = ? AND action LIKE 'drawing.%' "
                     "AND json_extract(details, '$.layer') = 'agent'", (uid, sid)).fetchone()[0]


def finite(v):
    """No NaN / Infinity anywhere: they are not JSON, so one of them would make the browser drop the whole layer."""
    if isinstance(v, float):
        return math.isfinite(v)
    return all(map(finite, v.values() if isinstance(v, dict) else v)) if isinstance(v, (dict, list, tuple)) else True


def _check_drawing(d):
    if not isinstance(d, dict) or not isinstance(d.get("kind"), str) or not isinstance(d.get("points"), list):
        raise ValueError("each drawing needs a 'kind' (string) and 'points' (list of {time, price})")
    if not finite(d):
        raise ValueError("a drawing contains a number that is not finite (NaN or Infinity)")
    if "tip" in d and not isinstance(d["tip"], str):
        raise ValueError("'tip' (hover text) must be a string")


def patch_agent_drawings(uid, sid, upsert=(), delete=(), who=CLI, rev=None):
    """Change single drawings of the `agent` layer: `upsert` = whole drawings (by id), `delete` = ids.
    An agent (who.actor = 'agent:<label>') may only touch its own group; new ones get id + group.
    The user (browser) may edit or delete any agent drawing. Returns {rev, clean}: clean = nobody else changed
    the layer since the caller's `rev` (so the caller's copy is current)."""
    agent = who["actor"] if who["actor"].startswith("agent:") else None
    with connect() as con, tx(con):
        before = agent_rev(uid, sid, con)
        old = _layer(con, uid, sid, "agent")
        by = {d.get("id"): d for d in old}
        for d in upsert:
            _check_drawing(d)
            if agent:
                if d.get("id") in by and by[d["id"]].get("group") != agent:
                    raise ValueError(f"drawing {d['id']} belongs to {by[d['id']].get('group')}, not to {agent}")
                d = dict(d, group=agent, id=d.get("id") or "ag_" + secrets.token_hex(6))
            elif not d.get("id") or d["id"] not in by:
                raise ValueError("the browser can only edit existing agent drawings")
            by[d["id"]] = d
        for i in delete:
            if i not in by:
                continue
            if agent and by[i].get("group") != agent:
                raise ValueError(f"drawing {i} belongs to {by[i].get('group')}, not to {agent}")
            del by[i]
        _save_layer(con, uid, sid, "agent", old, list(by.values()), who)
        return {"rev": agent_rev(uid, sid, con), "clean": rev is not None and int(rev) == before}


def replace_agent_drawings(uid, sid, data, who):
    """An agent sets its whole own set for one symbol (other agents' drawings stay). [] = clear its own."""
    agent = who["actor"]
    with connect() as con:
        mine = [d.get("id") for d in _layer(con, uid, sid, "agent") if d.get("group") == agent]
    keep = {d.get("id") for d in data if d.get("id")}
    return patch_agent_drawings(uid, sid, data, [i for i in mine if i not in keep], who)


# ---------- trades + broker positions (FEATURE-008; the math is in portfolio.py)
def trades(uid, sid=None):
    """Active trades, oldest first: [{id, symbol, side, date, qty, price, fees, note, by}]."""
    q, args = "SELECT * FROM trades WHERE user_id = ? AND status = 'active'", [uid]
    if sid:
        q += " AND symbol_id = ?"; args.append(sid)
    with connect() as con:
        return [{"id": r["id"], "symbol": r["symbol_id"], "side": r["side"], "date": r["date"], "qty": r["qty"], "price": r["price"],
                 "fees": r["fees"], "note": r["note"], "by": r["created_by"]} for r in con.execute(q + " ORDER BY date, id", args)]


def add_trades(uid, d, rows, who=CLI):
    """Add trades of symbol definition `d` in one transaction. The same side + day + qty + price again is not added
    twice (an agent may safely send its whole list again). -> (added ids, number already there)."""
    ids, dup, now = [], 0, int(time.time())
    with connect() as con, tx(con):
        if not con.execute("SELECT 1 FROM symbols WHERE id = ?", (d["id"],)).fetchone():
            upsert_symbol(d, con)
        have = {}
        for r in con.execute("SELECT side, date, qty, price FROM trades WHERE user_id = ? AND symbol_id = ? AND status = 'active'", (uid, d["id"])):
            k = tuple(r); have[k] = have.get(k, 0) + 1
        for t in rows:
            k = (t["side"], t["date"], float(t["qty"]), float(t["price"]))
            if have.get(k, 0) > 0:                        # two equal rows in ONE call are two real trades
                have[k] -= 1; dup += 1
                continue
            cur = con.execute("INSERT INTO trades (user_id, symbol_id, side, date, qty, price, fees, note, created, created_by) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (uid, d["id"], *k, float(t.get("fees") or 0), t.get("note") or "", now, who["actor"]))
            ids.append(cur.lastrowid)
            log_event(con, uid, who, "trade.add", d["id"], {"id": cur.lastrowid, **{x: t.get(x) for x in ("side", "date", "qty", "price", "fees", "note")}})
    return ids, dup


def remove_trades(uid, ids, who=CLI):
    """Hide trades by id (kept, status 'removed'). An unknown id -> ValueError, nothing changes."""
    with connect() as con, tx(con):
        for i in ids:
            r = con.execute("SELECT symbol_id FROM trades WHERE id = ? AND user_id = ? AND status = 'active'", (int(i), uid)).fetchone()
            if not r:
                raise ValueError(f"no trade with id {i} (nothing removed)")
            con.execute("UPDATE trades SET status = 'removed' WHERE id = ?", (int(i),))
            log_event(con, uid, who, "trade.remove", r["symbol_id"], {"id": int(i)})


def broker_positions(uid):
    with connect() as con:
        return {r["symbol_id"]: {"shares": r["shares"], "avg": r["avg"], "as_of": r["as_of"], "source": r["source"]}
                for r in con.execute("SELECT * FROM positions WHERE user_id = ?", (uid,))}


def set_position(uid, d, shares, avg, as_of, source="", who=CLI):
    with connect() as con, tx(con):
        if not con.execute("SELECT 1 FROM symbols WHERE id = ?", (d["id"],)).fetchone():
            upsert_symbol(d, con)
        old = con.execute("SELECT shares, avg, as_of, source FROM positions WHERE user_id = ? AND symbol_id = ?", (uid, d["id"])).fetchone()
        new = {"shares": shares, "avg": avg, "as_of": as_of, "source": source}
        con.execute("INSERT INTO positions (user_id, symbol_id, shares, avg, as_of, source, updated, updated_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(user_id, symbol_id) DO UPDATE SET shares = excluded.shares, avg = excluded.avg, as_of = excluded.as_of, "
                    "source = excluded.source, updated = excluded.updated, updated_by = excluded.updated_by",
                    (uid, d["id"], shares, avg, as_of, source, int(time.time()), who["actor"]))
        log_event(con, uid, who, "position.set", d["id"], {"before": dict(old) if old else None, "after": new})


def trade_rev(uid):
    """Changes whenever a trade or position of this user changes (the open page polls it)."""
    with connect() as con:
        return con.execute("SELECT COALESCE(MAX(id), 0) FROM events WHERE user_id = ? AND (action LIKE 'trade.%' OR action LIKE 'position.%')",
                           (uid,)).fetchone()[0]


# ---------- daily backup
def backup(keep=14):
    """One consistent copy per day in data/backups/ (the newest `keep` stay). -> path, or None when today's exists."""
    folder = os.path.join(os.path.dirname(DB), "backups")
    path = os.path.join(folder, time.strftime("iv-%Y-%m-%d.db"))
    if os.path.exists(path):
        return None
    os.makedirs(folder, exist_ok=True)
    src, dst = connect(), sqlite3.connect(path + ".tmp")
    try:
        src.backup(dst)
    finally:
        dst.close(); src.close()
    os.replace(path + ".tmp", path)
    for f in sorted(f for f in os.listdir(folder) if f.startswith("iv-") and f.endswith(".db"))[:-keep]:
        os.remove(os.path.join(folder, f))
    return path
