"""Data pool: fetch candles + quotes for every symbol on any user's watchlist (SQLite, see db.py).
Market data is shared by all accounts; only watchlists, settings and drawings are per user.

Sources (all free, no API key, personal use only, unofficial endpoints):
- Yahoo Finance chart API  -> candles for all symbols, quotes, pre/post-market
- Tradegate refresh.php    -> real-time last price for German UCITS ETFs
- SEC EDGAR (official, free) -> diluted EPS of US-listed companies (P/E column, also from press releases), earnings releases
- TradingView symbol data    -> EPS + revenue, actual vs expected, next earnings date

Run directly to fill ./data with daily candles for all symbols:
    python3 pool.py
"""
import datetime
import gzip
import html
import http.client
import json
import os
import queue
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import threading
import zoneinfo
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
    path = "/v1/finance/search?" + urllib.parse.urlencode({"q": q, "quotesCount": 10, "newsCount": 0, "listsCount": 0})
    out = []
    for r in _yahoo_json(path).get("quotes", []):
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


YAHOO = "query1.finance.yahoo.com"
_conns = queue.LifoQueue(maxsize=8)                      # open Yahoo connections, reused (no new TLS handshake per call)


def _yahoo_json(path):
    """GET from Yahoo over a reused connection, gzip (1h chart: 158 KB instead of 623 KB).
    A connection Yahoo closed meanwhile is replaced; HTTP errors raise urllib's HTTPError as before."""
    while True:
        try:
            con, reused = _conns.get_nowait(), True
        except queue.Empty:
            con, reused = http.client.HTTPSConnection(YAHOO, timeout=15), False
        try:
            con.request("GET", path, headers={**UA, "Accept-Encoding": "gzip"})
            r = con.getresponse()
            body = r.read()
        except TimeoutError:
            con.close()
            raise
        except (http.client.HTTPException, OSError):
            con.close()
            if reused:
                continue
            raise
        if r.will_close:
            con.close()
        else:
            try:
                _conns.put_nowait(con)
            except queue.Full:
                con.close()
        if r.status != 200:
            raise urllib.error.HTTPError(f"https://{YAHOO}{path}", r.status, r.reason, r.headers, None)
        return json.loads(gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body)


def _yahoo_chart(ticker, interval, rng, prepost=False):
    params = {"interval": interval, "includePrePost": "true" if prepost else "false"}
    if rng == "all" or isinstance(rng, int):
        start = 0 if rng == "all" else int(time.time()) - rng * 86400
        params.update(period1=start, period2=int(time.time()) + 86400)
    else:
        params["range"] = rng
    q = urllib.parse.urlencode(params)
    return _yahoo_json(f"/v8/finance/chart/{urllib.parse.quote(ticker)}?{q}")["chart"]["result"][0]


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
class Cache:
    """In-memory, per key: a value younger than `ttl` is reused, two callers of one key cost one request, and when the
    source fails the last good value is returned with `stale` = its age in seconds (instead of an error)."""
    def __init__(self):
        self.data, self.locks, self.lock = {}, {}, threading.Lock()

    def get(self, key, ttl, fn):
        with self.lock:
            lock = self.locks.setdefault(key, threading.Lock())
        with lock:
            hit = self.data.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
            try:
                val = fn()
            except Exception as e:
                if not hit:
                    raise
                return {**hit[1], "stale": int(time.time() - hit[0]), "error_source": str(e)}
            self.data[key] = (time.time(), val)
            return val


_candles, _dailies = Cache(), Cache()
CANDLE_TTL = {"1m": 20, "1h": 45, "1W": 300, "1M": 300}   # the live price keeps the last bar current in between
DAILY_TTL = 300


def fetch_candles(sym, tf="1h"):
    """Chart candles, cached for CANDLE_TTL seconds (shared by all users and agents)."""
    return _candles.get((sym["id"], tf), CANDLE_TTL[tf], lambda: _load_candles(sym, tf))


def _load_candles(sym, tf):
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
    return {"id": sym["id"], "tf": tf, "source": "yahoo", "ticker": sym["yahoo"], "currency": r["meta"].get("currency"),
            "tz": r["meta"].get("exchangeTimezoneName"), "fetched": int(time.time()), "bars": bars}


