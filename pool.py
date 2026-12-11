"""Data pool: fetch candles + quotes for every symbol on any user's watchlist (SQLite, see db.py).
Market data is shared by all accounts; only watchlists, settings and drawings are per user.

Sources (all free, no API key, personal use only, unofficial endpoints):
- Yahoo Finance chart API  -> candles for all symbols, quotes, pre/post-market
- Tradegate refresh.php    -> real-time last price for German UCITS ETFs
- SEC EDGAR (official, free) -> diluted EPS of US-listed companies (P/E column), past earnings dates
- Nasdaq api (unofficial)    -> next earnings date, last 4 results (EPS vs forecast)

Run directly to fill ./data with daily candles for all symbols:
    python3 pool.py
"""
import datetime
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import threading
from concurrent.futures import ThreadPoolExecutor

import db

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


def load_symbols():
    """Every symbol on at least one user's watchlist (quotes + scheduler fetch these)."""
    return db.watched_symbols()


def symbol_by_id(sid):
    """Any symbol in the shared catalog."""
    return db.symbol(sid)


TYPES = {"EQUITY": "stock", "ETF": "etf", "INDEX": "index", "CURRENCY": "fx", "CRYPTOCURRENCY": "crypto",
         "FUTURE": "future", "MUTUALFUND": "fund"}


def search(q):
    """Yahoo symbol search (keyless) -> [{yahoo, name, type, exchange}] for chartable types."""
    url = "https://query1.finance.yahoo.com/v1/finance/search?" + urllib.parse.urlencode(
        {"q": q, "quotesCount": 10, "newsCount": 0, "listsCount": 0})
    out = []
    for r in _get_json(url).get("quotes", []):
        if r.get("quoteType") in TYPES and r.get("isYahooFinance") and r.get("symbol"):
            out.append({"yahoo": r["symbol"], "name": " ".join((r.get("longname") or r.get("shortname") or "").split()),
                        "type": TYPES[r["quoteType"]], "exchange": r.get("exchDisp") or r.get("exchange") or ""})
    return out


def symbol_from_yahoo(ticker):
    """Catalog definition for a Yahoo ticker. Reuses an existing catalog entry (keeps e.g. a Tradegate `live`
    source); otherwise builds one from the chart metadata (404 = unknown ticker -> ValueError)."""
    known = db.symbol_by_yahoo(ticker)
    if known:
        return known
    try:
        meta = _yahoo_chart(ticker, "1d", "5d")["meta"]
    except urllib.error.HTTPError as e:
        raise ValueError(f"Yahoo has no chart for {ticker}") from e
    t = meta.get("symbol") or ticker
    full = re.sub(r"[^A-Z0-9.]", "", t.upper().replace("=X", "").replace("=F", ""))   # ^GDAXI->GDAXI, BTC-USD->BTCUSD
    base = full.split(".")[0] or full                                                   # SAP.DE -> SAP (if free)
    sid = next((c for c in (base, full) if c and not db.symbol(c)), None)
    n = 2
    while not sid:
        sid = f"{full}{n}" if not db.symbol(f"{full}{n}") else None
        n += 1
    return {"id": sid, "name": " ".join((meta.get("longName") or meta.get("shortName") or t).split()),
            "group": TYPES.get(meta.get("instrumentType"), "other"), "yahoo": t,
            "decimals": max(2, int(meta.get("priceHint") or 2)), "exchange": meta.get("fullExchangeName") or ""}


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


def fetch_daily(sym, days=730):
    """Daily candles of the last `days` days (not a chart timeframe; for agents + drawing recipes).
    -> {"id", "tz", "offset", "bars": [{time (UTC, market open), date (exchange day), open, high, low, close, volume}]}"""
    r = _yahoo_chart(sym["yahoo"], "1d", int(days) + 1)
    q, off = r["indicators"]["quote"][0], r["meta"].get("gmtoffset", 0)
    bars = []
    for i, t in enumerate(r.get("timestamp") or []):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        day = time.strftime("%Y-%m-%d", time.gmtime(t + off))
        if bars and bars[-1]["date"] == day:            # Yahoo's live bar duplicates today
            bars[-1].update(high=max(bars[-1]["high"], h), low=min(bars[-1]["low"], l), close=c)
            continue
        bars.append({"time": t, "date": day, "open": o, "high": h, "low": l, "close": c,
                     "volume": (q.get("volume") or [0] * (i + 1))[i] or 0})
    return {"id": sym["id"], "tz": r["meta"].get("exchangeTimezoneName"), "offset": off, "bars": bars}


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


