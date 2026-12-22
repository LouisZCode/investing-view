# LEARNINGS — Investing View

> Dated, append-only, never rewritten. What we learned in THIS project/environment.
> Read before touching data sources or chart internals. New entries go at the bottom of the matching section, with a date.

## Data sources

### 2026-12-04 — Yahoo Finance chart API
- `query1.finance.yahoo.com/v8/finance/chart/<ticker>` needs only a browser User-Agent, no key. Covers stocks, ETFs, Xetra (`.DE`), indices (`^VIX`), futures (`CL=F`), FX (`EURUSD=X`, `MXN=X`), crypto (`BTC-USD`).
- `range=max` with `interval=1wk` **silently returns monthly bars**. Use `period1=0&period2=<now>` instead. `interval=1mo&period1=0` works (NVDA from 1999).
- Intraday limits: 1m = 7 days (`range=7d` works), 5m/15m = 60 days, 60m = 730 days.
- Delays: Xetra (`.DE`) ~15 min, `^VIX` ~15 min, `CL=F` ~10 min. US stocks/ETFs, FX, crypto ≈ live.
- Yahoo appends an extra **"live" bar stamped with the current time** that duplicates the current minute/hour/week/month (e.g. a 1h bar at 13:47). Must be merged (see `pool.py` ALIGN/STEP/MIN_STEP).
- Pre-market 1m bars are live to the minute (NVDA 2026-12-04 15:01 CET) but **volume is 0** for pre/post bars.
- `includePrePost=true` on 1h: pre bars start on **:00** (4:00…9:00 ET, the last one 9:00–9:30), regular bars on **:30** (9:30…15:30), post on :00 (16:00…19:00). Not one hourly grid → detect the live bar by an off-:00/:30 timestamp, not by gap size.
- `meta.tradingPeriods` (dict with pre/regular/post spans per day) classifies bars into sessions. Use it instead of `currentTradingPeriod` (today only → Friday post bars would look like Monday "pre").
- Quote fields in **pre-market**: `regularMarketPrice` = yesterday's close; `chartPreviousClose` (range=1d) = the close before that. In **post-market**: `regularMarketPrice` = today's close, `chartPreviousClose` = yesterday's.

### 2026-12-04 — Tradegate
- `https://www.tradegate.de/refresh.php?isin=<ISIN>` (answers 301 → follow redirects) = real-time JSON: `last`, `bid`, `ask`, `delta` (% vs previous close), `high`, `low`, `close`.
- Numbers mix floats and German strings with spaces/commas ("1 447,80") → parse with `_num()`.
- Prices are Tradegate's venue, slightly different from Xetra (e.g. 737.40 vs 737.36).

### 2026-12-04 — Lang & Schwarz (not used yet)
- Search: `ls-tc.de/_rpc/json/.lstc/instrument/search/main?q=<ISIN|name>&localeId=2` → `instrumentId`.
- Chart: `ls-tc.de/_rpc/json/instrument/chart/dataForInstrument?instrumentId=<id>` = real-time **line** data (no OHLC), history since 2011. Intraday timestamps are shifted +1 h (local time stored as UTC).
- Has "WTI OIL" (id 84114) live. No VIX.