def fetch_daily(sym, days=730):
    """Daily candles of the last `days` days (not a chart timeframe; for agents + drawing recipes).
    -> {"id", "tz", "offset", "bars": [{time (UTC, market open), date (exchange day), open, high, low, close, volume}]}"""
    return _dailies.get((sym["id"], int(days)), DAILY_TTL, lambda: _load_daily(sym, days))


def _load_daily(sym, days):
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
    return {"id": sym["id"], "tz": r["meta"].get("exchangeTimezoneName"), "offset": off,
            "currency": r["meta"].get("currency"), "bars": bars}


# ---------------------------------------------------------------- quotes
def _tradegate(isin):
    d = _get_json(f"https://www.tradegate.de/refresh.php?isin={isin}", timeout=8)
    return {"last": _num(d["last"]), "chg": _num(d["delta"]), "src": "tradegate"}


BERLIN = zoneinfo.ZoneInfo("Europe/Berlin")


def _tradegate_time(meta, now=None):
    """(time of the price, is Tradegate open). Tradegate sends no trade time: during its hours (7:30-22:00 on a day
    Xetra trades) the price is from now; otherwise it is the last close at 22:00. Without this a closed market would
    keep drawing new candles on the 1m/1h chart."""
    now = now or time.time()
    t = datetime.datetime.fromtimestamp(now, BERLIN)
    day = lambda ts: datetime.datetime.fromtimestamp(ts, BERLIN).date()
    reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    trades = lambda d: d.weekday() < 5 and (d != t.date() or "start" not in reg or day(reg["start"]) == d)
    mins = t.hour * 60 + t.minute
    if trades(t.date()) and 450 <= mins < 1320:
        return int(now), True
    d = t.date() if trades(t.date()) and mins >= 1320 else t.date() - datetime.timedelta(days=1)
    while not trades(d):
        d -= datetime.timedelta(days=1)
    return int(datetime.datetime(d.year, d.month, d.day, 21, 59, 59, tzinfo=BERLIN).timestamp()), False


def fetch_quote(sym):
    """Quote fields:
    last     live price (pre/post-market price while in extended hours)
    reg      latest regular-session price (used for 1W/1M candles)
    session  'pre' | 'post' | None
    chg      regular-session day change (%), TradingView-style:
               pre-market -> yesterday's session change, regular -> today's live change,
               post-market -> today's final change
    ext_chg  extended-hours move vs the regular close it follows (%); None in regular hours
    open     is this market trading right now (regular or pre/post)
    delay    minutes the source runs behind while the regular market is open (VIX ~15, WTI ~10), else 0
    cur      currency of the price
    """
    r = _yahoo_chart(sym["yahoo"], "1m", "1d", prepost=True)
    m = r["meta"]
    reg = m.get("regularMarketPrice")
    prev = m.get("chartPreviousClose") or m.get("previousClose")
    quote = {"id": sym["id"], "last": reg, "reg": reg, "session": None,
             "chg": (reg / prev - 1) * 100 if prev else None,
             "ext": None, "ext_chg": None, "src": "yahoo", "time": m.get("regularMarketTime"),
             "cur": m.get("currency")}
    now, per = time.time(), m.get("currentTradingPeriod") or {}
    inside = lambda n: n in per and per[n]["start"] <= now < per[n]["end"]
    quote["open"] = inside("regular") or bool(m.get("hasPrePostMarketData")) and (inside("pre") or inside("post"))
    late = now - max(quote["time"] or 0, per["regular"]["start"]) if inside("regular") else 0
    quote["delay"] = round(late / 60) if late > 300 else 0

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
            quote["time"], quote["open"] = _tradegate_time(m)
            quote["delay"] = 0
        except Exception as e:  # keep the Yahoo quote if Tradegate fails
            quote["live_error"] = str(e)
    return quote


_quotes = {}                                            # id -> (fetched at, quote) as last served
COLD_AGE = 60                                           # seconds, for symbols of lists that are not on screen
_quote_lock = threading.Lock()
_good = {}                                              # id -> last quote that worked
_backoff = {"until": 0.0}                               # after a Yahoo 429 ("too many requests")
BACKOFF_S = 300                                         # fast lane pauses 5 min, the list polls once a minute


def _note_429(e):
    if getattr(e, "code", None) == 429 and time.time() > _backoff["until"]:
        _backoff["until"] = time.time() + BACKOFF_S
        print(f"[quotes] Yahoo 429: slowing down for {BACKOFF_S // 60} min", flush=True)


