"""Accounts on the command line (stdlib only).

    python3 manage.py user add <name>        create an account (asks for a password; without a terminal it prints a random one)
    python3 manage.py user passwd <name>     change the password (logs out every browser)
                                             add --show to see what you type (add and passwd)
    python3 manage.py user list
    python3 manage.py user del <name>
    python3 manage.py key add <name> <label> create an API key for an agent (MCP-001); shown once
    python3 manage.py history <name> [symbol] [n]   the last n changes (default 30): who, when, what
    python3 manage.py draw <name> <recipe> <SYMBOL> ...   agent drawings from docs/drawing-recipes.md (local test of
                                             what the MCP will do; drawn as agent "cli", --as <label> = as that agent):
        zones    <SYMBOL> [years]            2-year risk zones (orange = expensive half, cyan = cheap half)
        discount <SYMBOL> [10,25,50]         lines below the 2-year high (under 25% red, else cyan)
        avg      <SYMBOL> <price> ["note"]   average buy price line
        buy|sell <SYMBOL> <YYYY-MM-DD> <price> ["text"]   trade pin; hover = exactly the text, e.g. "5% → 8%"
        list     <SYMBOL>                    all agent drawings on the symbol
        clear    <SYMBOL> [zones|discount|avg|pins|all|<id>]   remove (kept in the history)
        delete   <SYMBOL> <id,id,...>        remove by exact id (as shown by list)
    python3 manage.py positions <name>       shares, average cost and trades per symbol
    python3 manage.py trades-from-pins <name> [--write]   one-time: turn pins like "10 → 12.5 sh" + the broker line of the average
                                             into recorded trades and positions (without --write: only show)
    python3 manage.py recolor <name>         one-time: older zones and discount lines -> today's colors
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


def draw(a):
    """manage.py draw <name> <recipe> <SYMBOL> ... [--as <label>]"""
    import recipes
    label = "cli"
    if "--as" in a:
        i = a.index("--as")
        label, a = a[i + 1], a[:i] + a[i + 2:]
    name, what, sid, rest = a[0], a[1], a[2], a[3:]
    try:
        uid = db.user_id(name)
        if what == "list":
            for d in recipes.listing(uid, sid):
                print(f"{d['id']:28} {d['by']:10} {d['kind']:16} {d['label']:12} {d['tip'].splitlines()[0] if d['tip'] else ''}")
            return
        if what == "zones":
            r = recipes.risk_zones(uid, sid, label, float(rest[0]) if rest else 2)
        elif what == "discount":
            r = recipes.discount_lines(uid, sid, label, [int(x) for x in rest[0].split(",")] if rest else (10, 25, 50))
        elif what == "avg" and rest:
            r = recipes.average_line(uid, sid, label, float(rest[0]), " ".join(rest[1:]))
        elif what in ("buy", "sell") and len(rest) >= 2:
            r = recipes.trade_pin(uid, sid, label, what, rest[0], float(rest[1]), " ".join(rest[2:]))
        elif what == "delete" and rest:
            r = recipes.delete(uid, sid, label, rest[0].split(","))
        elif what == "clear":
            r = recipes.clear(uid, sid, label, rest[0] if rest else "all")
        else:
            raise ValueError(f"unknown recipe or missing values: {what} (see python3 manage.py)")
    except (ValueError, LookupError) as e:
        print(f"error: {e}")
        sys.exit(1)
    print(r["summary"])
    print(f"drew {len(r['drew'])}, removed {len(r['deleted'])} as agent:{label} -> open {r['symbol']} in the browser (live within ~2 s)")


def trades_from_pins(name, write):
    """Pins drawn before trades existed carry "<shares before> → <shares after> sh"; the average line's hover text carries
    "<broker> cost basis 100.00 USD · 10 sh (live, 2026-01-31)"."""
    import re
    import portfolio
    uid = db.user_id(name)
    have, broker = {t["symbol"] for t in db.trades(uid)}, db.broker_positions(uid)
    for s in db.watchlist(uid) + db.watchlist(uid, "removed"):
        rows, snap, skipped = [], None, 0
        for d in db.get_drawings(uid, s["id"], "agent"):
            m = re.search(r":(buy|sell)-(\d{4}-\d\d-\d\d)(-\d+)?$", d.get("id", ""))
            t = re.fullmatch(r"\s*([\d.,]+) → ([\d.,]+)\s*sh\s*", d.get("tip", ""))
            b = re.search(r"(\w+) cost basis ([\d.]+) \w+ · ([\d.]+) sh \(live, (\d{4}-\d\d-\d\d)\)", d.get("tip", ""))
            if m and t:
                a, z = (float(x.replace(",", "")) for x in t.groups())
                rows.append((m[2], a if m[1] == "buy" else -a, {"side": m[1], "date": m[2], "qty": round(abs(z - a), 4), "price": d["points"][0]["price"],
                                                               "note": "from pin"}))
            elif m:
                skipped += 1
            if b:
                snap = {"source": b[1], "avg": float(b[2]), "shares": float(b[3]), "as_of": b[4]}
        rows = [r[2] for r in sorted(rows, key=lambda r: r[:2])]
        if not rows and not snap:
            continue
        lots, realized, over = portfolio.fifo(rows)
        n = sum(q for q, _ in lots)
        print(f"{s['id']:6} {len(rows):3} trades, {skipped} unreadable | from trades {n:.2f} sh avg {sum(q * p for q, p in lots) / n if n else 0:.2f}"
              + (f" | {snap['source']} {snap['shares']} sh avg {snap['avg']:.2f} ({snap['as_of']})" if snap else ""))
        if not write:
            continue
        if s["id"] in have or s["id"] in broker:
            print("       already recorded, skipped"); continue
        if rows:
            db.add_trades(uid, s, portfolio.check_trades(s, rows))
        if snap:
            db.set_position(uid, s, snap["shares"], snap["avg"], snap["as_of"], snap["source"])


def recolor(name):
    """Zones and discount lines drawn earlier -> today's recipe colors (same places, nothing else changes)."""
    import recipes
    uid = db.user_id(name)
    zone, line = {"#ef5350": recipes.EXPENSIVE, "#26a69a": recipes.CHEAP}, {"#ff9800": recipes.NEAR, "#26a69a": recipes.CHEAP}
    for s in db.watchlist(uid) + db.watchlist(uid, "removed"):
        up = []
        for d in db.get_drawings(uid, s["id"], "agent"):
            if ":zone-" in d.get("id", "") or ":discount-" in d.get("id", ""):
                new = zone if ":zone-" in d["id"] else line
                st = {k: new.get(v, v) if isinstance(v, str) else v for k, v in d["style"].items()}
                if st != d["style"]:
                    up.append({**d, "style": st})
        if up:
            db.patch_agent_drawings(uid, s["id"], up)
            print(f"{s['id']}: {len(up)} drawings recolored")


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
            extra = (f"{len(d['after'])} symbols: {' '.join(d['after'][:8])}{' …' if len(d['after']) > 8 else ''}" if "after" in d and e["action"] == "watchlist.reorder" else
                     f"{d['from']} -> {d['to']}" if "from" in d else f"place {d['place']}" if "place" in d
                     else "re-added" if d.get("readded")
                     else (d.get("drawing") or d.get("after") or {}).get("kind", "") if e["action"].startswith("drawing") else "")
            print(f"{_t.strftime('%Y-%m-%d %H:%M', _t.localtime(e['time']))}  {e['actor']:22} {e['via']:4} "
                  f"{e['action']:17} {e['symbol'] or '':8} {extra}")
    elif a[:1] == ["positions"] and len(a) == 2:
        import portfolio
        for s, p in portfolio.positions(db.user_id(a[1])).items():
            print(f"{s:8} {p['shares']:>10} sh  avg {p['avg'] or 0:>10.2f}  {p['trades']:>3} trades  as of {p['as_of']} ({p['source']})")
    elif a[:1] == ["trades-from-pins"] and len(a) in (2, 3):
        trades_from_pins(a[1], a[2:] == ["--write"])
    elif a[:1] == ["recolor"] and len(a) == 2:
        recolor(a[1])
    elif a[:1] == ["draw"] and len(a) >= 4:
        draw(a[1:])
    elif a[:1] == ["import"] and len(a) == 2:
        import_files(a[1])
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
