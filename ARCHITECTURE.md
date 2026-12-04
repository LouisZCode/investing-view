# ARCHITECTURE — Investing View

> Read this first in any new session. Status/backlog: `todo_list.md`. Discoveries & decisions: `LEARNINGS.md`.
> Last updated: 2026-12-04.

## 1. What it is

A personal, minimal TradingView-style chart viewer that runs on your own machine:
watchlist + candlestick chart + moving averages + extended hours, fed by **free** data,
with **no account limits**. One Python process, one HTML page, no build step, no dependencies.

```
python3 server.py   →   http://localhost:8765
```

## 2. Big picture

```mermaid
flowchart LR
    subgraph Browser["Browser: static/index.html"]
        UI["Watchlist + Chart UI"]
        LWC["Lightweight Charts v5.3.0<br/>(vendored, Apache 2.0)"]
        LCD["lightweight-charts-drawing v0.11.2<br/>(vendored, MIT)"]
    end
    subgraph Server["server.py (Python stdlib, :8765)"]
        API["HTTP handler<br/>/api/*  +  static files"]
        POOL["pool.py<br/>fetch + normalize"]
    end
    subgraph Local["Local files (gitignored)"]
        WL["watchlist.json"]
        ST["settings.json"]
        DR["drawings/&lt;id&gt;.json"]
        DATA["data/*.json"]
    end
    subgraph Ext["Free data sources (unofficial)"]
        Y["Yahoo Finance<br/>chart API"]
        TG["Tradegate<br/>refresh.php"]
        SEC["SEC EDGAR<br/>companyconcept (EPS)<br/>submissions (8-K dates)"]
        NQ["Nasdaq api<br/>next date + results"]
    end

    UI -- "GET /api/symbols, /api/candles, /api/quotes" --> API
    UI -- "GET/POST /api/settings, /api/drawings" --> API
    API --> POOL
    POOL -- "candles + quotes + pre/post" --> Y
    POOL -- "real-time last price (ISIN)" --> TG
    POOL -- "diluted EPS, quarterly; earnings dates" --> SEC
    POOL -- "next earnings date, last 4 results" --> NQ
    SCHED["scheduler thread<br/>(hourly, in server.py)"] --> POOL
    POOL --> WL
    POOL -- "writes (not read yet)" --> DATA
    API --> ST
    API --> DR
    UI --> LWC
    LCD --> LWC
```

**Why a server at all?** Browsers block direct calls to Yahoo/Tradegate (CORS). `server.py` is a thin local proxy that also serves the page.

## 3. Files

| File | Tracked in git | Role |
|---|---|---|
| `server.py` | ✅ | HTTP server: static files + `/api/*` routes. Reads/writes `settings.json` (atomic write-then-rename). |
| `pool.py` | ✅ | All data logic: Yahoo + Tradegate fetchers, bar normalization, session tagging, quote math. `python3 pool.py` = CLI smoke test. |
| `static/index.html` | ✅ | The whole frontend (HTML + CSS + JS in one file). |
| `static/vendor/lightweight-charts-5.3.0.js` | ✅ | Chart engine, vendored (no CDN at runtime). |
| `static/vendor/lightweight-charts-drawing-0.11.2.js` (+ `LICENSE-…txt`) | ✅ | Drawing engine (86 TradingView-style tools), UMD build → global `LightweightChartsDrawing`. |
| `docs/vendor/lightweight-charts-drawing/` | ✅ | The plugin's own guide for agents (SKILL.md, API, drawing model, tool list, CHANGELOG), matching v0.11.2. Read before drawing work. |
| `watchlist.example.json` | ✅ | Starter watchlist (5 generic symbols). Copied to `watchlist.json` on first run. |
| `watchlist.json` | ❌ personal | **Your** symbols + their data sources. |
| `settings.json` | ❌ personal | **Your** chart look (candle colors, MA color/thickness/on-off). Auto-saved by the UI. |
| `drawings/` | ❌ personal | **Your** drawings, one `<id>.json` per symbol (shared by all timeframes). Auto-saved. |
| `data/` | ❌ cache | Last fetched candles per `<id>_<tf>.json`. Currently write-only (see `todo_list.md` PERF-001). |
| `README.md` | ✅ | User-facing: how to run, watchlist format. |
| `ARCHITECTURE.md` / `todo_list.md` / `LEARNINGS.md` | ✅ | Project memory: how it works / what's next / what we learned. |

