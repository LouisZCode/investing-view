"""Offline tests (stdlib unittest, throwaway database, no network):  python3 -m unittest discover tests"""
import datetime as dt
import json
import os
import sys
import tempfile
import time
import unittest
import warnings
from unittest import mock

TMP = tempfile.TemporaryDirectory()
os.environ["IV_DB"] = os.path.join(TMP.name, "iv.db")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db, mcp_tools, pool, portfolio, recipes  # noqa: E402

pool.EARNINGS = os.path.join(TMP.name, "earnings.json")
pool.DATA = TMP.name
SYM = {"id": "TST", "name": "Test Inc", "group": "stock", "yahoo": "TST", "decimals": 2}


def daily(sym, days=730):
    """Weekday candles 98-102 up to yesterday."""
    out, d = [], dt.date.today() - dt.timedelta(days=int(days))
    while d < dt.date.today():
        if d.weekday() < 5:
            t = int(dt.datetime(d.year, d.month, d.day, 14, 30, tzinfo=dt.timezone.utc).timestamp())
            out.append({"time": t, "date": d.isoformat(), "open": 100.0, "high": 102.0, "low": 98.0, "close": 101.0, "volume": 5})
        d += dt.timedelta(days=1)
    return {"id": sym["id"], "tz": "America/New_York", "offset": -18000, "currency": "USD", "bars": out}


DAYS = [b["date"] for b in daily(SYM)["bars"]]


class Base(unittest.TestCase):
    n = 0

    def setUp(self):
        warnings.simplefilter("ignore", ResourceWarning)
        db.init()
        Base.n += 1
        self.uid = db.add_user(f"u{Base.n}", "password")
        db.add_to_watchlist(self.uid, SYM)
        self.user = {"id": self.uid, "username": "u", "label": "bot"}
        p = mock.patch.object(pool, "fetch_daily", daily)
        p.start()
        self.addCleanup(p.stop)

    def call(self, tool, **a):
        r = mcp_tools.call(self.user, tool, a)
        return r["isError"], r.get("structuredContent") or r["content"][0]["text"]


class Trades(Base):
    def test_fifo(self):
        t = [{"side": "buy", "qty": 10, "price": 100}, {"side": "buy", "qty": 10, "price": 200}, {"side": "sell", "qty": 15, "price": 300}]
        lots, realized, over = portfolio.fifo(t)
        self.assertEqual((lots, realized, over), ([[5, 200]], 2500, 0))

    def test_broker_numbers_win_and_later_trades_count(self):
        db.add_trades(self.uid, SYM, [{"side": "buy", "date": DAYS[-9], "qty": 10, "price": 99}])
        db.set_position(self.uid, SYM, 11, 100, DAYS[-5], "IBKR")
        db.add_trades(self.uid, SYM, [{"side": "buy", "date": DAYS[-2], "qty": 11, "price": 102}])
        p = portfolio.positions(self.uid)["TST"]
        self.assertEqual((p["shares"], p["avg"], p["as_of"], p["source"]), (22, 101, DAYS[-2], "IBKR"))

    def test_repeat_is_not_added_twice_but_twins_in_one_call_are(self):
        t = {"side": "buy", "date": DAYS[-3], "qty": 1, "price": 100}
        self.assertEqual(self.call("record_trades", symbol="TST", trades=[t, t])[1]["recorded"], 2)
        r = self.call("record_trades", symbol="TST", trades=[t, t])[1]
        self.assertEqual((r["recorded"], r["already_there"], r["position"]["shares"]), (0, 2, 2))

    def test_wrong_input_saves_nothing(self):
        good = {"side": "buy", "date": DAYS[-3], "qty": 1, "price": 100}
        for bad in ({"price": 10}, {"price": "nan"}, {"qty": -1}, {"date": "2999-01-01"}, {"side": "hold"}):
            err, msg = self.call("record_trades", symbol="TST", trades=[good, {**good, **bad}])
            self.assertTrue(err, bad)
        self.assertEqual(db.trades(self.uid), [])

    def test_remove_keeps_history(self):
        ids = self.call("record_trades", symbol="TST", trades=[{"side": "buy", "date": DAYS[-3], "qty": 1, "price": 100}])[1]["ids"]
        self.assertFalse(self.call("remove_trades", ids=ids)[0])
        self.assertEqual(portfolio.positions(self.uid), {})
        self.assertEqual([e["action"] for e in db.history(self.uid, "TST")][:2], ["trade.remove", "trade.add"])

    def test_one_user_never_sees_or_removes_the_trades_of_another(self):
        ids, _ = db.add_trades(self.uid, SYM, [{"side": "buy", "date": DAYS[-3], "qty": 1, "price": 100}])
        other = db.add_user(f"o{Base.n}", "password")
        self.assertEqual(portfolio.positions(other), {})
        self.assertRaises(ValueError, db.remove_trades, other, ids)


