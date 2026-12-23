# Build plan: step 8, risk measures and news windows

Deleted when the step closes. The design is `DESIGN.md`, sections 6, 9 and 10; the calendar's facts are in `PLAN.md`, 11.6.

**Goal:** what is held can be measured (value at risk, expected shortfall, a stress of the user's own), a hard limit caps it, another keeps the run out of the news, and the calendar is stored again.

**Rules:** test first; the live run and the backtest give the same answers (`test_Mirror.py`); no change to the cBot; no golden moves; without the new keys nothing is read and nothing costs more.

## Decided for this step

| Point | Choice |
|---|---|
| Source of the calendar | The weekly export of Forex Factory, read once an hour. It has no UID, no actual, and only this week. The page reader goes: a bot challenge stops it |
| UID of a release | A number made from its week, currency, title and place among its likes, above every UID stored so far, so a release that moves within its week stays one row |
| News window | `News: [High, 30, 30]`, `--news High 30 30`: from 30 minutes before a release of that impact or above in either currency of the product until 30 after, nothing opens and what waits is cancelled; `Close` also closes. A release of `All` counts for every product |
| A week the calendar does not hold | Nothing opens in it, since the limit cannot be known; what is held and what waits stays. The run says so at the start |
| Risk | Historical: today's holdings over the price changes of the last `Days` sessions (New York, 17:00), read from the tape. No model |
| `VaR` limit | `VaR: [2.0, 95, 250]`, `--max-var 2 95 250`: percent of the equity, confidence and days (95 and 250 when left out). An order that lowers it always goes. A waiting order counts on the days it would lose, since it may fill or not |
| Stress | `update.Portfolio.Risk.stress({"USD": 3.0})`: a move of a currency or a product in percent, on what is held, conversions included |

## Tasks

- [ ] **1. Calendar.** `CalendarAPI.week()` reads the export; `store` fills the country and the series of a release from earlier ones; `releases(db, start, stop)` gives what the windows need. `CalendarServiceAPI` reads once an hour, sooner after a failure, and no failure ends it. `Setup/Indicator.py` follows. Tests: rows, UIDs that stay, time zones, a refused request, a page that is no list.
- [ ] **2. `NewsAPI`** (`Library/System/News.py`): the windows by currency; `near(assets, now)`, `next(assets, now)`, `due(now)`; weeks without a calendar. Tests by hand on a small calendar.
- [ ] **3. The `News` limit** in `LimitAPI`, `_enforce_`, `_withdrawn_`, `_aims_`; both engines load the calendar, the live one again every 15 minutes. Tests: refusal, cancel, `Close`, the exact tick, `Auto` against `T1`, a mirror scenario.
- [ ] **4. `TapeAPI.closes`** and **`RiskAPI`** (`Library/System/Risk.py`): `VaR`, `Shortfall`, `measure(confidence, days)`, `stress(moves)`, on `ViewAPI.Risk`. Tests against an independent calculation from the raw ticks, and no look ahead.
- [ ] **5. The `VaR` limit.** Tests: a hedge goes, two orders of one instant do not pass it together, a waiting order, not enough days, a mirror scenario.
- [ ] **6. Close:** cost of a run with and without; suite, goldens, independent review; documents; store this week's calendar; commit, push, clean up.