## 4. HTTP API (`server.py`)

| Method | Path | Returns | Notes |
|---|---|---|---|
| GET | `/` , `/vendor/*` | static files from `static/` | |
| GET | `/api/symbols` | watchlist array | creates `watchlist.json` from the example if missing |
| GET | `/api/candles?id=<id>&tf=<1m\|1h\|1W\|1M>` | `{id, tf, source, ticker, tz, fetched, bars[]}` | always a fresh Yahoo fetch; also written to `data/` |
| GET | `/api/quotes` | array of quotes, one per watchlist symbol | 8 parallel fetches, **cached 10 s** server-side |
| GET | `/api/settings` | `settings.json` content or `{}` | |
| GET | `/api/fundamentals?id=<id>` | `{eps, quarters[{end, eps}], entity, concept, source, pending}` or `{eps: null, reason}` | trailing-12-month diluted EPS from SEC EDGAR, cached 12 h in memory (6 h while `pending`) |
| GET | `/api/earnings?id=<id>` | `{past[{date, eps?, forecast?, surprise?, quarter?}], next{date, estimated, when, forecast, quarter} \| null, fetched}` | from `data/earnings.json`, refetched when due |
| POST | `/api/settings` | `{ok:true}` | body = full settings object; must be a JSON object |
| GET | `/api/drawings?id=<id>` | array of drawings or `[]` | id must be in the watchlist (blocks `../` paths) |
| POST | `/api/drawings?id=<id>` | `{ok:true}` | body = full array for that symbol (atomic write) |

## 5. Data model

### Watchlist entry (`watchlist.json`)
```json
{"id": "EXS1", "name": "iShares Core DAX UCITS (Xetra)", "group": "de-etf",
 "yahoo": "EXS1.DE", "decimals": 2, "live": {"source": "tradegate", "isin": "DE0005933931"}}
```
`yahoo` = ticker for candles + quotes. `live` (optional) = real-time price override.

### Bar (from `/api/candles`)
```json
{"time": 1796396400, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 0, "s": "pre"}
```
- `time` = UTC seconds, bar **start**. The frontend adds `TZ_SHIFT` so the axis shows local time.
- `s` = `"pre"` / `"post"` only on 1m/1h extended-hours bars (absent = regular session).

### Quote (from `/api/quotes`)
| Field | Meaning |
|---|---|
| `last` | live price; during pre/post = the extended-hours price |
| `reg` | latest regular-session price (used for 1W/1M candles) |
| `session` | `"pre"` / `"post"` / `null` |
| `chg` | regular-session day change % (TradingView semantics, see §7) |
| `ext`, `ext_chg` | extended-hours price / % vs the regular close; `null` during regular hours |
| `src` | `"yahoo"` or `"tradegate"` |
| `time` | UTC seconds of `last` |

### Settings (`settings.json`)
```json
{"candles": {"up": "#ef5350", "down": "#26a69a"},
 "mas": {"sma50": {"on": true, "color": "#42a5f5", "width": 2}, "sma200": {...}, "ema20": {...}, "ema50": {...}}}
```
Defaults live in `index.html` (`DEFAULTS`); the file only overrides. Missing keys fall back to defaults.

### Drawings (`drawings/<id>.json`)
The plugin's own `Drawing` format (see `docs/vendor/lightweight-charts-drawing/references/drawing-model.md`), e.g.
```json
[{"id": "dw_mx94iz7n_4935d", "kind": "trend-line",
  "points": [{"time": 1796067000, "price": 146.4}, {"time": 1796331600, "price": 150.48}],
  "style": {"color": "#2962ff", "width": 1, "lineStyle": "solid"}}]
```
Point times are stored in **UTC**; the frontend adds/subtracts `TZ_SHIFT` on load/save (the chart runs on local-shifted times). Loaded through `importJSON` (validates + migrates old formats).

## 6. Backend flow (`pool.py`)