class Lists(Base):
    B = {"id": "BBB", "name": "B", "group": "stock", "yahoo": "BBB", "decimals": 2}

    def test_old_watchlist_becomes_portfolio_once(self):
        with db.connect() as con:
            uid = con.execute("INSERT INTO users (username, pw_hash, created) VALUES (?, 'x', 0)", (f"old{Base.n}",)).lastrowid
            db.upsert_symbol(self.B, con)
            con.executemany("INSERT INTO watchlist (user_id, symbol_id, pos, status) VALUES (?, ?, ?, ?)", [(uid, "TST", 1, "active"), (uid, "BBB", 0, "removed")])
            con.execute("INSERT INTO settings VALUES (?, ?)", (uid, json.dumps({"mas": {"sma50": {"on": False}}, "agentDrawings": False})))
        db.init(); db.init()
        l, = db.lists(uid)
        self.assertEqual((l["name"], l["main"], [s["id"] for s in l["symbols"]]), ("Portfolio", True, ["TST"]))
        self.assertEqual([s["id"] for s in db.watchlist(uid, "removed")], ["BBB"])
        self.assertEqual((l["config"]["show"]["sma50"], l["config"]["show"]["agent"], l["config"]["show"]["zones"]), (False, False, True))

    def test_lists_are_independent(self):
        lid = db.add_list(self.uid, "Ideas")
        db.add_to_watchlist(self.uid, SYM, lid=lid)
        db.add_to_watchlist(self.uid, self.B, lid=lid)
        db.remove_from_watchlist(self.uid, "TST", lid=lid)
        self.assertEqual([[s["id"] for s in l["symbols"]] for l in db.lists(self.uid)], [["TST"], ["BBB"]])
        self.assertIn("BBB", [s["id"] for s in db.watched_symbols()])

    def test_look_changes_only_what_is_given(self):
        lid = db.add_list(self.uid, "Ideas")
        db.update_list(self.uid, lid, config={"show": {"zones": False}})
        db.update_list(self.uid, lid, name="Later", config={"cols": ["pe"]}, place=1)
        l = db.lists(self.uid)[0]
        self.assertEqual((l["name"], l["config"]["cols"], l["config"]["show"]["zones"], l["config"]["show"]["discount"]), ("Later", ["pe"], False, True))

    def test_bad_changes_are_refused(self):
        lid = db.add_list(self.uid, "Ideas")
        for bad in ({"name": "portfolio"}, {"name": " "}, {"config": {"cols": ["nope"]}}, {"config": {"cols": list(db.COLS)}}, {"config": {"show": {"zones": 1}}}):
            self.assertRaises(ValueError, db.update_list, self.uid, lid, **bad)
        self.assertRaises(ValueError, db.remove_list, self.uid, None)                       # the main list stays
        other = db.add_user(f"x{Base.n}", "password")
        self.assertRaises(ValueError, db.update_list, other, lid, name="mine")              # someone else's list
        self.assertRaises(ValueError, db.watchlist, other, lid=lid)

    def test_removed_list_comes_back_whole(self):
        lid = db.add_list(self.uid, "Ideas", {"cols": ["high"]})
        db.add_to_watchlist(self.uid, self.B, lid=lid)
        db.remove_list(self.uid, lid)
        self.assertEqual(len(db.lists(self.uid)), 1)
        db.remove_list(self.uid, lid, restore=True)
        l = db.lists(self.uid)[1]
        self.assertEqual((l["config"]["cols"], [s["id"] for s in l["symbols"]]), (["high"], ["BBB"]))

    def test_agent_tools(self):
        r = self.call("create_list", name="AI picks", symbols=["TST"], columns=["high"], chart={"trades": True})[1]
        self.assertEqual((r["columns"], r["chart"]["trades"], r["symbols"]), (["high"], True, ["TST"]))
        self.assertEqual(self.call("update_list", list="ai PICKS", chart={"pe": False})[1]["chart"]["pe"], False)
        err, msg = self.call("add_symbols", symbols=["TST"], list="nope")
        self.assertTrue(err and "AI picks" in msg)
        self.assertEqual(self.call("remove_list", list="AI picks")[1]["lists"], ["Portfolio"])
        self.assertTrue(self.call("remove_list", list="Portfolio")[0])

    def test_symbols_off_screen_are_polled_less(self):
        got = []
        with mock.patch.object(pool, "load_symbols", lambda: [SYM, self.B]), mock.patch.dict(pool._quotes, clear=True), \
                mock.patch.object(pool, "fetch_quote", lambda s: got.append(s["id"]) or {"id": s["id"]}):
            pool.fetch_all_quotes({"TST"}); pool.fetch_all_quotes({"TST"}, max_age=0); pool.fetch_all_quotes({"TST"}, max_age=0)
        self.assertEqual((got.count("TST"), got.count("BBB")), (3, 1))


