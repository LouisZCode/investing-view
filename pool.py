"""Data pool: fetch candles + quotes for every symbol in your watchlist.json.

watchlist.json is personal and gitignored. On first run it is created from
watchlist.example.json.

Sources (all free, no API key, personal use only, unofficial endpoints):
- Yahoo Finance chart API  -> candles for all symbols, quotes, pre/post-market
- Tradegate refresh.php    -> real-time last price for German UCITS ETFs
- SEC EDGAR (official, free) -> diluted EPS of US-listed companies (P/E column)

Run directly to fill ./data with daily candles for all symbols:
    python3 pool.py
"""
import datetime
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}

# timeframe -> (yahoo interval, range)
#   range: Yahoo range string, "all" (period1=0; range=max silently downsamples),
#          or int = days back (Yahoo caps: 1m = 7 days, 60m = 730 days)
TIMEFRAMES = {
    "1m": ("1m",  "7d"),
    "1h": ("60m", 729),
    "1W": ("1wk", "all"),
    "1M": ("1mo", "all"),
}
INTRADAY = {"1m", "1h"}   # these include pre/post-market candles (US stocks/ETFs)

# Yahoo appends a "live" bar stamped with the current time that duplicates the
# current minute/hour/week/month.
# Intraday: real bars start on ALIGN boundaries (1h pre/post bars sit on :00 AND :30,
#   e.g. pre 9:00-9:30 ET then regular 9:30), the live bar does not -> merge it into
#   the previous bar if within STEP, else snap it onto the boundary as a new bar.
# Weekly/monthly: a gap shorter than MIN_STEP = the live duplicate.
ALIGN = {"1m": 60, "1h": 1800}
STEP = {"1m": 60, "1h": 3600}
MIN_STEP = {"1W": 6 * 86400, "1M": 27 * 86400}


WATCHLIST = os.path.join(ROOT, "watchlist.json")
WATCHLIST_EXAMPLE = os.path.join(ROOT, "watchlist.example.json")


def load_symbols():
    if not os.path.exists(WATCHLIST):
        shutil.copyfile(WATCHLIST_EXAMPLE, WATCHLIST)
        print("created watchlist.json from watchlist.example.json, edit it to add your symbols")
    with open(WATCHLIST) as f:
        return json.load(f)


def symbol_by_id(sid):
    return next((s for s in load_symbols() if s["id"] == sid), None)


def _get_json(url, timeout=15):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _yahoo_chart(ticker, interval, rng, prepost=False):
    params = {"interval": interval, "includePrePost": "true" if prepost else "false"}
    if rng == "all" or isinstance(rng, int):
        start = 0 if rng == "all" else int(time.time()) - rng * 86400
        params.update(period1=start, period2=int(time.time()) + 86400)
    else:
        params["range"] = rng
    q = urllib.parse.urlencode(params)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}?{q}"
    return _get_json(url)["chart"]["result"][0]


def _num(v):
    """Tradegate mixes floats and German strings like '1 447,80'."""
    if isinstance(v, (int, float)):
        return float(v)
    return float(str(v).replace("\u00a0", "").replace(" ", "").replace(",", "."))


def _session_classifier(meta):
    """Return f(t) -> 'pre' | 'post' | None using Yahoo's tradingPeriods."""
    tp = meta.get("tradingPeriods")
    if not meta.get("hasPrePostMarketData") or not isinstance(tp, dict):
        return lambda t: None
    spans = []
    for name in ("pre", "post"):
        for day in tp.get(name) or []:
            for p in day:
                spans.append((p["start"], p["end"], name))
    cur = meta.get("currentTradingPeriod") or {}
    for name in ("pre", "post"):
        if name in cur:
            spans.append((cur[name]["start"], cur[name]["end"], name))

    def f(t):
        for a, b, name in spans:
            if a <= t < b:
                return name
        return None
    return f


