# Investing View

Minimal personal chart viewer: your watchlist + candles, free data, no account limits.

## Run
    python3 manage.py user add <name>   # once: create your account (asks for a password)
    python3 server.py                   # then open http://localhost:8790 and log in

**Mac menu bar app (optional):** `sh ops/install_app.sh` builds **Investing View.app** into `/Applications`. Open it (Spotlight: "Investing View") → the server starts and the chart opens; a 📈 icon in the menu bar has *Open Investing View*, *Restart Server*, *Open Log* and *Quit* (Quit stops the server, so nothing runs in the background when you don't use it). First launch asks once for access to the Desktop folder: click Allow. To start it from the Dock: drag **Investing View** from Applications into the Dock (it's a launcher there: no running dot, quit from the 📈 menu).

Every account has its own watchlist, look and drawings, stored in `data/iv.db` (SQLite, local, gitignored). New accounts start with the symbols in `watchlist.example.json`. Change your password: `python3 manage.py user passwd <name>` (add `--show` to see what you type). The login page has an eye button to show the password.

Timeframes: **1m** (7 days) · **1h** (2 years) · **1W** · **1M** (full history).

Extended hours (US stocks/ETFs): watchlist **Last** = live price with a `pre`/`post` tag, **Chg%** = regular-session day change (TradingView-style: pre-market shows yesterday's, regular shows today's live, post keeps today's final), **Ext** = extended-hours move vs the regular close, empty during regular hours. 1m/1h charts include pre/post candles on shaded bands (orange = pre, blue = post); 1W/1M stay regular-session only.

Moving averages: **SMA 50 / SMA 200** (on by default) and **EMA 20 / EMA 50** (off), each with an on/off button in the top bar (remembered in the browser). The legend top-left shows their values, following the mouse. Calculated in the browser from the loaded candles, so they work on every timeframe and update live.

**Customize the look:** click a candle or a moving-average line (or its name in the legend) to open a small panel: candles = up/down color, lines = color + thickness. Every change applies instantly and auto-saves to your account, so it survives restarts and browser changes.

**Lists:** click the name at the top right (**Portfolio ▾**) to switch lists or make a new one. **Edit** next to it changes the open list: its name, its columns (up to 4: today, pre/post, your profit, distance from the 2-year high, P/E, days to earnings), what the chart shows (trades, zones, discount lines, earnings, P/E column, volume, moving averages) and its place. The on/off buttons above the chart also belong to the open list. A symbol can be on several lists; its drawings and trades are the same everywhere. In a narrow window the 4th column is hidden.

**Your position:** under the watchlist: profit, shares × average cost, worth now, place in the 2-year range, P/E, next earnings and the total of all positions. On the chart: red ▲ = you bought in that candle, blue ▼ = you sold (hover for shares and price), dashed blue line = your average. Trades come from your agents (`record_trades`) and are computed first in, first out. "Trades N" in the top bar hides them.

**Is this price fresh?** Top right: *Live*, *Delayed 15 min*, *Closed* or *⚠ Old price*. Rows without an update for 45 s go grey.

**Keys:** ↑ / ↓ = previous / next symbol, 1–4 = timeframe.

**P/E column:** right of the price axis, for US stocks: P/E = price ÷ earnings per share of the last 4 quarters (SEC filings, or the press release until the filing is in). Labels at 5x, 10x, 15x…, a badge for the current price and one that follows the cursor. Hover the "P/E" header for the EPS and quarter used. ETFs/FX/crypto show "n/a", loss-making companies "loss".

**Earnings:** a diamond **◆E** right above the dates for each quarterly release: **green** = earnings per share and revenue both beat the forecast, **red** = both missed, **yellow** = one of each (or no data). Hover it for the numbers. The next date sits after the company name ("E Feb 3 '27 (est.)") and as a dashed diamond; hover it for the forecasts. While the app runs it looks for new releases every 5 minutes around the expected date. The P/E then uses the company's press release at once ("PR" in the P/E header) until the official SEC report is filed; ⏳ = reported, but the number could not be read safely, so the P/E is still one quarter old.

**Drawings:** the drawing engine ([lightweight-charts-drawing](https://github.com/deepentropy/lightweight-charts-drawing), MIT, 86 TradingView-style tools) is installed; a toolbar is coming. Until then a tool can be armed from the browser console, e.g. `iv.drawings.setTool("trend-line")`, then click twice on the chart. Drawings are saved per symbol and shared by all timeframes.

**Texts on drawings:** **double-click** any drawing to edit its *Label* (text shown on the chart, e.g. "Avg 596.20" on a line) and its *Hover text* (appears in a box only while the mouse is over the drawing, e.g. a buy pin's date, size and exposure change).

**Price line:** the dotted current-price line has its own color: click a candle → "Price line" (or "auto" = the candle's up/down color).

**Live price:** the stock on the chart updates every second (while the tab is visible); the rest of the watchlist every 10 s. VIX (~15 min) and WTI (~10 min) are delayed by Yahoo itself.

**Any window size:** full screen, half screen or smaller: the watchlist narrows with the window, the top bar takes a second row when needed, and under 700 px the watchlist moves below the chart.

**Zoom stays:** switching to another symbol keeps your zoom: looking at the latest candles → the same number of candles; scrolled back in time → the same dates. Changing the timeframe jumps to the latest candles.

**Fit:** the **Fit** button in the top bar fits the price scale to the candles you see (10% space above, 8% below; the moving averages don't stretch it), like TradingView's "Auto (fits data to screen)". Click again for the previous view (more space, MAs included). Your choice is saved. Dragged the price axis by hand? Switching symbol or timeframe fits it again (or double-click the price axis).

**Agent drawings:** your AI agents draw on their own layer, so they never overwrite your drawings and you never overwrite theirs. What an agent draws shows up on the open chart within ~2 seconds. You can still move, edit or delete agent drawings (it's all in the history). The **Agent N** button in the top bar (only when there are agent drawings) hides or shows them. **How agents should draw** (buy/sell pins, average line, risk zones, discount lines: colors, labels, layout) is fixed in [`docs/drawing-recipes.md`](docs/drawing-recipes.md); the MCP server hands that guide to every agent.

**Connect an AI agent (MCP, local):** the server has an MCP endpoint at `http://localhost:8790/mcp`. Give each agent its own key and keep it in the Keychain:
```
KEY=$(python3 manage.py key add luis pi) && security add-generic-password -U -a pi -s investingview-mcp -w "$KEY" && unset KEY
```
Register it in the agent's MCP config (pi: `~/.pi/agent/mcp.json`):
```json
"investingview": {"url": "http://localhost:8790/mcp",
  "headers": {"Authorization": "!echo Bearer $(security find-generic-password -s investingview-mcp -a pi -w)"}}
```
Check with `pi mcp list`, then paste this into the agent: *"Use the investingview MCP server: list your tools, then draw the 2-year risk zones and the discount lines on NVDA and tell me where it trades relative to them."* Tools (25): lists, `get_symbol_overview`, positions and trades, watchlist (list, search, add, remove, set the order in one call), prices (candles incl. daily, daily closes for up to 25 symbols at once), the 4 drawing recipes (incl. many buy/sell pins in one call; a pin's hover shows exactly the agent's text, e.g. "5% → 8%"), list / delete / clear drawings, and the full drawing guide. Everything an agent changes is tagged with its name and logged.

**Draw the recipes from the terminal** (the same code the MCP tools use; shows up on the open chart within ~2 s):
```
python3 manage.py draw luis zones PLTR                 # 2-year risk zones
python3 manage.py draw luis discount PLTR              # −10 / −25 / −50 % from the 2-year high (or e.g. 10,20,30)
python3 manage.py draw luis avg PLTR 80                # average buy price line
python3 manage.py draw luis buy PLTR 2025-12-08 181.49 "0% → 5%"   # hover shows exactly the text
python3 manage.py draw luis list PLTR                  # what agents drew there
python3 manage.py draw luis clear PLTR pins            # zones | discount | avg | pins | all (kept in the history)
python3 manage.py draw luis delete PLTR cli:avg        # by exact id (see list)
```
They are drawn as agent "cli"; add `--as pi` to draw as (and update) the agent "pi".

No dependencies (Python stdlib + vendored TradingView Lightweight Charts v5.3.0, Apache 2.0).

## Adding symbols
Click **+** at the top of the watchlist, type a name or ticker (e.g. "nvidia", "SAP.DE", "bitcoin", "EURJPY"), pick a result with the mouse or ↑/↓ + Enter. It's added at the end and opens. Symbols already in your list show "✓ in list". **Reorder:** press on a row and drag it up or down (a blue line shows where it lands; Escape cancels). A plain click still opens the chart. **Remove:** hover a row and click the ✕ at its right; "Undo" appears at the bottom for 6 seconds. Your drawings on that symbol are kept and come back if you add it again.

**History:** every change (add, remove, move, drawings) is recorded with the date and **who** did it: you in the browser, or an AI agent through its key. See it with `python3 manage.py history <name>` (add a symbol to filter, e.g. `… history luis NVDA`). Removed symbols are only hidden, never deleted; a drawing you delete is kept in the history and can be restored. Your username and "log out" sit at the bottom of the watchlist.

## Symbol format (catalog / bulk import)
A whole list can also be loaded from a local `watchlist.json` (same format as `watchlist.example.json`, gitignored) with `python3 manage.py import <name>`. It replaces that account's watchlist in this order and leaves its look and drawings alone. One entry per symbol:

```json
{"id": "AAPL", "name": "Apple", "group": "us-stock", "yahoo": "AAPL", "decimals": 2}
```

| Field | Meaning |
|---|---|
| `id` | Short label shown in the watchlist |
| `name` | Full name (header + tooltip) |
| `group` | Free text, for your own grouping |
| `yahoo` | Yahoo Finance ticker, e.g. `AAPL`, `^VIX`, `CL=F` (WTI), `EURUSD=X`, `BTC-USD`, `EXS1.DE` (Xetra) |
| `decimals` | Price decimals (FX: 5) |
| `live` *(optional)* | Real-time override for German-listed ETFs/stocks: `{"source": "tradegate", "isin": "<ISIN>"}` |

## Files
| File | What |
|---|---|
| `data/iv.db` | **Your** accounts, watchlists, look and drawings (SQLite, local only, gitignored). Back it up. |
| `manage.py` | Accounts: `user add / passwd / list / del`, `key add` (agent key), `history`, `import`, `draw` (drawing recipes) |
| `recipes.py` | The drawing recipes as code (used by `manage.py draw` and the MCP tools). |
| `mcp_tools.py` | The MCP server for agents (`POST /mcp`): protocol + tools. |
| `db.py` | Database layer (stdlib `sqlite3`) |
| `watchlist.example.json` | Starter watchlist for new accounts |
| `pool.py` | Fetchers (Yahoo candles/quotes, Tradegate live). `python3 pool.py` = fill `data/` + print table. |
| `server.py` | Local proxy + static server (browsers can't call Yahoo/Tradegate directly). |
| `static/index.html` | Chart + watchlist UI. `static/login.html` = login page. |
| `docs/drawing-recipes.md` | The agreed drawing recipes for agents (guidelines the MCP serves). |
| `data/` | Cached candles per symbol/timeframe (gitignored). |

## Data sources (personal use only, unofficial endpoints)
- **Yahoo Finance**: candles, quotes, pre/post-market (Ext). Xetra (`.DE`) and `^VIX` ~15 min delayed, `CL=F` ~10 min; US stocks, FX, crypto ≈ live.
- **Tradegate**: real-time last price for symbols with a `live` entry (marked `RT` in the watchlist).
