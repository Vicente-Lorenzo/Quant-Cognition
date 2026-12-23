# Strategies, Mandates and the Portfolio

How several strategies run together under one portfolio on one account, and how the backtest mirrors live. Asked 2026-12-17, approved 2026-12-21, reviewed 2026-12-22. **Only what is not built yet is here:** steps 1 to 4 are done; each step that closes moves its facts to `ARCHITECTURE.md` and leaves this file, which is deleted with the last one.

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

- **Live:** time bars come from cTrader, checked equal to ours; one cTrader does not offer (`M90`) is made from its `M1` bars. Tick and Renko bars are built by our own rule in the Connector, seeded from the warm-up, because users report that cTrader's live and backtest bricks differ. `M7`, `D2` and `D3` are compared with cTrader's before they are allowed.
- **When a bar becomes known** is the same as offline, and the order fills at that tick's real price. One jump may complete several bricks: all are applied, then one decision.
- **The refusals left in `RealtimeAPI` go:** those of `_declare_`, with `_nests_`, and the stored warm-up of a tick run.
- **To measure on demo:** the live feed may count ticks differently from the stored tape. Tick bars start again each day, which keeps such a difference within one day; Renko does not depend on the count.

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

It is written like a strategy, with markets and indicators of its own (built, offline). Soft limits are states, so they adapt:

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
4. The mandate is told at once, whatever the answer. `Approved`: the portfolio and the limits let it through and it leaves in this instant. `Denied`: the reason, and it may order again. The answer is an event of its own that waits for no other, and there may be any number of them in one instant. The broker's own events, a fill or a rejection, follow as today.

- **No waiting for other products.** Orders of a time bar once waited until each product had closed the same bar, up to a whole bar when one was silent. Over three weeks of 2024 the last of seven USD pairs ticked 0.6 s after the first in the median hour, over 5.7 s after in one hour of twenty, and never in the same instant.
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

The account's limits work in both engines and a mandate's own in the backtest (`ARCHITECTURE.md`, "Hard limits"); live, a mandate's own must also survive a restart (step 6). Still to come:

| Limit | Scope |
|---|---|
| News windows (section 9) | Account |
| Rounds per instant (`RoundsPerInstant`): how often orders or messages may go back and forth in one instant; past it the rest is refused, with a warning | Account. No limit unless set |

- **A loss limit live is still checked once a cycle, and `Close` is refused there** (step 6): the Connector then watches its level of equity on every tick, as the backtest does.
- **`Spread` and `Age` read the last price the run has seen:** the last tick it was told, or the last closed bar of any market. At step 6 the Connector checks both again at the moment the order goes out.
- **cTrader's own cap:** a demo account that passes 500 new orders, 100 changes or 100 cancellations in a minute stops trading for a minute, closes included, so `Requests` keeps room for exits.
- **People keep their buttons, live:** pausing a deployment, and the kill switch (`Script/Trading/Kill.py`), which flattens everything. A person can also suspend one mandate.

## 7. Records

- **Decisions,** in both engines (`Decisions.csv`): every proposal and what became of it at each stage (portfolio, limits, broker), with the reason, and every message. Each trade and each trade that did not happen can be explained.
- **A report per mandate,** beside today's per product and account: net result, return, worst drawdown, costs, share of the total, correlation with the others, orders refused and the volume held against another mandate on the same product (on a hedged account both sides pay spread and swap).
- Folders: `Export/<Mandate>/<Product>/`, `Export/<Mandate>/`, then `Export/Account/`. A run without the file keeps today's folders.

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
| 5 | Talking and control: the view, messages, answers told, weights, suspend, the decision log, the mandate report | Random runs with fixed seeds: two runs are identical, and nothing leaves without the portfolio and the limits |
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
- Every mandate has its own share of the soft limits, set by its weight; the portfolio favors by size, never by who gets in, and closes no position to make room (2026-12-22, section 5).
- Strategies order, the portfolio approves or refuses, for every order and at once, and tells the answer, yes or no, as an event of its own. No number of rounds is built in (2026-12-22, section 5).
- One portfolio is one account; several accounts are `PLAN.md`, 11.10.

## 12. Choices made here, to correct if wrong

- What the portfolio opens belongs to the mandate it names; it has no positions of its own.
- **A mandate trades one product.** A pair traded on both legs is two mandates, each reading the other's product; messages and answers at once (step 5) let them act together. The first idea was one mandate over both.
- **One market is one product and one timeframe,** and a strategy's first market is the product it trades.
- **A mandate begins at its own first full bar** and hears the products it only reads from then on. At one instant the read bars come first, then the mandates in the run's order, then the portfolio's own markets.
- **A mandate's own loss limits count from the account's starting balance plus its own results,** as if it had traded alone; its day is the account's.
- **An order that needs no margin is still refused while the free margin is negative,** and `Account.MarginFree` and `MarginLevel` offline are brought up to date only when a volume changes.
- **A trade closed inside a bar replaces the last point of the equity curve,** as before.
- **Live, until step 6:** every product needs the same markets, and neither a read product nor a portfolio's own market is allowed.
- Optimization and training keep one mandate at a time; a trained model can trade in a portfolio.
- **`Approved` is told just before the order leaves, not after,** so what a mandate adds in answer leaves with it, in one send and one saved state. The fill still comes as an event of its own.
- The portfolio can read every message; mandates read only those sent to them.
- **A message to a name the run does not have stops the run,** as an order for an unknown mandate does, so a strategy that names another cannot run or be optimized alone; one to everyone can. A message to `Portfolio` in a run without one is not heard.
- **A mandate above its share keeps what it holds, and the others divide the rest,** so a soft cap holds as a whole also after a weight moved. While weights and prices stand still this is the plain share.
- **`MaxNetCurrencyRisk` is one cap for all,** since it measures the mandates against each other, so there the first to ask is judged first. A waiting order counts as risk but covers nothing until it fills.
- **A refused close is wanted until the mandate's next bar.** When the other side asks to leave in that time, both go; after it, the mandate must ask again.
- **A suspended or idle mandate keeps its share,** so the caps hold when it comes back.
- **A suspended mandate may still move its stops and targets,** wider too, as a paused deployment may.
- **A paused deployment keeps its waiting orders,** which may still fill; step 6 can have a pause cancel them, as a suspension does.
- **The record of a live run's decisions begins with its process;** what was decided before a restart is in the log.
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