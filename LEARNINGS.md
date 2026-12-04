# LEARNINGS

## 2026-12-04 — Data sources (tested live)
- Yahoo chart API (`query1.finance.yahoo.com/v8/finance/chart/<ticker>`) needs only a browser User-Agent. Covers all 24 watchlist symbols.
- Yahoo `range=max` with `interval=1wk` **silently returns monthly bars**. Use `period1=0&period2=<now>` instead.
- Yahoo intraday limits: 1m = 7 days, 5m/15m = 60 days, 60m = 730 days.
- Yahoo `includePrePost=true` + 1m bars outside `currentTradingPeriod.regular` = extended-hours price (TradingView "Ext" column). Matches TV values.
- Yahoo delays: Xetra (`.DE`) ~15 min, `^VIX` ~15 min, `CL=F` ~10 min. US stocks/ETFs, FX, crypto ≈ live.
- Tradegate `https://www.tradegate.de/refresh.php?isin=<ISIN>` (follow 301) = real-time JSON: last/bid/ask/delta(%). Numbers mix floats and German strings ("1 447,80").
- Lang & Schwarz `ls-tc.de/_rpc/json/instrument/chart/dataForInstrument?instrumentId=<id>` = real-time line data (no OHLC), history since 2011. Intraday timestamps are shifted +1h (local time stored as UTC). Has "WTI OIL" (id 84114) live. Not used yet.
- No free real-time VIX found.
- TradingView Advanced Charts library: NOT allowed for personal use. Lightweight Charts (Apache 2.0) is.

- Yahoo appends an extra **"live" bar stamped with the current time** that duplicates the current minute/hour/week/month (e.g. 1h bar at 13:47). `pool.py` snaps intraday bars onto the grid and merges weekly/monthly duplicates.
- Yahoo `interval=1mo&period1=0` works (NVDA from 1999). 1m via `range=7d` works (~2.5k bars for stocks, ~9.5k for 24/7 crypto/FX).
- Yahoo pre-market 1m bars are live to the minute (NVDA 2026-12-04 15:01 CET) but **volume is 0** for pre/post bars.

- Yahoo `includePrePost=true` on 1h: pre bars start on **:00** (4:00…9:00 ET, last one 9:00–9:30), regular bars on **:30** (9:30…15:30), post on :00 (16:00…19:00). Not one hourly grid → detect Yahoo's live bar by an off-:00/:30 timestamp, not by gap size.
- `meta.tradingPeriods` (dict with pre/regular/post spans per day) classifies bars into sessions. Use it instead of `currentTradingPeriod` (that is only today → Friday post bars would look like Monday "pre").
- Quote in pre-market: `regularMarketPrice` = yesterday's close; `chartPreviousClose` (range=1d) = the close before that. In post-market: `regularMarketPrice` = today's close, `chartPreviousClose` = yesterday's.
- Lightweight Charts: a full-height histogram as background shading looks striped (gaps between columns). A series primitive (`attachPrimitive`, `zOrder: "bottom"`) gives solid bands. `series.data()` strips custom fields (like `s`).
- Lightweight Charts `subscribeClick` → `param.hoveredSeries` tells which series was clicked: works for candles (on the body) and line series (±3 px). Two clicks <~300 ms apart become a double-click, so the second one is not reported as a click (watch this in automated tests).

## 2026-12-04 — Dev gotchas
- `pkill -f "python3 server.py"` misses the server on Homebrew Python (process shows as `Python server.py`). Use `kill $(lsof -ti :8765)`.