class Drawings(Base):
    def test_nan_is_refused(self):
        self.assertTrue(self.call("draw_average_line", symbol="TST", price="nan")[0])
        self.assertRaises(ValueError, db.patch_agent_drawings, self.uid, "TST",
                          [{"kind": "pin", "points": [{"time": 1, "price": float("nan")}]}], (), {"actor": "agent:x", "via": "api"})

    def test_second_buy_on_one_day_keeps_the_first(self):
        for price in (100, 101, 101):
            self.call("draw_trade_pin", symbol="TST", side="buy", date=DAYS[-3], price=price)
        self.assertEqual([d["id"] for d in recipes.listing(self.uid, "TST")], [f"bot:buy-{DAYS[-3]}", f"bot:buy-{DAYS[-3]}-2"])

    def test_unknown_argument_is_named(self):
        err, msg = self.call("get_candles", symbol="TST", limt=5)
        self.assertTrue(err and "limt" in msg and "limit" in msg)


class Earnings(Base):
    """One company from the evening of its release to the official report. Quarters end Jan/Apr/Jul/Oct."""
    ENDS = ["2025-04-30", "2025-07-31", "2025-10-31", "2026-01-31", "2026-04-30", "2026-07-31"]
    REL = ["2025-05-27", "2025-08-27", "2025-11-19", "2026-02-25", "2026-05-20", "2026-08-26"]
    PAGE = """<table><tr><td>Net income per share:</td></tr><tr><td>Basic</td><td>$</td><td>1.72</td></tr>
        <tr><td>Diluted</td><td>$</td><td>%s</td><td></td><td>$</td><td>%s</td></tr></table>"""

    def setUp(self):
        super().setUp()
        pool._eps_cache.clear(); pool._release_cache.clear(); pool._earn_rev.clear(); pool._tv_down["until"] = 0
        if os.path.exists(pool.EARNINGS):
            os.remove(pool.EARNINGS)
        self.filed, self.page, self.tv_new, self.tv_fails = 5, self.PAGE % ("1.70", "1.20"), False, False
        for name, fn in (("_us_company", lambda s: (1, None)), ("_sec_json", self.sec), ("_sec_get", lambda u: self.page.encode()), ("_get_json", self.tv)):
            p = mock.patch.object(pool, name, fn); p.start(); self.addCleanup(p.stop)

    def sec(self, url):
        n = self.filed
        if "submissions" in url:
            k = [("8-K", "2.02,9.01", d, "") for d in self.REL] + [("10-Q", "", d, e) for d, e in list(zip(self.REL, self.ENDS))[:n]]
            return {"filings": {"recent": {"form": [x[0] for x in k], "items": [x[1] for x in k], "filingDate": [x[2] for x in k],
                    "reportDate": [x[3] for x in k], "accessionNumber": [f"0-{i}" for i in range(len(k))], "primaryDocument": ["main.htm"] * len(k)}}}
        if "index.json" in url:
            return {"directory": {"item": [{"name": x} for x in ("main.htm", "R1.htm", "ex991.htm")]}}
        start = lambda e: (dt.date.fromisoformat(e) - dt.timedelta(days=90)).isoformat()
        return {"entityName": "Test", "units": {"USD/shares": [{"start": start(e), "end": e, "val": v, "form": "10-Q", "filed": d}
                for e, v, d in list(zip(self.ENDS, (1.1, 1.2, 1.3, 1.4, 1.5, 1.7), self.REL))[:n]]}}

    def tv(self, url, timeout=0):
        if self.tv_fails:
            raise OSError("timeout")
        n = 6 if self.tv_new else 5
        ts = lambda d: int(dt.datetime.fromisoformat(d + "T21:00:00+00:00").timestamp())
        h = lambda act, exp: [{"FiscalPeriod": f"{2025 + i // 4}-Q{i % 4 + 1}", "Actual": act[i] if i < n else None, "Estimate": exp, "IsReported": i < n} for i in range(7)]
        return {"earnings_fq_h": h([1, 1, 1, 3, 1, 3], 2.0), "revenues_fq_h": h([1e9, 3e9, 1e9, 3e9, 2.0001e9, 2.0001e9], 2e9),
                "earnings_release_date": ts(self.REL[n - 1]), "earnings_release_next_date": ts((dt.date.today() + dt.timedelta(days=60)).isoformat()),
                "earnings_release_next_time": 0, "earnings_per_share_forecast_next_fq": 2.1, "revenue_forecast_next_fq": 3e9, "fundamental_currency_code": "USD"}

    def test_pe_uses_the_press_release_until_the_report_is_filed(self):
        pool.fetch_earnings(SYM)
        r = pool.fetch_eps(SYM)
        self.assertEqual((r["eps"], r["release"]["date"], r["pending"]), (round(1.3 + 1.4 + 1.5 + 1.7, 4), "2026-08-26", None))
        self.assertEqual((r["quarters"][-1]["from"], r["quarters"][-1]["end"]), ("press release", "2026-07-31"))
        self.filed, rev = 6, pool.earnings_rev("TST")
        pool.fetch_earnings(SYM, force=True)
        pool._eps_cache["TST"] = (time.time() - 300, r)    # 5 min later
        r = pool.fetch_eps(SYM)
        self.assertEqual((r["eps"], r["release"], r["quarters"][-1].get("from")), (5.9, None, None))
        self.assertGreater(pool.earnings_rev("TST"), rev)

    def test_a_doubtful_press_release_keeps_the_old_pe(self):
        self.page = self.PAGE % ("0.17", "0.12")            # a 10:1 split: last year's number is not the SEC's
        pool.fetch_earnings(SYM)
        r = pool.fetch_eps(SYM)
        self.assertEqual((r["eps"], r["pending"], r["release"]), (5.4, "2026-08-26", None))

    def test_which_number_is_the_new_quarter(self):
        self.assertEqual(pool._pick_eps([1.95, 1.89, 5.2, 9.5], 1.95, 5.75), 1.89)          # Amazon: last year first
        self.assertEqual(pool._pick_eps([41.19, 32.87, 4.60], 4.60, 32.93), 41.19)          # Micron: previous quarter in between
        self.assertIsNone(pool._pick_eps([2.39, 1.33, 4.16], 0.83, 0.9))
        self.assertEqual(pool._eps_row("<tr><td>Non-GAAP earnings per share</td></tr><tr><td>Diluted</td><td>9.99</td></tr>"
                                       "<tr><td>Loss per common share, diluted</td><td>$</td><td>(0.12</td><td>)</td><td>(3.50%)</td></tr>"), [-0.12])

    def test_colors(self):
        self.tv_new = True
        p = pool.fetch_earnings(SYM)["past"]
        self.assertEqual([x["verdict"] for x in p], ["miss", "mixed", "miss", "beat", "miss", "beat"])   # 2.0001 vs 2 B = as expected
        self.assertEqual((p[-1]["rev_result"], p[-1]["quarter"], p[-1]["surprise"]), ("in line", "Q2 2026", 50.0))

    def test_result_that_is_not_out_yet_never_lands_on_the_wrong_date(self):
        p = pool.fetch_earnings(SYM)["past"]
        self.assertEqual((p[-1]["verdict"], p[-2]["quarter"], p[-2]["verdict"]), (None, "Q1 2026", "miss"))

    def test_failing_source_keeps_saved_results(self):
        pool.fetch_earnings(SYM)
        self.tv_fails = True
        r = pool.fetch_earnings(SYM, force=True)
        self.assertEqual((r["past"][3]["verdict"], r["next"]["forecast"]), ("beat", 2.1))

    def test_looks_more_often_around_a_report(self):
        now = dt.datetime(2026, 11, 18, 21, 5, tzinfo=dt.timezone.utc).timestamp()          # Wednesday, 16:05 in New York
        hit = {"past": [{"date": "2026-08-26", "verdict": "beat"}], "next": {"date": "2026-11-25"},
               "sec": {"release": {"date": "2026-08-26"}, "report": {"end": "2026-07-31", "filed": "2026-08-26"}}}
        every = lambda **k: pool._check_every({**hit, **k}, now) / 60
        self.assertEqual((every(), every(next={"date": "2027-01-20"})), (5, 360))
        out = {"release": {"date": "2026-11-18"}, "report": hit["sec"]["report"]}
        self.assertEqual((every(sec=out, past=[{"date": "2026-11-18"}]), every(sec=out)), (15, 30))