### Timeframes
| UI | Yahoo interval | Range | Pre/post bars |
|---|---|---|---|
| 1m | `1m` | `7d` (Yahoo max) | ✅ |
| 1h | `60m` | 729 days back (Yahoo max 730) | ✅ |
| 1W | `1wk` | `period1=0` (all) | ❌ |
| 1M | `1mo` | `period1=0` (all) | ❌ |

`range=max` is **never** used: Yahoo silently returns monthly bars for it.

### `fetch_candles(sym, tf)`
1. Yahoo chart call (`includePrePost=true` on 1m/1h).
2. Drop bars with null OHLC.
3. **Merge Yahoo's extra "live" bar** (stamped with the current time, duplicates the current period):
   - 1m/1h: real bars start on `ALIGN` boundaries (60 s / 1800 s). An off-boundary bar within one `STEP` of the previous bar is merged into it; otherwise snapped to the boundary.
   - 1W/1M: a gap shorter than `MIN_STEP` (6 d / 27 d) = duplicate → merged.
4. Tag each 1m/1h bar with session `s` via `_session_classifier(meta)` using `meta.tradingPeriods`.
5. Write `data/<id>_<tf>.json`, return.

### `fetch_eps(sym)` (P/E column)
1. Skip tickers with `.` `^` `=` `-` (Xetra, indices, futures, FX, crypto) → `reason`.
2. Ticker → CIK via `sec.gov/files/company_tickers.json` (cached 24 h).
3. `companyconcept/CIK…/us-gaap/EarningsPerShareDiluted` (fallback `…Basic`).
4. `_quarterly_eps`: ~90-day facts = quarters; Q4 = fiscal-year fact − 9-month YTD fact. Facts applied oldest filing first, so restated (split-adjusted) values win.
5. TTM EPS = sum of the last 4 quarters (must span ≤ 300 days). Negative = loss-making.
6. SEC requires a User-Agent with a real email: taken at runtime from the local `git config user.email` (never in the repo), or `IV_SEC_UA`.

### Earnings calendar + schedule (`fetch_earnings`, `refresh_all`, `server.scheduler`)
- `past`: SEC `submissions` → every 8-K with item **2.02** (earnings release) = date. Nasdaq `earnings-surprise` adds EPS / consensus / surprise % to the last 4 (matched to the SEC date ±3 days). Nasdaq EPS is **adjusted**; the P/E stays on SEC GAAP.
- `next`: Nasdaq `analyst/<sym>/earnings-date` text → date, `estimated` (Zacks algorithm, not confirmed), `when` (before open / after close), consensus forecast. `null` when Nasdaq has no date yet.
- Saved in `data/earnings.json` (cache, gitignored). Stale when older than 24 h, or hourly once `next.date` has passed (to pick up the result and the following date).
- `fetch_eps` adds `pending` = the latest earnings date when it is > 70 days after the latest SEC quarter end (company reported, 10-Q not filed yet) → EPS re-checked every 6 h instead of 12 h.
- `server.scheduler()`: daemon thread, first pass 10 s after start, then hourly: `refresh_all` = `fetch_earnings` + `fetch_eps` for every watchlist symbol (0.3 s apart). Cached calls cost nothing; the network is hit only when due. Logs `[schedule]` lines for pending 10-Qs. Runs only while the server runs (OPS-001).

### `fetch_quote(sym)` (per symbol, every ≤10 s via `fetch_all_quotes`)
1. Yahoo `1m`, `range=1d`, `includePrePost=true`.
2. `reg = regularMarketPrice`, `chg = reg / chartPreviousClose − 1`.
3. If the latest 1m bar is in a pre/post span → `last = ext = that close`, `session`, `ext_chg = ext / reg − 1`.
4. If `live.source == "tradegate"` → override `last`, `chg`, `reg` with Tradegate's real-time values.

## 7. Frontend flow (`static/index.html`)

```
startup:  GET /api/settings → mergeSettings → applySettings
          GET /api/symbols  → renderWatchlist
          select(lastSymbol, lastTf)                      (remembered in localStorage)
loops:    every 10 s  pollQuotes → renderWatchlist + applyLive
          every 60 s  loadCandles(false)  (1m/1h only: re-sync with Yahoo, keeps the view)
```

