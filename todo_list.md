# Investing View — open situations

> Situations carry their opened date. Solved entries move to the bottom section with their solved date. This file doubles as the project's work log. Never delete a situation; preserve thinking evolution.

## ARCH-001: Personal multi-user app with accounts (opened 2026-12-08, Luis)

**Situation:** Investing View becomes an app with accounts: Luis + maybe a couple of friends, each logs in and has their **own** watchlist, look and drawings. Each user can connect **their own agents** through an MCP server that reads *their* watchlist and draws on *their* symbols. The MCP is for the user's watchlist + drawings, not for driving the chart. Database: SQLite (personal project, no install), schema written so PostgreSQL stays possible later.

Parts (each its own item below): ACCT-001 accounts (done) · WL-001 search + add · WL-002 remove · WL-003 drag to reorder · WL-004 several watchlists (optional) · DRAW-002 agent drawing layer + live refresh · MCP-001 MCP server · MCP-002 API keys in the app · SHARE-001 friends' access · SEC-001 change the generated password.

## WL-005: Bigger search popup when adding symbols (opened 2026-12-08, Luis, later)

**Situation:** The "+" search opens inline in the narrow watchlist panel. It works ("right now it's completely fine"), but a popup would show the results better (more room for names, exchange, type).

**Proposal-1:** Centered popup (like TradingView's symbol search): wide input, results table with symbol · full name · type · exchange, filter chips (All / Stocks / ETFs / Crypto / FX / Indices), keyboard as today. Also opens by just starting to type on the chart.
**Proposal-2:** Keep it in the panel but let it widen over the chart while open.

## WL-006: Follow tools per stock on a list (opened 2026-12-22, Agent, later)

**Situation:** WL-004 gave each list its own symbols, columns and chart elements. The third option offered to Luis was left out: he said Proposal-2 is enough.

**Proposal-1:** Per stock and list: a note, a target price and a "% since I added it" column. `list_items.added_at` exists already; the price on that day comes from the daily candles.

## DRAW-003: Discount-% lines Luis places himself (opened 2026-12-08, Luis)

**Situation:** Luis wants lines that show a discount percentage depending on where he puts them: drag the line, the % on it updates live. The app computes it (not an agent). Open question: discount measured from what? Current price, his average buy price, or the all-time high (or the last high).
**Proposal-1:** A "discount line" = `horizontal-line` with a flag (e.g. `calc: "discount"`); on every change/price tick the frontend rewrites its label `−12.4% · 610.00` from the chosen reference. Reference chosen per line in the double-click editor.
**Proposal-2:** One global reference in settings (e.g. always the current price) and every horizontal line the user draws shows its % automatically.

## MCP-001: MCP server per user for agents (opened 2026-12-08, Luis)

**Situation:** Luis (and later friends) give their own agents access to *their* account: read the watchlist and prices, draw on any symbol. Supersedes INTEG-001.

**Proposal-1:** `mcp_server.py` (stdio, Python stdlib, JSON-RPC by hand: no SDK dependency) that calls the running server's HTTP API with the user's API key (`IV_API_KEY` env). Tools: `list_watchlist`, `get_candles(id, tf)`, `get_quote`, `get_pe`, `get_earnings`, `list_drawings`, `draw_lines` / `draw_zone`, `clear_agent_drawings(id)`, later `add_to_watchlist`. Registered in the agent's `mcp.json` (pi, Claude Code, Claude Desktop). Needs DRAW-002 + the server running (OPS-001).
**Proposal-2:** Same tools as an HTTP MCP endpoint inside `server.py` (`/mcp`, streamable HTTP + bearer key): no local script per agent, works for friends' agents on other machines too (with SHARE-001).

**Update 2026-12-08 (Luis):** The agent must also be able to **add and delete stocks** on the watchlist. Not building the MCP yet; first the list of what the tools give the LLM. Every tool acts only on the account of the API key.

**Planned tool list (v1, to confirm with Luis):**

*Watchlist*
| Tool | Input | Gives the LLM / does |
|---|---|---|
| `list_watchlist` | – | the user's symbols in order: id, name, type, last price, day change %, extended-hours % |
| `search_symbols` | `query` | matches from Yahoo: ticker, name, type, exchange, "already in list" |
| `add_to_watchlist` | `ticker` (e.g. `SAP.DE`), optional `before` | adds it (at the end or before a symbol), returns the symbol id; unknown ticker → clear error |
| `remove_from_watchlist` | `id` | removes it; the user's and the agent's drawings for it are kept (come back when re-added) |
| `move_in_watchlist` | `id`, `before` (id or end) | reorders, same as dragging |

*Market data (read only, any symbol, not only listed ones)*
| Tool | Input | Gives |
|---|---|---|
| `get_quote` | `id` | last price, session (pre/post), day change %, extended-hours price/% |
| `get_candles` | `id`, `tf` (1m/1h/1W/1M), optional `limit` | OHLCV bars (time in UTC + ISO date) |
| `get_pe` | `id` | TTM diluted EPS, P/E now, the quarters used, "10-Q pending" flag (US stocks) |
| `get_earnings` | `id` | past release dates with EPS vs forecast / surprise %, the next date (estimated or confirmed) |

*Drawings (agent layer only, see DRAW-002; the user's drawings are read-only for the agent)*
| Tool | Input | Does |
|---|---|---|
| `list_drawings` | `id` | the user's + the agent's drawings on that symbol (kind, points, label, who drew it) |
| `draw_level` | `id`, `price`, `label`, `color` | horizontal price line (buy level, stop, target) |
| `draw_zone` | `id`, `price_from`, `price_to`, `label`, `color`, optional `time_from` / `time_to` | shaded price area (buy zone / "don't buy" zone) |
| `draw_trend_line` | `id`, two points (date + price), `label`, `color` | trend line |
| `draw` | `id`, a drawing in the plugin's JSON format | any of the 86 tools (fib, channels, text…), for advanced use |
| `delete_drawing` | `id`, `drawing_id` | removes one of the agent's own drawings |
| `clear_agent_drawings` | `id` (or all symbols) | removes everything the agent drew there, the user's drawings stay |

*Later (own items)*: `draw_buy_zones(id, window, levels)` once Luis gives his formulas (FEATURE-007) · `add_trade` / `list_trades` / `get_pnl` (FEATURE-008) · `show_symbol(id, tf)` to switch the open chart (needs a live channel to the browser).

*Never through the MCP*: password, API keys, other users' data, the user's own drawings (only read), settings/colors.

**Dependencies:** WL-002 (the remove endpoint is shared with the ✕ button), DRAW-002 (agent layer + live refresh), OPS-001 (server must run).

**Update 2026-12-08 (Luis):** Architecture of all agent/MCP elements written first (`ARCHITECTURE.md` §11, design only). After building, §11 is updated with how it was actually built.

**Update 2026-12-08 (Luis):** the drawing recipes are guidelines the MCP must give every LLM, and lines must align automatically. → `docs/drawing-recipes.md` is the guide; the MCP sends it as server `instructions` and via `get_drawing_guide`; recipe tools (`draw_trade_pin`, `draw_average_line`, `draw_risk_zones`, `draw_discount_lines`) compute window, high/low, prices, ids, colors and label positions server-side (ARCHITECTURE §11.5).

**Update 2026-12-08 (Luis, P1 = local first, two steps):** looked at Youtube-2-Text: TubeText = one streamable-HTTP `/mcp` URL (pi registers just the URL), ~6 tools with one-line descriptions, safe by design, one-paste setup prompt; Langfuse MCP = per-person registration, keys never committed. Plan: **A)** recipes as code + terminal command → ✅ (`6332c9c`): `recipes.py` + `manage.py draw`, tested on a throwaway account (PLTR identical to the approved picture, live refresh, errors for non-trading day / bad levels / unknown symbol or user). **B)** local-only `/mcp` in `server.py` calling the same `recipes.py`, registered in `~/.pi/agent/mcp.json` by URL + key → next.