def fetch_all_quotes(hot=None, max_age=10):
    """Quotes of every watched symbol. `hot` = symbol ids of the list on screen: these are at most `max_age` s old, all others
    COLD_AGE (several lists must not multiply the load on Yahoo); None = all of them fresh. A symbol whose source fails keeps
    its last good quote plus `error`, so the page can show the old price AND say that it is old."""
    with _quote_lock:
        now = time.time()
        if now < _backoff["until"]:
            max_age = max(max_age, 60)

        def load(s):
            try:
                q = _good[s["id"]] = fetch_quote(s)
            except Exception as e:
                _note_429(e)
                q = {**_good.get(s["id"], {"id": s["id"]}), "error": str(e)}
            _quotes[s["id"]] = (now, q)

        syms = load_symbols()
        age = lambda s: max_age if hot is None or s["id"] in hot else max(max_age, COLD_AGE)
        due = [s for s in syms if now - _quotes.get(s["id"], (0, None))[0] >= age(s) - 0.5]
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(load, due))
        return [_quotes[s["id"]][1] for s in syms]


# ---------- fast lane (UI-006): the symbol on the chart, every 1 s (the watchlist stays on the 10 s cache above)
FAST_TTL = 1.0          # shared per symbol: several tabs / users on one symbol still cost 1 request per second
_fast = {}              # id -> {"t": fetched_at, "q": quote}
_fast_lock = threading.Lock()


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
            _note_429(e)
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


def _sec_get(url):
    req = urllib.request.Request(url, headers={**SEC_UA, "Accept-Encoding": "gzip"})   # filings list: 150 KB -> 25 KB
    with urllib.request.urlopen(req, timeout=15) as r:
        raw = r.read()
        return gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw


def _sec_json(url):
    return json.loads(_sec_get(url))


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


def _rows(page):
    """Table rows of an HTML page as lists of non-empty cell texts."""
    for tr in re.findall(r"(?is)<tr\b.*?</tr>", page):
        cells = [" ".join(html.unescape(re.sub(r"(?s)<[^>]+>", " ", c)).split()) for c in re.findall(r"(?is)<t[dh]\b.*?</t[dh]>", tr)]
        if cells := [c for c in cells if c]:
            yield cells


def _eps_row(page):
    """Numbers of the first GAAP "diluted earnings per share" row of a press release, left to right ([] = none)."""
    head = ""
    for c in _rows(page):
        label = c[0].lower()
        if "non-gaap" in label or "adjusted" in label:
            head = ""
            continue
        if "per share" in label or "per common share" in label:
            head = label
        if "diluted" in label and head and "shares" not in label:
            nums = re.findall(r"(\(|-)?\s*\$?\s*(\d{1,4}\.\d{2,4})(?!\s*%|\d)", " ".join(c[1:]))
            if nums:
                return [-float(v) if neg else float(v) for neg, v in nums]
    return []


def _pick_eps(vals, year_ago, prev):
    """Which number of the row is the new quarter? Companies print it first, except those that start with last year
    (Amazon). Last year's quarter (or the previous one) must be next to it as the SEC has it, else None:
    a P/E that is wrong is worse than one that is late (also catches stock splits)."""
    near = lambda i, ref, tol: i < len(vals) and abs(vals[i] - ref) <= max(tol, abs(ref) * 0.02)
    if len(vals) < 2:
        return None
    if any(near(i, year_ago, 0.021) for i in range(1, 5)):    # 2 cents / 2%: a 4th quarter is computed (year - 9 months)
        return vals[0]
    if near(0, year_ago, 0.011):
        return vals[1]
    return vals[0] if near(1, prev, 0.011) else None


_release_cache = {}        # accession -> numbers of the EPS row


def _release_eps(cik, rel, year_ago, prev):
    """(diluted EPS of the new quarter or None, link) from the press release attached to the 8-K `rel`."""
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{rel['acc'].replace('-', '')}/"
    if rel["acc"] not in _release_cache:
        names = [x["name"] for x in _sec_json(base + "index.json")["directory"]["item"]]
        docs = [n for n in names if re.search(r"\.html?$", n, re.I) and n != rel.get("doc") and "index" not in n and not re.match(r"R\d+\.htm", n)]
        docs.sort(key=lambda n: (not re.search(r"99[-_.]?0?1", n), n))       # exhibit 99.1 = the press release
        found = [], base
        for n in docs[:4]:
            if vals := _eps_row(_sec_get(base + n).decode("utf-8", "replace")):
                found = vals, base + n
                break
        _release_cache[rel["acc"]] = found
    vals, url = _release_cache[rel["acc"]]
    return _pick_eps(vals, year_ago, prev), url


