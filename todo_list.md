# Investing View — open situations

> Situations carry their opened date. Solved entries move to the bottom section with their solved date. This file doubles as the project's work log. Never delete a situation; preserve thinking evolution.

## FEATURE-001: Drawing tools (opened 2026-12-04, Luis)

**Situation:** The core reason for the project: TradingView Basic caps drawings at 30 per chart (Luis had 960). We need trendline, horizontal line, rectangle (minimum), unlimited, saved locally, editable like the MAs (click → color + thickness).

**Proposal-1:** Use the MIT plugin `deepentropy/lightweight-charts-drawing` (86 TradingView-style tools, JSON export/import). Vendor it; store drawings per symbol in a local gitignored `drawings/` folder via a new `/api/drawings` route.
**Proposal-2:** Write 3 minimal tools ourselves as series primitives (same technique as the session shading). Smaller and fully understood, but fewer tools.

**Update 2026-12-04:** Proposal-1 chosen; the **engine** is installed and tested (see Solved FEATURE-006). Still open: the drawing **UX**. Luis has his own ideas about how the drawings should work. Wait for them before building any toolbar or style panel. Then test "each one of the drawings" he uses.

**Update 2026-12-04 (Luis):** A manual toolbar is not the priority. The chart is mainly the **base canvas for another LLM** (his finance/investment agent) that draws on it automatically. See FEATURE-007, INTEG-001, FEATURE-008.

## FEATURE-007: LLM-drawn buy zones from discount levels (opened 2026-12-04, Luis)

**Situation:** Luis's finance LLM should, per symbol: (1) take the price over a chosen window (last 2–3 years), (2) compute discount levels from the high of that window (e.g. −10%, −25%, −50%), (3) draw them as price lines plus colored areas: **correct area to buy** vs **incorrect area to buy**. Fully automated, no manual drawing. Luis will provide his exact calculations (open input).

**Proposal-1:** The LLM writes plain drawings (`horizontal-line` + `rectangle`) into `drawings/<id>.json` in the plugin format, tagged `group: "llm-zones"` so they can be replaced in one go without touching Luis's own drawings.
**Proposal-2:** A small "zones" spec per symbol (`zones/<id>.json`: window, levels, colors); the app computes and paints the zones itself. The LLM only edits the spec, so the math lives in one tested place.

## INTEG-001: Access from other folders / other agents (opened 2026-12-04, Luis)

**Situation:** The finance LLM works in another folder on this Mac. It needs to read prices and write drawings/zones/trades here.

**Proposal-1:** HTTP API (server already running): `/api/candles`, `/api/drawings` exist; add the missing write routes. The other agent uses `curl`. Needs the server up (see OPS-001).
**Proposal-2:** A CLI `iv` (e.g. `iv candles NVDA 1W`, `iv zones set NVDA …`, `iv trade add …`) that reads/writes the same files, so no server is needed. Documented in this repo's `AGENTS.md` for the other agent.
**Proposal-3:** Both (the CLI calls `pool.py` directly; the browser uses the API).

## FEATURE-008: Trade markers, position size and PnL (opened 2026-12-04, Luis)

**Situation:** Mark exactly when/where Luis bought or sold, to see how he is doing: per trade the date, price, quantity, amount, **% of the portfolio at that moment**, and **PnL** (per trade + running, realized/unrealized).

**Proposal-1:** Local gitignored `trades.json` (one list, all symbols: date, symbol, side, qty, price, fees, portfolio value at that time). The chart shows buy/sell arrows (Lightweight Charts series markers) with a tooltip; a small panel shows position, average cost and PnL.
**Proposal-2:** Same, but imported from the broker's CSV export instead of entered by hand / by the LLM.

## FEATURE-002: Add/search symbols in the app (opened 2026-12-04, Luis)

**Situation:** The watchlist is edited by hand in `watchlist.json`. Luis wants each person to add/search symbols in the UI later ("another day").

**Proposal-1:** Search box using Yahoo's search endpoint → append to `watchlist.json` via a new POST route. Tradegate `live` ISIN still entered manually.
**Proposal-2:** Same, plus auto-lookup of the ISIN for German listings.

## FEATURE-003: Editable MA period (opened 2026-12-04, Agent)

**Situation:** MA periods are fixed (SMA 50/200, EMA 20/50). Offered as an optional panel field; Luis didn't pick it yet.

**Proposal-1:** Add a "Period" number field to the MA panel, saved in `settings.json`.