# ---------------------------------------------------------------- candles
def fetch_candles(sym, tf="1h"):
    interval, rng = TIMEFRAMES[tf]
    r = _yahoo_chart(sym["yahoo"], interval, rng, prepost=tf in INTRADAY)
    ts = r.get("timestamp") or []
    q = r["indicators"]["quote"][0]
    session = _session_classifier(r["meta"]) if tf in INTRADAY else (lambda t: None)
    bars = []
    for i, t in enumerate(ts):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        v = (q.get("volume") or [0] * len(ts))[i] or 0
        if bars:
            p = bars[-1]
            if tf in ALIGN:
                dup = False
                if t % ALIGN[tf]:                       # off-boundary = Yahoo live bar
                    dup = t - p["time"] < STEP[tf]
                    t -= t % ALIGN[tf]
                dup = dup or t == p["time"]
            else:
                dup = t - p["time"] < MIN_STEP[tf]
            if dup:
                p.update(high=max(p["high"], h), low=min(p["low"], l), close=c)
                continue
        bar = {"time": t, "open": o, "high": h, "low": l, "close": c, "volume": v}
        s = session(t)
        if s:
            bar["s"] = s                                # "pre" / "post"
        bars.append(bar)
    out = {"id": sym["id"], "tf": tf, "source": "yahoo", "ticker": sym["yahoo"],
           "tz": r["meta"].get("exchangeTimezoneName"), "fetched": int(time.time()), "bars": bars}
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, f"{sym['id']}_{tf}.json"), "w") as f:
        json.dump(out, f)
    return out


# ---------------------------------------------------------------- quotes
def _tradegate(isin):
    d = _get_json(f"https://www.tradegate.de/refresh.php?isin={isin}", timeout=8)
    return {"last": _num(d["last"]), "chg": _num(d["delta"]), "src": "tradegate"}


def fetch_quote(sym):
    """Quote fields:
    last     live price (pre/post-market price while in extended hours)
    reg      latest regular-session price (used for 1W/1M candles)
    session  'pre' | 'post' | None
    chg      regular-session day change (%), TradingView-style:
               pre-market -> yesterday's session change, regular -> today's live change,
               post-market -> today's final change
    ext_chg  extended-hours move vs the regular close it follows (%); None in regular hours
    """
    r = _yahoo_chart(sym["yahoo"], "1m", "1d", prepost=True)
    m = r["meta"]
    reg = m.get("regularMarketPrice")
    prev = m.get("chartPreviousClose") or m.get("previousClose")
    quote = {"id": sym["id"], "last": reg, "reg": reg, "session": None,
             "chg": (reg / prev - 1) * 100 if prev else None,
             "ext": None, "ext_chg": None, "src": "yahoo", "time": m.get("regularMarketTime")}

    # Extended hours (US stocks/ETFs): is the latest 1m bar a pre/post bar?
    if m.get("hasPrePostMarketData"):
        session = _session_classifier(m)
        ts = r.get("timestamp") or []
        closes = r["indicators"]["quote"][0].get("close") or []
        for t, c in zip(reversed(ts), reversed(closes)):
            if c is None:
                continue
            s = session(t)
            if s:
                # reg = last regular close (pre: yesterday's, post: today's)
                quote.update(last=c, session=s, ext=c, time=t,
                             ext_chg=(c / reg - 1) * 100)
            break

    # Real-time override (German ETFs: Yahoo/Xetra is ~15 min delayed)
    live = sym.get("live")
    if live and live.get("source") == "tradegate":
        try:
            quote.update(_tradegate(live["isin"]))
            quote["reg"] = quote["last"]
            quote["time"] = int(time.time())
        except Exception as e:  # keep the Yahoo quote if Tradegate fails
            quote["live_error"] = str(e)
    return quote


_quote_cache = {"t": 0, "data": None}


def fetch_all_quotes(max_age=10):
    if _quote_cache["data"] and time.time() - _quote_cache["t"] < max_age:
        return _quote_cache["data"]
    syms = load_symbols()

    def safe(s):
        try:
            return fetch_quote(s)
        except Exception as e:
            return {"id": s["id"], "error": str(e)}

    with ThreadPoolExecutor(max_workers=8) as ex:
        data = list(ex.map(safe, syms))
    _quote_cache.update(t=time.time(), data=data)
    return data


