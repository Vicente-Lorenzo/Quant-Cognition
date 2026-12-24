# Strategies, Mandates and the Portfolio

How several strategies run together under one portfolio on one account, and how the backtest mirrors live. Asked 2026-12-17, approved 2026-12-21, reviewed 2026-12-22. **Only what is not built yet is here:** steps 1 to 11 are done, and step 12 was measured and waits for a decision (section 9); each step that closes moves its facts to `ARCHITECTURE.md` and leaves this file, which is deleted with the last one.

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

Every bar and every mix run in all engines (`ARCHITECTURE.md`: `Library/Market`, the strategy definition). Left:

- **To measure on demo:** the live feed may count ticks differently from the stored tape. Tick bars start again each day, which keeps such a difference within one day; Renko does not depend on the count.

## 5. The portfolio: soft limits

Built, and one runs in both engines (`ARCHITECTURE.md`, `Library/Strategy`). Left:

- **Weights that follow performance are off by default.** Simulated on 2026-12-22, five mandates of equal skill over five years, 1,000 trials: letting only the best three trade shut some mandate out for over a year in every trial, and shares in none. Weights moved by performance did better than equal ones only when some mandates were really worthless (Sharpe 1.19 against 1.13).
- **Set aside:** closing a weaker mandate's position to make room (refused 2026-12-22), and keeping room for the best ranked, which freezes the record of the others.

## 6. The limit: hard limits

The account's limits and a mandate's own work in both engines (`ARCHITECTURE.md`, "Hard limits").

- **cTrader's own cap:** a demo account that passes 500 new orders, 100 changes or 100 cancellations in a minute stops trading for a minute, closes included, so `Requests` keeps room for exits.

## 9. Crossing: measured, not built

| Step | Design |
|---|---|
| Crossing inside the portfolio | `Crossing: On`: opposite orders of two mandates on one product, or an order against another mandate's position, send only the difference to the broker. Each mandate is filled at the price it would have had alone; the spread saved goes to a `Crossing` line, so everything still adds up. Mandates then hold shares of one broker position, which also lets two mandates share a product on a netted account. **Risk:** live, the stop of a crossed share is watched by the program, so it cannot fire while the program is down |

**Measured 2026-12-23, with accurate costs:**

| Run | Dealt | Opposite at the same instant | Saved |
|---|---|---|---|
| Golden month, two mandates on EURUSD | 9.8 M | 0.06 M | 5.84 of 648 EUR |
| 2023, three mandates on EURUSD (`Trend` H1, `Test` M30, `Context` M15) | 1,156 M | 7.1 M | 868 of 75,640, and 565 of swap: 1.9 % |

- **Recommended: drop it.** It saves little, because mandates seldom trade against each other in the same instant. A buy pays the ask whether it opens or closes, so an order against a position that is already open saves swap and margin, never spread.
- **The price is high:** the stop of a crossed share is no longer at the broker, and the books, the recovery and the reports would all have to split one broker position into shares. That is costly to undo, so it was not built.
- **Two mandates on one product of a netted account** need the same shares, so they stay refused. A hedged account does it today.

## 10. Order of work

Each step is useful alone, keeps every golden identical unless a difference is explained first, and is committed by itself. Its tasks are planned when its turn comes, because the code they touch will have changed by then, and the plan is deleted with the step.

- **Built without stopping for answers** (asked 2026-12-22): a doubt that is easy to change later takes the simplest option and is recorded in section 12; one that is costly to undo stops only its own part, and is recorded too.
- **Every task:** its test first, seen failing; then the whole suite and the goldens. `--noconftest` lets the goldens, which only read `Quant`, run beside the suite.

| Step | What | Proof |
|---|---|---|
| 12, if wanted | Crossing inside the portfolio, then netted accounts | Each mandate's result equals its run without crossing; the `Crossing` line equals the spread saved |

## 11. Decided

