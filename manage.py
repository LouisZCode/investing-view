"""Accounts on the command line (stdlib only).

    python3 manage.py user add <name>        create an account (asks for a password; without a terminal it prints a random one)
    python3 manage.py user passwd <name>     change the password (logs out every browser)
                                             add --show to see what you type (add and passwd)
    python3 manage.py user list
    python3 manage.py user del <name>
    python3 manage.py key add <name> <label> create an API key for an agent (MCP-001); shown once
    python3 manage.py history <name> [symbol] [n]   the last n changes (default 30): who, when, what
    python3 manage.py import <name>          watchlist.json -> <name>'s watchlist (replaces it, keeps the order);
                                             settings.json / drawings/ only where <name> has none yet (never overwrites)

New accounts start with the watchlist from watchlist.example.json.
"""
import getpass
import glob
import json
import os
import secrets
import sys

import db

ROOT = db.ROOT


def _password(show=False):
    if sys.stdin.isatty():
        ask = input if show else getpass.getpass       # --show: visible typing, no second entry needed
        while True:
            a = ask("new password: ")
            if len(a) < 8:
                print("min. 8 characters, try again")
            elif show or a == ask("same again: "):
                return a, False
            else:
                print("the two entries differ, try again")
    return secrets.token_urlsafe(12), True


def _read(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def import_files(name):
    """watchlist.json (replaces the list) + settings.json / drawings/*.json only where the user has none yet."""
    uid = db.user_id(name)
    wl = _read(os.path.join(ROOT, "watchlist.json"), None)
    if wl:
        db.set_watchlist(uid, wl)
    st = _read(os.path.join(ROOT, "settings.json"), None)
    st = st if st and not db.get_settings(uid) else None
    if st:
        db.put_settings(uid, st)
    n = 0
    for p in glob.glob(os.path.join(ROOT, "drawings", "*.json")):
        sid = os.path.basename(p)[:-5]
        if db.symbol(sid) and not db.get_drawings(uid, sid):
            db.put_drawings(uid, sid, _read(p, []))
            n += 1
    print(f"imported into {name}: watchlist {len(wl) if wl else 0} symbols, settings {'yes' if st else 'kept'}, drawings {n} symbols")


def main(a):
    db.init()
    show = "--show" in a
    a = [x for x in a if x != "--show"]
    if a[:2] == ["user", "add"] and len(a) == 3:
        pw, generated = _password(show)
        uid = db.add_user(a[2], pw)
        db.set_watchlist(uid, _read(os.path.join(ROOT, "watchlist.example.json"), []))
        print(f"user {a[2]} created" + (f", password: {pw}  (change it: python3 manage.py user passwd {a[2]})" if generated else ""))
    elif a[:2] == ["user", "passwd"] and len(a) == 3:
        pw, generated = _password(show)
        db.set_password(a[2], pw)
        print("password changed" + (f": {pw}" if generated else ""))
    elif a[:2] == ["user", "list"]:
        for u in db.list_users():
            print(f"{u['id']:>3}  {u['username']:20} {u['symbols']} symbols")
    elif a[:2] == ["user", "del"] and len(a) == 3:
        db.delete_user(a[2])
        print(f"user {a[2]} deleted (watchlist, settings, drawings, keys, sessions)")
    elif a[:2] == ["key", "add"] and len(a) == 4:
        print(db.add_api_key(a[2], a[3]))
    elif a[:1] == ["history"] and 2 <= len(a) <= 4:
        sym = a[2] if len(a) > 2 and not a[2].isdigit() else None
        n = int(a[-1]) if a[-1].isdigit() else 30
        import time as _t
        for e in reversed(db.history(db.user_id(a[1]), sym, n)):
            d = e["details"] or {}
            extra = (f"{d['from']} -> {d['to']}" if "from" in d else f"place {d['place']}" if "place" in d
                     else "re-added" if d.get("readded")
                     else (d.get("drawing") or d.get("after") or {}).get("kind", "") if e["action"].startswith("drawing") else "")
            print(f"{_t.strftime('%Y-%m-%d %H:%M', _t.localtime(e['time']))}  {e['actor']:22} {e['via']:4} "
                  f"{e['action']:17} {e['symbol'] or '':8} {extra}")
    elif a[:1] == ["import"] and len(a) == 2:
        import_files(a[1])
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
