# Strategies, Mandates and the Portfolio

How several strategies run together under one portfolio on one account, and how the backtest mirrors live. Asked 2026-12-17, names decided 2026-12-18, approved 2026-12-21, reviewed against the code, measurements and other systems on 2026-12-22 (sections 3, 5, 6, 8 and 10 changed). **Status: nothing here is built.** Once built, its facts move to `ARCHITECTURE.md` and this file is deleted.

## 1. The classes

| Today | Becomes | What it is |
|---|---|---|
| `StrategyAPI` | unchanged | The logic: settings sections that feed state machines. Generic, it fits many products |
| `LaneAPI` | `MandateAPI` | One strategy at work on its products and timeframes, with its own machines, memory and book |
| `BookAPI` · `LedgerAPI` | `BookAPI` | Positions, orders, trades and equity. A book can also add up other books, so no second class is needed |
| `PortfolioAPI` | unchanged, with `Mandates` and `Book` | The strategy above the others, written like one: settings, markets, indicators, a state machine, the total book, the last say |
| `LimitsPortfolioAPI`, `RotationPortfolioAPI` | `ExposureAPI`, `RotationAPI` | The ready-made portfolio strategies: one caps currency risk and margin, the other rotates by momentum. One word before `API` |
| `GuardAPI` | `LimitAPI` | The hard limits, in both engines |
| `LifecycleAPI` | `DispatcherAPI` | Brings every event to the right machines, and their messages to each other |
| `SystemAPI` · `RealtimeAPI` · `BacktestingAPI` · `OptimizationAPI` · `LearningAPI` | unchanged | What drives it all: live, or history |

```
 market ──> Dispatcher ──> Mandate (Strategy + products + Book) ──┐
                  │        Mandate (Strategy + products + Book) ──┤ proposals
                  │          ^ events, messages, refusals         v
                  └───────────> Portfolio (machine + total Book) ──> Limit ──> broker, live or simulated
```

**One rule above all: soft and hard limits are never talked around.** A message is only words. Every order, whoever sends it and whatever led to it, passes the portfolio and then the hard limits.

Nothing is dropped: every section, machine, event and setting of today stays.

## 2. Running several strategies

One file, given with `--portfolio`:

```yaml
Portfolio:
  Strategy: Exposure
  MaxCurrencyRisk: 3.0
  MarketManagement: {Daily: D1}
  TechnicalManagement: {Daily: {Volatility: [ATR, 14]}}
Limits: {Positions: 6, DailyLoss: 3.0, TotalLoss: [10.0, Close], RequestsPerMinute: 60}
Mandates:
  Trend:     {Strategy: Trend,   Products: [EURUSD, GBPUSD], Timeframe: H1}
  TrendFast: {Strategy: Trend,   Products: [EURUSD],         Timeframe: M30, TechnicalManagement: {Baseline: [EMA, 20]}}
  Context:   {Strategy: Context, Products: [EURUSD],         Timeframe: M45, Limits: {Positions: 1}}
```

- **Four mandates here:** `Trend EURUSD`, `Trend GBPUSD`, `TrendFast EURUSD` and `Context EURUSD`. A strategy over several products gets one independent mandate per product, as today.
- **A strategy that needs its products together** (a pair, a basket) names them in its own `MarketManagement`, with the `[securities, timeframes]` form that exists today and is refused for several products. It then gets one mandate over all of them.
- **Traded and read products:** `Products` are what a mandate trades. Any other product its markets name is only read, as a filter or a signal (EURGBP beside EURUSD).
- **Two mandates may trade the same product and timeframe.** A position belongs to the mandate that opened it; this replaces the rule of 2026-10-20, where it belonged to the product.
- **Parameters** come from the ladder as today, and the file may change any of them for one mandate.
- **Names are unique:** a name used twice in the file is refused (a YAML reader would silently keep the last one).
- **Without the file**, `--strategy` and `--ticker` work as today and give the same results.

## 3. Any bar, any mix

Every bar is a slice of the tick tape, so every kind of bar is one more way to cut it. Nothing else in the engine knows which kind it is.

