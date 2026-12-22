# Drawing recipes (guide for agents)

> Source of truth for how agents draw on Investing View. The MCP server (MCP-001) sends this file to every
> agent (server `instructions` + a `get_drawing_guide` tool), and its recipe tools build exactly these drawings,
> so an agent only supplies the numbers and the layout follows automatically.
> Recipes agreed with Luis on 2026-12-08 (tested on PLTR). Change a recipe here first, then in `recipes.py` (the code
> behind both the MCP tools and `python3 manage.py draw …`).

## First: trades and positions are data, not drawings (2026-12-22)
Report buys and sells with **`record_trades`** (date, shares, price) and the broker's own numbers with **`set_position`** (shares, average cost, date).
The chart then draws the trade marks, the average line and the profit **by itself**, always up to date. Pins and an average line
(recipes 1 and 2) are only for symbols **without** a recorded position; on a symbol with one they are stored but not shown.
Zones and discount lines (recipes 3 and 4) are drawings as before.

## General rules
1. **Your own layer.** Everything you draw lands on the `agent` layer, tagged `agent:<your key label>`. You can never change the person's own drawings. The person *can* edit or delete yours (it is logged).
2. **Re-draw = update, never duplicate.** Use stable ids (below). Drawing an id that exists replaces it. The recipe tools (`recipes.py`) store ids as `<your label>:<recipe id>`, e.g. `pi:zone-cheap`, so two agents never collide.
3. **Times are UTC Unix seconds**, prices in the symbol's currency. Use the bar time of the day/candle you mean (daily bar = market open time of that day).
4. **Hover text (`tip`) carries the details.** It appears only while the mouse is over the drawing. Plain text, `\n` for new lines. Keep the label on the chart short.
5. **Colors** (fixed meaning, the person reads them at a glance):
   | Color | Hex | Means |
   |---|---|---|
   | orange | `#ff9800` | expensive / riskier zone |
   | cyan | `#4dd0e1` | cheaper / less risky zone · discount lines from 25% |
   | red | `#ef5350` | a buy · discount lines under 25% |
   | blue | `#2962ff` | a sell · the average price |

   Luis's own code for buys, sells, average and the first discount line: don't change it (tried white / grey / orange on 2026-12-22, he asked for these back).
6. **Window and high/low:** "the last 2 years" = daily candles from today minus 2 years to today. High = highest daily *high*, low = lowest daily *low* in that window (not closes). Say which dates they came from in the `tip`.
7. Send only the style keys you need; the chart fills the rest from its defaults.
8. **Minus sign:** write percentages with a true minus `−` (U+2212), e.g. `−25%`.

## 1. Buy / sell pin
When: every buy or sell. Shows when it happened (its place on the chart) and how it changed the position.
- tools: `draw_trade_pin` (one) / `draw_trade_pins` (many in one call); placed on that day's daily candle
- id `buy-YYYY-MM-DD` / `sell-YYYY-MM-DD` (same side + day + price again = update; another price on that day gets `-2`, `-3`). The price must fit that day's low-high, else the call is refused
- no label on the chart (a pin is a marker only)
- **hover = exactly the text you pass, nothing added** (Luis 2026-12-08: only the exposure change, e.g. `5% → 8%`;
  date and price are already visible from the pin's place). Without text the hover falls back to "BUY · 8 Dec 2025 @ 181.49"
```json
{"id": "buy-2025-12-08", "kind": "pin", "points": [{"time": 1765204200, "price": 181.49}],
 "style": {"color": "#ef5350"}, "tip": "0% → 5%"}
```
Sell = same with `"color": "#2962ff"`, e.g. `"tip": "10% → 3%"`.

## 2. Average price line
When: the person holds the stock. Shows the average buy price.
- id `avg`
- a `trend-line` from the start of the 2-year window to today at the average price, **extended both ways** (looks like a full horizontal line). Its label sits **in the middle of the window** (about 1 year ago) and moves with the chart.
- **no price box on the axis** (`showPriceLabels: false`): the label already has the number
```json
{"id": "avg", "kind": "trend-line",
 "points": [{"time": <window start>, "price": 80.0}, {"time": <today>, "price": 80.0}],
 "style": {"color": "#2962ff", "width": 2, "text": "Avg 80.00", "textColor": "#2962ff",
           "extendLeft": true, "extendRight": true, "horzLabelsAlign": "center", "vertLabelsAlign": "bottom",
           "showPriceLabels": false},
 "tip": "Average buy price 80.00"}
```

## 3. Risk zones (2-year range)
When: to show where the price sits in its 2-year range. Orange half = expensive / riskier to buy, cyan half = cheaper / less risky.
- ids `zone-expensive`, `zone-cheap`
- middle = (high + low) / 2 (not the median close)
- two `rectangle`s from the window start to today, **extended both ways** (`extendLeft` + `extendRight`: the bands run across the whole chart, Luis 2026-12-08)
- see-through so the candles stay visible: `transparency: 85` (on 1m/1h the chart shows them fainter by itself), no border (`width: 0`), **no text, no tip**
```json
{"id": "zone-expensive", "kind": "rectangle",
 "points": [{"time": <window start>, "price": <high>}, {"time": <today>, "price": <middle>}],
 "style": {"color": "#ff9800", "width": 0, "fillBackground": true, "backgroundColor": "#ff9800",
           "transparency": 85, "extendLeft": true, "extendRight": true}}
{"id": "zone-cheap", "kind": "rectangle",
 "points": [{"time": <window start>, "price": <middle>}, {"time": <today>, "price": <low>}],
 "style": {"color": "#4dd0e1", "width": 0, "fillBackground": true, "backgroundColor": "#4dd0e1",
           "transparency": 85, "extendLeft": true, "extendRight": true}}
```

## 4. Discount lines
When: to show how far below the high a price is. Reference = the 2-year high (state it in the `tip`; on PLTR it was also the all-time high).
- ids `discount-10`, `discount-25`, `discount-50`
- price = high × (1 − p): −10% **red**, −25% and −50% **cyan** (other levels: under 25% red, 25% and more cyan). Re-drawing with other levels removes this agent's old discount lines
- `horizontal-line`, label = only the percentage, **on the right** end of the line; **no price box on the axis** (the person wants the %, not the price, highlighted); the exact price goes in `tip`
```json
{"id": "discount-25", "kind": "horizontal-line", "points": [{"time": <today>, "price": 159.70}],
 "style": {"color": "#4dd0e1", "width": 2, "text": "−25%", "textColor": "#4dd0e1",
           "horzLabelsAlign": "right", "showPriceLabels": false},
 "tip": "−25% from the high 212.94 (12 Oct 2026)\n= 159.70"}
```

## Layout rules (why the labels sit where they do)
| Drawing | Label position | Axis price box | Reason |
|---|---|---|---|
| Pin | none | – | marker only; text on hover |
| Average line | middle of the 2-year window | no | readable, away from today's candles; number is in the label |
| Discount lines | right end | no | the % is what matters; prices would crowd the axis |
| Risk zones | none | – | pure background |
Centered labels on horizontal lines land on candles and zones and become unreadable: don't use them except for the average line as above.
