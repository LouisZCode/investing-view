# ARCHITECTURE — Investing View

> Read this first in any new session. Status/backlog: `todo_list.md`. Discoveries & decisions: `LEARNINGS.md`.
> Last updated: 2026-12-22 (lists, trades and positions, MCP v3, quarterly results).

## 1. What it is

A personal, minimal TradingView-style chart viewer that runs on your own machine:
watchlist + candlestick chart + moving averages + extended hours + P/E + earnings, fed by **free** data,
with **no account limits**. Accounts (Luis + a few friends), each with their own lists, trades, look and drawings,
and their own **agents** that read the lists, record trades and draw through an MCP server (§11).
One Python process, one HTML page, one SQLite file, no build step, no dependencies.

```
python3 server.py   →   http://localhost:8790
```

### How it works in 2 minutes

| What you see | Where it comes from | Kept in |
|---|---|---|
| **Lists** (Portfolio ▾ + others) | you or your agent; each list has its own symbols, columns and chart elements (§7.1) | `lists`, `list_items` |
| **Prices + candles** | Yahoo / Tradegate through `pool.py`; chart symbol every 1 s, open list 10 s, other lists 60 s | memory only |
| **Trades, average, profit** | recorded trades + the broker's own numbers, computed by `portfolio.py` (FIFO) | `trades`, `positions` |
| **Zones, discount lines, pins** | your agent, following `docs/drawing-recipes.md` (`recipes.py`) | `drawings` (layer `agent`) |
| **Colors, thickness, Fit** | the settings panel; the same on every list | `settings` |

Rules behind it:
1. **A symbol's drawings and trades belong to the symbol**, not to a list. A list only decides what to *show*.
2. **Nothing you made is hard-deleted.** Removed = hidden, and every change is in `events` (who, when, what).
3. **You and your agent use the same functions** (`db.py`, `portfolio.py`, `pool.py`), so both see the same data. An open page picks up agent changes within about 2 s.
4. **No tool places orders.** Trades are only recorded.

**Quarterly results** (§6 Earnings): the SEC notice of a release is seen within ~5 min → the P/E moves on the press release at once ("PR") → TradingView adds beat / miss (diamond green / yellow / red) → the official SEC report replaces the press release number.

## 2. Big picture

```mermaid
flowchart LR
    subgraph Browser["Browser: static/index.html"]
        UI["Watchlist + Chart UI"]
        LWC["Lightweight Charts v5.3.0<br/>(vendored, Apache 2.0)"]
        LCD["lightweight-charts-drawing v0.11.2<br/>(vendored, MIT)"]
    end
    subgraph Server["server.py (Python stdlib, :8790)"]
        API["HTTP handler<br/>/api/*  +  static files"]
        POOL["pool.py<br/>fetch + normalize"]
        PF["portfolio.py<br/>positions, profit, columns"]
    end
    subgraph Local["Local, gitignored (data/)"]
        DB["iv.db (SQLite, db.py)<br/>users · sessions · api_keys · symbols<br/>lists · trades · positions · settings<br/>drawings · events (per user)"]
        DATA["earnings.json, backups/"]
    end
    CLI["manage.py<br/>user add / passwd / key add / import"] --> DB
    AGENT["Agent (pi, …)<br/>Bearer API key"] -- "POST /mcp" --> MCPT["mcp_tools.py (25 tools)<br/>recipes.py"]
    MCPT --> POOL
    MCPT --> PF
    MCPT --> DB
    subgraph Ext["Free data sources (unofficial)"]
        Y["Yahoo Finance<br/>chart API"]
        TG["Tradegate<br/>refresh.php"]
        SEC["SEC EDGAR<br/>companyconcept (EPS)<br/>submissions (8-K dates)"]
        TV["TradingView symbol data<br/>EPS + revenue vs expected,<br/>next date"]
    end

    UI -- "POST /api/login (cookie)" --> API
    UI -- "GET /api/lists, /api/candles, /api/quotes, /api/positions" --> API
    UI -- "GET/POST /api/settings, /api/drawings" --> API
    API --> POOL
    API --> PF
    PF --> POOL
    PF --> DB
    POOL -- "candles + quotes + pre/post" --> Y
    POOL -- "real-time last price (ISIN)" --> TG
    POOL -- "diluted EPS; releases (8-K) + press releases" --> SEC
    POOL -- "results, forecasts, next date" --> TV
    SCHED["scheduler thread<br/>(every 5 min, in server.py)"] --> POOL
    POOL -- "symbol catalog, watched symbols" --> DB
    POOL -- "earnings calendar" --> DATA
    API -- "auth + per-user data" --> DB
    UI --> LWC
    LCD --> LWC
```

**Why a server at all?** Browsers block direct calls to Yahoo/Tradegate (CORS). `server.py` is a thin local proxy that also serves the page.

**Accounts (since 2026-12-08).** Personal project for Luis + maybe a few friends, each with their own agents. Every user has their own lists, trades, settings and drawings in SQLite (`data/iv.db`). **Market data is shared**: one quote cache and one earnings/EPS cache for all users; the symbol catalog (`symbols` table) is shared too, so a symbol is fetched once no matter how many users watch it.

## 3. Files

| File | Tracked in git | Role |
|---|---|---|
| `server.py` | ✅ | HTTP server: static files + `/api/*` routes, login (cookie) / API-key auth, `POST /mcp` (agents), scheduler thread (every 5 min). |
| `mcp_tools.py` | ✅ | MCP server logic (JSON-RPC 2.0 by hand, stdlib): `initialize`, `tools/list`, `tools/call`, `ping`; 25 tools (§11.5), strict argument checks. Called in-process by `server.py`. |
| `portfolio.py` | ✅ | Positions and profit (FEATURE-008): FIFO over the recorded trades, broker snapshot + later trades, trade validation, 2-year range, `overview` (everything an agent needs about a symbol). |
| `tests/test_core.py` | ✅ | Offline tests (throwaway database, no network): `python3 -m unittest discover tests`. |
| `db.py` | ✅ | SQLite store (stdlib `sqlite3`): schema, scrypt passwords, sessions, API keys, catalog, per-user lists, trades, positions, settings, drawings, history, daily backup. |
| `ops/install_app.sh`, `ops/menubar/*.swift` | ✅ | macOS menu bar app (OPS-001): starts/stops the server, opens the chart; the build output lives only in `/Applications`, never in git. |
| `manage.py` | ✅ | Account CLI: `user add/passwd/list/del`, `key add`, `history`, `import` (old files → an account), `draw` (the drawing recipes from the terminal = local test of the MCP tools). |
| `recipes.py` | ✅ | The 4 drawing recipes as code (`risk_zones`, `discount_lines`, `average_line`, `trade_pin`, `clear`, `listing`): fetches daily candles (Yahoo `1d`) for the window, computes high/low/middle/prices/dates, builds the plugin JSON per `docs/drawing-recipes.md`, writes via `db.patch_agent_drawings`. Shared by `manage.py draw` and the MCP (MCP-001). |
| `static/login.html` | ✅ | Login form (eye button shows/hides the password) → `POST /api/login` → `/`. |
| `pool.py` | ✅ | All data logic: Yahoo + Tradegate fetchers, bar normalization, session tagging, quote math. `python3 pool.py` = CLI smoke test. |
| `static/index.html` | ✅ | The whole frontend (HTML + CSS + JS in one file). |
| `static/vendor/lightweight-charts-5.3.0.js` | ✅ | Chart engine, vendored (no CDN at runtime). |
| `static/vendor/lightweight-charts-drawing-0.11.2.js` (+ `LICENSE-…txt`) | ✅ | Drawing engine (86 TradingView-style tools), UMD build → global `LightweightChartsDrawing`. |
| `docs/drawing-recipes.md` | ✅ | **Guide for agents**: the agreed drawing recipes (pins, average line, risk zones, discount lines) with ids, colors, label positions, JSON. The MCP serves it; change recipes here first. |
| `docs/vendor/lightweight-charts-drawing/` | ✅ | The plugin's own guide for agents (SKILL.md, API, drawing model, tool list, CHANGELOG), matching v0.11.2. Read before drawing work. |
| `watchlist.example.json` | ✅ | Starter watchlist (5 generic symbols) for every new account. |
| `data/iv.db` (+ `-wal`, `-shm`) | ❌ personal | **The database**: accounts + every user's lists, trades, settings, drawings. Copied daily to `data/backups/`. |
| `watchlist.json` / `settings.json` / `drawings/` | ❌ personal | **Legacy** (before accounts). No longer read by the app; only `manage.py import` reads them. |
| `data/earnings.json`, `data/backups/` | ❌ cache / personal | Earnings calendar; daily database copies (last 14). Candles are cached in memory only (older `data/<id>_<tf>.json` files are unused). |
| `README.md` | ✅ | User-facing: how to run, watchlist format. |
| `ARCHITECTURE.md` / `todo_list.md` / `LEARNINGS.md` | ✅ | Project memory: how it works / what's next / what we learned. |