| Kind | Names | A bar ends | Where the count starts |
|---|---|---|---|
| Time | `M1`, `M7`, `M30`, `M45`, `H1`, `H4`, `D1`, `W1`, `MN1` (monthly), any count | At its boundary | The New York 17:00 day, as today |
| Tick | `T10`, `T40`, `T1000`, any count | After N ticks | Again at each 17:00 New York |
| Renko | `R5`, `R10`, any size in pips | When the bid has moved one box, or two boxes to turn | Box levels are multiples of the box. A read follows every state the past could have left and gives bricks only once they agree, about three bricks in, so any start gives the same ones (300 starts, none wrong; dropping only the first brick was wrong on 21) |

- **The start must not depend on where the reading starts,** or a warm-up, a fold, a restart and a live run each see other bars. Today's tick bars fail this: read 7 ticks later, a year's first 20,000 `T10` bars share none.
- **One clock, made of every market's bars.** The moments of a run are all the ticks at which some market's bar becomes known, merged. At each one the engine applies every bar that ended, then lets the machines decide once. `_nests_`, "the run's timeframe is the finest" and "a tick market runs alone" go away, and so does the difference between the executed market and the others.
- **When a bar becomes known,** the same live and offline: a time or tick bar at the first tick after it, as cTrader does; a Renko brick at the tick that completes it. The decision is filled at that tick's real price. One jump may complete several bricks: all are applied, then one decision.
- **What the strategy reads and what the engine uses are separate.** A brick's open and close are its box levels, its high and low the prices really traded. Fills, stops, marks and equity always use real ticks, so a Renko backtest cannot earn prices that never traded, the usual trap of Renko results.
- **Live:** time bars come from cTrader, checked equal to ours; one cTrader does not offer (`M90`) is made from its `M1` bars. Tick and Renko bars are built by our own rule in the Connector, seeded from the warm-up, because users report that cTrader's live and backtest bricks differ. `M7`, `D2` and `D3` are compared with cTrader's before they are allowed.
- **To measure on demo:** the live feed may count ticks differently from the stored tape. Restarting tick bars each day keeps such a difference within one day; Renko does not depend on the count.
- **Optimization** can search the bar itself (`M30` against `R10`), since the markets are already a searched section; each kind tried counts as a trial. **Learning** gains several markets.

### Computed once, revealed by a cursor

Today every closed bar copies a row of 154 columns, streams each indicator, and holds each bar as objects. A backtest knows the whole tape, so instead:

- **Columns** are cut from the tape only when something reads them, once, and shared by every mandate, the portfolio and every candidate of an optimization.
- **Indicators** are computed over the whole run in one pass, once per market, indicator and settings. An indicator without a fast pass is streamed once, as today, so a new one works at once.
- **One cursor per market** moves forward; every series and indicator reads up to it and nothing after it, so the future cannot be read, not even through a whole frame. Live keeps streaming.
- **The engine and the book read plain numbers.** A bar becomes an object only when a strategy asks for one: a first try that built objects on demand was slower than today.
- **A market no machine listens to sends no event,** and is still up to date when read.
- **Charts are thinned** to what a screen can show; tables, exports and statistics keep every bar.

This replaces Learning's own frozen indicators, so the two ways become one and that code goes.

| Measured 2026-12-22, exports byte-identical | Today | Prototype |
|---|---|---|
| EURUSD H1, 2023: the trading loop | 2.70 s | 1.48 s |
| EURUSD M1, a month: loading | 6.1 s | 0.8 s |
| EURUSD M1, a month: the trading loop | 204 µs a bar | 142 µs, 40 of them the test strategy's own |
| One indicator, one bar (SMA, EMA, ATR: identical to the last bit) | 59-123 µs | 0.1-0.3 µs |
| Cutting a year (22.4 M ticks) into bars, from `D1` to `T10` | 0.2-1.0 s | the same code |
| Cutting a year into Renko, 1 to 20 pips | none | 0.8-2.5 s, equal to a plain loop over every tick on the two sizes compared |
| The merged clock of a year: `M30` with `M45` · `H1` with `T10` | refused | 0.7 s · 2.9 s |
| `T10` as the run's timeframe | refused | 2.2 M bars a year, estimated at about 4 minutes plus the strategy's own time |