### 2026-12-04 — Fundamentals (EPS / P/E)
- Yahoo rate-limits per User-Agent: after the crumb attempts, a full Chrome UA got **429** on the chart API while the app's short UA (`Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)`) still got 200. Don't experiment with Yahoo endpoints using the app's UA.
- Yahoo `ws/fundamentals-timeseries` returns empty series without a session; `v7/finance/quote` (trailingPE) answers 401 without a crumb, and `/v1/test/getcrumb` answered **429 Too Many Requests**. Don't build on it.
- SEC EDGAR is free and official: `data.sec.gov/api/xbrl/companyconcept/CIK<10 digits>/us-gaap/EarningsPerShareDiluted.json`, header `User-Agent: <app> <contact email>` required. Ticker → CIK via `www.sec.gov/files/company_tickers.json` (10,348 tickers). Facts carry `start`/`end`/`fp` (Q1–Q3, FY); there is no Q4 fact → Q4 = FY − 9-month YTD. US filers only.
- SEC answers **403** to a User-Agent with a GitHub noreply address (`…@users.noreply.github.com`) or no email; a normal email works. `pool.py` reads it from the local `git config user.email` so it stays out of the public repo.
- Coverage of Luis's list: 10 stocks get EPS; RDW and NVTS are loss-making (negative TTM EPS); ETFs (SPY, QQQ, VOO), `.DE`, FX, crypto, indices have none.
- Earnings dates: SEC `data.sec.gov/submissions/CIK<10>.json` → `filings.recent` with `form == "8-K"` and `"2.02" in items` = earnings release dates (official, past only). The 10-Q can come later than that 8-K (NVDA: 8-K 2026-11-17, 10-Q still missing on 2026-12-04).
- Nasdaq (`api.nasdaq.com`, browser UA + `Accept: application/json`, no key): `/api/analyst/<sym>/earnings-date` (next date, only when the vendor has it), `/api/company/<sym>/earnings-surprise` (reported **adjusted** EPS on the day + consensus + surprise %), `/api/calendar/earnings?date=YYYY-MM-DD` (all companies that day, pre/after market, EPS forecast).
- A quarter appears only once its 10-Q/10-K is filed (weeks after the earnings call): on 2026-12-04 NVDA's latest SEC quarter still ended 2026-07-26.

### 2026-12-08 — Yahoo search + metadata (WL-001)
- `query1.finance.yahoo.com/v1/finance/search?q=…&quotesCount=10&newsCount=0` works keyless with the app's short UA. Fields: `symbol, longname, shortname, quoteType, exchDisp, isYahooFinance`. It can take several seconds.
- Chart `meta` has everything to build a symbol: `longName` (None for futures → use `shortName`), `instrumentType`, `fullExchangeName`, `priceHint` (= decimals: EURJPY 4, stocks 2). An unknown ticker → HTTP 404.

### 2026-12-04 — Others checked
- Binance (`api.binance.com/api/v3/klines`, `wss://stream.binance.com:9443/ws/<pair>@kline_1m`) and Coinbase (`api.exchange.coinbase.com/products/BTC-USD/candles`) work without keys. Binance has USDT pairs, not USD.
- No free real-time VIX found. Alpaca (IEX only) / Finnhub free tiers = real-time US stocks with keys; Twelve Data streaming is paid.
- TradingView **Advanced Charts** library: NOT allowed for personal/hobby use. **Lightweight Charts** (Apache 2.0) is.

## Chart (Lightweight Charts v5.3.0)

### 2026-12-04
- A full-height histogram as background shading looks striped (gaps between columns). A **series primitive** (`attachPrimitive`, pane view `zOrder: "bottom"`, draw in bitmap space) gives solid bands.
- `series.data()` strips custom fields (like `s`), so keep our own `bars` array.
- `subscribeClick` → `param.hoveredSeries` tells which series was clicked: works for candles (on the body) and line series (±3 px).
- Two clicks <~300 ms apart become a double-click; the second one is not reported as a click (watch this in automated tests).
- Timestamps are shown as UTC → add the browser's offset (`TZ_SHIFT`) to show local time. Whole-hour shifts keep the :00/:30 grid intact.

### 2026-12-04 — lightweight-charts-drawing 0.11.2
- npm tarball `dist/*.umd.cjs` works as a plain `<script>` (global `LightweightChartsDrawing`); it imports only *types* from lightweight-charts, so no second copy of the chart lib. Drop its `//# sourceMappingURL` line when vendoring without the map (avoids a devtools 404).
- Its primitive's `hitTest` returns `externalId: "lwcd:<drawingId>:<cursor>"` → shows up as `param.hoveredObjectId` in `subscribeClick`/crosshair events. That's how to tell a drawing click from a candle click (`hoveredSeries` is still the candle series).
- `add`, `update`, `remove`, `clear`, `importJSON` all fire `change` (with the full list). Guard it during `importJSON`/`clear` so a load doesn't re-save.
- `importJSON` replaces everything; accepts a string or an array. `style` replaces defaults (no merge): always `{ ...defaultStyleFor(kind), ... }`.
- Point times must use the same time base as the series → we store UTC and shift by `TZ_SHIFT` on load/save.

## Dev & ops