def _newer_release(quarters, er):
    """The newest earnings release when it is about a later quarter than `quarters` (the SEC report is not in yet)."""
    rel = ((er or {}).get("sec") or {}).get("release")
    return rel if rel and quarters and _days(quarters[-1]["end"], rel["date"]) > 70 else None


def _eps_due(res, age, er):
    if age > EPS_MAX_AGE:
        return True
    sec, q, today = (er or {}).get("sec") or {}, res.get("quarters") or [], datetime.date.today().isoformat()
    rel, rep = sec.get("release"), sec.get("report")
    if rel and rel["acc"] != res.get("seen"):
        return True                                       # a new earnings release
    if rep and q and _days(q[-1]["end"], rep["end"]) > 10 and _days(rep["filed"], today) <= 3:
        return age > 240                                  # report filed, its numbers show up at the SEC any minute
    if q and q[-1].get("from") and rep and _days(q[-1]["end"], rep["end"]) > -10:
        return age > 240                                  # same, while we show the press release
    return bool(res.get("pending")) and age > 900 and _days(res["pending"], today) <= 2


def fetch_eps(sym):
    """Trailing-12-month diluted EPS = sum of the last 4 reported quarters.
    Returns {eps, quarters, entity, concept, source, pending, release} or {eps: None, reason}.
    release = {date, url}: the last quarter comes from the company's press release, the SEC report is not filed yet.
    pending = date of a release whose EPS could not be read safely: the P/E still stands on the quarter before."""
    hit, er = _eps_cache.get(sym["id"]), _load_earnings().get(sym["id"])
    if hit and not _eps_due(hit[1], time.time() - hit[0], er):
        return hit[1]
    try:
        res = _load_eps(sym, er)
    except Exception as e:
        if not hit:
            raise
        print(f"[eps] {sym['id']}: {e}, keeping the last value", flush=True)
        _eps_cache[sym["id"]] = (time.time() - EPS_MAX_AGE + 300, hit[1])        # asked again in 5 min
        return hit[1]
    if hit and any(hit[1].get(k) != res.get(k) for k in ("eps", "release", "pending")):
        _changed(sym["id"])
    _eps_cache[sym["id"]] = (time.time(), res)
    return res