- One market's clock is exactly its own bars, and a nested mix's exactly the finest timeframe's, both checked, which is why the goldens should not move.
- Memory today is about 25 KB a bar, so a year of `T10` would need more than 50 GB; the aim is under 1 KB.
- **No compiled code and no new package:** the measured gains come from doing the work once.

## 4. Talking

- **Seeing:** `update.Portfolio`, read only, on every event: the total book, every mandate's book, weight and state, the exposure per product and per currency, and the risk measures of section 9. One exposure calculation serves this view, the soft limits and the hard limits.
- **Speaking:** a message is one more action a machine can return, and it arrives as one more event, so a trigger can select it:

```python
# In one strategy
long.on(event=UpdateID.BarClosed, trigger=self.losing_confidence, action=lambda update: [MessageActionAPI(To="Context EURUSD", Subject="Reduce", Value=0.5)])

# In another
long.on(event=UpdateID.Message, trigger=lambda update: update.Subject == "Reduce", action=self.reduce, to=reduced, reason="Asked to Reduce")
```

- `To` is a mandate, a strategy's name (all its mandates), `Portfolio`, or nothing for everyone. The portfolio speaks the same way, and can read every message, as a compliance desk would.
- A message from a mandate is a request: the receiver decides. The portfolio and the hard limits impose.
- Messages arrive at the same instant, in the order sent, for as many rounds as it takes. Nothing is capped unless the file sets `RoundsPerInstant` (section 6): an exchange that never settles is a mistake in a strategy or a portfolio. Live, the link's silence timeout already stops a run whose code never returns, and the deployment restarts it.
- **Every answer is told, yes or no:** `Approved`, a new event, or `Denied`, which the broker and the hard limits already send, with the reason. Today a portfolio's answer is told to nobody.

## 5. The portfolio: soft limits