- **Two identical mandates are refused:** same strategy, same parameters once the ladder is resolved, same products and timeframes. The same strategy with any other parameter is another mandate (2026-12-21).
- Each mandate sizes from the account's starting balance plus its own result, as today, times its weight (2026-12-21).
- **Netted accounts** hold one position per product, so two mandates on one product are refused there (2026-12-21; see section 9).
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
- **Commissions stay in whole cents,** as all 1,069 trades of the demo have them; cTrader's backtester stopped rounding them (seen 2026-12-23), so its goldens recorded before then stand.
- **Equity counts only the commission already paid,** as the broker's server does (measured on the demo, 2026-12-23), though cTrader shows a cBot a net with the one of closing taken off too. A live position holds the opening one alone, as in the backtester (the demo, 2026-12-23: 45 a million open, 90 closed).
- **The average run-up and drawdown, and the Sterling ratio, depend on how many times a bar is marked,** once more for each moment a mandate has to look again (330 or 338 times in 9,483 bars moved them by up to 0.13 %). The curve and its worst point do not. Marking closed bars alone would end it, and move goldens.
- **The value at risk is history, not a model:** what is held now, over the last 250 days (each day the same weight), at a confidence of 95 %. Two years, an exponential weight or a normal curve would be other choices of the same place in the code.
- **There is no soft `MaxVaR`.** The hard limit holds for all, and the portfolio reads `update.Portfolio.Risk` when it wants a rule of its own.
- **An order that waits counts on the days it would lose,** and one that is on its way too, so two orders that cover each other cover nothing before they fill.
- **A week the calendar lacks blocks what would open,** and only that (the user's yes, 2026-12-23). A release called off leaves the calendar at the next read, and its window with it.
- **A live run with a news limit wakes every 15 minutes to read the calendar again,** and a backtest, whose calendar never changes, does not. It moves no order; the strategy only sees newer prices in its book.
- **A close makes no room under the value at risk in its own instant,** since the broker may refuse it: the room is there once it is filled.
- **The value at risk counts the days that every product of the run traded,** so a weekend of one never thins out the days of the others.
- **An actual value arrives within about an hour of its release,** when the service reads the page again; asking more often risks a refusal, as the source limits its readers. The first figure published is kept apart from its revision.
- **Slippage and delay are off unless a run asks for them,** and one delay in milliseconds serves every order, stop and target. A stop-out has slippage but no delay, since none was measured.
- **A close, a cancel or a smaller volume on its way wins over a stop or a trigger reached meanwhile,** since it is booked when it is sent; live, the broker may be first, within the same 300 ms. Every other change leaves the former level in force until it arrives.
- **A trailing stop rests while its own stop is being changed,** and stop-outs, margin calls and loss limits wait while a volume is on its way, 300 ms each.
- **What a strategy hears of an order comes at once, stamped with its moment,** before the ticks that lie between, since live Python is held while an order is under way.
- **The slippage of a run is in its reports, not in the database:** storing it needs a new column on tables that live trading writes, and live it would first have to be measured. The launch form and the result page get it with the web work (`PLAN.md`, 5.9).
- **Products that tick in the same millisecond** are handled in the run's order here and in cTrader's own order there: 7 of 470 entries of a trial were priced one quote apart, none lost.
- Optimization and training keep one mandate at a time; a trained model can trade in a portfolio.
- **`Approved` is told just before the order leaves, not after,** so what a mandate adds in answer leaves with it, in one send and one saved state. The fill still comes as an event of its own. Live, an order that adds may be told `Approved` and then `Denied` (`Snapshot Unsaved`), when that state cannot be saved.
- **The weights of a portfolio are found by `Optimization --portfolio`,** with a rule in place of a fitness, and not by a command of their own. They keep the sum they have in the file, so a rule moves size between mandates and never adds any.
- **A rule judged on no window stands, with a warning;** one that loses to equal risk over all windows together gives way to it, however it did on each.
- **The days of a mandate count its costs and its size,** so the search takes a unit of it to make the same at any weight. The last full run tells how far limits, volume steps and messages make that wrong.
- **A performance of zero is a neutral score:** when the others lose, a mandate with too few days gains weight against them. Its period is counted in days heard, from the start of the run.
- **The rules learn from the day every mandate has begun,** so one that starts late shortens the past for all, and a warning says by how much.
- **`Tilt` asks for a `MinWeight` above zero,** or a mandate that fell to zero could never trade its way back.
- **A mandate on trial runs offline once a day, and not inside the live run:** the stored ticks are the ones that streamed, so the figures are those of the live prices, without a second engine that fills orders. Given up: they are as old as the last daily run, and the live mandates cannot hear a trial.
- **The day of `Tilt` is the platform's daily bar,** the one a chart shows, and not the day of the value at risk, which ends at 17:00 in New York.
- The portfolio can read every message; mandates read only those sent to them.
- **A message to a name the run does not have stops the run,** as an order for an unknown mandate does, so a strategy that names another cannot run or be optimized alone; one to everyone can. A message to `Portfolio` in a run without one is not heard.
- **A mandate above its share keeps what it holds, and the others divide the rest,** so a soft cap holds as a whole also after a weight moved. While weights and prices stand still this is the plain share.
- **What closes gives its room back in the same instant,** so a strategy can turn around under a full cap; after that instant, once the broker has told it. Live, a netted position that is closed and ordered against again before the broker answers could still open the other side.
- **`MaxNetCurrencyRisk` is one cap for all,** since it measures the mandates against each other, so there the first to ask is judged first. A waiting order counts as risk but covers nothing until it fills.
- **A refused close is wanted until the mandate's next bar.** When the other side asks to leave in that time, both go; after it, the mandate must ask again.
- **A suspended or idle mandate keeps its share,** so the caps hold when it comes back.
- **A suspended mandate may still move its stops and targets,** wider too.
- **Pausing a deployment suspends every mandate** (the user's word, 2026-12-24), so its waiting orders are cancelled, within about a minute.
- **What a person suspends, the portfolio cannot open either,** by orders of its own; what the portfolio itself suspends, it can.
- **A reached loss limit is told to `Operations`** (the user's yes, 2026-12-24), a daily one again the next day when an open position still holds the loss, since a day counts from the balance without open results.
- **An unknown name in `--suspended`** is a warning, told once: a mandate that has left stays named there until a person takes it out.
- **A mandate joins or leaves by a restart of some seconds, for any product,** and not inside the running engine: a restart already restores everything exactly, so one way is enough. Given up: those seconds, in which only the stops at the broker watch.
- **A mandate leaves only when a person suspended it before and it holds nothing.** The change waits and says why; the program closes nothing by itself.
- **A deployment runs its own copy of the file and of the parameters,** the last ones it took. A start goes on with them and takes a change about a minute later, or at once when they are refused; any other argument that changed waits for a restart of the task.
- **What passed once is not judged again** until its files, its arguments or its commit change, so a live deployment restarts also after its demo went on to something else, and after its backtest was cleaned up.
- **A change the engine itself refuses at its start halts the deployment,** for one a new product with too few days for the limit on the value at risk. Correct the file, delete the folder `Taken` and start it again.
- **Only a finished backtest counts as one,** on the same type of account, and it tells whether the change fits what is saved. Those run before 2026-12-23 do not count.
- **A mandate that changed product, or strategy under the same name, never fits what is saved** and is not matched by guess: the change waits. A renamed one is one that leaves and one that joins; another portfolio class needs a task of its own.
- **The 14 days on demo begin again when a mandate joins or leaves or any parameter changes,** and not when a weight does. The replay starts every mandate fresh, so one that went on from before the change may not match it.
- **A mandate that joins counts its own losses from its own start,** and not from the day the deployment began.
- **Who joined or left is in the log and in a message,** and not in the record of decisions, which begins with the process.
- **After a downtime, closes, price targets and what the broker did are replayed; bars' opens and plain ticks are not.** Missed bars of a product that is only read carry no conversion rates, and the other rates are the last live ones.
- **Nobody watches the loss limits while a live run is down.** The stops at the broker still hold.
- **A close the broker refuses at a loss limit** is asked again at the next ticks of its own product. A reached limit is only logged; nobody is notified yet.
- **A live start waits 10 to 20 s for the stored ticks,** which run that far behind the clock, and reads its history inside the 180 s of the handshake.
- **With `Spread` or `Age` set, an order the broker side refused and that is sent again at once, unchanged,** is refused without being told, or the two would answer each other without end. The next event may send it again.
- **The record of a live run's decisions begins with its process;** what was decided before a restart is in the log.
- **No golden holds a message or a suspension,** since no strategy of the library uses them; the tests of both do.
- **`RoundsPerInstant` counts the answers given before the orders leave.** A strategy that opens again on every fill is not stopped by it, but by the other limits. Past it a close still goes.
- A total loss limit, once breached, stays until a person lifts it.
- An opening stop inside the spread is left out by the broker, which says nothing: 8 positions of the demo ran without one, all in the hour after the daily rollover. Both engines do the same, and the strategy sees a position without a stop; the `Spread` limit of section 6 is what prevents it. The other way would be to refuse such an order.
- **Margin** counts an order at the margin it would hold alone, though a hedge may need less (`Max`), so the limit is on the safe side.
- **A refusal of a hard limit is answered before the cycle's other orders leave,** in both engines, so the answers leave together with them. The same order sent again in answer to its refusal is logged and not told a second time, since nothing changed and the run would never go on.
- **The requests of the last minute are forgotten at a restart.**
- **A bar that opens and closes on one tick is only told closed,** and when one tick completes several bricks, only the last one is decided on. An opened brick shows the real tick and volume 0, live too.
- Range bars would be one more way to cut the tape, not planned unless asked.
- The equity curve keeps one point per bar of the run's timeframe, whatever other bars are used.

**How others do it** (checked 2026-12-22): applying every bar of an instant before deciding is stricter than NautilusTrader and LEAN, which call one handler at a time, and is what backtrader does; indicators in one pass under an event-driven strategy is backtrader's `runonce`; reserving approved orders, a state where only reductions pass, and a book per strategy are NautilusTrader's; the checks of section 6 are drawn from the European (RTS 6) and American (15c3-5) rules for automated trading. LEAN's models may not talk to each other; here they may, in bounded, logged messages that never move a limit.

**Considered and set aside:** cTrader's own Renko bars, compiled engines (Numba, Cython, Rust), one program per strategy exchanging messages (two backtests could differ), and strategies written with event methods instead of state machines (rejected 2026-12-18).