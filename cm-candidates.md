# CM candidates — promotion counter

> Append-only. Every time work lands in a domain that has no Context Master, log a trigger here.
> Triggers: **Recurring** (≥3 delegations) · **Important + risky** · **Rule-heavy** · **Flash-shaped** (bulk/consistency).
> ≥2 triggers on one domain → Manager proposes promotion to the owner at task end. Declined → log it; re-proposing needs a NEW trigger.

| Date | Domain | Files | Trigger | Note |
|---|---|---|---|---|
| 2026-12-04 | data sources | `pool.py` | Rule-heavy | Yahoo quirks: live duplicate bar, `range=max` downsampling, pre/post 1h grid, tradingPeriods, Tradegate number format |
| 2026-12-04 | data sources | `pool.py` | Important + risky | Wrong prices/changes → wrong buy/sell decisions; unofficial endpoints can break silently |
| 2026-12-04 | data sources | — | **Proposed → declined (owner)** | Owner: "not now"; re-propose on a NEW trigger (e.g. next data task: L&S WTI, data/ cache) |
| 2026-12-04 | chart UI | `static/index.html` | Rule-heavy | Lightweight Charts specifics: series primitives for shading, `hoveredSeries` click detection, TZ shift |
| 2026-12-04 | drawings | `static/index.html`, `docs/vendor/lightweight-charts-drawing/` | Rule-heavy | Plugin rules: point models per tool, style replaces defaults, change-event guard, UTC shift, `lwcd:` click routing. Watch when the UX work starts |
| 2026-12-04 | fundamentals (EPS, P/E) | — (future `pool.py` / new module) | Rule-heavy | SEC EDGAR: User-Agent with contact required, Q4 = FY − Q1..Q3, splits, US-only. Watch when FEATURE-009 starts |