## UI-001: Watchlist colors vs inverted candle colors (opened 2026-12-04, Agent)

**Situation:** Luis's candles are up = red, down = green, but the watchlist Chg%/Ext still use green = up, red = down. Asked, not answered yet.

**Proposal-1:** Watchlist colors follow `settings.json` candle colors.
**Proposal-2:** Keep the standard watchlist colors (separate setting).

## DATA-001: VIX only ~15 min delayed (opened 2026-12-04, Agent)

**Situation:** No free real-time VIX source found (Yahoo `^VIX` ~15 min delayed).

**Proposal-1:** Accept the delay (VIX moves slowly).
**Proposal-2:** Paid feed later if needed.

## DATA-002: WTI ~10 min delayed (opened 2026-12-04, Agent)

**Situation:** Yahoo `CL=F` is ~10 min delayed. Lang & Schwarz has "WTI OIL" (id 84114) live, but as line data, not candles; it is also a different instrument (spot/CFD vs front future).

**Proposal-1:** Add an `ls` live source in `pool.py` (like Tradegate) for the last price only.

## DATA-003: Gap on German ETF intraday charts (opened 2026-12-04, Agent)

**Situation:** On 1m/1h, Yahoo `.DE` candles are ~15 min delayed while the live Tradegate price starts a new candle → ~15 min hole of missing candles until Yahoo catches up.

**Proposal-1:** Build the missing 1m candles from Tradegate ticks while the page is open.
**Proposal-2:** Use L&S intraday line data to fill the gap.

## DATA-004: Unofficial endpoints can break (opened 2026-12-04, Agent)

**Situation:** Yahoo, Tradegate (and L&S) are website-internal endpoints. Any change breaks the app silently.

**Proposal-1:** Health check in `python3 pool.py` (already prints a table) + a visible error badge in the UI per symbol.
**Proposal-2:** Fallback source per market (e.g. Coinbase for crypto, Finnhub/Alpaca free tier for US stocks).

## PERF-001: `data/` cache is write-only (opened 2026-12-04, Agent)

**Situation:** `fetch_candles` writes `data/<id>_<tf>.json` but never reads it. Every chart switch refetches everything from Yahoo (1h = 2 years of bars).

**Proposal-1:** Serve from cache when younger than N seconds (1m: 30 s, 1h: 5 min, 1W/1M: 1 h).
**Proposal-2:** Incremental: load cache, fetch only the tail, merge.

## OPS-001: Server must be started by hand (opened 2026-12-04, Agent)

**Situation:** After a reboot the app is down until `python3 server.py` is run.

**Proposal-1:** macOS LaunchAgent that starts it at login.

**Update 2026-12-04:** More important now: the earnings/EPS scheduler (FEATURE-010) only runs while the server runs.

## TEST-001: Post-market tag not verified live (opened 2026-12-04, Agent)