It is written like a strategy: the same sections, its own markets and indicators (in the file, or in its class's `Defaults`, as a strategy has), and its own machine. It trades nothing itself. A market it gives only a timeframe covers every product of the portfolio, read per product. Soft limits are states, so they adapt:

```python
normal.on(event=UpdateID.BarClosed, market="Daily", trigger=self.drawdown_above_five, action=self.halve_everyone, to=cautious, reason="Drawdown")
cautious.on(event=UpdateID.BarClosed, market="Daily", trigger=self.recovered, to=normal, reason="Recovered")
normal.on(event=UpdateID.Proposals, action=self.review)
cautious.on(event=UpdateID.Proposals, action=self.review_cautiously)
```

### Who decides on an order (decided 2026-12-22)

**Strategies order, the portfolio approves or refuses.** One rule for every order: market, limit, stop, stop-limit, increase, change, cancellation and close. No order skips the portfolio, not even a close: closing one side of a hedge can raise the account's risk.

1. A mandate orders. Its weight is applied as the order leaves, so the portfolio judges the final volume.
2. The portfolio answers in the same instant: yes or no, never a changed order, and it never holds one back.
3. Approved, it goes through the hard limits to the broker in the same cycle.
4. The mandate is told at once, whatever the answer. `Approved`: the portfolio and the limits let it through and it has left. `Denied`: the reason, and it may order again. The answer is an event of its own that waits for no other, and there may be any number of them in one instant. The broker's own events, a fill or a rejection, follow as today.

- **No waiting for other products.** Today every order, closes included, waits until each product has closed the same bar, up to a whole bar when one is silent. Over three weeks of 2024 the last of seven USD pairs ticked 0.6 s after the first in the median hour, over 5.7 s after in one hour of twenty, and never in the same instant.
- **A limit, stop or stop-limit entry is judged when it is placed** and counts in full from then on, since the broker fills it without asking. A portfolio that suspends a mandate, or a limit that is breached, cancels its waiting entries.
- **What already stands at the broker fills without asking:** stop losses and take profits. The portfolio judges a change to them, not their fill. A hard limit that closes, and a person's buttons, ask nobody.
- **Protecting a hedge:** `Exposure` measures each side of a currency alone, so a close always looks like less risk. A new setting, `MaxNetCurrencyRisk`, measures both sides together and refuses the close that would pass it. When two mandates hold the two sides and neither may leave alone, the portfolio closes both.

### Who gets the room when there is not enough (decided 2026-12-22)

**Every mandate has its own share of the room, set by its weight.** The portfolio's preference decides how large a share is, never who may trade.

- **An order is judged against its mandate's share alone,** so the answer needs no other order: nobody waits, nobody asks first, no position is closed for another, and the backtest and live agree.
- **Each soft limit is divided by weight among the mandates that can use it:** `MaxCurrencyRisk` on the euro is shared by those whose products hold the euro. The weight already sizes the orders, so there is no second number to set.
- **Each mandate starts from the weight the file gives it,** equal when none is given. With the performance adjustment off, the default, it stays there; with it on, the portfolio moves it from there over time, on its own clock. A changed weight applies to the next order and never touches what is held.
- **A weak mandate keeps trading and can recover:** a smallest and a largest weight, both settings, bound its share, and performance is measured per unit of risk, so a small share is no handicap.
- **Cost:** the share of an idle mandate stays unused. Since mandates seldom all trade at once, the soft limit can be set higher to make up for it; the hard limits still hold.
- **A limit that counts positions cannot be divided.** `MaxPositions` and the hard `Positions` stay as a stop for the whole account, to be set high enough for every mandate, or the first to ask wins again when they fill. `Ranking` still orders what one instant brings, as today.

Simulated on 2026-12-22, five mandates of equal skill over five years, 1,000 trials: letting only the best three trade shut some mandate out for over a year in every trial, and shares in none. Weights moved by performance did better than equal ones only when some mandates were really worthless (Sharpe 1.19 against 1.13), so equal weights are the start and step 9 must beat them.

**Set aside:** closing a weaker mandate's position to make room (refused 2026-12-22), and keeping room for the best ranked, which freezes the record of the others.

What it can do:

| Lever | Effect |
|---|---|
| Approve · refuse | Every order; a refusal is told with its reason |
| Weight (the main lever: slow, and it keeps each mandate's result its own) | Each mandate has one, 1 by default (today's behavior). What the mandate opens is multiplied by it before the portfolio sees it, so a mandate is scaled up or down without touching its code. It also sets its share of every soft limit |
| Suspend · resume | A suspended mandate keeps running and managing what it holds, but only reductions pass and its waiting entries are cancelled |
| Act | Reduce, close or open on any mandate's behalf; what it opens belongs to that mandate |
| Speak | Messages, as in section 4 |

`Exposure` (today `Limits`) and `Rotation` keep working.

## 6. The limit: hard limits

| Limit | Scope |
|---|---|
| Volume of one order · open positions | Account, and optionally one mandate |
| Daily loss · total loss, as a percentage | Account, and optionally one mandate |
| Gross exposure per currency · margin used | Account |
| Spread and age of the quote | Account: no opening on a stale price or an abnormal spread |
| Requests per minute | Account and each mandate. Openings, changes and cancellations count, with a reserve kept for exits: cTrader stops all trading for a minute, closes included, once a demo account passes 500 new orders, 100 changes or 100 cancellations in one |
| News windows (section 9) | Account |
| Rounds per instant (`RoundsPerInstant`): how often orders or messages may go back and forth in one instant; past it the rest is refused, with a warning | Account. No limit unless set |

- **The same class and rules in both engines.** A backtest takes them from the file or from the flags a deployment uses today; with none given, nothing changes.
- **Checked last,** after the portfolio. Closing and reducing are always allowed.
- **Counted at approval:** an order counts against every limit from the moment it is let through, before the broker confirms it.
- **On a breach,** each limit either stops new exposure (`Stop`, the default and today's behavior) or also closes what its scope holds (`Close`): `TotalLoss: [10.0, Close]`. A daily limit lifts at the next day; a total one stays until a person lifts it.
- **A loss limit is a level of equity, armed like a price target:** live the Connector watches it on every tick, offline it joins the levels the tick filter already tests, so it fires at the exact tick in both and costs nothing while far away.
- **People keep their buttons, live:** pausing a deployment, and the kill switch (`Script/Trading/Kill.py`), which flattens everything. A person can also suspend one mandate.
- **Waiting entries count as positions,** those of every product included, and a change that raises a volume is checked like an opening, as live today.

## 7. Records

- **Decisions,** in both engines (`Decisions.csv`): every proposal and what became of it at each stage (portfolio, limits, broker), with the reason, and every message. Each trade and each trade that did not happen can be explained.
- **A report per mandate,** beside today's per product and account: net result, return, worst drawdown, costs, share of the total, correlation with the others, orders refused and the volume held against another mandate on the same product (on a hedged account both sides pay spread and swap).
- Folders: `Export/<Mandate>/<Product>/`, `Export/<Mandate>/`, then `Export/Account/`. A run without the file keeps today's folders.

## 8. The backtest as a mirror

| Today | Change |
|---|---|
| Hard limits only live | Section 6 |
| One clock: timeframes must nest, tick bars do not run | Section 3 |
| The order of things at one instant is written nowhere | Always: prices move and orders fill, bars that ended are applied, mandates decide in the file's order, the portfolio answers, the limits check, orders go out, refusals return to their mandates |
| Tick and bar-open events never arrive offline | They arrive whenever a machine is wired to them, so a run that does not use them costs nothing more |
| When a position changes twice in one cycle, both events show the final state | Each event shows the position as it was at that event |
| Perfect fills: exact price, no delay | Delay and slippage, off by default; the first model uses the demo's measurements |
| Costs chosen from fixed lists | Spread, commission, swap and slippage become one small class each, so a new model is one class. Today's choices keep their names and results |
| Only the first leverage tier | Every tier of the contract |
| The demo lost 2,090 over 20 trades, its twin 1,560 over 21 | Explained, or fixed |

- **So it cannot happen again:** a test lists every event and every control, and fails when one exists live and not in the backtest, unless it is named there with its reason (a person's button, a lost connection).
- **Speed:** each product's prices are read once, shared by every mandate and the portfolio, and read in parallel. Seven pairs over half a year take 30 s today, 22 of them reading; the aim is under 12 s, measured.

## 9. Later steps, designed now

| Step | Design |
|---|---|
| Risk measures | `update.Portfolio.Risk`: value at risk and expected shortfall of what is held, from the last N days of the tape; stress tests that apply a given move (USD +3 %, every JPY pair −5 %) to what is held. Computed at most once per bar of the portfolio's clock. Read by soft limits; `MaxVaR` can also be a hard limit |
| News windows | A hard limit: no new exposure on a product whose currencies have a release of a given impact within minutes before and after; optionally `Close`. Offline it reads the stored calendar history. Needs the calendar source decided (`PLAN.md`, 11.6) |
| Weights by optimization | Weights proposed from each mandate's own results over the same span by a chosen rule (equal risk, best Sharpe within a cap, smallest drawdown), with equal risk as the start that any other rule must beat out of sample, then confirmed by one full portfolio backtest, since limits and messages make the mandates depend on each other. Walk-forward: chosen on one window, judged on the next |
| Trial mandates | `Trial: true` runs a mandate on live prices with the backtest's fill rules: its orders are never sent, its book and report are its own, and it counts in neither the account nor the limits. Promoting it removes the flag; it starts with nothing held |
| Adding a mandate live | The deployment reads its file again. A mandate on products it already streams starts after its warm-up; one on a new product restarts the deployment from its snapshot in seconds, since the Connector names its products at the start. A mandate is removed only once it holds nothing; the portfolio can close what it holds first. Every change is in the decision log |
| Crossing inside the portfolio | `Crossing: On`: opposite orders of two mandates on one product, or an order against another mandate's position, send only the difference to the broker. Each mandate is filled at the price it would have had alone; the spread saved goes to a `Crossing` line, so everything still adds up. Mandates then hold shares of one broker position, which also lets two mandates share a product on a netted account. **Risk:** live, the stop of a crossed share is watched by the program, so it cannot fire while the program is down |

## 10. Order of work

Each step is useful alone, keeps every golden identical unless a difference is explained first, and is committed by itself.

| Step | What | Proof |
|---|---|---|
| 1 | The names | Goldens identical |
| 2 | The core of section 3 for one strategy: columns, cursor, indicators in one pass, the merged clock, tick and Renko bars, thinned charts | Goldens identical; every indicator's pass equals its stream to the last bit; a tape cut at any moment gives the same bars; reading past the cursor is impossible; the slow full walk gives the same fills; the speeds above |
| 3 | The mirror: hard limits offline with the new ones, ticks and bar opens, each event's own state, the test that compares both engines, the demo difference | The same sequence gives the same answers in both engines |
| 4 | Several strategies in one backtest: the file, read products, the portfolio's own markets, prices read once | One mandate equals today's run byte for byte; mandates that do not interact equal their single runs, trade for trade; the books add up to the cent |
| 5 | Talking and control: the view, messages, answers told, weights, suspend, the decision log, the mandate report | Random runs with fixed seeds: two runs are identical, and nothing leaves without the portfolio and the limits |
| 6 | The same live, with the Connector's tick and Renko bars: orders carry their mandate, restarts find it, a person can suspend one mandate | Crash laboratory, then a demo against its twin |
| 7 | Costs as classes, delay and slippage, leverage tiers | The demo's fills reproduced within what was measured |
| 8 | Risk measures, then news windows | Against an independent calculation; the news window against a calendar case by hand |
| 9 | Weights by optimization | The chosen weights, run in full, give what the proposal promised within a named margin |
| 10 | Trial mandates | A trial mandate equals the same mandate backtested over the same span |
| 11 | Adding a mandate live | On demo: added, warmed up, trading; removed only when flat |
| 12 | Crossing inside the portfolio, then netted accounts | Each mandate's result equals its run without crossing; the `Crossing` line equals the spread saved |

## 11. Decided

- **Two identical mandates are refused:** same strategy, same parameters once the ladder is resolved, same products and timeframes. The same strategy with any other parameter is another mandate (2026-12-21).
- Each mandate sizes from the account's starting balance plus its own result, as today, times its weight (2026-12-21).
- **Netted accounts** hold one position per product, so two mandates on one product are refused there until step 12 (2026-12-21).
- `LimitsPortfolioAPI` becomes `ExposureAPI` and `RotationPortfolioAPI` becomes `RotationAPI` (2026-12-22).
- Tick bars start again at each 17:00 New York (2026-12-22).
- Every mandate has its own share of the soft limits, set by its weight; the portfolio favors by size, never by who gets in, and closes no position to make room (2026-12-22, section 5).
- Strategies order, the portfolio approves or refuses, for every order and at once, and tells the answer, yes or no, as an event of its own. No number of rounds is built in (2026-12-22, section 5).
- One portfolio is one account; several accounts are `PLAN.md`, 11.10.

## 12. Choices made here, to correct if wrong

- What the portfolio opens belongs to the mandate it names; it has no positions of its own.
- Optimization and training keep one mandate at a time; a trained model can trade in a portfolio.
- The portfolio can read every message; mandates read only those sent to them.
- A total loss limit, once breached, stays until a person lifts it.

- Renko is built on the bid, turns after two boxes and keeps real highs and lows. Range bars would be one more way to cut the tape, not planned unless asked.
- The equity curve keeps one point per bar of the run's timeframe, whatever other bars are used.

**How others do it** (checked 2026-12-22): applying every bar of an instant before deciding is stricter than NautilusTrader and LEAN, which call one handler at a time, and is what backtrader does; indicators in one pass under an event-driven strategy is backtrader's `runonce`; reserving approved orders, a state where only reductions pass, and a book per strategy are NautilusTrader's; the checks of section 6 are drawn from the European (RTS 6) and American (15c3-5) rules for automated trading. LEAN's models may not talk to each other; here they may, in bounded, logged messages that never move a limit.

**Considered and set aside:** cTrader's own Renko bars, compiled engines (Numba, Cython, Rust), one program per strategy exchanging messages (two backtests could differ), and strategies written with event methods instead of state machines (rejected 2026-12-18).