### 2026-12-04
- (2026-12-08) A scripted `str.replace` edit that appended code after a line ending in a `//` comment put `localStorage.setItem(...)` **inside the comment** → the last symbol/timeframe silently stopped being remembered. After automated edits, check the joined lines (`grep -n "// .*;  *[a-z]"`).
- (2026-12-08) Drawing engine `add()` / `importJSON` with a **partial `style`** replaces the defaults entirely: a line or rectangle without `color` is drawn invisible. Fill with `{...LightweightChartsDrawing.defaultStyleFor(kind), ...style}` (the browser does this for agent drawings).
- (2026-12-08) Where the engine draws text: lines use `style.text` (+ `textColor`); rectangles/shapes and text tools use the top-level `text`. A `pin` shows its `text` only when **selected** (click), never on hover, so hover text is our own `tip` field + `hitTestKind`. Unknown top-level keys (`tip`) survive `exportJSON`.
- (2026-12-08) A selected `pin` draws a dark bubble with its `text`, or a faint placeholder ("Note" / "Add text") when empty; Luis didn't want it. Switched off without touching data: `LCD.setDefaultStyleOverride(k => k === "pin" ? {fillBackground: false} : {})` **before** creating the manager (agent pins with a partial style get it through `defaultStyleFor`) + `formatLabel: l => l.id === "caption" && l.kind === "pin" ? " " : undefined`. Pins the user saved with a full style keep `fillBackground: true`.
- (2026-12-08) Polling routes after a logout/deleted session answer 401 `{error}`: treat anything without the expected field as "no change" (the agent-layer poller once took a 401 as a new revision and would have emptied the agent drawings on screen).
- (2026-12-08) Hover tests in a background Brave tab: `requestAnimationFrame` is paused (`document.hidden`), so the hover box shows a stale result. `page.bringToFront()` before hover tests, or call `drawingAt()` directly.
- (2026-12-08) The engine fires `textEdit` on a double-click of a text tool (pin, note, …); other kinds fire nothing, so double-click editing needs our own `dblclick` + `hitTestKind`. Its key listener is on `window`: stop key events inside our own text fields, or Backspace/Delete removes the selected drawing.
- (2026-12-08) `SimpleHTTPRequestHandler` sends `Last-Modified` but no `Cache-Control`, so the browser served a **stale `index.html`** after a change (heuristic caching). Static files now get `Cache-Control: no-cache` (revalidate, cheap 304).
- (2026-12-08) Playwright over CDP in Brave: `page.screenshot()` fires a `mouseleave` on the chart (the real cursor position), so hover boxes vanish in screenshots. For a hover screenshot block `mouseleave` in capture phase during the shot.
- (2026-12-08) SQLite `ALTER TABLE … ADD COLUMN` on a live table is fine (default fills old rows), but every positional `INSERT … VALUES (?, ?, ?)` then breaks with "table has N columns". Always name the columns in INSERTs.
- (2026-12-08) Python `sqlite3`: `with con:` only commits/rolls back, it does **not close** the connection. We open with `isolation_level=None` (autocommit) and wrap multi-statement writes in `BEGIN IMMEDIATE … COMMIT` (`db.tx`).
- (2026-12-08) Playwright MCP fails with `ECONNREFUSED 127.0.0.1:9223` when Brave-Pi isn't running → `~/.pi/agent/playwright-brave/launch_brave.sh`, wait ~4 s.
- (2026-12-08) `manage.py user add` without a terminal (agent shell) can't prompt → it prints a random password. That password then sits in the agent's chat log: the owner should change it with `manage.py user passwd`.
- `pkill -f "python3 server.py"` misses the server on Homebrew Python (the process shows as `Python server.py`). Use `kill $(lsof -ti :8765)`.
- Lightweight Charts `timeScale().logicalToCoordinate(L)` returns **0 for a fractional logical index**; whole indexes (also beyond the last bar) work → interpolate between `floor(L)` and `floor(L)+1`.
- `typeof x` does NOT protect against a `let` in its temporal dead zone (still a ReferenceError). Functions defined early may use later `let`s only if they are first called after the declaration ran.
- Nasdaq `reportText` sentences end with a period right after numbers ("is $4.86.") → a `[\d.]+` regex grabs "4.86." and float() fails. Use `\d+(?:\.\d+)?`.
- `requestAnimationFrame` loops **stop in background tabs** (`document.visibilityState === "hidden"`), which includes the Playwright Brave window when it isn't in front. Anything painted only from rAF goes stale there → add a `setInterval` fallback.
- Playwright `waitForFunction(() => fetch(...).then(...))` returns at once: the returned Promise counts as truthy. Poll with `page.evaluate` instead.
- The Brave-Pi window is shared: if Luis uses the app in it during a test, state (`iv.sym`, selected symbol) changes under the test. Re-check `state.id` before asserting.
- Playwright (Brave-Pi over CDP) element clicks can time out with "waiting for element to be stable" when the window is in the background. Use `page.mouse.click(x, y)` or `page.evaluate` instead.