## 4. HTTP API (`server.py`)

**Auth:** every `/api/*` route except login/logout needs a logged-in user: browser = cookie `iv_session` (HttpOnly, SameSite=Lax, 30 days); agents = header `Authorization: Bearer iv_…` (API key from `manage.py key add`). No user → `401 {"error": "login required"}`; `/` without a session → `302 /login.html`. Data routes act on **that user's** rows.

| Method | Path | Returns | Notes |
|---|---|---|---|
| GET | `/` , `/vendor/*`, `/login.html` | static files from `static/` | `/` redirects to the login page without a session |
| POST | `/api/login` | `{ok:true}` + `Set-Cookie` | body `{username, password}`; wrong → 401 after a 1 s delay |
| POST | `/api/logout` | `{ok:true}`, cookie cleared | deletes the session row |
| GET | `/api/me` | `{username}` | |
| GET | `/api/lists` | `{lists: [{id, name, main, config: {cols, show}, symbols}], rev}` | everything the page needs about the user's lists |
| POST | `/api/lists/add` · `/update` · `/remove` · `/restore` | `{id}` / `{ok}` | bodies `{name, config?}` · `{list, name?, config?, place?}` · `{list}`; removed = hidden with symbols and look |
| GET | `/api/columns?list=` | `{id: {high, eps, next, estimated}}` | slow-moving data for the High / P/E / Earn columns |
| GET | `/api/symbols` | the main list (symbol definitions, in order) | not used by the page any more |
| GET | `/api/search?q=<text>` | `[{yahoo, name, type, exchange, id}]` | Yahoo search (keyless), chartable types only; `id` set = already on `list` (optional parameter) |
| POST | `/api/watchlist/remove` | `{ok:true}` | body `{id}`; sets `status = removed` (hidden; row, drawings and catalog entry stay, re-adding reactivates it); not active → 400 |
| GET | `/api/watchlist/removed` | hidden symbols of the main list (definitions) | **not used by the UI** (owner decision 2026-12-08: no "show removed" view; the way back is adding the symbol again with "+"). Kept for agents/diagnostics |
| GET | `/api/history?id=&limit=` | `[{time, actor, via, action, symbol, details}]` newest first | `id` optional (one symbol), `limit` ≤ 500 (default 100) |
| POST | `/api/watchlist/move` | the new id order | body `{id, before}` (`before` = id or `null` = end); only that row's `pos` changes (midpoint of its new neighbours); renumbered 0,1,2… when the gap gets < 1e-6 |
| POST | `/api/watchlist/add` | the symbol definition | body `{yahoo}`; reuses the catalog entry if that Yahoo ticker exists (keeps `live`), else builds one from Yahoo chart metadata (404 → 400 "Yahoo has no chart"); appended at the end; a removed row is reactivated; already active = no change |
| GET | `/api/health` | `{app, ok, problem}`, `503` when the server can't read its page or database | no login; the menu bar app asks every 5 s |
| GET | `/api/positions[?id=]` | `{positions: {id: {shares, avg, as_of, source, realized, trades, incomplete}}, trades[], rev}` | `trades` = those of `id` |
| GET | `/api/range?id=` | `{high, high_date, low, low_date, …}` | 2-year range from daily candles |
| GET | `/api/candles?id=<id>&tf=<1m\|1h\|1W\|1M>` | `{id, tf, source, ticker, tz, fetched, bars[]}` | short in-memory cache; if Yahoo fails, the last good candles with `stale` (seconds) + `error_source` |
| GET | `/api/quotes?list=` | quotes of all symbols on **this user's** lists | symbols of `list` at most 10 s old, the others 60 s (`pool.COLD_AGE`), so more lists don't multiply the load on Yahoo |
| GET | `/api/quote?id=<id>` | one quote (same fields) or `{id, backoff: s}` | **fast lane (UI-006)**: the chart polls its symbol every 1 s while the tab is visible; shared 1 s cache per symbol; an answer with an older trade time than the one served is dropped; a Yahoo 429 pauses the fast lane 5 min (the 10 s list poll keeps running) |
| GET | `/api/settings` | this user's settings or `{}` | |
| GET | `/api/fundamentals?id=<id>` | `{eps, quarters[{end, eps, from?}], entity, concept, source, release, pending}` or `{eps: null, reason}` | trailing-12-month diluted EPS. `release` = `{date, url}`: the last quarter comes from the press release; `pending` = date of a release whose EPS could not be read safely (P/E is one quarter old) |
| GET | `/api/earnings?id=<id>` | `{past[{date, quarter?, eps?, forecast?, surprise?, eps_result, rev?, rev_forecast?, rev_surprise?, rev_result, verdict}], next{date, estimated, when, forecast, rev_forecast} \| null, currency, sec, fetched, rev, refreshing?}` | **answers at once** from `data/earnings.json`; when due it refreshes in the background, and `rev` moves when something changed |
| POST | `/api/settings` | `{ok:true}` | body = full settings object; must be a JSON object |
| GET | `/api/drawings?id=<id>` | this user's own drawings (layer `user`) or `[]` | id must be in the symbol catalog |
| GET | `/api/drawings?id=<id>&layer=agent` | `{drawings, rev}` | all agents' drawings for the symbol + the layer revision |
| GET | `/api/drawings/rev?id=<id>` | `{rev, trades, lists, earnings}` | `rev` = id of the newest agent drawing event, `trades` = of the newest trade / position event, `lists` = of the newest list change, `earnings` = `pool.earnings_rev` (last change of this symbol's earnings or EPS); the chart polls it every 2 s |
| POST | `/api/drawings?id=<id>` | browser: `{ok:true}`; agent key: `{rev, clean}` | body = whole array. **Browser** → its `user` layer (`[]` deletes the row). **Agent key** → that agent's own set in the `agent` layer (its drawings not in the body are deleted, other agents' stay; missing `id` → `ag_…`, `group` forced to `agent:<key label>`). An agent asking for `layer=user` → 400 |
| POST | `/api/drawings/patch?id=<id>` | `{rev, clean}` | body `{upsert: [drawings], delete: [ids], rev}`, agent layer only. Browser: edit/delete any agent drawing (no new ones); agent: only its own group. `clean` = nobody else changed the layer since `rev` |
| POST | `/mcp` | JSON-RPC answer (or a batch); `202` without body for notifications only | **MCP for agents** (streamable HTTP, plain JSON, no stream). **API key only** (`Bearer iv_…`; cookies ignored → a web page can't drive it); a browser `Origin` other than localhost → 403 (DNS-rebinding guard); no/bad key → 401 JSON-RPC error. Tools in `mcp_tools.py`, see §11 |
| GET | `/mcp` | `405` (`Allow: POST`) | no server-to-client stream |

Every write route logs to `events` with the caller's actor/via (settings excepted: not logged). The `/api/watchlist/add|remove|move` bodies take an optional `list` (list id); without it they mean the main list.

Static files (pages, vendored JS) are sent with `Cache-Control: no-cache` (always revalidated → a new `index.html` is never served stale); `/api` answers with `no-store`.

Candles / fundamentals / earnings accept any symbol in the shared catalog (not only the user's own list).

## 5. Data model

### Database (`data/iv.db`, schema in `db.py`)
| Table | Key | Content |
|---|---|---|
| `users` | `id`, `username` (unique, case-insensitive) | `pw_hash` = `scrypt$<salt>$<hash>` (n=2^14, r=8, p=1) |
| `sessions` | sha256(cookie token) | `user_id`, `expires` (30 days); cleaned on each login |
| `api_keys` | sha256(key) | `user_id`, `name`, `last_used`; key shown once at creation (`iv_…`) |
| `symbols` | `id` | `def` = the symbol definition JSON below (shared catalog) |
| `lists` | `id` | WL-004: `user_id`, `name`, `is_main` ("Portfolio": can't be removed), `pos`, `config` = `{cols: [...], show: {element: bool}}` (only what differs from the defaults in `db.py`), `status` |
| `list_items` | (`list_id`, `symbol_id`) | `pos` (REAL, so drag-reorder can insert between two rows), `status` (`active` \| `removed`: rows are **never deleted**), `added_at`/`added_by`, `removed_at`/`removed_by` |
| `watchlist` | (`user_id`, `symbol_id`) | **legacy** (one list per user, until 2026-12-22): copied once into `lists` / `list_items` by `db._make_main`, no longer read or written |
| `settings` | `user_id` | `data` = settings JSON |
| `trades` | `id` | one buy or sell: `user_id`, `symbol_id`, `side`, `date`, `qty`, `price`, `fees`, `note`, `status` (`active` \| `removed`, never deleted) |
| `positions` | (`user_id`, `symbol_id`) | the broker's own numbers: `shares`, `avg`, `as_of`, `source` |
| `drawings` | (`user_id`, `symbol_id`, `layer`) | `data` = the plugin array; `layer` = `user` (browser) or `agent` (MCP), so agent and user never overwrite each other |
| `events` | `id` (autoincrement) | **append-only history** (HIST-001): `time`, `user_id`, `actor` (`user` \| `agent:<key label>`), `via` (`web` \| `api` \| `mcp` \| `cli`), `action` (`list.add/edit/move/remove/restore`, `watchlist.add/remove/move/reorder/import`, `drawing.add/edit/delete`, `trade.add/remove`, `position.set`), `symbol`, `details` JSON (positions; full drawing for add/delete, before+after for edit). Never UPDATEd or DELETEd (only cascades when a whole user is deleted) |

**Who did it:** `server._user()` attaches `who = {actor, via}`: browser cookie → `user`/`web`; API key → `agent:<key label>`/`api`, or `mcp` through `/mcp`; `manage.py` → `user`/`cli`. Every write in `db.py` takes `who` and logs one event in the same transaction.
**Perpetual drawings:** removing a symbol only flips its status in that list; its drawings (both layers) stay and reappear when it is re-added. There is deliberately **no "show removed" list** in the UI: a removed symbol comes back only by adding it again ("+" search or an agent's `add_to_watchlist`), which reactivates the old row. A drawing deleted by hand survives as a full copy in its `drawing.delete` event.
**Migrations:** new columns go into `db.MIGRATIONS` (checked with `PRAGMA table_info`, added with `ALTER TABLE … ADD COLUMN` on every start). `db.init()` also gives every user without a main list one ("Portfolio", `_make_main`). Always name columns in `INSERT`s.

WAL mode (browser + scheduler + agents read while one writes). Passwords/tokens/keys are never stored in clear text.

### Symbol definition (`symbols.def`, also the format of `watchlist.example.json`)
```json
{"id": "EXS1", "name": "iShares Core DAX UCITS (Xetra)", "group": "de-etf",
 "yahoo": "EXS1.DE", "decimals": 2, "live": {"source": "tradegate", "isin": "DE0005933931"}}
```
`yahoo` = ticker for candles + quotes. `live` (optional) = real-time price override.

### Bar (from `/api/candles`)
```json
{"time": 1796396400, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 0, "s": "pre"}
```
- `time` = UTC seconds, bar **start**. The frontend shows local time with `toLocal` / `toUTC` (offset of that date, so summer and winter bars are both right).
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
| `time` | UTC seconds of `last` (Tradegate, market closed: the last close) |
| `open`, `delay`, `cur` | market open now · minutes the source runs behind (VIX 15, WTI 10) · currency |
| `error` | the source failed; the other fields are the last good values. The page marks a price "old" after 45 s without a good answer |

### Settings (`settings` table, per user)
```json
{"candles": {"up": "#ef5350", "down": "#26a69a", "priceLine": "#ab47bc"},   // priceLine "" = last candle's color
 "mas": {"sma50": {"on": true, "color": "#42a5f5", "width": 2}, "sma200": {...}, "ema20": {...}, "ema50": {...}},
 "trades": true, "agentDrawings": true, "fit": false, "fitMargins": {"top": 0.1, "bottom": 0.08}}
```
Defaults live in `index.html` (`DEFAULTS`); the file only overrides. Missing keys fall back to defaults.
**On/off of chart elements lives in the list since 2026-12-22** (§7.1): `mas.*.on` is only the fallback, `trades` and `agentDrawings` were copied once into Portfolio.

### Drawings (`drawings` table, per user + symbol + layer)
The plugin's own `Drawing` format (see `docs/vendor/lightweight-charts-drawing/references/drawing-model.md`), e.g.
```json
[{"id": "dw_mx94iz7n_4935d", "kind": "trend-line",
  "points": [{"time": 1796067000, "price": 146.4}, {"time": 1796331600, "price": 150.48}],
  "style": {"color": "#2962ff", "width": 1, "lineStyle": "solid"}}]
```
Point times are stored in **UTC**; the frontend converts with `toLocal` / `toUTC` on load/save (the chart runs on local-shifted times). Loaded through `importJSON` (validates + migrates old formats).

**Two layers (DRAW-002):** `user` = what the person draws (saved as the whole array); `agent` = what their agents draw, each drawing tagged `"group": "agent:<key label>"`, changed **per drawing** (`patch_agent_drawings`), so an agent drawing and the person editing at the same time never overwrite each other. The person may edit or delete agent drawings (logged as `user`; the agent's next full write of its own set can overwrite such an edit, the history keeps both).

**Extra fields we add** (the engine keeps unknown keys through `exportJSON`):
| Field | Meaning |
|---|---|
| `tip` | **hover text**: shown in a box while the mouse is over the drawing, gone when it leaves (multi-line, `\n`). Any drawing, either layer |
| `group` | `agent:<key label>` on agent drawings (absent on the user's) |

Text the engine draws itself: lines (`horizontal-line`, `trend-line`, `ray`, …) → `style.text` (label on the line, e.g. `"Avg 596.20"`, + `textColor`); shapes (`rectangle`, …) and text tools (`pin`, `note`, `text`, `comment`, `callout`, `price-note`, `signpost`) → `text`. A `pin` is a **marker only** in this app: the engine's bubble on a selected pin is switched off (`setDefaultStyleOverride` → `fillBackground: false` for pins + `formatLabel` blanks the "Note"/"Add text" placeholder), and the editor shows only "Hover text" for pins. Buy/sell details go into `tip`. The hover box ends with "by agent: <key label>" for agent drawings. Agents may send a partial `style`: the browser fills the rest from `defaultStyleFor(kind)` (without it the engine draws a colorless, invisible shape).

**Drawing recipes** (buy/sell pin, average line, 2-year risk zones, discount lines: ids, colors, label positions, JSON) live in **`docs/drawing-recipes.md`**, the single source the MCP hands to agents. Agreed with Luis 2026-12-08 on PLTR.

Example agent buy pin (the main use: every buy/sell with how it changed the exposure):
```json
{"id": "buy-2025-04-07", "kind": "pin", "points": [{"time": 1744032600, "price": 508.5}], "style": {"color": "#2962ff"},
 "tip": "BUY · 7 Apr 2025, 15:42\n10 sh @ 508.50 = 5,085 €\nSPY exposure: 18.0% → 22.4% (+4.4 pp)"}
```

## 6. Backend flow (`pool.py`)

### Timeframes
| UI | Yahoo interval | Range | Pre/post bars |
|---|---|---|---|
| 1m | `1m` | `7d` (Yahoo max) | ✅ |
| 1h | `60m` | 729 days back (Yahoo max 730) | ✅ |
| 1W | `1wk` | `period1=0` (all) | ❌ |
| 1M | `1mo` | `period1=0` (all) | ❌ |

`range=max` is **never** used: Yahoo silently returns monthly bars for it.

### `search(q)` / `symbol_from_yahoo(ticker)` (WL-001)
- `search`: `query1.finance.yahoo.com/v1/finance/search` → keeps `EQUITY, ETF, INDEX, CURRENCY, CRYPTOCURRENCY, FUTURE, MUTUALFUND` with `isYahooFinance`.
- `symbol_from_yahoo`: chart meta (`1d`/`5d`) → `name` = longName/shortName, `group` = type (stock/etf/index/fx/crypto/future/fund), `decimals` = `priceHint` (min 2), `exchange` = fullExchangeName. **id**: ticker cleaned (`^GDAXI`→`GDAXI`, `BTC-USD`→`BTCUSD`, `EURJPY=X`→`EURJPY`, `GC=F`→`GC`); exchange suffix dropped when that id is free (`SAP.DE`→`SAP`), else kept (`SAP.DE`), else a number is appended.

### `fetch_candles(sym, tf)`
1. Yahoo chart call (`includePrePost=true` on 1m/1h).
2. Drop bars with null OHLC.
3. **Merge Yahoo's extra "live" bar** (stamped with the current time, duplicates the current period):
   - 1m/1h: real bars start on `ALIGN` boundaries (60 s / 1800 s). An off-boundary bar within one `STEP` of the previous bar is merged into it; otherwise snapped to the boundary.
   - 1W/1M: a gap shorter than `MIN_STEP` (6 d / 27 d) = duplicate → merged.
4. Tag each 1m/1h bar with session `s` via `_session_classifier(meta)` using `meta.tradingPeriods`.
5. Return; `pool.Cache` keeps it in memory for a short time and serves the last good answer if the next fetch fails. Yahoo connections are reused and compressed.

### `fetch_eps(sym)` (P/E column)
1. Skip tickers with `.` `^` `=` `-` (Xetra, indices, futures, FX, crypto) → `reason`.
2. Ticker → CIK via `sec.gov/files/company_tickers.json` (cached 24 h).
3. `companyconcept/CIK…/us-gaap/EarningsPerShareDiluted` (fallback `…Basic`).
4. `_quarterly_eps`: ~90-day facts = quarters; Q4 = fiscal-year fact − 9-month YTD fact (so a Q4 can be a few cents off). Facts applied oldest filing first, so restated (split-adjusted) values win.
5. TTM EPS = sum of the last 4 quarters (must span ≤ 300 days). Negative = loss-making.
6. **Released, but the 10-Q / 10-K is not filed yet** (`_newer_release`: release > 70 days after the last quarter end): `_release_eps` reads the GAAP "diluted" row of the press release (exhibit 99.1 of the 8-K). `_pick_eps` accepts a number only when last year's quarter (or the previous one) stands next to it as the SEC has it; that also finds the right column (Amazon prints last year first) and stops after a stock split. Accepted → `release` ("PR" in the column header); doubtful → `pending` (⏳), P/E unchanged.
7. In-memory cache (`_eps_due`): 12 h; again at once for a new release; every ~4 min while a filed report's numbers are not in the SEC's data yet; every 15 min for 2 days while `pending`. An SEC error keeps the last value.
8. SEC requires a User-Agent with a real email: taken at runtime from the local `git config user.email` (never in the repo), or `IV_SEC_UA`.

### Earnings + schedule (`fetch_earnings`, `refresh_all`, `server.scheduler`)
- **Dates:** SEC `submissions` → 8-K with item **2.02** = a release (`_sec_filings`; the first time also the archive files of the last 6.5 years). `_quarter_releases`: per quarterly report the last release before it (an earlier one is a warning, not the results).
- **Results:** `scanner.tradingview.com/symbol` (`_tradingview`, no key) → `earnings_fq_h` / `revenues_fq_h` = actual + expected per quarter (~6 years), next date + forecasts. `_results` lays them on the SEC dates backwards from the release both know, so a missing new result never lands on the wrong date. Asked once a day, and while a new release has no result yet. Failure → 15 min pause, saved results stay.
- **Verdict** (`_judge`): per metric beat / miss / in line, compared as shown on screen (`shown`: cents, 4 digits of revenue). Both beat (or one in line) = `beat`, both missed (or one in line) = `miss`, one of each = `mixed`.
- **`next.estimated`** = no time of day yet, i.e. the company has not announced it. No date at all → last year's + 52 weeks.
- **How often the SEC is asked** (`_check_every`, per company): 5 min within ±10 days of the expected date while the SEC is open (Mon-Fri 6-22 New York; 1 h otherwise) · 15 min right after a release until beat / miss is in (2 days) · 30 min until the official report is filed · else 6 h.
- `server.scheduler()`: daemon thread, 10 s after start, then every 5 min: `fetch_earnings` + `fetch_eps` for every watched symbol; what is not due costs nothing. Runs only while the server runs; it catches up after a start.
- TradingView's EPS is mostly **adjusted** (sometimes GAAP, e.g. META Q3 2026); the P/E always stays on **GAAP** from the SEC / press release.

### `fetch_quote(sym)` (per symbol, every ≤10 s via `fetch_all_quotes`)
1. Yahoo `1m`, `range=1d`, `includePrePost=true`.
2. `reg = regularMarketPrice`, `chg = reg / chartPreviousClose − 1`.
3. If the latest 1m bar is in a pre/post span → `last = ext = that close`, `session`, `ext_chg = ext / reg − 1`.
4. If `live.source == "tradegate"` → override `last`, `chg`, `reg` with Tradegate's real-time values.

## 7. Frontend flow (`static/index.html`)

```
startup:  GET /api/me        → no session = /login.html
          GET /api/settings  → mergeSettings → applySettings        (colors, thickness)
          GET /api/lists     → loadLists → open list (remembered) → applyShow, renderWatchlist, loadColumns
          select(lastSymbol, lastTf)                                 (remembered in localStorage)
loops:    1 s     pollFast      price of the chart's symbol
          2 s     drawings/rev  agent drawings, trades or lists changed → reload that part
          10 s    pollQuotes    all lists (server: open list ≤ 10 s old, others ≤ 60 s)
          60 s    loadCandles   re-sync 1m/1h with Yahoo, keeps the view (1W/1M every 5 min)
          10 min  loadColumns   2-year high, EPS, next earnings
```

**Layout:** `#chart` = flex row: `#cv` (the Lightweight Charts canvas) + `#pe` (58 px P/E column, right of the price axis). Legend and settings panel are absolute overlays inside `#chart`; the earnings layer `#elayer` is an overlay inside `#cv`.

**Chart layers** (bottom → top): session shading primitive → candles → volume histogram (own scale, bottom 18%) → 4 MA line series → drawings primitive (on the candle series). Legend (HTML overlay, top-left) and settings panel (HTML overlay).

**Key functions**
| Function | Does |
|---|---|
| `select(id, tf)` | **all at once** (2026-12-08): sets `want` (the clicked row lights up at once), fetches candles + (on a symbol change) both drawing layers + earnings + EPS **in parallel**, waits for candles/drawings/earnings, then swaps in **one synchronous step**: `state`, header, price precision, `applyCandles`, `applyDrawings`, E diamonds. **Same timeframe keeps the zoom** (`captureView` / `restoreView`, UI-004): at the live edge = same number of bars + right gap; scrolled into history = same dates (a younger stock without those dates → latest 150 bars). A timeframe change jumps to the latest 150 bars. Until then the previous chart stays untouched. P/E (own column) fills in when its fetch lands. A newer click wins (`want` check) |
| `state` / `want` | `state` = what the chart shows (used by live price, P/E, E diamonds, refresh); `want` = last click, still loading. Nothing applies data of `want` onto the candles of `state` |
| `applyCandles(res, fit)` / `loadCandles(fit)` | apply bars → `bars` (global) → shading, candles, volume, `setMAs()`, E markers, `applyLive()`; `loadCandles` = the 60 s refresh of what is shown (skipped while a switch is pending) |
| `applyLive()` | push the latest quote into the chart: update the last bar or start a new one (1m/1h use `q.last` incl. ext; 1W/1M use `q.reg`, start a **new week / month candle** when the period is over, and show the pre/post price as a dotted line). Then `updateLastMA()`. |
| `setMAs()` / `maAt()` / `updateLastMA()` | SMA = rolling sum; EMA = SMA seed + `k = 2/(p+1)`; the last point is recomputed on every live tick |
| `shading` (series primitive) | paints one solid band per run of pre/post bars (orange = pre, blue = post) |
| `applyPositions` / `setTradeMarks` / `avgLine` / `renderPos` | FEATURE-008: red ▲ = bought in that candle, blue ▼ = sold (a number = several), dashed blue line = average cost, panel under the watchlist (profit, 2-year range, worth, today, realized, P/E, next earnings, totals per currency). On a symbol with a position the agent's pins and average line are not shown (kept in the database). "Trades N" button toggles |
| `renderFresh` / `isOld` | top right: Live · time, Delayed N min, Closed, or ⚠ Old price; old rows go grey |
| `fade` / `unfade` | risk zones are painted fainter on 1m/1h; the real value is what gets saved |
| `chartCache` / `prefetch` | charts seen or preloaded open at once, then refresh; the rest of the list is preloaded one by one |
| `renderWatchlist()` | Last (+ `pre`/`post`/`15m`/`old` tag), Chg%, Ext; `RT` badge for Tradegate symbols, white dot = owned. **% is always green = positive, red = negative**, independent of the candle colors (`cls`, `--up` / `--down`, UI-001). ↑/↓ = symbol, 1–4 = timeframe |
| `loadLists` / `openList` / `applyShow` / `saveList` (WL-004) | `cur` = the open list, `symbols` = its symbols, `catalog` = every symbol on any list. Name button = menu, "Edit" = name, columns (`COLS`, max 4), chart elements (`SHOW`), order, remove. **On/off of chart elements belongs to the list** (`show`), colors and thickness to the user (`cfg`). The top-bar buttons change the open list |
| `agent.snap` / `agent.hidden` | agent drawings on the chart / hidden by the open list. Hidden ones are in neither the manager nor `snap`, so the save-by-difference never takes them for deleted |
| `openPanel(target)` | settings popover for `"candles"` or an MA id; every change → apply + `saveSettings()` (debounced 300 ms POST) |
| `chart.subscribeClick` | armed drawing tool or `hoveredObjectId` starting with `lwcd:` → it's a drawing click, close the panel; else `param.hoveredSeries` → candles or MA → `openPanel`; empty space → close |
| `drawings` (`DrawingManager`) | the drawing engine on the candle series (`bars` getter, magnet off). Mouse/keys built in: click to place an armed tool, drag anchors, Delete removes, Escape cancels. **No toolbar yet**; arm a tool from the console: `iv.drawings.setTool("trend-line")` |
| `fetchEPS` + `applyEPS` / `renderPE()` | P/E column: labels at round multiples (5x, 10x, 15x… or 1x steps when zoomed in) placed with `candles.priceToCoordinate(pe × eps)`; badge for the current price (candle color) and the crosshair (grey); "loss" / "n/a" + tooltip reason otherwise. Read-only: changes nothing on the chart. Repaints on rAF while visible + every 500 ms (rAF pauses in background tabs), only when the scale/price/crosshair changed |
| P/E header note | `Jul '26` = month of the last quarter used; `PR` = from the press release; `⏳` = reported, but not readable safely (also in the list's P/E column) |
| `fetchEarnings` (applied in `select`) / `setEarningsMarkers()` / `reloadEarnings` | maps each `past` date to a bar (intraday = first bar of that day, 1W/1M = the bar containing it) → `eByTime` (bar time → releases); the legend shows the result of the hovered bar. `reloadEarnings` = the 2 s revision poll saw a change: earnings, P/E and position panel update in the open chart |
| `renderE()` (HTML layer `#elayer` over the chart) | **diamonds with "E"** on a strip 10 px above the date axis: **green = EPS and revenue beat, red = both missed, yellow = one of each or no data** (several in one 1M candle: their color if they agree). Hover → box `#etip` (`eTip`: actual, expected, beat / miss %; `nextBox`: forecasts). The next date = dashed diamond, x by average bar spacing (`nextX`). Repaints only when the visible range / size changes |
| `renderNextHeader()` | next date as text after the company name ("E Jan 27 '27 (est.)") |
| "+" search (WL-001) | "+" in the watchlist header → search box; typing → 250 ms debounce → `/api/search` (stale answers dropped via `searchSeq`); ↑/↓ + Enter or click → `POST /api/watchlist/add` → append, open the chart, poll quotes. Already-listed results show "✓ in list" and just open the chart. Escape closes |
| drag to reorder (WL-003) | mousedown on a row + move > 5 px = drag (row follows the mouse, see-through; blue line = drop spot; auto-scroll near the edges; Escape cancels); less = normal click = open chart (`justDragged` swallows the click after a drag). On drop: local reorder at once + `POST /api/watchlist/move`; on error the list is reloaded. `renderWatchlist` skips while dragging (quotes poll) |
| remove (WL-002) | hovering a row shows a ✕ (over the last cell); click → `POST /api/watchlist/remove`, row gone, the next symbol opens if the removed one was open. Removes from the open list only. A bar "X removed · Undo" sits above the account line for 6 s; Undo = add again + move before its old neighbour. The ✕ never starts a drag |
| account line | bottom of the watchlist panel: "Logged in as <name>" + "log out" |
| startup | `GET /api/me` → no session = go to `/login.html`; fills the account line at the bottom of the watchlist. `pollQuotes` sends you to the login page on a 401 (session expired / password changed) |
| `fetchDrawings(id)` + `applyDrawings(id, data)` | on symbol change (inside `select`'s swap): clear, both layers (fetched in parallel), shift to local time, `importJSON` the user layer, then `takeAgent` (agent drawings + `defaultStyleFor` fill) → `agent = {id, snap, rev}` (`snap` = id → JSON as last saved) |
| `drawings.on("change")` | split by `group`: user drawings → debounced 400 ms POST of the whole array (skipped when unchanged); agent drawings → diffed against `snap` → queued `{upsert, delete}` → `POST /api/drawings/patch` with our `rev` (`clean` answer → keep `rev`, else the next poll reloads). `pagehide` sends both via `sendBeacon` |
| live refresh | every 2 s (tab visible): `GET /api/drawings/rev`; changed → reload the agent layer (`takeAgent`), but not while the mouse button is down, the editor is open or an agent patch is pending (retried next tick) |
| "Fit" button (top bar, after "Agent N") | toggles `cfg.fit` (saved). **On:** price scale fits the visible **candles only** (MA series return `null` from `autoscaleInfoProvider`), margins `cfg.fitMargins` (10% top / 8% bottom), autoscale re-enabled on every symbol/timeframe switch (a hand-dragged axis turns it off). **Off:** library default 20% / 10%, MAs included. TradingView names: "Auto (fits data to screen)", "Scale price chart only", scale margins |
| "Agent N" button (top bar, after the MA buttons) | only when the symbol has agent drawings; toggles `agent` in the open list (saved): hidden = removed from the chart only, never deleted |
| hover text (`#dtip`) | `mousemove` on `#cv` (rAF): topmost drawing with a `tip` under the mouse via the engine's `hitTestKind` (screen points from `makeCoords`) → box next to the cursor with the text + the agent name; hidden on leave / while dragging / tool armed |
| text editor (`#dedit`) | **double-click** any drawing (or the engine's `textEdit`, e.g. a pin) → "Label" (`style.text` on lines, `text` on shapes/text tools) + "Hover text" (`tip`); applies while typing, saves like any change; Esc / click outside closes. Keys typed there never reach the engine (no Delete of the drawing) |

### 7.1 Lists (WL-004)

**One list = symbols + columns + chart elements.** "Portfolio" is the main list: it can be renamed, but never removed.

| Part | Choices | Portfolio starts with | A new list starts with |
|---|---|---|---|
| **Columns** (`cols`, max 4; the Edit form always uses this order, an agent can set another) | `chg` today · `ext` pre/post · `profit` vs your average · `high` below the 2-year high · `pe` · `earn` days to earnings | `chg, ext, profit` | `chg, high, pe, earn` |
| **Chart elements** (`show`) | `trades` · `agent` · `zones` · `discount` · `earnings` · `pe` · `volume` · `sma50` · `sma200` · `ema20` · `ema50` | all on; moving averages as in the settings | the same, but `trades` off; moving averages copied from Portfolio |

**What belongs where**
| Belongs to the list | Belongs to the symbol (same on every list) | Belongs to the user (same everywhere) |
|---|---|---|
| name, place, symbols + their order, columns, what is shown | drawings, trades, position | colors, thickness, Fit, last timeframe |

**What happens when…**
1. **You open a list:** `openList` applies its look at once and polls quotes. If the symbol on the chart is not on it, its first symbol opens.
2. **You change it** (Edit form or the buttons above the chart): the page changes at once; `saveList` collects clicks for 0.4 s, then `POST /api/lists/update`. Columns are replaced, chart elements merged.
3. **An agent changes it:** `create_list` / `update_list` / `remove_list` or the symbol tools with `list` → a new event → `/api/drawings/rev` returns a higher `lists` → the page reloads its lists. It waits while you drag, edit or save.
4. **You remove it:** `status = removed`, Undo for 6 s (`/api/lists/restore`). Its symbols, look, drawings and trades stay in the database.

**Checks (`db.py`):** list names are unique per user (1–30 characters), at most 4 known columns (none is allowed), known chart elements only. The page and the agents get the same error text.
**Narrow window:** the 4th column is hidden. **White dot** = you own the symbol.

### 7.2 Watchlist semantics (TradingView-style)

| Market phase | Last | Chg% | Ext |
|---|---|---|---|
| Pre-market | pre price + `pre` tag | yesterday's session change | pre move vs yesterday's close |
| Regular | live price | today's live change | empty |
| Post-market | post price + `post` tag | today's final change | post move vs today's close |

## 8. Data sources & freshness

| Market | Source | Freshness |
|---|---|---|
| US stocks/ETFs (incl. pre/post) | Yahoo | ≈ live (0–1 min) |
| EPS for the P/E column (US-listed companies) | SEC EDGAR | ~10 min after the 8-K when its press release is readable, else when the 10-Q/10-K is filed (same evening to 4 weeks) |
| Beat / miss, forecasts, next date | TradingView symbol data | checked every 15 min after a release; its own delay is not measured yet |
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
| Add a list column | `COLS` in `db.py` + `COLS` in `index.html` (header, tooltip, cell); data beyond quotes and positions → `portfolio.columns` (and the check in `loadColumns`) |
| Add a chart element to switch per list | `SHOW` in `db.py` (moving averages stay last) + `SHOW` + `applyShow` in `index.html` |
| Add an MCP tool | `mcp_tools.py`: handler + entry in `TOOLS`; write through `db.*` with `who`; add it to §11.5 and a test |
| Add an API route | `server.py` `do_GET` / `do_POST`; per-user data via `user["id"]` + a function in `db.py` |
| Add a per-user table | `db.py` `SCHEMA` (`CREATE TABLE IF NOT EXISTS`, runs on every start) + accessors |
| Add drawing UI (toolbar, style panel) | `index.html`: call `drawings.setTool(kind)` / `drawings.update(...)`; tool kinds in `docs/vendor/lightweight-charts-drawing/references/tools.md` |

## 10. Operations

- First time: `python3 manage.py user add <name>` (asks for a password). Moving from the old files: `python3 manage.py import <name>`.
- Start: the **menu bar app** (OPS-001): `sh ops/install_app.sh` once (builds `ops/menubar/InvestingView.swift` into `/Applications/Investing View.app`, writes `Contents/Resources/config.json` {repo, python, port}, ad-hoc signs, starts it). Launching the app starts `python3 -u server.py` (log `~/Library/Logs/investingview.log`) and opens the chart; the 📈 menu: Open Investing View · status · Restart Server · Open Log · Quit (**Quit stops the server**). A server started by hand is used as is ("started outside the app") and never stopped by the app. First launch: macOS asks once for Desktop access (the repo lives there); python started by the app inherits it. Rebuild after editing the Swift file or moving the repo: re-run the script; `sh ops/install_app.sh uninstall` removes it. Luis has it **pinned in the Dock** (a launcher only: `LSUIElement` apps show no running dot and no Dock "Quit"; quitting is in the 📈 menu).
- Start by hand (agents, tests): `python3 server.py` (port via `PORT=…`). Logs to stdout.
- History: `python3 manage.py history <name> [symbol] [n]` (who / when / what, oldest first).
- Accounts: `python3 manage.py user list | passwd <name> | del <name>`; agent key: `python3 manage.py key add <name> <label>`.
- Backup: automatic, once per day to `data/backups/iv-<date>.db` (last 14 kept). By hand: `sqlite3 data/iv.db ".backup x.db"`. Before schema changes a copy goes to `data/iv.db.bak-<date>-before-<item>`.
- Tests: `python3 -m unittest discover tests` (offline). Positions: `python3 manage.py positions <name>`; one-time imports: `trades-from-pins <name> [--write]`, `recolor <name>`.
- Sick server (runs but can't read its files): the menu bar icon says so and restarts it after 3 failed checks, at most once per hour.
- Restart: `kill $(lsof -ti :8790)` then start again (`pkill -f` misses Homebrew Python, see LEARNINGS).
- Reset a user's look: `sqlite3 data/iv.db "DELETE FROM settings WHERE user_id=…"`.
- Smoke test data layer: `python3 pool.py`.
- Repo: https://github.com/LouisZCode/investing-view (public; personal files are gitignored).

## 11. Agents & MCP (v3, 2026-12-22, local)

> **Built (v3, local):** `POST /mcp` in `server.py` + `mcp_tools.py` (25 tools) + `recipes.py`. Registered in Luis's pi
> (`~/.pi/agent/mcp.json`, entry `investingview`, URL + key from the macOS Keychain). v2 = the first real use's wish list
> (watchlist editing, daily prices, many pins per call, delete by id, structured answers, short instructions).
> v3 = overview, trades and positions, prices as compact `columns` + `rows`. Still open (MCP-001): free-form drawing, a stdio bridge for stdio-only apps, friends (SHARE-001).

### 11.0 How an agent connects
1. Key per agent: `python3 manage.py key add <name> <label>` (shown once; the label = the agent's name on drawings + history).
2. Keep the key out of files: `security add-generic-password -U -a <label> -s investingview-mcp -w "<key>"` (macOS Keychain).
3. Register (pi: `~/.pi/agent/mcp.json`; other clients use the same shape):
```json
"investingview": {"url": "http://localhost:8790/mcp",
  "headers": {"Authorization": "!echo Bearer $(security find-generic-password -s investingview-mcp -a pi -w)"}}
```
4. Check: `pi mcp list` → `investingview: connected, 25 tools`. Then ask the agent e.g. "draw the 2-year risk zones and discount lines on NVDA". The server must run (`python3 server.py`); the log shows each call: `[mcp] luis pi draw_risk_zones ok`.

**Protocol (hand-written, stdlib):** `initialize` echoes the client's `protocolVersion` if known (2024-11-05 … 2025-11-25, else the newest), capabilities `{tools}`, `instructions` = a ~120-word summary (`INSTRUCTIONS`; the full guide only via `get_drawing_guide`); notifications → 202; `ping`; `tools/list`; `tools/call` → `{content: [{type: "text"}], structuredContent, isError}`: **`structuredContent`** = the data as an object (codemode scripts use it directly), the text = the same as compact JSON (recipe results: the summary sentence first, then the ids). Batch tools (`add_symbols`, `remove_symbols`, `get_daily_closes`) do what they can and list per-item `failed` entries; `draw_trade_pins` / `delete_drawings` are all-or-nothing. Unknown method → -32601. Errors inside tools are `isError: true` with one sentence the LLM can act on.

### 11.1 Elements and status
| Element | Todo | Status |
|---|---|---|
| Accounts, API keys table, `Bearer` auth on every `/api` route | ACCT-001 | ✅ built |
| Lists and their symbols: create, look, add, order, remove | WL-001/002/003/004 | ✅ built (page + MCP) |
| Trades, positions, overview | FEATURE-008 | ✅ built (page + MCP) |
| Agent drawing layer + live refresh + hover text + text editor | DRAW-002 | ✅ built (§4, §5 Drawings, §7) |
| Drawing recipes as code (`recipes.py`, `manage.py draw`) | MCP-001 A | ✅ built |
| MCP endpoint `/mcp` + 25 tools, registered in pi | MCP-001 B | ✅ built (local) |
| Free-form drawing, stdio bridge | MCP-001 | open |
| Create / revoke agent keys in the app | MCP-002 | planned (CLI `manage.py key add` ✅ exists) |
| Reaching the server from friends' machines | SHARE-001 | open (Tailscale / own copy / tunnel) |
| Server running (agents need it) | OPS-001 | ✅ menu bar app |

### 11.2 Big picture
```mermaid
flowchart LR
    subgraph AgentSide["User's agent (pi, Claude Code, Claude Desktop…)"]
        LLM["LLM"]
    end
    subgraph Server["server.py (:8790)"]
        MCP["/mcp endpoint<br/>JSON-RPC: initialize,<br/>tools/list, tools/call"]
        TOOLS["mcp_tools.py<br/>tool schemas + handlers"]
        API["/api/* (browser)"]
    end
    DB[("data/iv.db<br/>lists · trades · positions<br/>drawings(layer) · api_keys")]
    POOL["pool.py<br/>Yahoo · SEC · TradingView"]
    UI["Browser chart"]

    LLM -- "HTTP + Authorization: Bearer iv_…" --> MCP
    MCP --> TOOLS
    TOOLS -- "user_id from the key" --> DB
    TOOLS --> POOL
    API --> DB
    UI -- "polls /api/drawings/rev (2 s)" --> API
```
One tool layer (`mcp_tools.py`), called in-process by the `/mcp` route: same functions the browser routes use (`db.*`, `pool.*`), so the agent and the UI can never drift apart.

### 11.3 Transport
- **Built:** `POST /mcp` inside `server.py` (MCP "streamable HTTP", JSON-RPC 2.0, plain JSON answers, no stream). Hand-written, stdlib only (no MCP SDK → "no dependencies" law holds).
- **Not built:** `mcp_stdio.py`, a ~30-line bridge for agents that only speak stdio: reads JSON-RPC lines from stdin, forwards each to `/mcp` with the key, prints the answer. Build it when such an agent is needed (MCP-001).

### 11.4 Auth and scope
- Key `iv_…` (shown once) → `sha256` → `api_keys` row → **user**. Every tool runs with that `user_id`; there is no parameter to name another user.
- The key's label (e.g. `finance-agent`) becomes the drawing owner tag `group: "agent:finance-agent"`, so several agents of one user stay apart.
- Never reachable through tools: passwords, keys, settings/colors, other users, editing or deleting the **user's** drawings.
- Each change is already written to `events` with `actor = agent:<key label>` ✅ with `via = mcp`. Each call also goes to the server log: `[mcp] luis finance-agent add_to_watchlist SAP.DE ok`.

### 11.5 Tool → backend mapping
**Built (`mcp_tools.py`, v3):**
| Tool | Backend | Notes |
|---|---|---|
| **`get_symbol_overview(symbols[])`** | `portfolio.overviews` | price + freshness, 2-year range, P/E, earnings, position with profit; start here |
| **`create_list`** / **`update_list`** / **`remove_list`** | `db.add_list` / `update_list` / `remove_list` | name, columns, chart elements, place; the watchlist tools below take `list` (name, default Portfolio) |
| **`get_positions`** / **`list_trades(symbol)`** | `portfolio.positions` / `db.trades` | |
| **`record_trades(symbol, trades[])`** | `portfolio` checks + `db.add_trades` | price must fit that day; a repeated call adds nothing twice; one bad trade = nothing saved |
| **`remove_trades(ids[])`** / **`set_position(…)`** | `db.*` | hidden, never deleted / the broker's own shares + average win over the computed ones |
| `get_drawing_guide` | `docs/drawing-recipes.md` | full rules; `initialize` sends only the short `INSTRUCTIONS` |
| `list_watchlist` | `db.lists` + `db.watchlist` + `pool.fetch_all_quotes` (10 s cache) | all lists with their look + the symbols of one: symbol, name, yahoo, last, chg_pct, session, ext_pct (TradingView semantics) |
| `search_symbols(query)` | `pool.search` | `lists` = names of the lists it is already on |
| `add_symbols(symbols[])` | `_resolve` (catalog id, else `pool.symbol_from_yahoo`) + `db.add_to_watchlist` | per-item `failed`; re-adding a removed symbol restores it |
| `remove_symbols(symbols[])` | `db.remove_from_watchlist` | hidden, never deleted |
| `set_watchlist_order(symbols[])` | **`db.reorder_watchlist`** | listed first, unlisted keep their order after; one `watchlist.reorder` event (before/after) |
| `get_candles(symbol, timeframe, limit)` | `pool.fetch_candles`; **1D** = `pool.fetch_daily` | any catalog id or Yahoo ticker |
| `get_daily_closes(symbols[], days=30)` | `pool.fetch_daily` | ≤ 25 symbols, also not-listed / removed ones; `[{date, close}]` per symbol |
| `draw_risk_zones` / `draw_discount_lines` / `draw_average_line` | `recipes.*` | |
| `draw_trade_pin` / **`draw_trade_pins(pins[])`** | `recipes.trade_pins` | hover = exactly `text` (Luis: only "X% → Y%"); one daily fetch per call; same side+day twice in one call → `-2` |
| `list_drawings(symbol)` | `recipes.listing` | + color and points (date, price) |
| **`delete_drawings(symbol, ids[])`** | `recipes.delete` | own drawings by exact id (prefix optional); unknown / not-yours → error naming them, nothing deleted |
| `clear_drawings(symbol, what)` | `recipes.clear` | recipe groups; "removed 0" explains why (e.g. own drawings with other names → use delete_drawings) |

**Later (designed, not built):**
| Tool | Backend (✅ exists / new) | Notes |
|---|---|---|
| `get_history` | `db.history` ✅ | what changed, when, by whom |
| *(quotes, P/E, earnings)* | in `get_symbol_overview` ✅ | since v3 |
| `draw_level` / `draw_zone` / `draw_trend_line` / `draw` (free-form) | `db.patch_agent_drawings` ✅ | only if the recipes are not enough |

### 11.6 Agent layer + live refresh (DRAW-002) ✅
Built 2026-12-08: see §4 (routes), §5 Drawings (layers, `tip`, text fields, example), §7 (save split, live refresh, hover, editor, "Agent N" button).

### 11.7 Errors
Tool errors return MCP `isError: true` with one plain sentence the LLM can act on ("Yahoo has no chart for XYZ", "NVDA is not on the watchlist", "server not running: start python3 server.py").

## 12. Phase ledger (append-only)

| Date | Phase | Commit | What changed in the architecture |
|---|---|---|---|
| 2026-12-04 | MVP | `2ab2d9d` | `pool.py` (Yahoo + Tradegate) → `server.py` proxy → `index.html` with Lightweight Charts; watchlist + candles + volume; timeframes 1m/1h/1W/1M; Yahoo live-bar merging; extended hours (session tags, shading primitive, `pre`/`post` quotes); personal `watchlist.json` |
| 2026-12-04 | Moving averages | `fac381f` | 4 line series (SMA 50/200, EMA 20/50) computed in the browser; legend overlay; toggle buttons |
| 2026-12-04 | Settings | `6c2230f` | `/api/settings` GET/POST + local `settings.json`; click-to-edit panel via `hoveredSeries`; `DEFAULTS` + `mergeSettings` pattern |
| 2026-12-04 | Project memory | `194f831` | `AGENTS.md`, `ARCHITECTURE.md`, `todo_list.md`, regrouped `LEARNINGS.md`, `cm-candidates.md`; Manager + Context Masters with zero CMs |
| 2026-12-04 | Drawing engine | `8524008` | vendored `lightweight-charts-drawing` 0.11.2 (MIT); `DrawingManager` on the candles; `/api/drawings` + gitignored `drawings/<id>.json` (UTC times); click routing between drawings and the style panel; no toolbar yet |
| 2026-12-04 | P/E column (v1, trial) | `e3f5f72` | `pool.fetch_eps` (SEC EDGAR) → `/api/fundamentals`; `#pe` column beside the price axis showing price ÷ TTM EPS; chart moved into `#cv` |
| 2026-12-04 | Earnings markers + schedule | `9f05961` | `fetch_earnings` (SEC 8-K 2.02 + Nasdaq) → `data/earnings.json` + `/api/earnings`; hourly `scheduler` thread in `server.py`; `pending` 10-Q detection; "E" markers, legend result, next date; P/E quarter note |
| 2026-12-04 | Earnings diamonds at the date axis | `804f751` | series markers replaced by the `#elayer` HTML strip above the date axis (diamonds, tooltip per release) |
| 2026-12-08 | Accounts (SQLite) | `9bc46c5` | `db.py` + `manage.py` + `login.html`; cookie sessions + API keys; per-user watchlist/settings/drawings; shared symbol catalog + market-data caches; legacy files imported into `luis` |
| 2026-12-08 | Add symbols (WL-001) | `aef01cb` | "+" search box → `/api/search` (Yahoo) → `/api/watchlist/add` (catalog entry from chart meta); account line moved to the bottom of the watchlist; fix: last symbol/timeframe remembered again |
| 2026-12-08 | Drag to reorder (WL-003) | `ef4b253` | mouse drag with drop line + `/api/watchlist/move` (`db.move_in_watchlist`, REAL `pos` midpoints) |
| 2026-12-08 | MCP architecture (design) | `cf814e2` | §11 written: elements + status, `/mcp` + stdio bridge on one tool layer, key → user scope, tool → backend mapping, agent drawing layer with `locked` + `group`, live refresh. Nothing built |
| 2026-12-08 | Remove symbols (WL-002) | `91d10c9` | ✕ on hover + 6 s Undo; `/api/watchlist/remove` (`db.remove_from_watchlist`, drawings kept) |
| 2026-12-08 | Status + history (HIST-001) | `a0e98a5` | `watchlist.status` soft delete + added/removed at/by; append-only `events` (actor/via/action/details) for watchlist + drawing changes; `who` from session/API key/CLI; `/api/history`, `/api/watchlist/removed`, `manage.py history`; additive `MIGRATIONS` |
| 2026-12-08 | Agent drawing layer + hover text (DRAW-002) | `b320971` | browser loads `user` + `agent` layers into one manager; user layer saved whole, agent layer per drawing (`/api/drawings/patch`, `db.patch_agent_drawings`, `rev` = newest agent drawing event); agent key POST = its own set (`replace_agent_drawings`); live refresh by polling `/api/drawings/rev` (2 s); `tip` hover text via `hitTestKind`; double-click text editor; "Agent N" show/hide (`cfg.agentDrawings`); static files `Cache-Control: no-cache` |
| 2026-12-08 | Drawing recipes as code (MCP-001 step A) | `6332c9c` | `recipes.py`: pins, average line, 2-year risk zones, discount lines computed server-side from Yahoo daily candles (window, high/low/middle with dates, prices, colors, label layout); ids `<label>:<recipe id>` so re-drawing updates; `manage.py draw <name> zones|discount|avg|buy|sell|list|clear <SYMBOL> … [--as <label>]` for local testing |
| 2026-12-08 | MCP v1, local (MCP-001 step B) | `f644208` | `POST /mcp` in `server.py` (API key only, Origin guard, 202 for notifications, 405 on GET) + `mcp_tools.py` (hand-written JSON-RPC, 9 tools: guide, watchlist, candles, 4 recipes, list/clear); guide sent as `instructions`; history `via = mcp`; registered in pi with the key from the Keychain; tested by protocol script + a real pi agent on a throwaway account |
| 2026-12-08 | Symbol switch all at once | `047b9c2` | `select()`: candles, drawings, earnings, EPS fetched in parallel, applied in one synchronous swap (`state` = shown, `want` = loading); loaders split into fetch + apply. Fixes the new symbol's drawings / P/E / live price briefly landing on the old candles |
| 2026-12-08 | Fit button (UI-003) | `819d0af` | on/off "Fit": candles-only autoscale + 10%/8% margins vs the library default (20%/10%, MAs included); saved in settings; re-fit on switch |
| 2026-12-08 | MCP v2 (from the first real use) | `540ee25` | 16 tools: watchlist add/remove/order (`db.reorder_watchlist`, one event), `get_candles` 1D + `get_daily_closes` (`pool.fetch_daily`), `draw_trade_pins` (batch, hover = only the text), `delete_drawings` (exact ids, clear errors), `list_drawings` with points; `structuredContent` on every answer; short `instructions`. Tested: protocol script, real pi agent on a throwaway account (today's job in 5 calls), read-only pi check on Luis's account |
| 2026-12-08 | Purple price line + keep zoom (UI-005, UI-004) | `d54a9ed` | `cfg.candles.priceLine` (panel row "Price line" + "auto"; Luis = `#ab47bc`); symbol switch on the same timeframe keeps bars-from-edge or dates |
| 2026-12-11 | Port 8765 → 8790 (OPS-002) | `54d1b7b` | jobapply also uses 8765; Investing View now `PORT` default 8790, pi MCP URL `http://localhost:8790/mcp` |
| 2026-12-11 | Fast lane: chart symbol every 1 s (UI-006) | `dce01e8` | `/api/quote` + `pool.fetch_fast_quote` (1 s shared cache, out-of-order guard, 429 → 5 min pause); browser `pollFast` (visible tab only) patches the chart, its watchlist row (`updateRow`, in place) and the title; `newer()` keeps both polls from overwriting a newer price. Yahoo load ~1.3 → ~2.3 req/s |
| 2026-12-11 | Layout follows the window (UI-007) | `c0f19df` | CSS only: watchlist `clamp(260px, 25vw, 340px)`; top bar `nowrap` buttons, status text shrinks first (ellipsis), then the bar wraps to a 2nd row; narrow watchlist tightens cells (container query); under 700 px the watchlist moves below the chart (34%); `100dvh`, no page scroll. Tested 1440 / 1280 / 960 / 720 / 600 / 420 px wide + 450 px high: no overflow, no wrapped button, all 4 watchlist columns fit |
| 2026-12-11 | Menu bar app (OPS-001) | `6108c5b` | `/Applications/Investing View.app` (Swift, `NSStatusItem`, no Dock icon): launch = server + chart, Quit = server off; one-time Desktop prompt instead of Full Disk Access. Tested: start via app (server = child of the app), Quit frees the port, relaunch, server killed → app restarts it on Open, hand-started server kept on Quit, pi MCP connected. Replaces `ops/autostart.sh` (LaunchAgent, blocked by TCC) |
| 2026-12-22 | Audit: reliability, positions, clearer chart, MCP v3, speed (AUDIT-001) | `148eba1` | `trades` + `positions` tables, `portfolio.py`, `/api/health` `/api/positions` `/api/range`; in-memory candle cache with last-good fallback; earnings in the background; freshness shown; daily backups; trade marks + average line computed from trades; colors with one meaning; tests |
| 2026-12-22 | Several lists, each with its own look (WL-004) | `24444e9` | `lists` + `list_items` (old `watchlist` copied once into "Portfolio"); all watchlist routes and MCP tools take a list; columns and chart elements per list; `/api/lists*`, `/api/columns`; quotes of lists off screen every 60 s; MCP `create_list`, `update_list`, `remove_list` |
| 2026-12-22 | Quarterly results: fast P/E, beat / miss colors (FEATURE-011) | `b140c5f` | press release EPS (`_release_eps`), TradingView results instead of Nasdaq, checks every 5 min around a report, `earnings` revision in `/api/drawings/rev`, `#etip` hover box |