**Situation:** Extended hours were built and tested during pre-market only. Post-market (22:00–02:00 CET) logic (`post` tag, Ext vs today's close, blue band) is untested with live data.

**Proposal-1:** Check NVDA on 1m after 22:00 CET; record the result here.

## LEGAL-001: No LICENSE file (opened 2026-12-04, Agent)

**Situation:** The repo is public without a license, so others may view but not reuse the code. The vendored Lightweight Charts keeps its Apache 2.0 header.

**Proposal-1:** Add MIT. **Proposal-2:** Leave as is (personal project).

# Solved

## RESEARCH-001: Can a self-built chart replace TradingView? (opened 2026-12-04, Luis)
**Situation:** TradingView Basic now caps drawings at 30; Luis wants a minimal personal version with free (ideally real-time) data.
**→ Solution (solved 2026-12-04):** Yes. Tested live: Binance/Coinbase/Yahoo without keys. Lightweight Charts (Apache 2.0) allowed for personal use; Advanced Charts is not. Drawing plugin `lightweight-charts-drawing` (MIT) found.

## DATA-005: Data availability for the watchlist, especially European symbols (opened 2026-12-04, Luis)
**Situation:** Check all 24 watchlist symbols, especially the German ETFs.
**→ Solution (solved 2026-12-04):** 24/24 covered by Yahoo. Xetra/VIX ~15 min delayed, CL=F ~10 min; German ETFs real-time via Tradegate (and L&S). Only VIX has no free real-time source.

## MVP-001: Minimal chart with the watchlist (opened 2026-12-04, Luis)
**Situation:** "Super small MVP": data pool per symbol + basic chart.
**→ Solution (solved 2026-12-04):** `pool.py` + `server.py` + `static/index.html`; watchlist with Last/Chg%/Ext, candles + volume, live last candle, Tradegate `RT` for German ETFs. Fixed Yahoo `range=max` → monthly bars. Commit `2ab2d9d`.

## UI-002: Timeframes 1m / 1h / 1W / 1M (opened 2026-12-04, Luis)
**Situation:** Luis uses exactly these four.
**→ Solution (solved 2026-12-04):** Replaced 5m/15m/1D. Fixed Yahoo's duplicate "live" bar (grid snap intraday, MIN_STEP merge weekly/monthly). Verified 16 symbol×timeframe combos. Commit `2ab2d9d`.

## DATA-006: Extended hours, real time (opened 2026-12-04, Luis)
**Situation:** Watchlist showed yesterday's close while NVDA was moving in pre-market.
**→ Solution (solved 2026-12-04):** Proposal-1: Last = live price + `pre`/`post` tag; 1m/1h include pre/post candles on solid shaded bands (series primitive); 1W/1M stay regular-only. Commit `2ab2d9d`.

## UI-003: Chg% repeated Ext during pre-market (opened 2026-12-04, Luis)
**Situation:** Chg% showed the same number as Ext.
**→ Solution (solved 2026-12-04):** TradingView semantics: Chg% = regular-session day change; Ext = extended-hours move only, empty during regular hours. Verified: NVDA −0.76% / −7.16%. Commit `2ab2d9d`.

## REPO-001: Public repo without the personal watchlist (opened 2026-12-04, Luis)
**Situation:** First push contained Luis's 24 symbols.
**→ Solution (solved 2026-12-04):** `watchlist.json` gitignored, `watchlist.example.json` (5 generic symbols) auto-copied on first run; commit rewritten, repo deleted and re-created (old SHA verified gone). https://github.com/LouisZCode/investing-view, commit `2ab2d9d`.

## FEATURE-004: Moving averages (opened 2026-12-04, Luis)
**Situation:** SMA and EMA, short + long term, toggle buttons.
**→ Solution (solved 2026-12-04):** SMA 50/200 (on), EMA 20/50 (off), legend follows the crosshair, live last point. Values match an independent Python calculation to the cent. Commit `fac381f`.

## FEATURE-005: Click to edit colors/thickness, auto-saved (opened 2026-12-04, Luis)
**Situation:** Click candles → color; click MA line → color + thickness; save automatically.
**→ Solution (solved 2026-12-04):** Settings panel via `hoveredSeries` click + legend labels; auto-saved (debounced) to local gitignored `settings.json` via `/api/settings`. Luis's settings: up red / down green, blue MAs. Verified edit → reload → persisted. Commit `6c2230f`.

## FEATURE-006: Install the drawing plugin (opened 2026-12-04, Luis)
**Situation:** Install the free drawing plugin correctly and test it; no drawing UI yet (Luis designs it later).
**→ Solution (solved 2026-12-04):** `lightweight-charts-drawing` 0.11.2 (MIT, 0 runtime deps) vendored + license + its agent guide in `docs/vendor/`. `DrawingManager` on the candles; `/api/drawings?id=` GET/POST → gitignored `drawings/<id>.json` (UTC times, per symbol, shared by all timeframes); debounced save + `sendBeacon` on page close. Browser-tested: add by code, mouse placement (rectangle), select by click without opening the style panel, candle click still opens it, Delete, reload persistence, symbol switch isolation, timeframe switch keeps drawings, save on immediate reload, 0 console errors. Test drawings removed. Commit `8524008`.

## FEATURE-009: P/E multiple scale beside the price (opened 2026-12-04, Luis)

**Situation:** Luis wants to see, next to the price, which P/E multiple the stock trades at: levels at P/E 5, 10, 15, 20… (price = P/E × EPS). **Reference only**: it must not change candles, MAs or drawings. Data: SEC EDGAR `companyconcept/.../EarningsPerShareDiluted` (free, official, quarterly; tested: NVDA TTM EPS 7.91). Yahoo P/E needs a crumb and was rate-limited (429). Only US-listed companies have this; ETFs, FX, crypto show nothing.

**Proposal-1:** Flat lines at P/E 5/10/15/… from **today's** TTM EPS, labeled on the price axis ("P/E 15"), toggle button. Simple, but wrong for old candles when earnings changed a lot.
**Proposal-2:** Historical P/E bands: stepped lines that follow trailing EPS quarter by quarter (FAST Graphs style), so 2–3 years back shows the real multiple of that time. Toggle button, own color.
**Proposal-3:** Left price axis labeled in P/E instead of price (same scale, label = price ÷ today's EPS).

**Update 2026-12-04 (Luis):** Chosen: a **column beside the price axis**, based on **current** data only (no history). Built as v1 trial: `#pe` column, P/E = price ÷ trailing-12-month diluted EPS (SEC, last 4 quarters), labels at 5x/10x/15x…, badges for the current price and the crosshair; "loss" / "n/a" otherwise. Tested: NVDA 17.4x (137.46 ÷ 7.91), MSFT 23.7x (454.03 ÷ 19.16), RDW "loss", SPY "n/a", 0 console errors. **Waiting for Luis's verdict:** keep, adjust, or try another way. Known limit: EPS updates only when the 10-Q is filed (NVDA's latest available quarter ends 2026-07-26).
**→ Solution (solved 2026-12-04):** v1 column kept (Luis: "that's perfect"). Commits `e3f5f72`, `be47971`.

## FEATURE-010: Earnings "E" markers + schedule for earnings data (opened 2026-12-04, Luis)

**Situation:** Luis wants (1) a small **"E"** on the chart for each earnings date, past ones with the result, the next one before it happens; (2) the earnings dates saved, so the app knows when to fetch new numbers and refresh the P/E. Today the P/E refreshes only by a 12 h in-memory cache (on first view after restart/expiry) and depends on the SEC 10-Q, which can lag the earnings call: NVDA reported 2026-11-17 (8-K) but its 10-Q is not filed yet, so the P/E still uses the July quarter.
Sources tested 2026-12-04: SEC `submissions` 8-K item 2.02 = exact past earnings-release dates (NVDA: 26). Nasdaq `api/analyst/<sym>/earnings-date` = next date when announced (AVGO Dec 9 after close, MSFT Jan 27 estimated, CAKE none yet). Nasdaq `api/company/<sym>/earnings-surprise` = reported EPS **same day** + consensus + surprise % (NVDA Oct-2026 qtr: 2.68 vs 2.47, +8.5%); note this is **adjusted** EPS, the SEC number is GAAP.

**Proposal-1:** Nasdaq dates/results for the "E" markers (hover: EPS vs forecast, surprise %), next date in the header; P/E stays SEC GAAP. In-server scheduler saves `data/earnings.json`, refreshes daily, and re-fetches SEC EPS daily after each earnings date until the new quarter appears.
**Proposal-2:** Proposal-1 + P/E switch: GAAP (SEC, official, lags) vs adjusted (Nasdaq, same day as the call).
**Proposal-3:** SEC only: past "E" markers from 8-K dates, no upcoming date, no forecast.
**Update 2026-12-04 (Luis):** P1 chosen, plus a note in the P/E column of the quarter it is based on ("Jul '26").
**→ Solution (solved 2026-12-04):** `fetch_earnings` (SEC 8-K item 2.02 dates + Nasdaq results/next date) saved in `data/earnings.json`; hourly scheduler thread in `server.py` refreshes what is due (24 h calendar, hourly after a passed date, EPS every 6 h while a 10-Q is pending). Chart: orange "E" under each earnings bar, hover → "E Nov 17 '26 · EPS 2.68 vs 2.47 est. (+8.5%)", next date in the header + dashed "E" in the future area (moved to diamonds above the date axis, see update below), P/E header "Jul '26 ⏳" for NVDA (reported Nov 17, 10-Q not filed). Tested NVDA/MSFT on 1h/1W/1M, SPY (none), 0 console errors. Autostart (OPS-001) not done: the schedule runs while the server runs. Commit `9f05961`.

**Update 2026-12-04 (Luis):** E's moved from under the candles to a strip right above the date axis, as orange diamonds with the "E" inside (tooltip = result). Commit `804f751`.
## DOCS-001: Project memory for future sessions (opened 2026-12-04, Luis)
**Situation:** Need ARCHITECTURE, todo list, learnings and AGENTS.md so any session understands the project.
**→ Solution (solved 2026-12-04):** `ARCHITECTURE.md` (system map + phase ledger), `todo_list.md` (this file), `LEARNINGS.md` (regrouped, dated), `AGENTS.md` (laws, preferences, decisions ledger), Manager + Context Masters installed with zero CMs + `cm-candidates.md`.