# ---------- fundamentals: trailing-12-month EPS from SEC EDGAR (US filers only)
# SEC requires a User-Agent with a real contact email (it answers 403 to github noreply addresses).
# The email comes from your LOCAL git config at runtime, so it never lands in this public repo.
# Override: IV_SEC_UA="investingview you@example.org"
def _sec_contact():
    if os.environ.get("IV_SEC_UA"):
        return os.environ["IV_SEC_UA"]
    try:
        email = subprocess.run(["git", "config", "user.email"], cwd=ROOT, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        email = ""
    return f"investingview personal-use {email}".strip()


SEC_UA = {"User-Agent": _sec_contact()}
_cik_map = {"t": 0, "map": {}}
_eps_cache = {}            # id -> (fetched_at, result)
EPS_MAX_AGE = 12 * 3600    # earnings change 4x a year


def _sec_json(url):
    req = urllib.request.Request(url, headers=SEC_UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def _cik(ticker):
    if time.time() - _cik_map["t"] > 86400:
        d = _sec_json("https://www.sec.gov/files/company_tickers.json")
        _cik_map.update(t=time.time(), map={v["ticker"]: v["cik_str"] for v in d.values()})
    return _cik_map["map"].get(ticker.upper())


def _days(a, b):
    return (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days


def _quarterly_eps(facts):
    """{quarter_end: eps}. 10-Q facts give Q1-Q3 directly; Q4 = fiscal year - 9-month YTD.
    Facts are applied oldest filing first, so restated values (e.g. after a split) win."""
    facts = sorted((f for f in facts if "start" in f and f.get("form", "").startswith(("10-Q", "10-K"))),
                   key=lambda f: f.get("filed", ""))
    q, ytd9 = {}, {}
    for f in facts:
        d = _days(f["start"], f["end"])
        if 80 <= d <= 100:
            q[f["end"]] = f["val"]
        elif 260 <= d <= 285:
            ytd9[(f["start"], f["end"])] = f["val"]
    for f in facts:
        if 350 <= _days(f["start"], f["end"]) <= 380:
            nine = [v for (s, e), v in ytd9.items() if s == f["start"] and 80 <= _days(e, f["end"]) <= 100]
            if nine:
                q.setdefault(f["end"], round(f["val"] - nine[-1], 4))
    return q


def fetch_eps(sym, max_age=EPS_MAX_AGE):
    """Trailing-12-month diluted EPS = sum of the last 4 reported quarters.
    Returns {eps, quarters, entity, concept, source} or {eps: None, reason}."""
    hit = _eps_cache.get(sym["id"])
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    ticker = sym.get("yahoo", "")
    res = {"id": sym["id"], "eps": None, "source": "SEC EDGAR"}
    if any(c in ticker for c in ".^=-"):
        res["reason"] = "no P/E: not a US stock (ETF, index, FX, crypto or foreign listing)"
    else:
        cik = _cik(ticker)
        if not cik:
            res["reason"] = "no P/E: not found at the SEC (ETF or non-US company)"
        else:
            for concept in ("EarningsPerShareDiluted", "EarningsPerShareBasic"):
                try:
                    d = _sec_json(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/{concept}.json")
                except urllib.error.HTTPError:
                    continue
                q = _quarterly_eps(d.get("units", {}).get("USD/shares", []))
                ends = sorted(q)[-4:]
                if len(ends) == 4 and _days(ends[0], ends[-1]) <= 300:   # 4 consecutive quarters
                    res.update(eps=round(sum(q[e] for e in ends), 4), entity=d.get("entityName"), concept=concept,
                               quarters=[{"end": e, "eps": q[e]} for e in ends])
                    break
            else:
                res["reason"] = "no P/E: no company earnings at the SEC (fund/ETF, or a foreign filer)"
    _eps_cache[sym["id"]] = (time.time(), res)
    return res


if __name__ == "__main__":
    syms = load_symbols()
    print(f"{'id':8}{'ticker':10}{'bars':>6}  {'first':10}  {'last':10}  {'close':>12}")
    for s in syms:
        try:
            d = fetch_candles(s, "1W")
            b = d["bars"]
            day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
            print(f"{s['id']:8}{s['yahoo']:10}{len(b):>6}  {day(b[0]['time'])}  {day(b[-1]['time'])}  {b[-1]['close']:>12.{s['decimals']}f}")
        except Exception as e:
            print(f"{s['id']:8}{s['yahoo']:10} ERROR {e}")
    print("\nquotes:")
    for q in fetch_all_quotes():
        print(" ", q)