# ---------- fast lane (UI-006): the symbol on the chart, every 1 s (the watchlist stays on the 10 s cache above)
FAST_TTL = 1.0          # shared per symbol: several tabs / users on one symbol still cost 1 request per second
BACKOFF_S = 300         # after a Yahoo 429 ("too many requests") the fast lane pauses 5 min
_fast = {}              # id -> {"t": fetched_at, "q": quote}
_fast_lock = threading.Lock()
_backoff = {"until": 0.0}


def fetch_fast_quote(sym):
    """One symbol's quote, at most 1 s old. Yahoo's edge servers sometimes answer with an older snapshot:
    an answer with an older trade time than the one already served is dropped (the price never jumps back).
    During a 429 backoff -> {"id", "backoff": seconds left}; the 10 s watchlist poll keeps running."""
    with _fast_lock:
        now = time.time()
        c = _fast.get(sym["id"])
        if c and now - c["t"] < FAST_TTL:
            return c["q"]
        if now < _backoff["until"]:
            return {"id": sym["id"], "backoff": int(_backoff["until"] - now)}
        try:
            q = fetch_quote(sym)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                _backoff["until"] = now + BACKOFF_S
                print(f"[quotes] Yahoo 429: fast lane paused {BACKOFF_S // 60} min", flush=True)
            raise
        if c and (q.get("time") or 0) < (c["q"].get("time") or 0):
            q = c["q"]                                  # out-of-order answer: keep the newer one
        _fast[sym["id"]] = {"t": now, "q": q}
        return q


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


def _us_company(sym):
    """(cik, None) for a US-listed company, else (None, reason)."""
    ticker = sym.get("yahoo", "")
    if any(c in ticker for c in ".^=-"):
        return None, "not a US stock (ETF, index, FX, crypto or foreign listing)"
    cik = _cik(ticker)
    return (cik, None) if cik else (None, "not found at the SEC (ETF or non-US company)")


def _eps_pending(res):
    """The company already reported a newer quarter (earnings calendar) than the SEC data holds:
    latest earnings date is > 70 days after the latest SEC quarter end -> 10-Q not filed yet."""
    q = res.get("quarters") or []
    past = (_load_earnings().get(res["id"]) or {}).get("past") or []
    if not q or not past:
        return None
    last = past[-1]["date"]
    return last if _days(q[-1]["end"], last) > 70 else None


def fetch_eps(sym, max_age=EPS_MAX_AGE):
    """Trailing-12-month diluted EPS = sum of the last 4 reported quarters.
    Returns {eps, quarters, entity, concept, source, pending} or {eps: None, reason}.
    pending = date of an earnings release whose 10-Q is not at the SEC yet (re-checked every 6 h)."""
    hit = _eps_cache.get(sym["id"])
    if hit and time.time() - hit[0] < (6 * 3600 if _eps_pending(hit[1]) else max_age):
        return {**hit[1], "pending": _eps_pending(hit[1])}
    res = {"id": sym["id"], "eps": None, "source": "SEC EDGAR"}
    cik, reason = _us_company(sym)
    if not cik:
        res["reason"] = "no P/E: " + reason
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
    return {**res, "pending": _eps_pending(res)}


# ---------- earnings calendar (FEATURE-010): saved in data/earnings.json, refreshed by the server scheduler
#   past: SEC 8-K item 2.02 filing dates (official earnings releases) + Nasdaq results for the last 4 quarters
#   next: Nasdaq (Zacks) next date, "estimated" when the company has not confirmed it yet
NASDAQ_HDR = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/120 Safari/537.36", "Accept": "application/json"}
EARNINGS = os.path.join(DATA, "earnings.json")
EARNINGS_MAX_AGE = 24 * 3600
_earn_lock = threading.Lock()