**Layout:** `#chart` = flex row: `#cv` (the Lightweight Charts canvas) + `#pe` (58 px P/E column, right of the price axis). Legend and settings panel are absolute overlays inside `#chart`; the earnings layer `#elayer` is an overlay inside `#cv`.

**Chart layers** (bottom → top): session shading primitive → candles → volume histogram (own scale, bottom 18%) → 4 MA line series → drawings primitive (on the candle series). Legend (HTML overlay, top-left) and settings panel (HTML overlay).

**Key functions**
| Function | Does |
|---|---|
| `select(id, tf)` | switch symbol/timeframe, set price precision, `loadCandles(true)` |
| `loadCandles(fit)` | fetch bars → `bars` (global) → shading, candles, volume, `setMAs()`, `applyLive()` |
| `applyLive()` | push the latest quote into the chart: update the last bar or start a new one (1m/1h use `q.last` incl. ext; 1W/1M use `q.reg`). A session change on 1h starts a bar on the half hour. Then `updateLastMA()`. |
| `setMAs()` / `maAt()` / `updateLastMA()` | SMA = rolling sum; EMA = SMA seed + `k = 2/(p+1)`; the last point is recomputed on every live tick |
| `shading` (series primitive) | paints one solid band per run of pre/post bars (orange = pre, blue = post) |
| `renderWatchlist()` | Last (+ `pre`/`post` tag), Chg%, Ext; `RT` badge for Tradegate symbols |
| `openPanel(target)` | settings popover for `"candles"` or an MA id; every change → apply + `saveSettings()` (debounced 300 ms POST) |
| `chart.subscribeClick` | armed drawing tool or `hoveredObjectId` starting with `lwcd:` → it's a drawing click, close the panel; else `param.hoveredSeries` → candles or MA → `openPanel`; empty space → close |
| `drawings` (`DrawingManager`) | the drawing engine on the candle series (`bars` getter, magnet off). Mouse/keys built in: click to place an armed tool, drag anchors, Delete removes, Escape cancels. **No toolbar yet**; arm a tool from the console: `iv.drawings.setTool("trend-line")` |
| `loadEPS(id)` / `renderPE()` | P/E column: labels at round multiples (5x, 10x, 15x… or 1x steps when zoomed in) placed with `candles.priceToCoordinate(pe × eps)`; badge for the current price (candle color) and the crosshair (grey); "loss" / "n/a" + tooltip reason otherwise. Read-only: changes nothing on the chart. Repaints on rAF while visible + every 500 ms (rAF pauses in background tabs), only when the scale/price/crosshair changed |
| P/E header note | `Jul '26` = month of the last SEC quarter used; `⏳` + tooltip when `pending` |
| `loadEarnings(id)` / `setEarningsMarkers()` | maps each `past` date to a bar (intraday = first bar of that day, 1W/1M = the bar containing it) → `eByTime` (bar time → releases). `renderLegend` appends `E <date> · EPS a vs f est. (+s%)` when the crosshair is on that bar |
| `renderE()` (HTML layer `#elayer` over the chart) | orange **diamonds with "E"** on a strip 10 px above the date axis, x = `timeToCoordinate(bar)`; tooltip = result. The next date = dashed diamond, x by average bar spacing (`nextX`). Repaints only when the visible range / size changes |
| `renderNextHeader()` | next date as text after the company name ("E Jan 27 '27 (est.)") |
| `loadDrawings(id)` | on symbol change: clear, GET `/api/drawings`, shift to local time, `importJSON` |
| `drawings.on("change")` | debounced 400 ms POST per symbol; `pagehide` sends pending saves via `sendBeacon` |

**Watchlist semantics (TradingView-style)**
| Market phase | Last | Chg% | Ext |
|---|---|---|---|
| Pre-market | pre price + `pre` tag | yesterday's session change | pre move vs yesterday's close |
| Regular | live price | today's live change | empty |
| Post-market | post price + `post` tag | today's final change | post move vs today's close |

## 8. Data sources & freshness

