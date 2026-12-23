# Strategies, Mandates and the Portfolio

How several strategies run together under one portfolio on one account, and how the backtest mirrors live. Asked 2026-12-17, approved 2026-12-21, reviewed 2026-12-22. **Only what is not built yet is here:** steps 1 to 5 are done; each step that closes moves its facts to `ARCHITECTURE.md` and leaves this file, which is deleted with the last one.

## 1. The classes

| Class | What it is |
|---|---|
| `StrategyAPI` | The logic: settings sections that feed state machines. Generic, it fits many products |
| `MandateAPI` | One strategy at work on one product and timeframe, with its own machines, memory and book; it may read other products |
| `BookAPI` | Positions, orders, trades and equity. A book can also add up other books |
| `PortfolioAPI` | With `Mandates` and `Book`. The strategy above the others, written like one: settings, markets, indicators, a state machine, the total book, the last say |
| `ExposureAPI`, `RotationAPI` | The ready-made portfolio strategies: one caps currency risk and margin, the other rotates by momentum |
| `LimitAPI` | The hard limits, in both engines |
| `DispatcherAPI` | Brings every event to the right machines, and their messages to each other |
| `SystemAPI` · `RealtimeAPI` · `BacktestingAPI` · `OptimizationAPI` · `LearningAPI` | What drives it all: live, or history |

```
 market ──> Dispatcher ──> Mandate (Strategy + products + Book) ──┐
                  │        Mandate (Strategy + products + Book) ──┤ proposals
                  │          ^ events, messages, refusals         v
                  └───────────> Portfolio (machine + total Book) ──> Limit ──> broker, live or simulated
```

**One rule above all: soft and hard limits are never talked around.** A message is only words. Every order, whoever sends it and whatever led to it, passes the portfolio and then the hard limits.

Nothing is dropped: every section, machine, event and setting of today stays.

## 3. Any bar, any mix

Offline every bar and every mix run, in a backtest, an optimization and a learning run (`ARCHITECTURE.md`: `Library/Market`, the strategy definition). Left for live:

- **Live:** time bars come from cTrader, checked equal to ours; any other (`M90`, `M7`, `D2`, `D3`, tick and Renko bars) is built from the ticks by our own rule in Python, seeded from the tape, because users report that cTrader's live and backtest bricks differ.
- **When a bar becomes known** is the same as offline, and the order fills at that tick's real price. One jump may complete several bricks: all are applied, then one decision.
- **The refusals left in `RealtimeAPI` go:** those of `_declare_`, with `_nests_`, and the stored warm-up of a tick run.
- **To measure on demo:** the live feed may count ticks differently from the stored tape. Tick bars start again each day, which keeps such a difference within one day; Renko does not depend on the count.

## 5. The portfolio: soft limits

Built in both engines, and one runs in the backtest (`ARCHITECTURE.md`, `Library/Strategy`). Live from step 6. Left:

- **Weights that follow performance** (step 9): a setting, off by default. On, the portfolio moves each weight from the one in the file over time, on its own clock, between a smallest and a largest weight, with performance measured per unit of risk so that a small share is no handicap. Equal weights are the start it must beat.

  Simulated on 2026-12-22, five mandates of equal skill over five years, 1,000 trials: letting only the best three trade shut some mandate out for over a year in every trial, and shares in none. Weights moved by performance did better than equal ones only when some mandates were really worthless (Sharpe 1.19 against 1.13).
- **Set aside:** closing a weaker mandate's position to make room (refused 2026-12-22), and keeping room for the best ranked, which freezes the record of the others.

## 6. The limit: hard limits

The account's limits work in both engines and a mandate's own in the backtest (`ARCHITECTURE.md`, "Hard limits"); live, a mandate's own must also survive a restart (step 6). Still to come:

| Limit | Scope |
|---|---|
| News windows (section 9) | Account |

- **A loss limit live is still checked once a cycle, and `Close` is refused there** (step 6): the Connector then watches its level of equity on every tick, as the backtest does.
- **`Spread` and `Age` read the last price the run has seen:** the last tick it was told, or the last closed bar of any market. At step 6 the Connector checks both again at the moment the order goes out.
- **cTrader's own cap:** a demo account that passes 500 new orders, 100 changes or 100 cancellations in a minute stops trading for a minute, closes included, so `Requests` keeps room for exits.
- **People keep their buttons, live:** pausing a deployment, and the kill switch (`Script/Trading/Kill.py`), which flattens everything. A person can also suspend one mandate.

## 8. The backtest as a mirror

| Today | Change |
|---|---|
| Perfect fills: exact price, no delay | Delay and slippage, off by default; the first model uses the demo's measurements |
| Costs chosen from fixed lists | Spread, commission, swap and slippage become one small class each, so a new model is one class. Today's choices keep their names and results |
| Only the first leverage tier | Every tier of the contract |

- **`Tests/System/test_Mirror.py` compares both engines** and lists what stands in one alone, with its reason (`APART`); each step empties what it closes: bricks at step 6.