def _nasdaq(path):
    req = urllib.request.Request("https://api.nasdaq.com/api/" + path, headers=NASDAQ_HDR)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r).get("data") or {}


def _mdy(s):
    m, d, y = s.split("/")
    return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"


def _f(s):
    """'2.47' / '($5.42)' / '' -> float or None."""
    s = str(s or "").replace("$", "").replace(",", "").strip()
    neg = s.startswith("(") and s.endswith(")")
    try:
        v = float(s.strip("()"))
    except ValueError:
        return None
    return -v if neg else v


def _load_earnings():
    try:
        with open(EARNINGS) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _earnings_stale(hit):
    if not hit:
        return True
    age = time.time() - hit["fetched"]
    nxt = (hit.get("next") or {}).get("date")
    today = datetime.date.today().isoformat()
    # the next date has passed -> fetch the result (hourly at most) until Nasdaq moves to the following date
    return age > EARNINGS_MAX_AGE or (nxt is not None and nxt < today and age > 3600)


def fetch_earnings(sym, force=False):
    hit = _load_earnings().get(sym["id"])
    if not force and not _earnings_stale(hit):
        return hit
    res = {"id": sym["id"], "fetched": time.time(), "past": [], "next": None}
    cik, reason = _us_company(sym)
    if not cik:
        res["reason"] = reason
    else:
        ticker = sym["yahoo"]
        rec = _sec_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")["filings"]["recent"]
        past = {rec["filingDate"][i]: {"date": rec["filingDate"][i]}
                for i, form in enumerate(rec["form"]) if form == "8-K" and "2.02" in (rec["items"][i] or "")}
        try:
            rows = (_nasdaq(f"company/{ticker}/earnings-surprise").get("earningsSurpriseTable") or {}).get("rows") or []
        except Exception:
            rows = []
        for r in rows:
            d = _mdy(r["dateReported"])
            key = next((x for x in past if abs(_days(x, d)) <= 3), d)     # same release, SEC date may differ by a day
            past.setdefault(key, {"date": key}).update(
                eps=_f(r.get("eps")), forecast=_f(r.get("consensusForecast")),
                surprise=_f(r.get("percentageSurprise")), quarter=r.get("fiscalQtrEnd"))
        res["past"] = sorted(past.values(), key=lambda x: x["date"])
        try:
            txt = _nasdaq(f"analyst/{ticker}/earnings-date").get("reportText") or ""
        except Exception:
            txt = ""
        m = re.search(r"(\d{1,2}/\d{1,2}/\d{4})", txt)
        if m:
            fc = re.search(r"consensus EPS forecast for the quarter is \$?(\(?\d+(?:\.\d+)?\)?)", txt)
            qt = re.search(r"fiscal Quarter ending (\w+ \d{4})", txt)
            res["next"] = {"date": _mdy(m.group(1)),
                           "estimated": "estimated" in txt[:m.start()],
                           "when": "after close" if "after market close" in txt else
                                   "before open" if "before market open" in txt or "pre-market" in txt else None,
                           "forecast": _f(fc.group(1)) if fc else None,
                           "quarter": qt.group(1) if qt else None}
    with _earn_lock:                                      # read-modify-write of the shared file
        allc = _load_earnings()
        allc[sym["id"]] = res
        os.makedirs(DATA, exist_ok=True)
        with open(EARNINGS + ".tmp", "w") as f:
            json.dump(allc, f, indent=1)
        os.replace(EARNINGS + ".tmp", EARNINGS)
    return res


def refresh_all(log=print):
    """One scheduler pass: earnings calendar + EPS for every watchlist symbol. Cached calls cost nothing,
    so this can run often; the network is only hit when something is due."""
    for s in load_symbols():
        try:
            e = fetch_earnings(s)
            p = fetch_eps(s)
            if p.get("pending"):
                log(f"[schedule] {s['id']}: reported {p['pending']}, SEC 10-Q not filed yet (P/E still on {p['quarters'][-1]['end']})")
        except Exception as ex:
            log(f"[schedule] {s['id']}: {ex}")
        time.sleep(0.3)                                   # gentle on SEC (max 10 req/s) and Nasdaq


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