class Sources(Base):
    def test_cache_serves_old_data_when_the_source_fails(self):
        c = pool.Cache()
        self.assertEqual(c.get("k", 0, lambda: {"v": 1}), {"v": 1})
        r = c.get("k", 0, lambda: 1 / 0)
        self.assertTrue(r["v"] == 1 and "stale" in r)

    def test_page_never_waits_for_earnings(self):
        with mock.patch.object(pool, "fetch_earnings", lambda s: time.sleep(1)):
            t = time.time()
            r = pool.get_earnings(dict(SYM, id="NEW"))
            self.assertTrue(time.time() - t < 0.3 and r["refreshing"])

    def test_tradegate_closed_market(self):
        ts = lambda *a: dt.datetime(*a, tzinfo=pool.BERLIN).timestamp()
        meta = lambda t: {"currentTradingPeriod": {"regular": {"start": t}}}
        tue = ts(2026, 12, 22, 9)
        self.assertEqual(pool._tradegate_time(meta(tue), ts(2026, 12, 22, 15)), (int(ts(2026, 12, 22, 15)), True))
        self.assertEqual(pool._tradegate_time(meta(tue), ts(2026, 12, 22, 23)), (int(ts(2026, 12, 22, 21, 59, 59)), False))
        self.assertEqual(pool._tradegate_time(meta(tue), ts(2026, 12, 20, 12)), (int(ts(2026, 12, 18, 21, 59, 59)), False))      # Sunday -> Friday
        self.assertFalse(pool._tradegate_time(meta(ts(2026, 12, 23, 9)), ts(2026, 12, 25, 12))[1])                               # holiday

    def test_next_date_estimate(self):
        r = pool._estimate_next([{"date": "2026-02-25"}, {"date": "2026-08-26"}], dt.date(2026, 12, 22))
        self.assertEqual((r["date"], r["estimated"]), ("2027-02-24", True))

    def test_backup_once_per_day(self):
        self.assertTrue(os.path.exists(db.backup()))
        self.assertIsNone(db.backup())


if __name__ == "__main__":
    unittest.main()