## 9. Later steps, designed now

| Step | Design |
|---|---|
| Risk measures | `update.Portfolio.Risk`: value at risk and expected shortfall of what is held, from the last N days of the tape; stress tests that apply a given move (USD +3 %, every JPY pair −5 %) to what is held. Computed at most once per bar of the portfolio's clock. Read by soft limits; `MaxVaR` can also be a hard limit |
| News windows | A hard limit: no new exposure on a product whose currencies have a release of a given impact within minutes before and after; optionally `Close`. Offline it reads the stored calendar history (`PLAN.md`, 11.6) |
| Weights by optimization | Weights proposed from each mandate's own results over the same span by a chosen rule (equal risk, best Sharpe within a cap, smallest drawdown), with equal risk as the start that any other rule must beat out of sample, then confirmed by one full portfolio backtest, since limits and messages make the mandates depend on each other. Walk-forward: chosen on one window, judged on the next |
| Trial mandates | `Trial: true` runs a mandate on live prices with the backtest's fill rules: its orders are never sent, its book and report are its own, and it counts in neither the account nor the limits. Promoting it removes the flag; it starts with nothing held |
| Adding a mandate live | The deployment reads its file again. A mandate on products it already streams starts after its warm-up; one on a new product restarts the deployment from its snapshot in seconds, since the Connector names its products at the start. A mandate is removed only once it holds nothing; the portfolio can close what it holds first. Every change is in the decision log |
| Crossing inside the portfolio | `Crossing: On`: opposite orders of two mandates on one product, or an order against another mandate's position, send only the difference to the broker. Each mandate is filled at the price it would have had alone; the spread saved goes to a `Crossing` line, so everything still adds up. Mandates then hold shares of one broker position, which also lets two mandates share a product on a netted account. **Risk:** live, the stop of a crossed share is watched by the program, so it cannot fire while the program is down |

## 10. Order of work

Each step is useful alone, keeps every golden identical unless a difference is explained first, and is committed by itself. Its tasks are planned when its turn comes, because the code they touch will have changed by then, and the plan is deleted with the step.

- **Steps 3 to 12 are built without stopping for answers** (asked 2026-12-22): a doubt that is easy to change later takes the simplest option and is recorded in section 12; one that is costly to undo stops only its own part, and is recorded there too.
- **Every task:** its test first, seen failing; then the whole suite and the goldens. `--noconftest` lets the goldens, which only read `Quant`, run beside the suite.
- **The first restart of a deployment on the new names** reads a snapshot saved with the old ones. Once it has recovered, step 6 deletes `RealtimeAPI._renamed_`.

| Step | What | Proof |
|---|---|---|
| 6 | The same live, with the Connector's tick and Renko bars, the equity watched on every tick so a loss limit can `Close`, and `mandate` where it still says `lane`: orders carry their mandate, restarts find it, a person can suspend one mandate | Crash laboratory, then a demo against its twin |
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
- Every mandate has its own share of the soft limits, set by its weight; the portfolio favors by size, never by who gets in, and closes no position to make room (2026-12-22).
- **An idle mandate's share stays unused.** Mandates seldom all trade at once, so a soft limit can be set higher to make up for it; the hard limits still hold.
- **A limit that counts positions cannot be divided:** `MaxPositions` and the hard `Positions` stop the whole account, so set them high enough for every mandate, or the first to ask wins again when they fill.
- Strategies order, the portfolio approves or refuses, for every order and at once, and tells the answer, yes or no, as an event of its own. No order skips the portfolio, not even a close, since closing one side of a hedge can raise the account's risk; what already stands at the broker (a stop, a target) fills without asking, and a hard limit that closes and a person's buttons ask nobody. No number of rounds is built in (2026-12-22).
- **An order counts from the moment it is let through,** not from its fill, so no rule is passed by splitting an order in two (2026-12-23).
- **An order waits for no other product.** Over three weeks of 2024 the last of seven USD pairs ticked 0.6 s after the first in the median hour, over 5.7 s after in one hour of twenty, and never in the same instant (2026-12-22).
- One portfolio is one account; several accounts are `PLAN.md`, 11.10.

## 12. Choices made here, to correct if wrong