## GitHub

### 2026-12-04
- After an amend + force push, GitHub **still serves the old commit by SHA** (`gh api repos/<r>/commits/<sha>`). Only deleting the repo (or GitHub Support) purges it.
- `gh repo delete` needs the `delete_repo` scope: `gh auth refresh -h github.com -s delete_repo` (device code in the browser; it can run in the background and wait).
- `gh repo create --source . --push` fails with "Unable to add remote origin" when `origin` already exists. The repo is still created → just `git push -u origin main`.

## 2026-12-08: recipes from daily candles
- The app's timeframes have no daily candles; `recipes.py` asks Yahoo for `interval=1d` with `period1/period2` (`pool._yahoo_chart(…, "1d", days)`). Daily bar times = market open in UTC → the bar's **exchange date** needs `meta.gmtoffset` (a pin "on 2025-12-08" matches the bar whose open + offset falls on that day; weekends/holidays → error with the nearest trading day).
- High/low of the window use daily **highs/lows**, not closes; the same window computed from weekly bars would match here, but intraday extremes only show up in daily (or finer) data.

## 2026-12-08: MCP v1
- pi's `mcp.json` header values can be a command: `"Authorization": "!echo Bearer $(security find-generic-password -s investingview-mcp -a pi -w)"` (the command must be the whole value) → the API key stays in the macOS Keychain, never in a config file. `pi mcp list` checks the connection without a session.
- Streamable HTTP without SSE is enough: answer `POST /mcp` with `application/json`, notifications with `202` and no body, `GET /mcp` with `405`. pi connected first try.
- `nohup python3 server.py > log` buffers `print` → the log looks empty; start with `python3 -u` to see `[mcp]` lines live.
- Testing with a real agent: put a TEMP entry with the throwaway account's key (`!echo Bearer $(cat /tmp/…key)`) into `~/.pi/agent/mcp.json`, run `pi -p --no-session "…"` from `/tmp`, then restore the backup of `mcp.json`.