| Market | Source | Freshness |
|---|---|---|
| US stocks/ETFs (incl. pre/post) | Yahoo | ≈ live (0–1 min) |
| EPS for the P/E column (US-listed companies) | SEC EDGAR | as filed: a quarter appears once its 10-Q/10-K is filed (weeks after the earnings call) |
| FX, crypto | Yahoo | ≈ live |
| German ETFs with `live` | Tradegate (price) + Yahoo `.DE` (candles) | price real-time; candles ~15 min delayed |
| `^VIX` | Yahoo | ~15 min delayed (no free real-time found) |
| `CL=F` (WTI) | Yahoo | ~10 min delayed |

All sources are **unofficial website endpoints**, personal use only, no API keys. They can change without notice → first place to look when something breaks.

## 9. How to extend

| Want to… | Touch |
|---|---|
| Add a data source | `pool.py`: new `_<source>()` fetcher + a `live.source` branch in `fetch_quote` |
| Add a timeframe | `pool.py` `TIMEFRAMES` (+ `ALIGN`/`STEP` or `MIN_STEP`) and `TFS` in `index.html` |
| Add an indicator | `index.html`: entry in `MAS` + `DEFAULTS.mas`; reuse `setMAs`/`applyMA` pattern |
| Add a user setting | `DEFAULTS` + `mergeSettings` + a row in `openPanel` → auto-saved |
| Add an API route | `server.py` `do_GET` / `do_POST` (use `read_json` / `write_json`) |
| Add drawing UI (toolbar, style panel) | `index.html`: call `drawings.setTool(kind)` / `drawings.update(...)`; tool kinds in `docs/vendor/lightweight-charts-drawing/references/tools.md` |

## 10. Operations

- Start: `python3 server.py` (port via `PORT=…`). Logs to stdout.
- Restart: `kill $(lsof -ti :8765)` then start again (`pkill -f` misses Homebrew Python, see LEARNINGS).
- Reset look: delete `settings.json`. Reset watchlist: delete `watchlist.json` (re-created from example).
- Smoke test data layer: `python3 pool.py`.
- Repo: https://github.com/LouisZCode/investing-view (public; personal files are gitignored).

## 11. Phase ledger (append-only)

| Date | Phase | Commit | What changed in the architecture |
|---|---|---|---|
| 2026-12-04 | MVP | `2ab2d9d` | `pool.py` (Yahoo + Tradegate) → `server.py` proxy → `index.html` with Lightweight Charts; watchlist + candles + volume; timeframes 1m/1h/1W/1M; Yahoo live-bar merging; extended hours (session tags, shading primitive, `pre`/`post` quotes); personal `watchlist.json` |
| 2026-12-04 | Moving averages | `fac381f` | 4 line series (SMA 50/200, EMA 20/50) computed in the browser; legend overlay; toggle buttons |
| 2026-12-04 | Settings | `6c2230f` | `/api/settings` GET/POST + local `settings.json`; click-to-edit panel via `hoveredSeries`; `DEFAULTS` + `mergeSettings` pattern |
| 2026-12-04 | Project memory | `194f831` | `AGENTS.md`, `ARCHITECTURE.md`, `todo_list.md`, regrouped `LEARNINGS.md`, `cm-candidates.md`; Manager + Context Masters with zero CMs |
| 2026-12-04 | Drawing engine | `8524008` | vendored `lightweight-charts-drawing` 0.11.2 (MIT); `DrawingManager` on the candles; `/api/drawings` + gitignored `drawings/<id>.json` (UTC times); click routing between drawings and the style panel; no toolbar yet |
| 2026-12-04 | P/E column (v1, trial) | `e3f5f72` | `pool.fetch_eps` (SEC EDGAR) → `/api/fundamentals`; `#pe` column beside the price axis showing price ÷ TTM EPS; chart moved into `#cv` |
| 2026-12-04 | Earnings markers + schedule | `9f05961` | `fetch_earnings` (SEC 8-K 2.02 + Nasdaq) → `data/earnings.json` + `/api/earnings`; hourly `scheduler` thread in `server.py`; `pending` 10-Q detection; "E" markers, legend result, next date; P/E quarter note |
| 2026-12-04 | Earnings diamonds at the date axis | (this commit) | series markers replaced by the `#elayer` HTML strip above the date axis (diamonds, tooltip per release) |