**Update 2026-12-08: step B done** (`f644208`): `POST /mcp` in `server.py` + `mcp_tools.py`, 9 tools (`get_drawing_guide`, `list_watchlist`, `get_candles`, `draw_risk_zones`, `draw_discount_lines`, `draw_average_line`, `draw_trade_pin`, `list_drawings`, `clear_drawings`); the guide goes out as `instructions`. Tested: protocol script (initialize, notifications 202, batch, errors, 401 without/with bad key, 403 foreign Origin, 405 GET) + a real `pi -p` agent on a throwaway account (drew zones + discount lines on NVDA, its price 130.80 matched the app's 130.675). Registered as `investingview` in Luis's `~/.pi/agent/mcp.json` (key label `pi`, key in the Keychain), `pi mcp list` → connected, 9 tools. **Still open here:** watchlist-edit tools, quotes/P/E/earnings tools, free-form drawing, stdio bridge (Claude Desktop), friends (SHARE-001).

**Update 2026-12-08: v2** (`540ee25`), from Luis's first real agent session (its own ranked wish list): watchlist tools (`add_symbols`, `remove_symbols`, `set_watchlist_order` → `db.reorder_watchlist`), `get_candles` 1D + `get_daily_closes` (≤ 25 symbols), `draw_trade_pins` (batch; hover = only the text, Luis chose A), `delete_drawings` (exact ids), `clear_drawings` explains "removed 0", `list_drawings` with points, `structuredContent` on every answer, `instructions` cut to ~120 words. Tested: all 16 tools + error cases by script; real pi agent on a throwaway account did today's job (remove 2, reorder, 3 pins, check) in **5 calls**; read-only pi check on Luis's account (13 symbols, PLTR 45 drawings = DB). Backup before: `data/iv.db.bak-2026-12-08-before-MCP-v2`. **Still open:** quotes/P/E/earnings tools, free-form drawing, stdio bridge, friends (SHARE-001).

## MCP-002: Create / revoke agent API keys in the app (opened 2026-12-08, Agent)

**Situation:** Keys exist (`manage.py key add <user> <label>`, table `api_keys`), but friends can't run commands on Luis's Mac.

**Proposal-1:** "Agents" section in a small account menu: create key (shown once, copy button), list (label, last used), revoke.
**Proposal-2:** Keep it CLI-only while only Luis uses agents.

## SHARE-001: How friends reach the app (opened 2026-12-08, Agent)

**Situation:** The server listens on `127.0.0.1` only (this Mac). Friends need a way in, and their agents too. Data sources are free for personal use only (LEGAL-001): sharing with a few friends is still private use; a public site would not be.

**Proposal-1:** Tailscale (private network between your devices and invited friends, free): bind to the Tailscale address, no public exposure, HTTPS via `tailscale serve`.
**Proposal-2:** Each friend runs their own copy (git clone + `manage.py user add`); nothing shared, nothing exposed.
**Proposal-3:** Cloudflare Tunnel to a private URL with Cloudflare Access login in front.

## SEC-001: Change Luis's generated password (opened 2026-12-08, Agent)

**Situation:** The account `luis` was created by the agent with a random password, which therefore appears in the chat log.

**Proposal-1:** Luis runs `python3 manage.py user passwd luis` in his own terminal (asks twice, min. 8 characters, logs out every browser).

**Update 2026-12-08 (Luis):** he had lost the generated password (it can't be read back: only the scrypt hash is stored). At his request the agent set a **short, weak test password he chose** (value not written anywhere in the repo). The generated one from the chat log no longer works. **Still open:** set a real password (`python3 manage.py user passwd luis --show`) **before** the app is reachable by anyone else (SHARE-001) or runs on a network.

**Update 2026-12-08 (Luis):** First try failed (hidden typing, entries didn't match; the temp password still worked). Added `--show` (visible typing, one entry) and an eye button on the login page.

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

**Update 2026-12-08 (Luis):** Direction changed: agents connect through an MCP server **per user** (read that user's watchlist, draw for them). Continued in MCP-001 + DRAW-002.

## FEATURE-002: Add/search symbols in the app (opened 2026-12-04, Luis)

**Situation:** The watchlist is edited by hand in `watchlist.json`. Luis wants each person to add/search symbols in the UI later ("another day").

**Proposal-1:** Search box using Yahoo's search endpoint → append to `watchlist.json` via a new POST route. Tradegate `live` ISIN still entered manually.
**Proposal-2:** Same, plus auto-lookup of the ISIN for German listings.

**Update 2026-12-08 (Luis):** Now part of the accounts work: continued in WL-001 (search + "+" button), WL-002 (remove), WL-003 (drag to reorder).

## FEATURE-003: Editable MA period (opened 2026-12-04, Agent)

**Situation:** MA periods are fixed (SMA 50/200, EMA 20/50). Offered as an optional panel field; Luis didn't pick it yet.

**Proposal-1:** Add a "Period" number field to the MA panel, saved in `settings.json`.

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

## ACCT-001: Accounts: login + Luis's account + move his data into it (opened 2026-12-08, Luis)
**Situation:** First step of ARCH-001: a real database and an account for Luis, so watchlist, look and drawings belong to a user, and agents can later get a key for that user.
**→ Solution (solved 2026-12-08):** `db.py` (SQLite `data/iv.db`, stdlib: users with scrypt passwords, cookie sessions, API keys, shared symbol catalog, per-user watchlist/settings/drawings with a `layer` column for agents), `manage.py` (`user add/passwd/list/del`, `key add`, `import`), `static/login.html`, every `/api` route behind a session or `Authorization: Bearer` key, username + "log out" in the watchlist header. Account `luis` created; his 24 symbols (order kept) + settings imported (old files kept as backup, no longer read). Tested: redirect + 401 without login, wrong password, login/logout in the browser, two accounts fully separate (drawings, watchlist, quotes), API key auth, 0 console errors; test account deleted. Commit `9bc46c5`.

## WL-001: Search a stock and add it to the watchlist ("+" button) (opened 2026-12-08, Luis)

**Situation:** Today symbols can only be added by editing a local `watchlist.json` + `manage.py import`. Luis wants to search a stock in the app and add it, e.g. with a "+" button. Supersedes FEATURE-002.

**Proposal-1:** "+" in the watchlist header opens a search box; Yahoo's keyless search endpoint (`query1.finance.yahoo.com/v1/finance/search?q=`) returns matches (ticker, name, exchange, type) → click one → `POST /api/watchlist` adds it at the end. The catalog entry is built automatically (`id` = short ticker, `name`, `group` from the type, `decimals` 2, FX 5). Already in the catalog → reused.
**Proposal-2:** Same, plus German listings get the Tradegate `live` ISIN automatically (Tradegate search by ticker/ISIN) so they're real-time like SXR8.

**Update 2026-12-08 (Luis):** "continue with the + button" → Proposal-1 built; also: move "log out"/profile to a small line at the bottom of the watchlist.
**→ Solution (solved 2026-12-08):** "+" in the watchlist header opens a search box (Yahoo search, ↑/↓/Enter/click, Escape closes, "✓ in list" for symbols you have). Adding builds the catalog entry from Yahoo chart metadata (name, type, decimals from `priceHint`, clean id like `SAP.DE`→`SAP`), reuses existing entries, rejects tickers without a chart. Account line "Logged in as … · log out" at the bottom of the watchlist. Also fixed: the last symbol/timeframe weren't remembered (the localStorage line had slipped into a comment). Tested with a throwaway account: search, add (NVDA, SAP.DE, EURJPY=X), duplicate, bogus ticker, persists after reload, quotes appear at once, 0 console errors. Tradegate auto-ISIN (Proposal-2) not done. Commit `aef01cb`.

## WL-003: Drag symbols to reorder; a single click opens the chart (opened 2026-12-08, Luis)

**Situation:** Luis wants to move e.g. MSFT above SPY by clicking and dragging; a plain click keeps opening the chart.

**Proposal-1:** Mouse down on a row + move > 5 px = drag (row follows, a line shows the drop position); less = click = open chart. On drop: the row gets `pos` = midpoint between its new neighbours (`watchlist.pos` is REAL for this), one small `POST /api/watchlist/move`. No library.
**Proposal-2:** Same via the native HTML5 drag-and-drop API (less code, but the drag image looks less polished in Brave/Chrome).

**Update 2026-12-08 (Luis):** "let's go for the reordering" → Proposal-1.
**→ Solution (solved 2026-12-08):** Press on a row and move > 5 px = drag: the row follows the mouse (see-through), a blue line shows the drop spot, auto-scroll near the edges, Escape cancels; a plain click still opens the chart. Server `POST /api/watchlist/move {id, before}` changes only the moved row's `pos` (midpoint), renumbers when gaps get tiny. Tested with a throwaway account: last → top, first → end, Escape, click after drag doesn't open, persists after reload, 120 back-and-forth moves (renumber path), 0 console errors. Commit `ef4b253`.

## WL-002: Remove a symbol from the watchlist (opened 2026-12-08, Agent)

**Situation:** Follows from WL-001: what is added must be removable.

**Proposal-1:** Hover a row → small "✕" at the right → removed at once (`DELETE /api/watchlist?id=`). The user's drawings for that symbol stay in the database, so re-adding it brings them back.
**Proposal-2:** Right-click menu on the row (Remove, Move to top, later: Move to list…).

**Update 2026-12-08 (Luis):** Asked for explicitly: deleting stocks from the watchlist goes on the list (this item). Not built yet. The same remove endpoint will serve the agent's `remove_from_watchlist` (MCP-001).

**Update 2026-12-08 (Luis):** "wl-002" → Proposal-1, plus a 6 s Undo (agent's idea, against accidental clicks).
**→ Solution (solved 2026-12-08):** Hover a row → ✕ at its right → removed at once (`POST /api/watchlist/remove`, `db.remove_from_watchlist`); if it was open, the next symbol opens; "X removed · Undo" bar for 6 s (Undo = add + move back to its spot). Drawings and the catalog entry stay. The same function serves the agent's `remove_from_watchlist` (MCP-001). Tested with a throwaway account: hover shows ✕, remove the open symbol, Undo restores the spot, expired undo + reload = gone, drawings kept after removal, removing twice = clear error, 0 console errors. Commit `91d10c9`.

## HIST-001: Status + history for watchlist symbols and drawings (opened 2026-12-08, Luis)

**Situation:** Removing a symbol today deletes its `watchlist` row. Its drawings already stay in the database, but nothing records that the symbol was ever on the list, when it was added or removed, or **who** did it (Luis in the browser, or an AI agent through the MCP). Luis wants:
- every symbol to keep a **status** (active / removed); removed = **hidden** from the watchlist so it doesn't clutter the order, but never lost;
- **drawings perpetual**: they outlive the symbol's removal and come back with it;
- a **date + actor** for every change (user directly vs. agent via MCP, which agent).

**Proposal-1 ⭐:** Soft delete + an append-only history table.
- `watchlist` gets `status` (`active` | `removed`), `added_at`, `added_by`, `removed_at`, `removed_by`. Remove = status `removed` (hidden); re-add = `active` again (at the end, or its old spot).
- New `events` table, never edited or deleted: `time, user_id, actor` (`user` or `agent:<key label>`), `via` (`web` | `mcp` | `cli`), `action` (`watchlist.add / remove / move`, `drawing.add / edit / delete`), `symbol`, `details` (JSON, e.g. the old and new position, or the full drawing before a delete).
- Drawings: never deleted with a symbol (as now); a drawing deleted by hand is still in `events` → can be restored later.
- Later UI: "Show removed (3)" under the watchlist to bring one back; a small history panel per symbol.
**Proposal-2:** Only the status + date/actor columns on `watchlist` (no `events` table). Simpler, but keeps only the last add/remove per symbol, no history of moves or drawing changes.
**Proposal-3:** Event log only, the watchlist rebuilt from events ("event sourcing"). Most complete, but much more code for the same result as Proposal-1.

**Update 2026-12-08 (Luis):** "p1".
**→ Solution (solved 2026-12-08):** Backup `data/iv.db.bak-2026-12-08-before-HIST-001` first. `watchlist` got `status` (active/removed) + `added_at/by`, `removed_at/by` via additive `db.MIGRATIONS`; remove = hidden, re-add = reactivated (drawings untouched). New append-only `events` table: every watchlist add/remove/move/import and every drawing add/edit/delete, with `actor` (`user` or `agent:<key label>`), `via` (`web`/`api`/`cli`, `mcp` later), full drawing copies on delete (restorable). Read it: `python3 manage.py history <name> [symbol]`, `GET /api/history`, hidden list `GET /api/watchlist/removed`. Tested with a throwaway account through an agent key and the browser (add, move, remove, re-add, undo, draw, edit, delete), Luis's 25 symbols migrated unchanged, 0 console errors. Restoring a deleted drawing in the UI is not built yet. Commit `a0e98a5`.

**Update 2026-12-08 (Luis):** No "show removed" view needed: removed symbols stay hidden; to bring one back the user just adds it again (old row, drawings and history return). The "Later UI: Show removed" idea in Proposal-1 is dropped; `/api/watchlist/removed` stays for agents/diagnostics only.

## DRAW-002: Agent drawing layer + live refresh (opened 2026-12-08, Agent)

**Situation:** When an agent draws for a user, two problems appear: (1) the browser keeps drawings in memory and saves the whole array on every change, so a user edit would erase what the agent drew meanwhile; (2) the open chart doesn't notice the agent's new drawings.

**Proposal-1:** Agent drawings live in their own `layer = 'agent'` row (column already in the `drawings` table). The chart shows both layers; the user's edits only write the `user` layer; the agent can clear/replace only its own. The browser checks a cheap `/api/drawings/rev?id=` every 2 s and reloads when it changed.
**Proposal-2:** Same layer split, but agent drawings are read-only in the chart (can't be moved/deleted by hand) and get a small "🤖" in the tooltip.

**Update 2026-12-08 (Luis):** the point is text the agent writes for him, shown on **hover** (not click). Examples: (1, most important) a pin at every buy with date/time + how much that buy raised his portfolio exposure to the stock; (2) the same for sells (how much it reduced it); (3) an average-price line with the number on it; (4) discount-% lines he places himself (→ DRAW-003). He also wants to **edit drawings and change their text**, agent ones included. Chose "P1" (hover text on any agent drawing) + editable.
**→ Solution (solved 2026-12-08):** Two layers in one engine: `user` (saved whole) and `agent` (per drawing via `POST /api/drawings/patch`, so nobody overwrites anybody); agent drawings tagged `group: "agent:<key label>"`. Agents draw today with `POST /api/drawings?id=` + their key (= their own set; the person's layer is refused). New `tip` field = **hover text** (box next to the cursor, gone on leave, with the agent's name). **Double-click** any drawing → editor with "Label" (text on the chart) + "Hover text", applied while typing; agent drawings can be edited/moved/deleted by Luis (logged as `user`, restorable). **Live refresh**: the chart polls `/api/drawings/rev` every 2 s. "Agent N" button in the top bar shows/hides agent drawings (saved). Also fixed: the browser served a stale `index.html` (static files now `no-cache`). Tested with a throwaway account + agent key: buy pin, sell pin, average line, buy zone; hover boxes, edit (one `drawing.edit` event by `user/web`), Delete of an agent drawing (in history), agent drawing appeared live, hide/show, rev stays in sync after own saves, 0 console errors. Commit `b320971`.

**Update 2026-12-08 (Luis):** after test pins on PLTR (red buy, blue sell, hover texts) he saw an "Add text" block when a pin is clicked: he wants **only** the hover text. Fixed: pins are markers only (no engine bubble, blank placeholder, editor shows only "Hover text" for pins); hover box footer now reads "by agent: <name>" (he asked what the "pi" was).

**Update 2026-12-08 (Luis):** test the drawing recipes before the MCP so agents learn them: average-price line (blue, at 80 on PLTR) and **risk zones** = last 2 years' high and low, middle = (high+low)/2; semi-transparent red from the middle to the high (expensive / riskier), green from the middle to the low (less risky), no text. Drawn on PLTR (high 212.94, low 63.40, middle 138.17; window 2024-12-09 → 2026-12-08). Recipes documented in ARCHITECTURE §5 Drawings. Also fixed: the live-refresh poll treated a 401 as a change.

**Update 2026-12-08 (Luis):** "perfect". Last recipe: **discount lines** from the highest price: red −10%, green −25%, green −50%, like the average line but with their own text/colors. Drawn on PLTR from the high 212.94 (2-year high = all-time high): 191.65 / 159.70 / 106.47. All line labels moved to the left edge (centered ones sat on candles/zones). These are fixed agent-drawn lines; DRAW-003 (lines Luis drags himself with a live %) stays open.

**Update 2026-12-08 (Luis):** discount lines should show only the %: no colored price box on the axis, % label on the right of the line. Done (`showPriceLabels: false`, `horzLabelsAlign: "right"`); the average line unchanged.

**Update 2026-12-08 (Luis):** risk zones extend to the left edge too (`extendLeft: true` + `extendRight: true`), so the bands run across the whole chart. Recipe doc + `recipes.py` changed; Luis's PLTR and NVDA zones updated.

**Update 2026-12-08 (Luis):** (1) the average line's label should sit in the middle of the 2-year window (~1 year ago), not at the edge. Done: the average is now a `trend-line` from the window start to today, extended both ways, label centered on that stretch (moves with the chart); its axis price box is off (a trend line shows one per end point = two "80.00"; the number is in the label). (2) All recipe details must reach the LLMs through the MCP as guidelines so they align the lines automatically → written to `docs/drawing-recipes.md` (single source); MCP-001 plan: serve it as `instructions` + `get_drawing_guide`, plus recipe tools that compute the layout server-side.

## UI-002: Symbol switch flickers (opened + solved 2026-12-08, Luis)
**Situation:** clicking a ticker showed the new symbol's drawings briefly on the old chart, then everything re-arranged once the candles arrived. Cause: `select()` drew each part (drawings, P/E, E diamonds, live price) as soon as it loaded; drawings (local DB) arrive before candles (Yahoo).
**Proposal-1 ⭐ (chosen):** load all in parallel, swap in one step. **Proposal-2:** + in-memory chart cache. **Proposal-3:** blank first.
**Solution:** (`047b9c2`) `select()` fetches candles + drawings + earnings + EPS in parallel and swaps everything in one synchronous step; `state` (shown) vs `want` (clicked). Tested frame by frame: PLTR→NVDA shows only two states (old until 259 ms, then new complete); fast double click ends on the last click; timeframe switch keeps the drawings. Also: Luis's NVDA risk zones + discount lines were drawn by a real pi agent through the MCP (`[mcp] luis pi draw_risk_zones ok`).

## UI-003: Empty space above/below the candles (opened + solved 2026-12-08, Luis)
**Situation:** TradingView fits the candles to the chart height; ours left lots of space (measured on NVDA 1W: 20% above, 22% below). Names: "Auto scale (fits data to screen)", "scale margins", "Scale price chart only".
**Proposal-1:** TradingView-like fit always. **Proposal-2:** margins only. **Proposal-3:** + controls in the panel. Luis chose: an **on/off button** to compare.
**Solution:** (`819d0af`) "Fit" button in the top bar, saved as `cfg.fit` (+ `cfg.fitMargins` 10%/8%). On: candles-only autoscale, re-fit on every switch; off: as before. Tested: off 20%/22% → on 10%/8%, survives reload, hand-dragged axis re-fits on a timeframe switch, back off restores 20%/10%.

## UI-005: Purple current-price line (opened + solved 2026-12-08, Luis)
**Situation:** Luis wants the dotted current-price line purple.
**Solution:** (`d54a9ed`) `cfg.candles.priceLine` (default "" = candle color, so other accounts are unchanged); candle panel row "Price line" with swatches + "auto"; Luis's account set to `#ab47bc`. Tested: color applied, auto → candle color, swatch back, survives reload. The axis label turns purple too (library behavior).

## UI-004: Keep the zoom when switching symbols (opened + solved 2026-12-08, Luis)
**Situation:** every symbol switch jumped back to the latest 150 bars, losing the zoom / period Luis had set.
**Solution:** (`d54a9ed`) same timeframe → keep the view: at the live edge the same bar count + right gap (NVDA 44 bars → SPY 44 bars), scrolled into history the same dates (SPY 2022 → AAPL 2022); timeframe change → latest bars as before.

## OPS-002: Port clash with jobapply (opened + solved 2026-12-11, Luis)
**Situation:** Luis couldn't run Investing View while working on jobapply: both default to port 8765; jobapply held it, Investing View was down, and the pi MCP reached jobapply.
**Solution:** (`54d1b7b`) Investing View moved to **8790** (server default, `ops/autostart.sh`, docs, `~/.pi/agent/mcp.json` URL; jobapply untouched). Tested with jobapply still running: 8765 = "Log in · Job Apply", 8790 = Investing View (login, chart, no page errors), pi MCP `connected, 16 tools` on 8790 + read-only call OK.

## UI-006: Faster price for the symbol on the chart (opened + solved 2026-12-11, Luis)
**Situation:** Luis compared with TradingView and saw a lag. Measured: stocks were ≤ 8 s old at Yahoo, but our page polled every 10 s (+ 10 s server cache) → up to ~20 s; VIX 15 min / WTI 10 min are Yahoo's own delay. Options: P1 fast lane for the chart symbol at 1 s, P2 at 2 s, P3 everything at 1 s (block risk).
**Solution:** (`dce01e8`) Luis chose P1 ("if something breaks, we increase it"): `/api/quote` + `pool.fetch_fast_quote` (1 s shared cache, out-of-order guard, 429 → 5 min pause), browser `pollFast` every 1 s while visible. Tested in the browser: NVDA price changed 11 times in 20 s, 0 backward jumps, chart candle = quote in 19 of 20 samples, ~1 request/s, clicking another row works (SXR8 via Tradegate), no page errors. If Yahoo answers 429: raise `FAST_TTL` + the browser interval to 2 s.

## UI-007: Layout scrambles in a smaller window (opened + solved 2026-12-11, Luis)
**Situation:** Luis wants the app full-screen sometimes and in half the screen other times; at smaller sizes the top bar buttons wrapped and stacked, the watchlist kept 340 px and pushed the page sideways (columns cut off).
**Solution:** (`c0f19df`) CSS only: watchlist scales 260–340 px, top bar items never wrap inside, the status text gives way first, then the bar takes a 2nd row; under 700 px the watchlist sits below the chart. Tested at 1440 / 1280 / 960 / 720 / 600 / 420 px wide and 450 px high: no sideways scroll, no wrapped button, all watchlist columns visible, no page errors.

## OPS-001: Server must be started by hand (opened 2026-12-04, Agent; solved 2026-12-11)

**Situation:** After a reboot the app is down until `python3 server.py` is run.

**Proposal-1:** macOS LaunchAgent that starts it at login.

**Update 2026-12-04:** More important now: the earnings/EPS scheduler (FEATURE-010) only runs while the server runs.

**Update 2026-12-08:** Even more important with MCP-001: agents can only reach the account while the server runs.

**Update 2026-12-08 (Luis: "OPS-001", tried):** `ops/autostart.sh install|uninstall|status|restart` writes a LaunchAgent (`com.investingview.server`, RunAtLoad + KeepAlive, log `~/Library/Logs/investingview.log`). **Blocked by macOS privacy (TCC):** a launchd-started python may not read `~/Desktop` → `can't open file …/server.py: [Errno 1] Operation not permitted`. Agent removed again, server restarted by hand. Options for Luis: **Proposal-1:** give the Homebrew Python "Full Disk Access" (2 min, but broad, and likely lost on a Python upgrade). **Proposal-2:** move the repo out of Desktop, e.g. `~/GitHub/investingview` (no permission needed, robust). **Proposal-3:** a login item that opens Terminal with a `.command` file (Terminal already has access; a window opens at login).

**Update 2026-12-11:** Luis asked for a menu bar icon like his `interview_recorder` app, and to run the server only when he opens it. Options: P1 menu bar app ⭐, P2 Dock app, P3 P1 + "open at login". Luis chose **P1**.

**Solution:** (`6108c5b`) `ops/install_app.sh` + `ops/menubar/InvestingView.swift` → `/Applications/Investing View.app`: launching it starts the server and opens the chart, the 📈 menu has Open / status / Restart Server / Open Log / Quit, Quit stops the server; a hand-started server is used and left alone. One-time Desktop prompt (Luis allowed) instead of Full Disk Access. `ops/autostart.sh` removed. Pinned in Luis's Dock (2026-12-11, "working perfectly"); optional later: make it a normal Dock app (running dot + right-click Quit). Tested: server runs as the app's child, Quit frees the port, relaunch, killed server restarts on Open, hand-started server survives Quit, pi MCP connected.

## FEATURE-008: Trade markers, position size and PnL (opened 2026-12-04, Luis)

**Situation:** Mark exactly when/where Luis bought or sold, to see how he is doing: per trade the date, price, quantity, amount, **% of the portfolio at that moment**, and **PnL** (per trade + running, realized/unrealized).

**Proposal-1:** Local gitignored `trades.json` (one list, all symbols: date, symbol, side, qty, price, fees, portfolio value at that time). The chart shows buy/sell arrows (Lightweight Charts series markers) with a tooltip; a small panel shows position, average cost and PnL.
**Proposal-2:** Same, but imported from the broker's CSV export instead of entered by hand / by the LLM.

**Solution (2026-12-22):** (`148eba1`) `trades` + `positions` tables instead of a file; agents fill them (`record_trades`, `set_position`), the existing pins were imported once. Marks, average line and profit panel are computed from them. FIFO, because it matches the broker's average. Not built: % of the portfolio at the moment of each trade.

## UI-001: Watchlist colors vs inverted candle colors (opened 2026-12-04, Agent)

**Situation:** Luis's candles are up = red, down = green, but the watchlist Chg%/Ext still use green = up, red = down. Asked, not answered yet.

**Proposal-1:** Watchlist colors follow `settings.json` candle colors.
**Proposal-2:** Keep the standard watchlist colors (separate setting).

**Solution (2026-12-22):** (`148eba1`) P1: watchlist colors follow the candle colors; switch in the candle panel ("Watchlist: like candles / green = up").

**Update 2026-12-22 (Luis):** percentages stay positive = green, negative = red (P2, without a setting). The switch is removed; only the candles are up = red, down = green.

## PERF-001: `data/` cache is write-only (opened 2026-12-04, Agent)

**Situation:** `fetch_candles` writes `data/<id>_<tf>.json` but never reads it. Every chart switch refetches everything from Yahoo (1h = 2 years of bars).

**Proposal-1:** Serve from cache when younger than N seconds (1m: 30 s, 1h: 5 min, 1W/1M: 1 h).
**Proposal-2:** Incremental: load cache, fetch only the tail, merge.

**Solution (2026-12-22):** (`148eba1`) in-memory cache on the server (last good answer kept) and in the page; candle files are no longer written.

## DATA-004: Unofficial endpoints can break (opened 2026-12-04, Agent)

**Situation:** Yahoo, Tradegate (and L&S) are website-internal endpoints. Any change breaks the app silently.

**Proposal-1:** Health check in `python3 pool.py` (already prints a table) + a visible error badge in the UI per symbol.
**Proposal-2:** Fallback source per market (e.g. Coinbase for crypto, Finnhub/Alpaca free tier for US stocks).

**Solution (2026-12-22):** (`148eba1`) P1: old or delayed prices are marked in the page, failed sources keep the last good value, the menu bar app checks `/api/health`. A second source per market (P2) is not built.

## AUDIT-001: Deep audit: information, position, visuals, MCP, speed (opened + solved 2026-12-22, Luis)
**Situation:** Luis asked for an audit of everything, with focus on nice visuals and fast information when he buys or sells. Found: Nasdaq hangs for non-browser clients (30 s per US stock, and saved earnings were overwritten with blanks), old prices shown without a warning, new week drawn into last week's candle, summer hours 1 h off, one NaN price hid all drawings of a symbol, red with five meanings, no position data, 16 h outage on 2026-12-16 with nothing visible.
**Solution:** (`148eba1`) Luis chose all five proposals: P1 reliability, P2 position panel, P3 clearer chart, P4 MCP v3, P5 speed. Tested with `tests/test_core.py` and in the browser on a copy of the database. Later options: Yahoo WebSocket for the whole watchlist, library updates (charts 5.4.0, drawing 0.12.2 with a breaking rename).

## WL-004: Several watchlists per user (opened 2026-12-08, Agent, optional)

**Situation:** Luis spoke of "creating the watchlists". Today each user has exactly one list. Not confirmed that several are wanted.

**Proposal-1:** Keep one list (simplest).
**Proposal-2:** Named lists (e.g. "Core", "Crypto", "Ideas") with a switcher above the table; `watchlist` gets a `list_id`.

**Update 2026-12-22 (Luis):** today's list is his portfolio, so call it Portfolio; clicking the name should offer new lists with other stocks, each flexible in which elements it shows. Options: P1 lists, P2 lists + own look, P3 + notes, target price and "% since added". He chose **P2**.

**Solution (2026-12-22):** (`24444e9`) `lists` + `list_items`; name menu + "Edit" panel (columns, chart elements, order, remove with Undo); agents can do the same through MCP. VIX, WTI and SPY stay in Portfolio. How it works: `ARCHITECTURE.md` §7.1. Not built: P3 (note, target price, % since added), open for later as WL-006.

## FEATURE-011: Quarterly results: P/E on time, beat / miss on the diamonds (opened + solved 2026-12-22, Luis)

**Situation:** Are the quarterly results and the P/E on time and reliable? Found: the P/E waited for the official SEC report (hours to 4 weeks after the release), an open chart never refreshed it, and Nasdaq (beat / miss, next date) no longer answered.

**Proposal-1:** Faster SEC checks + open charts update by themselves.
**Proposal-2:** P1 + EPS from the press release until the official report is in.
**Proposal-3:** P2 + a results card (revenue and earnings vs last year, outlook added by the agent).

**Update 2026-12-22 (Luis):** P2, plus hover with expected vs actual EPS and revenue like TradingView, and the diamond green (both beat), red (both missed) or yellow (mixed).

**Solution (2026-12-22):** (`b140c5f`) as above; TradingView's symbol data replaces Nasdaq. How it works: `ARCHITECTURE.md` §6. **To check at the first real reports (late January 2027):** how fast TradingView shows a new result, and the P/E on the evening itself.