## 2026-12-08: switching symbols
- **Data of the next symbol must never touch the chart of the current one.** Drawings come from SQLite (~20 ms), candles from Yahoo (0.3–1.5 s): drawing them on arrival placed NVDA's lines on PLTR's price scale for a moment, then everything jumped. Same for the P/E column and the live price (`applyLive` pushed the new quote into the old last bar). Fix: fetch in parallel, swap in one synchronous block; keep "shown" (`state`) apart from "clicked" (`want`).
- Verify such fixes by sampling every animation frame during the switch (header, last close, a drawing's price): the fixed version shows exactly two states, old and new.

## 2026-12-08: price scale fit
- Lightweight Charts' right price scale defaults to `scaleMargins {top: 0.2, bottom: 0.1}` and every series on it (also the MA lines) counts for autoscale: on NVDA 1W that left 20% empty above and 22% below the candles (SMA 200 pulled the bottom down). "Candles only" = `autoscaleInfoProvider: orig => cfg.fit ? null : orig()` on the MA series (set once; the function reads `cfg`, so toggling needs only `priceScale().applyOptions({autoScale: true, …})`).
- Dragging the price axis by hand sets `autoScale: false` for good; re-enable it on symbol/timeframe switch.
- Browser test login: Brave's password autofill can overwrite the filled fields → 401. Log in with `fetch('/api/login', …)` from the page instead of typing into the form.

## 2026-12-08: MCP v2 (lessons from the first real agent session)
- An agent works around missing tools: it read the key from the Keychain and called `/api/*` directly (25 watchlist calls, logged `via api`). Watch `manage.py history` for `via api` from an agent: it marks a missing MCP tool.
- Long `instructions` cost tokens in every session: send a short summary, keep the full guide behind a tool.
- In pi, MCP tools run through codemode scripts: `structuredContent` arrives as an object the script can use directly; text-only answers had to be parsed first.
- Batch tools: watchlist/price batches report per-item `failed` (one bad ticker shouldn't block the rest); drawing batches are all-or-nothing (a half-drawn set is worse than an error).
- Drawings without the `<label>:` prefix (made before the recipe ids) are invisible to prefix-based `clear`; `delete_drawings` by exact id covers them.

## 2026-12-08: price line, zoom, test races
- `priceLineColor` colors the dotted line **and** the last-price label on the axis; `""` = the series' bar color.
- Keeping the zoom across symbols: logical ranges are per series length, so store "bars from the right edge" at the live edge, and real times (`getVisibleRange`) when scrolled into history.
- Never start a browser test in the same parallel tool batch as the account setup: the login raced the `set_password` and got 401 (looked like a login bug).

## 2026-12-08: LaunchAgent vs Desktop
- macOS privacy (TCC) blocks programs started by launchd from reading `~/Desktop`, `~/Documents`, `~/Downloads`: the LaunchAgent's python failed with `can't open file …/server.py: [Errno 1] Operation not permitted` (exit 2, KeepAlive retries every 10 s). Terminal and pi work because Terminal was granted access. Autostart needs the code outside those folders or Full Disk Access for the interpreter.

## 2026-12-11: port clash with jobapply
- `~/GitHub/jobapply` (FastAPI) also defaults to **8765**. Whoever starts first gets the port; the other fails, and pi's `investingview` MCP silently reached jobapply instead. Investing View moved to **8790** (`PORT` env still overrides). Before picking a port: `lsof -nP -iTCP -sTCP:LISTEN`. Taken on this Mac: 8765 jobapply, 8767 + 9119 Hermes, 9223 Brave-Pi, 6505 gopeak.
- Cookies on `localhost` are shared across ports (ports don't isolate cookies); ours is named `iv_session`, so logins in both apps don't collide.

## 2026-12-11: how live Yahoo quotes are
- Measured (NVDA, market open, 1 request/s for 20 s): the price changed in 10 of 19 answers (~every 2 s), each request 0.05–0.17 s. "Age 8 s" in a quote = time since the last trade Yahoo knows, not our delay.
- **Yahoo's edge servers answer out of order**: an older snapshot (older `regularMarketTime`) can arrive after a newer one. At 1 s polling the price would jump back and forth, so answers with an older trade time are dropped (server: `fetch_fast_quote`, browser: `newer()`).
- Rebuilding the whole watchlist (`innerHTML`) every second would swallow clicks/drags; the fast lane patches one row in place (`updateRow`).
- Yahoo's limits are unpublished: keep the per-second load to one symbol; on a 429 back off (5 min) instead of retrying.

## 2026-12-11: layout at half-screen widths
- The old grid (`1fr 340px`, fixed 40 px top bar, wrapping buttons) broke below ~1000 px: MA buttons wrapped inside ("SMA" over "50"), the timeframes stacked out of the bar (top −26 px), and under 857 px the page scrolled sideways and cut the watchlist. Fixes: `white-space:nowrap` + `flex:none` on bar items, let the bar itself wrap, give the shrinking job to the status text, and `minmax(0, 1fr)` + `min-height:0` so the chart cell may shrink (grid items default to `min-width:auto`).
- Test sizes with Playwright `page.setViewportSize()` and check `scrollWidth - innerWidth` (sideways overflow) plus the height of each button (> 30 px = wrapped).

## 2026-12-11: menu bar app vs macOS privacy (OPS-001)
- A compiled app bundle (Mach-O main executable + `NSDesktopFolderUsageDescription`) gets the one-time "access the Desktop folder?" prompt; **the python it starts with `Process` inherits that grant** (TCC "responsible process" = the app). So no Full Disk Access and no repo move were needed. Same lesson as `interview_recorder`'s launcher.
- The app reads `server.py` itself before starting python: that read is what shows the prompt, and it blocks until the person answers (the app looked "stuck" until Allow was clicked).
- Quit an `LSUIElement` app from a script: `osascript -e 'tell application id "com.investingview.menubar" to quit'` (runs `applicationWillTerminate`, which stops the server).
- `open` on an already running app calls `applicationShouldHandleReopen` → used as "open the chart (and start the server if it died)".
- Ad-hoc signing changes with every rebuild: macOS may ask for Desktop access again after `ops/install_app.sh`.
- Pin an app to the Dock from a script: `defaults write com.apple.dock persistent-apps -array-add '<dict><key>tile-data</key><dict><key>file-data</key><dict><key>_CFURLString</key><string>file:///Applications/Investing%20View.app/</string><key>_CFURLStringType</key><integer>15</integer></dict></dict><key>tile-type</key><string>file-tile</string></dict>'` then `killall Dock`. An `LSUIElement` (menu bar) app works as a Dock launcher but shows no running dot.
- On macOS 26+ menu bar items have no per-app windows in `CGWindowListCopyWindowInfo`, so a script can't check whether a status item is visible; ask the person (and without Screen Recording permission `screencapture` fails).
- "Menu bar" for Luis can mean the Dock: confirm with a screenshot before building.

## 2026-12-22: quarterly results
- **How long the official report takes after the release** (72 quarters, 9 companies): 50 within a day; SOFI and DELL 1-4 weeks every time; NVDA usually the same evening, but 22 days for Oct 2026; MU and PLTR sometimes 9-15 days.
- The press release (8-K exhibit 99.1) has the GAAP diluted EPS. Replayed on 120 past releases with what the SEC had filed before: no wrong pick, 11 held back (8 of them TSLA: no readable table). Column order differs: Amazon prints last year first.
- `scanner.tradingview.com/symbol?symbol=NASDAQ:NVDA&fields=earnings_fq_h,revenues_fq_h` works from Python without a key; an unknown `exchange:ticker` answers `null`. The fiscal label is TradingView's (NVDA's Oct 2026 quarter = "2026-Q3", MSFT's Sep 2026 = "2027-Q1").
- Sources disagree on EPS: META Q3 2026 = 3.83 vs 6.54 (TradingView, GAAP with a one-time cost) or 7.40 vs 6.52 (Nasdaq, adjusted). We show TradingView's.
- Yahoo's fundamentals and quoteSummary endpoints answer 429 or empty without a session; Nasdaq is no longer used.
- SEC `submissions`: ask with `Accept-Encoding: gzip` (150 KB -> 25 KB); older filings are in extra files (META's recent file starts in 2024).

## 2026-12-22: lists
- **Hiding is not deleting:** the page saves agent drawings by comparing the chart with its last copy. Anything taken off the chart must also leave that copy (`agent.snap`), or the next save deletes it in the database.
- The menu bar app serves the working folder: a half-done `index.html` is live at once, and any `manage.py` call runs migrations on the real database. Build bigger changes in a copy (`rsync` without `.git` and `data`) and stop the app before copying back.

## 2026-12-22: audit
- **Nasdaq (`api.nasdaq.com`) hangs for Python and curl** (even with browser headers) while a real browser gets an answer in 0.2 s. So: short timeout, 1 h pause after a failure, never overwrite saved results with an empty answer, estimate the next date from last year's (+ 52 weeks).
- **Average cost depends on the method.** FIFO matches the broker's average closely; the running average is far off after partial sells. Always FIFO here.
- `json.dumps` writes `NaN`, which `JSON.parse` in the browser refuses: one bad number hid every agent drawing of a symbol. NaN / Infinity are now refused on the way in and never sent out.
- **Time offset per date, not per page:** one fixed offset showed July bars 1 h early in December. In October one local hour repeats (FX, crypto) and must be merged, or the chart rejects the data.
- 2026-12-16 22:30 to 12-17 14:13: the server kept running but could not open its database or pages (cause not proven; a lost macOS Desktop permission fits). A process that runs is not a process that works: check `/api/health`.
- Series markers hover: `param.hoveredObjectId` = the marker's `id`.