- What the portfolio opens belongs to the mandate it names; it has no positions of its own.
- **A mandate trades one product.** A pair traded on both legs is two mandates, each reading the other's product; messages and answers at once let them act together. The first idea was one mandate over both.
- **One market is one product and one timeframe,** and a strategy's first market is the product it trades.
- **A mandate begins at its own first full bar** and hears the products it only reads from then on. At one instant the read bars come first, then the mandates in the run's order, then the portfolio's own markets.
- **A mandate's own loss limits count from the account's starting balance plus its own results,** as if it had traded alone; its day is the account's.
- **An order that needs no margin is still refused while the free margin is negative,** and `Account.MarginFree` and `MarginLevel` offline are brought up to date only when a volume changes.
- **A trade closed inside a bar replaces the last point of the equity curve,** as before.
- **Live, tick and Renko bars and the time bars cTrader cuts differently are built in Python,** not in the Connector as first planned: one rule, the backtest's. The price is a message at every tick of that product, about 15 000 a second in cTrader's backtester.
- **A live run starts from the stored ticks,** which `Data.Market` keeps. Without them it waits for the platform's bars as before, or is refused with the reason when it hears anything those cannot give.
- **A live tick bar can drift from the stored one** by the ticks the platform does not deliver, until the session day ends. To measure on the demo.
- **A market may name any whole number of a unit** (`H5`, `M90`), not only cTrader's timeframes.
- **cTrader's backtester no longer rounds commissions to the cent** (seen 2026-12-23), while the committed online goldens hold rounded ones; for step 7.
- **cTrader's equity counts the commission of closing too,** at the rate of the opening one, while a position is open (measured 2026-12-23: equity less balance is gross plus twice `Commissions` plus swap). Ours counts only the one paid, so a loss limit or a stop-out acts a little late: with it counted, a total loss closes at cTrader's millisecond. It moves the equity curve of every golden; for step 7.
- Optimization and training keep one mandate at a time; a trained model can trade in a portfolio.
- **`Approved` is told just before the order leaves, not after,** so what a mandate adds in answer leaves with it, in one send and one saved state. The fill still comes as an event of its own. Live, an order that adds may be told `Approved` and then `Denied` (`Snapshot Unsaved`), when that state cannot be saved.
- The portfolio can read every message; mandates read only those sent to them.
- **A message to a name the run does not have stops the run,** as an order for an unknown mandate does, so a strategy that names another cannot run or be optimized alone; one to everyone can. A message to `Portfolio` in a run without one is not heard.
- **A mandate above its share keeps what it holds, and the others divide the rest,** so a soft cap holds as a whole also after a weight moved. While weights and prices stand still this is the plain share.
- **What closes gives its room back in the same instant,** so a strategy can turn around under a full cap; after that instant, once the broker has told it. Live, a netted position that is closed and ordered against again before the broker answers could still open the other side.
- **`MaxNetCurrencyRisk` is one cap for all,** since it measures the mandates against each other, so there the first to ask is judged first. A waiting order counts as risk but covers nothing until it fills.
- **A refused close is wanted until the mandate's next bar.** When the other side asks to leave in that time, both go; after it, the mandate must ask again.
- **A suspended or idle mandate keeps its share,** so the caps hold when it comes back.
- **A suspended mandate may still move its stops and targets,** wider too, as a paused deployment may.
- **A paused deployment keeps its waiting orders,** which may still fill; step 6 can have a pause cancel them, as a suspension does.
- **A restart gives each mandate its state back by its place in the run,** so a deployment whose products changed or moved halts and says so. Step 6 saves the names and can then match them.
- **The record of a live run's decisions begins with its process;** what was decided before a restart is in the log.
- **No golden holds a message or a suspension,** since no strategy of the library uses them; the tests of both do.
- **What a portfolio itself remembers is not saved yet** (the clock of `Rotation`, a close `Exposure` refused): step 6, which lets one run live.
- **`RoundsPerInstant` counts the answers given before the orders leave.** A strategy that opens again on every fill is not stopped by it, but by the other limits. Past it a close still goes.
- A total loss limit, once breached, stays until a person lifts it.
- An opening stop inside the spread is left out by the broker, which says nothing: 8 positions of the demo ran without one, all in the hour after the daily rollover. Both engines do the same, and the strategy sees a position without a stop; the `Spread` limit of section 6 is what prevents it. The other way would be to refuse such an order.
- **Margin** counts an order at the margin it would hold alone, though a hedge may need less (`Max`), so the limit is on the safe side.
- **A refusal of a hard limit is answered before the cycle's other orders leave,** in both engines, so the answers leave together with them. The same order sent again in answer to its refusal is logged and not told a second time, since nothing changed and the run would never go on.
- **The requests of the last minute are forgotten at a restart.**
- **A bar that opens and closes on one tick is only told closed,** and when one tick completes several bricks, only the last one is decided on. An opened brick shows the real tick and volume 0; step 6's Connector does the same.
- Range bars would be one more way to cut the tape, not planned unless asked.
- The equity curve keeps one point per bar of the run's timeframe, whatever other bars are used.

**How others do it** (checked 2026-12-22): applying every bar of an instant before deciding is stricter than NautilusTrader and LEAN, which call one handler at a time, and is what backtrader does; indicators in one pass under an event-driven strategy is backtrader's `runonce`; reserving approved orders, a state where only reductions pass, and a book per strategy are NautilusTrader's; the checks of section 6 are drawn from the European (RTS 6) and American (15c3-5) rules for automated trading. LEAN's models may not talk to each other; here they may, in bounded, logged messages that never move a limit.

**Considered and set aside:** cTrader's own Renko bars, compiled engines (Numba, Cython, Rust), one program per strategy exchanging messages (two backtests could differ), and strategies written with event methods instead of state machines (rejected 2026-12-18).