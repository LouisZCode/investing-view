# AGENTS.md — Investing View

Rules for any agent working in this repo. Read these first, in this order:
1. `ARCHITECTURE.md`: how the system is built and connected (start with "How it works in 2 minutes"; lists = §7.1, agents = §11)
2. `todo_list.md`: open situations (dated) + Solved log = project progress
3. `LEARNINGS.md`: traps and quirks already discovered (read before touching data sources)
4. For drawing work: `docs/vendor/lightweight-charts-drawing/SKILL.md` (the plugin's own guide, matches the vendored version) + `docs/drawing-recipes.md` (the agreed recipes; agents draw only these unless Luis asks otherwise)

## Current goal (updated 2026-12-22)
A minimal, personal TradingView replacement with **no account limits** that doubles as the **canvas for Luis's finance LLM**.
Done so far: watchlist, candles, extended hours, MAs, style panel, drawing engine (no toolbar), P/E column, earnings diamonds + hourly schedule, **accounts** (SQLite, login, per-user watchlist/settings/drawings).
Direction (2026-12-08): a **personal multi-user app**: Luis + maybe a few friends, each with their own watchlist, drawings and agents. Agents connect through an **MCP server per user** (API key) to read that user's watchlist and draw on their symbols.
Done 2026-12-08: watchlist editing (WL-001 add via "+", WL-002 remove with Undo, WL-003 drag), HIST-001 status + history (who/when/what, perpetual drawings), DRAW-002 agent layer + hover text + text editor, drawing recipes (`docs/drawing-recipes.md`, `recipes.py`, `manage.py draw`), **MCP v2 local** (`/mcp`, 16 tools incl. watchlist editing + batch pins, registered in Luis's pi).
Done 2026-12-11: purple price line (UI-005), zoom kept on symbol switch (UI-004), port **8790** (OPS-002, jobapply has 8765), chart symbol price every **1 s** (UI-006 fast lane), layout follows the window size (UI-007), **menu bar app** `/Applications/Investing View.app` pinned in Luis's Dock (OPS-001: open = server + chart, Quit = server off).
Done 2026-12-22 (AUDIT-001): price freshness + health check + backups, **positions and trades** (`portfolio.py`), MCP v3, chart cache, offline tests. **Lists** (WL-004): Portfolio + any others, each with its own columns and chart elements; MCP 25 tools. **Quarterly results** (FEATURE-011): P/E from the press release until the SEC report is in, diamonds green / yellow / red = EPS + revenue vs forecast. **Luis's color code stays as he chose it** (buy / expensive = red, sell / average = blue, cheap = green; `docs/drawing-recipes.md`): don't change it.
Next candidates (Luis picks): DRAW-003 discount-% lines Luis drags himself · WL-005 search popup · FEATURE-007 buy zones (waits for his formulas).
The drawing toolbar (FEATURE-001) is low priority: the LLM draws; Luis designs any manual UX himself.

## Project laws
1. **No dependencies.** Backend = Python stdlib only. Frontend = one `static/index.html` + vendored Lightweight Charts. No npm, no build step, no CDN at runtime.
2. **Personal data never reaches git.** All user data lives in `data/iv.db` (SQLite); `data/` and the legacy `watchlist.json`, `settings.json`, `drawings/` are gitignored. The repo ships only `watchlist.example.json` + defaults in code. Before every push: `git check-ignore data/iv.db watchlist.json settings.json drawings/x.json`. **Tests use a throwaway account** (`manage.py user add ivtest`, then `user del ivtest`), never Luis's account; never print or commit passwords/API keys.
3. **The repo is public.** No personal watchlist (the list itself), keys, or account data in tracked files. Single well-known tickers as test examples in docs are fine.
4. **Personal use only.** Data comes from unofficial endpoints (Yahoo, Tradegate, TradingView symbol data) plus the official SEC EDGAR API (needs a real contact email in the User-Agent, read at runtime from local `git config user.email`, never committed). Keep request rates gentle (quotes cached 10 s server-side). Never add a paid/licensed library that forbids personal use (TradingView Advanced Charts is NOT allowed).
5. **TradingView semantics for the watchlist.** Chg% = regular-session day change; Ext = extended-hours move only, empty during regular hours. Don't "fix" this into a total change.
6. **Settings are data, not code.** User-visible look (colors, thickness, on/off) goes into `DEFAULTS` + the user's `settings` row via the panel, never hard-coded per user.
10. **Everything per user goes through `db.py`.** Every `/api` data route acts on the authenticated user (`user["id"]`); market data (quotes, candles, EPS, earnings) stays shared. Schema changes = `CREATE TABLE IF NOT EXISTS` + `db.MIGRATIONS` (additive only); back up `data/iv.db` first; never drop user data without Luis's OK. **Nothing user-made is hard-deleted:** watchlist rows get `status = removed`, every change is logged to the append-only `events` table with `who` (actor + via). New write paths must pass `who`.
7. **Test in the browser before claiming done.** Run `python3 -m unittest discover tests` first. Restart the server (`kill $(lsof -ti :8790)`, then `python3 server.py`, or `open "/Applications/Investing View.app"` to hand it back to the menu bar app), load the page, check the console for errors, verify the feature. Numbers in reports must come from the running app or files, not memory.
8. **Doc law.** A change that alters how the system works updates `ARCHITECTURE.md` in the same commit. A new trap/quirk goes to `LEARNINGS.md` (dated). A finished situation moves to Solved in `todo_list.md` with date + commit.
9. **No CLAUDE.md with content.** Rules live here.

## Owner preferences (Luis)
- Candles: **up = red, down = green** (buys great companies when they fall). Stored in his account's settings, not in defaults. **Percentages are the opposite: positive = green, negative = red**, always; never tie them to the candle colors.
- Moving averages in **blue** tones. SMA 50 / SMA 200 on by default.
- Timeframes used: 1m, 1h, 1W, 1M.
- Workflow: explain first, present numbered proposals, wait for approval; then implement, test, commit + push.

## Decisions ledger (append-only)
| Date | Decision | Why |
|---|---|---|
| 2026-12-04 | Build own chart instead of paying TradingView | Basic plan capped drawings at 30 (owner had 960) |
| 2026-12-04 | Lightweight Charts v5.3.0 (Apache 2.0), vendored | Free for personal use; Advanced Charts forbids personal use |
| 2026-12-04 | Yahoo for candles/quotes, Tradegate for real-time German ETFs | All 24 watchlist symbols covered free; Xetra on Yahoo is ~15 min delayed |
| 2026-12-04 | Python stdlib server as CORS proxy | Browsers can't call Yahoo/Tradegate directly; zero install |
| 2026-12-04 | Timeframes 1m / 1h / 1W / 1M only | Owner's actual usage |
| 2026-12-04 | Extended hours = Proposal-1: live price + pre/post tag, shaded pre/post candles on 1m/1h only | Owner choice |
| 2026-12-04 | Watchlist moved to gitignored `watchlist.json`; first commit rewritten and repo re-created | Owner's list must not be public |
| 2026-12-04 | MAs: SMA 50/200 + EMA 20/50, toggle buttons | Short + long term per type |
| 2026-12-04 | Look saved in local `settings.json` (not browser storage) | Survives browser changes; per-person like the watchlist |
| 2026-12-04 | Manager + Context Masters installed with **zero** CMs | Project young (3 files, 1 session); CMs are earned, not planned |
| 2026-12-04 | Drawing engine = `lightweight-charts-drawing` 0.11.2 (MIT), vendored; drawings per symbol in local `drawings/<id>.json`, shared across timeframes, UTC times | Free, 86 TV-style tools, no deps; same "local file" model as watchlist/settings |
| 2026-12-04 | P/E column beside the price axis = price ÷ current TTM diluted EPS (SEC EDGAR); current data only, reference only | Luis wants to see the multiple at each price to judge how much cheaper a buy is; SEC is free/official, Yahoo P/E needs a crumb (429) |
| 2026-12-04 | Earnings: SEC 8-K dates + Nasdaq results/next date, hourly scheduler inside `server.py`, P/E stays on SEC GAAP (adjusted EPS only shown as the earnings result) | Luis: "E" markers + knowing when to refresh the P/E; one process, no cron |
| 2026-12-08 | Accounts on **SQLite** (stdlib `sqlite3`, `data/iv.db`), not PostgreSQL; login with cookie sessions, API keys for agents; shared market data, per-user watchlist/settings/drawings | Luis: personal project for him + a few friends, each with their own agents via MCP; SQLite keeps "no dependencies" |
| 2026-12-08 | HIST-001 P1: soft delete (`watchlist.status`) + append-only `events` history with actor (`user` / `agent:<key>`) and channel (`web` / `api` / `mcp` / `cli`); drawings perpetual, deleted drawings restorable from `events` | Luis: removed stocks must not clutter the list but nothing may be lost; must see when and whether he or an AI changed something |
| 2026-12-08 | No "show removed" view: removed symbols stay hidden; re-adding with "+" (or an agent) is the only way back | Luis: keep the UI simple; adding again already restores row, drawings and history |
| 2026-12-08 | DRAW-002: agent drawings on their own layer, **hover text** (`tip`) instead of click, everything editable by the person (double-click: label + hover text), live refresh 2 s, "Agent N" show/hide | Luis: agents write buy/sell pins with exposure change, average-price lines; text appears on mouse-over; he must be able to change it |
| 2026-12-08 | Drawing recipes (buy/sell pins, average line, 2-year risk zones, discount lines) fixed in `docs/drawing-recipes.md`; the MCP serves it as guidelines + recipe tools compute the layout | Luis: tested on PLTR, "perfect"; LLMs using the MCP must draw them the same way, aligned automatically |
| 2026-12-08 | MCP v1 = local only, `POST /mcp` inside `server.py` (streamable HTTP, JSON answers, hand-written JSON-RPC, no SDK), registered in pi by URL; agent key kept in the macOS Keychain and read by the `!command` header; v1 tools = guide + watchlist + candles + the 4 recipes + list/clear | Luis: "something simple that first runs locally and I can test"; same pattern as TubeText (one `/mcp` URL, few tools, one-paste test prompt); keys never in files |
| 2026-12-08 | MCP v2: watchlist editing, daily prices, batch pins, delete by id, structured answers, short instructions; **pin hover = only the agent's text** (option A) | Luis's first real agent session: 25 direct API calls for the watchlist, 39 pin calls, unwanted "BUY · date @ price" header; Luis chose P2 (all) + A |
| 2026-12-11 | Port **8790** instead of 8765 | jobapply also uses 8765; both projects must run side by side; moving Investing View touches only this repo |
| 2026-12-11 | Fast lane: the chart's symbol polls every **1 s** (watchlist stays 10 s), 429 → 5 min pause | Luis wants to see the price move like on TradingView; Yahoo changes ~every 2 s; only one symbol fast keeps the load gentle (law 4). If it breaks: go to 2 s |
| 2026-12-11 | Menu bar app (`ops/install_app.sh`, Swift) starts/stops the server; no LaunchAgent | Luis: one click to open, nothing running when not used; a real app bundle gets the Desktop permission (TCC) that blocked the LaunchAgent. Swift is macOS tooling outside the app itself, so law 1 (stdlib + one HTML) still holds |
| 2026-12-22 | Trades are data (`trades`, `positions`), not pins; marks, average line and profit are computed; FIFO; the broker's own numbers win | Luis approved the audit's 5 proposals; pins carried shares only as text; FIFO matches the broker |
| 2026-12-22 | One meaning per color: red/green = price only, orange = expensive, cyan = cheap, white = own trades/average, blue = MAs; watchlist follows the candle colors (switchable) | Red had five meanings; average line and SMA 200 were the same blue |
| 2026-12-22 | Back to Luis's color code: buy = red, sell = blue, average = blue, discount lines under 25% = red; zones stay orange / cyan | Luis: those colors were chosen psychologically; the new white / grey / orange lost that |
| 2026-12-22 | Zones and the −25% / −50% lines too: expensive = red, cheap = green (all original recipe colors again) | Luis asked for the full original code |
| 2026-12-22 | Several lists; the main one is "Portfolio" and stays; on/off of chart elements belongs to the list, colors to the user | Luis: watch other stocks separately, each list with the elements he wants |
| 2026-12-22 | Watchlist and legend %: positive = green, negative = red, fixed; candles keep up = red, down = green | Luis: the % must stay standard; the audit had tied it to the candle colors |
| 2026-12-22 | P/E may use the EPS of the press release until the SEC report is filed, only if last year's number next to it matches the SEC; else it stays old and says so (⏳) | Luis chose P2: on time, but a wrong P/E is worse than a late one |
| 2026-12-22 | Beat / miss + forecasts from TradingView's public symbol data instead of Nasdaq; diamond green = both beat, red = both missed, yellow = mixed | Luis wants it like TradingView; Nasdaq stopped answering and has no revenue; unofficial, a few requests a day |

## Manager & Context Masters organization (installed 2026-12-04)

One Manager (the session agent) talks to the owner. Context Masters (CMs) are small, isolated specialists in `.pi/agents/`. Knowledge lives in files, never sessions.

### Roster
| CM | Domain | Knowledge area | Model |
|---|---|---|---|
| *(none yet)* | | | |

Ladder: work is done at Manager level until a domain earns a CM (≥2 triggers in `cm-candidates.md`). First candidate: **data sources** (`pool.py`).

### Laws
1. **CM-first**: before editing files in a CM's domain, spawn that CM's brain first; implement inside its checklist; declare deviations in one line. Exempt: read-only work, typo fixes, doc/git upkeep, test runs.
2. **Isolation**: every CM carries `isolated: true` + `model: zai-coding-cn/glm-5.3-flash` (overrides are owner-decided, recorded here).
3. **Verification**: a CM's report is a claim; the Manager checks the files.
4. **Use + evaluate**: the Manager delegates domain work to CMs and periodically tasks each CM to audit its own domain (does the knowledge area match reality? are the learnings current?).
5. **New-area radar**: recurring work outside every CM's domain gets logged in `cm-candidates.md`; ≥2 triggers → promotion proposal to the owner at task end.
6. **Naming**: "Context Masters", never "Masters".

Full pattern: the `manager-and-context-master-organization` skill (user scope).
