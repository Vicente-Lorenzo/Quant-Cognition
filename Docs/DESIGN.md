# Strategies, Mandates and the Portfolio

How several strategies run together under one portfolio on one account, and how the backtest mirrors live. Asked 2026-12-17, names decided 2026-12-18, approved 2026-12-21, reviewed against the code, measurements and other systems on 2026-12-22 (sections 3, 5, 6, 8 and 10 changed). **Status: nothing here is built.** Once built, its facts move to `ARCHITECTURE.md` and this file is deleted.

## 1. The classes

| Today | Becomes | What it is |
|---|---|---|
| `StrategyAPI` | unchanged | The logic: settings sections that feed state machines. Generic, it fits many products |
| `LaneAPI` | `MandateAPI` | One strategy at work on its products and timeframes, with its own machines, memory and book |
| `BookAPI` · `LedgerAPI` | `BookAPI` | Positions, orders, trades and equity. A book can also add up other books, so no second class is needed |
| `PortfolioAPI` | unchanged, with `Mandates` and `Book` | The strategy above the others, written like one: settings, markets, indicators, a state machine, the total book, the last say |
| `LimitsPortfolioAPI` | `ExposurePortfolioAPI` | A ready-made portfolio strategy that caps currency risk and margin, renamed so it is not mistaken for `LimitAPI` |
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
| Renko | `R5`, `R10`, any size in pips | When the bid has moved one box, or two boxes to turn | Box levels are multiples of the box, so any start gives the same bricks after the first (checked on six) |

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
- Messages arrive at the same instant, in the order sent. An exchange that never settles is stopped after eight rounds, naming who is still talking: a backtest fails, a live run drops the rest and alerts.
- **Refusals are told:** a mandate whose order the portfolio refuses gets the `Denied` event it already gets from the broker and the hard limits, with the reason. Today it is told nothing.

## 5. The portfolio: soft limits

It is written like a strategy: the same sections, its own markets and indicators (in the file, or in its class's `Defaults`, as a strategy has), and its own machine. It trades nothing itself. A market it gives only a timeframe covers every product of the portfolio, read per product. Soft limits are states, so they adapt:

```python
normal.on(event=UpdateID.BarClosed, market="Daily", trigger=self.drawdown_above_five, action=self.halve_everyone, to=cautious, reason="Drawdown")
cautious.on(event=UpdateID.BarClosed, market="Daily", trigger=self.recovered, to=normal, reason="Recovered")
normal.on(event=UpdateID.Proposals, action=self.review)
cautious.on(event=UpdateID.Proposals, action=self.review_cautiously)
```

### Who decides on an order (open, under discussion since 2026-12-22)

What counts is what an order does to the risk, never its type; today's portfolio strategies already judge that way.

| The strategy sends | Risk | Who decides |
|---|---|---|
| A close, a reduction, a tighter stop, a take profit, a cancelled entry | Same or less | The strategy alone, at once |
| A market open or increase | More | The portfolio, then the hard limits |
| A limit, stop or stop-limit entry | More, perhaps later | The same, when it is placed. It counts in full from then on, since the broker fills it without asking. Suspending a mandate or breaching a limit cancels its waiting entries |
| A larger or riskier change: more volume, a wider or removed stop | More | The same, for the difference; if refused, what stood stays |
| A reversal on a netted account | Both | The closing part passes, the rest is reviewed |

- **Today** a close waits until every product has closed the same bar, and a portfolio may refuse it.
- **Proposed: the strategy sets the terms of its order, the portfolio keeps the last word.** Three optional terms: `Minimum` (below this volume, drop the order instead of shrinking it), `Group` (orders that only make sense together: all or none) and `Urgent` (not held for the other products). Without them an order behaves as today. A refusal arrives as `Denied`, and the strategy can argue with a message.
- **Possible addition:** the file, so a person and never the strategy's code, frees one mandate from the portfolio's preferences (weight, ranking, waiting). Never from its limits (currency risk, margin, suspension) nor from the hard ones.
- **Not proposed:** a strategy that overrules the portfolio by itself. Every strategy would use it, and the rule of section 1 would be gone.
- **The cost of free exits:** closing one side of a hedge can raise the account's risk. The portfolio answers at the same instant by reducing something else, never by holding a strategy in its position.

What it can do:

| Lever | Effect |
|---|---|
| Approve · resize · refuse | Each proposal; a refusal is told with its reason |
| Weight (the main lever: slow, and it keeps each mandate's result its own) | Each mandate has one, 1 by default (today's behavior). What the mandate opens is resized by it, so a mandate is scaled up or down without touching its code |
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

- **The same class and rules in both engines.** A backtest takes them from the file or from the flags a deployment uses today; with none given, nothing changes.
- **Checked last,** after the portfolio. Closing and reducing are always allowed.
- **Counted at approval:** an order counts against every limit from the moment it is let through, before the broker confirms it.
- **On a breach,** each limit either stops new exposure (`Stop`, the default and today's behavior) or also closes what its scope holds (`Close`): `TotalLoss: [10.0, Close]`. A daily limit lifts at the next day; a total one stays until a person lifts it.
- **A loss limit is a level of equity, armed like a price target:** live the Connector watches it on every tick, offline it joins the levels the tick filter already tests, so it fires at the exact tick in both and costs nothing while far away.
- **People keep their buttons, live:** pausing a deployment, and the kill switch (`Script/Trading/Kill.py`), which flattens everything. A person can also suspend one mandate.
- **Judged by what it does to the risk,** like the portfolio: waiting entries count as positions, and a change that raises a volume is checked like an opening. Today neither is.

## 7. Records

- **Decisions,** in both engines (`Decisions.csv`): every proposal and what became of it at each stage (portfolio, limits, broker), with the reason, and every message. Each trade and each trade that did not happen can be explained.
- **A report per mandate,** beside today's per product and account: net result, return, worst drawdown, costs, share of the total, correlation with the others, orders refused and the volume held against another mandate on the same product (on a hedged account both sides pay spread and swap).
- Folders: `Export/<Mandate>/<Product>/`, `Export/<Mandate>/`, then `Export/Account/`. A run without the file keeps today's folders.

## 8. The backtest as a mirror

| Today | Change |
|---|---|
| Hard limits only live | Section 6 |
| One clock: timeframes must nest, tick bars do not run | Section 3 |
| The order of things at one instant is written nowhere | Always: prices move and orders fill, bars that ended are applied, mandates decide in the file's order, the portfolio reviews, the limits check, orders go out |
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
| 5 | Talking and control: the view, messages, refusals told, weights, suspend, the decision log, the mandate report | Random runs with fixed seeds: two runs are identical, and nothing leaves without the portfolio and the limits |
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
- `LimitsPortfolioAPI` becomes `ExposurePortfolioAPI` (2026-12-21).
- Tick bars start again at each 17:00 New York (2026-12-22).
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