def _load_eps(sym, er):
    res = {"id": sym["id"], "eps": None, "source": "SEC EDGAR", "pending": None, "release": None,
           "seen": (((er or {}).get("sec") or {}).get("release") or {}).get("acc")}
    cik, reason = _us_company(sym)
    if not cik:
        return {**res, "reason": "no P/E: " + reason}
    for concept in ("EarningsPerShareDiluted", "EarningsPerShareBasic"):
        try:
            d = _sec_json(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/{concept}.json")
        except urllib.error.HTTPError as e:
            if e.code != 404:                            # SEC problem, not "no data": don't cache "no P/E" for 12 h
                raise
            continue
        q = _quarterly_eps(d.get("units", {}).get("USD/shares", []))
        ends = sorted(q)[-4:]
        if len(ends) == 4 and _days(ends[0], ends[-1]) <= 300:   # 4 consecutive quarters
            quarters = [{"end": e, "eps": q[e]} for e in ends]
            if rel := _newer_release(quarters, er):
                eps = url = None
                try:
                    eps, url = _release_eps(cik, rel, quarters[0]["eps"], quarters[-1]["eps"])
                except Exception as e:
                    print(f"[eps] {sym['id']}: press release not read: {e}", flush=True)
                if eps is None:
                    res["pending"] = rel["date"]
                else:                                    # quarter end = last year's, one year later
                    y = datetime.date.fromisoformat(ends[0]) + datetime.timedelta(days=365)
                    quarters = quarters[1:] + [{"end": y.isoformat(), "eps": eps, "from": "press release"}]
                    res["release"] = {"date": rel["date"], "url": url}
            return {**res, "eps": round(sum(x["eps"] for x in quarters), 4), "entity": d.get("entityName"),
                    "concept": concept, "quarters": quarters}
    return {**res, "reason": "no P/E: no company earnings at the SEC (fund/ETF, or a foreign filer)"}


# ---------- earnings calendar (FEATURE-010/011): saved in data/earnings.json, refreshed by the server scheduler
#   dates:   SEC 8-K item 2.02 = the official earnings releases; one per quarterly report (10-Q / 10-K)
#   results: TradingView's public symbol data: EPS + revenue, actual and expected, ~6 years, and the next date
EARNINGS = os.path.join(DATA, "earnings.json")
MIN, HOUR = 60, 3600
HISTORY_DAYS = 6.5 * 365
_earn_lock = threading.Lock()
_tv_down = {"until": 0.0}
_earn_rev = {}             # id -> time of the last change of its earnings or EPS (the open chart reloads them)


def _changed(sid):
    _earn_rev[sid] = round(time.time(), 3)


def earnings_rev(sid):
    return _earn_rev.get(sid, 0)


def _tradingview(sym, known=None):
    """(tv symbol, {field: value}). `known` = the exchange:ticker that worked last time."""
    if time.time() < _tv_down["until"]:
        raise OSError("TradingView did not answer, paused")
    fields = ("earnings_fq_h,revenues_fq_h,earnings_release_date,earnings_release_next_date,earnings_release_next_time,"
              "earnings_per_share_forecast_next_fq,revenue_forecast_next_fq,fundamental_currency_code")
    first = "NYSE" if "NYSE" in (sym.get("exchange") or "") else "NASDAQ"
    names = [known] if known else [f"{x}:{sym['yahoo']}" for x in sorted(("NASDAQ", "NYSE", "AMEX"), key=lambda x: x != first)]
    try:
        for name in names:
            d = _get_json(f"https://scanner.tradingview.com/symbol?symbol={urllib.parse.quote(name)}&fields={fields}&no_404=true", timeout=8)
            if d:
                return name, d
    except (OSError, http.client.HTTPException, ValueError):
        _tv_down["until"] = time.time() + 15 * MIN
        print("[earnings] TradingView does not answer: paused 15 min, saved results are kept", flush=True)
        raise
    return None, {}


def _utc_day(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).date().isoformat()


def shown(kind, v):
    """The value as the page shows it. Equal on screen = as expected, not a beat or miss by a rounding error."""
    return float(f"{v:.4g}") if kind == "rev" else round(v, 2 if abs(v) >= 0.1 else 3)


def _judge(e):
    """Adds surprise %, eps_result / rev_result (beat | miss | in line) and verdict to one past release:
    beat = nothing missed, miss = nothing beaten, mixed = one of each. No verdict unless both are known."""
    for kind, act, exp, sur in (("eps", "eps", "forecast", "surprise"), ("rev", "rev", "rev_forecast", "rev_surprise")):
        a, f = e.get(act), e.get(exp)
        if a is None or f is None:
            e[kind + "_result"] = None
            continue
        x, y = shown(kind, a), shown(kind, f)
        e[kind + "_result"] = "beat" if x > y else "miss" if x < y else "in line"
        e[sur] = round((a / f - 1) * 100, 1) if f > 0 else None     # a % of an expected loss says nothing
    r = {e["eps_result"], e["rev_result"]}
    e["verdict"] = None if None in r else "mixed" if r in ({"beat", "miss"}, {"in line"}) else "beat" if "beat" in r else "miss"
    return e


def _sec_filings(cik, older=False):
    """(releases [{date, acc, doc}], reports [{end, filed}]) oldest first. older = also the archive files of the last years."""
    d = _sec_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")["filings"]
    parts = [d["recent"]]
    if older:
        since = (datetime.date.today() - datetime.timedelta(days=HISTORY_DAYS)).isoformat()
        parts += [_sec_json("https://data.sec.gov/submissions/" + f["name"]) for f in d.get("files", []) if f["filingTo"] >= since]
    releases, reports = {}, {}
    for r in parts:
        for i, form in enumerate(r["form"]):
            if form == "8-K" and "2.02" in (r["items"][i] or ""):
                releases.setdefault(r["filingDate"][i], {"date": r["filingDate"][i], "acc": r["accessionNumber"][i], "doc": r["primaryDocument"][i]})
            elif form in ("10-Q", "10-K") and r["reportDate"][i]:
                reports[r["reportDate"][i]] = {"end": r["reportDate"][i], "filed": r["filingDate"][i]}
    return [releases[k] for k in sorted(releases)], [reports[k] for k in sorted(reports)]


def _quarter_releases(releases, reports):
    """One entry per quarter, oldest first: the date its results came out (None = no 8-K for it). A quarter can have an
    early warning before the results, so the last release up to the report counts. Released but not yet filed = last."""
    out = []
    for p in reports:
        c = [r["date"] for r in releases if p["end"] < r["date"] <= p["filed"]]
        out.append(c[-1] if c else None)
    if releases and (not reports or (releases[-1]["date"] > reports[-1]["filed"] and _days(reports[-1]["end"], releases[-1]["date"]) > 70)):
        out.append(releases[-1]["date"])
    return out


def _results(tv, dates):
    """{release date: {quarter, eps, forecast, rev, rev_forecast}}: TradingView's quarters, newest first, laid on the
    release dates; the anchor is the release date both sources know."""
    rev = {x["FiscalPeriod"]: x for x in tv.get("revenues_fq_h") or []}
    done = [x for x in tv.get("earnings_fq_h") or [] if x.get("IsReported") and x.get("Actual") is not None]
    if not done or not tv.get("earnings_release_date"):
        return {}
    last = _utc_day(tv["earnings_release_date"])
    at = next((i for i in range(len(dates) - 1, -1, -1) if dates[i] and abs(_days(dates[i], last)) <= 4), None)
    out = {}
    for k, x in enumerate(reversed(done)):
        if at is None or at - k < 0:
            break
        if not dates[at - k]:
            continue
        y, m = rev.get(x["FiscalPeriod"]) or {}, re.fullmatch(r"(\d{4})-(Q\d)", x["FiscalPeriod"])
        out[dates[at - k]] = {"quarter": f"{m[2]} {m[1]}" if m else x["FiscalPeriod"], "eps": x["Actual"], "forecast": x.get("Estimate"),
                              "rev": y.get("Actual") if y.get("IsReported") else None, "rev_forecast": y.get("Estimate")}
    return out


def _next_date(tv, past, today=None):
    today = today or datetime.date.today().isoformat()
    ts = tv.get("earnings_release_next_date")
    if not ts or _utc_day(ts) < today:
        return _estimate_next(past, datetime.date.fromisoformat(today))
    t = tv.get("earnings_release_next_time")              # the time of day is known only once the company announced it
    return {"date": _utc_day(ts), "estimated": not t, "when": {1: "after close", -1: "before open"}.get(t),
            "forecast": tv.get("earnings_per_share_forecast_next_fq"), "rev_forecast": tv.get("revenue_forecast_next_fq")}


def _estimate_next(past, today=None):
    """Next release from last year's date (+52 weeks, same weekday) when nobody has one."""
    today = today or datetime.date.today()
    c = [datetime.date.fromisoformat(p["date"]) + datetime.timedelta(days=364) for p in past]
    c = [d for d in c if d >= today]
    return {"date": min(c).isoformat(), "estimated": True, "basis": "last year's date", "when": None,
            "forecast": None, "rev_forecast": None} if c else None


def _load_earnings():
    try:
        with open(EARNINGS) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _sec_open(now=None):
    """The SEC publishes filings Mon-Fri 6:00-22:00 New York time."""
    t = datetime.datetime.fromtimestamp(now or time.time(), zoneinfo.ZoneInfo("America/New_York"))
    return t.weekday() < 5 and 6 <= t.hour < 22


def _check_every(hit, now=None):
    """Seconds between two looks at the SEC for this company: 5 min when results can come out any moment, else hours."""
    now = now or time.time()
    if "sec" not in hit:                                  # no US company (or saved by an older version: look now)
        return 24 * HOUR if hit.get("reason") else 0
    today = _utc_day(now)
    rel, rep = hit["sec"].get("release"), hit["sec"].get("report")
    if rel and hit["past"][-1].get("verdict") is None and _days(rel["date"], today) <= 2:
        return 15 * MIN                                   # just reported: beat / miss still missing
    if rel and rep and rel["date"] > rep["filed"] and _days(rep["end"], rel["date"]) > 70:
        return 30 * MIN                                   # reported, waiting for the official SEC report
    nxt = (hit.get("next") or {}).get("date")
    if nxt and abs(_days(nxt, today)) <= 10 and (not rel or _days(rel["date"], today) > 45):   # dates are often estimates
        return 5 * MIN if _sec_open(now) else HOUR
    return 6 * HOUR


def _earnings_stale(hit):
    return not hit or time.time() - hit["fetched"] > _check_every(hit) - 20      # 20 s: the 5-min scheduler must not skip a turn


_refreshing = set()


def get_earnings(sym):
    """For the page and agents: what is saved, at once. A due refresh runs in the background (`refreshing`: true);
    when it changes something, `earnings_rev` moves and the open chart reloads."""
    rev, hit = earnings_rev(sym["id"]), _load_earnings().get(sym["id"])      # rev first: a change in between is seen next time
    if not _earnings_stale(hit):
        return {**hit, "rev": rev}
    sid = sym["id"]
    with _earn_lock:
        start = sid not in _refreshing
        _refreshing.add(sid)

    def run():
        try:
            fetch_earnings(sym)
        except Exception as e:
            print(f"[earnings] {sid}: {e}", flush=True)
        finally:
            with _earn_lock:
                _refreshing.discard(sid)
    if start:
        threading.Thread(target=run, daemon=True).start()
    return {**(hit or {"id": sid, "past": [], "next": None}), "refreshing": True, "rev": rev}


def fetch_earnings(sym, force=False):
    """Refresh when due (blocking: scheduler / background thread). A failing source never erases saved results."""
    hit = _load_earnings().get(sym["id"])
    if not force and not _earnings_stale(hit):
        return hit
    hit = hit or {}
    res = {"id": sym["id"], "fetched": time.time(), "past": [], "next": None}
    cik, reason = _us_company(sym)
    if not cik:
        res["reason"] = reason
    else:
        releases, reports = _sec_filings(cik, older="sec" not in hit)
        res["sec"] = {"release": releases[-1] if releases else None, "report": reports[-1] if reports else None}
        past = {p["date"]: dict(p) for p in hit.get("past", [])}         # keep every result we ever had
        for r in releases:
            past.setdefault(r["date"], {"date": r["date"]})
        res.update(tv=hit.get("tv"), tv_time=hit.get("tv_time", 0), next=hit.get("next"), currency=hit.get("currency"))
        newest = past[max(past)] if past else {}
        if time.time() - res["tv_time"] > 20 * HOUR or (newest.get("verdict") is None and _days(newest.get("date", "2000-01-01"), _utc_day(time.time())) <= 14):
            try:
                res["tv"], tv = _tradingview(sym, res["tv"])
                res.update(tv_time=time.time(), currency=tv.get("fundamental_currency_code"))
                for day, x in _results(tv, _quarter_releases(releases, reports)).items():
                    past[day] = {"date": day, **x}
                res["next"] = _next_date(tv, past.values())
            except Exception as e:
                print(f"[earnings] {sym['id']}: no results from TradingView ({e})", flush=True)
        if past and (not res["next"] or res["next"]["date"] < datetime.date.today().isoformat()):
            res["next"] = _estimate_next(past.values()) or res["next"]
        res["past"] = [_judge(past[k]) for k in sorted(past)]
    with _earn_lock:                                      # read-modify-write of the shared file
        allc = _load_earnings()
        allc[sym["id"]] = res
        os.makedirs(DATA, exist_ok=True)
        with open(EARNINGS + ".tmp", "w") as f:
            json.dump(allc, f, indent=1)
        os.replace(EARNINGS + ".tmp", EARNINGS)
    if any(hit.get(k) != res.get(k) for k in ("past", "next", "sec")):
        _changed(sym["id"])
    if (hit.get("sec") or {}).get("release") and hit["sec"]["release"] != res["sec"]["release"]:
        print(f"[earnings] {sym['id']}: new release {res['sec']['release']['date']}", flush=True)
    return res


def refresh_all(log=print):
    """One scheduler pass (every 5 min): earnings + EPS for every watched symbol. What is not due costs nothing."""
    for s in load_symbols():
        try:
            before = _earn_rev.get(s["id"])
            fetch_earnings(s)
            p = fetch_eps(s)
            if p.get("pending") and _earn_rev.get(s["id"]) != before:
                log(f"[schedule] {s['id']}: reported {p['pending']}, EPS not readable yet (P/E still on {p['quarters'][-1]['end']})")
        except Exception as ex:
            log(f"[schedule] {s['id']}: {ex}")
        time.sleep(0.3)                                   # gentle on the SEC (max 10 req/s)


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
