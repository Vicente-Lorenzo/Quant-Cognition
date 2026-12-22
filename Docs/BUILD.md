# Build Plan: Names and Core

**Goal:** steps 1 and 2 of `DESIGN.md` (section 10): the decided names, then one engine in which any bar (time, tick, Renko) runs fast and light, alone or mixed.

**Approach:** the features go inside today's classes. Every step keeps the goldens byte-identical; one that must differ is explained first. Steps 3 to 12 each get their tasks here when their turn comes, because the code they touch will have changed by then. This file is deleted when `DESIGN.md` is.

**Design:** `Docs/DESIGN.md`. Read sections 1, 3 and 10 before starting.

## Rules for every task

- Test first, and watch it fail. Then the code, the task's tests, and one commit per task once approved.
- **Gate** at the end of every task: the full suite and `Tests/Golden/test_Golden.py`, side by side (the goldens only read `Quant`, so `--noconftest` lets them run beside the session that holds the test lock). At most two heavy processes.
- No new package, no compiled code, no number built in: a value that shapes behavior is a setting.
- Nothing is lost: every section, machine, event, setting and command of today keeps working.
- Live keeps today's timeframes until step 6: what only works offline is refused live with a message that says so.
- `ARCHITECTURE.md` has 22 bytes left, so a task that adds a fact compresses its section first.

## What a user could trip over

| Case | Expected | Task |
|---|---|---|
| A deployment restarts on a snapshot saved with the old names | It recovers as if nothing changed | 1, 3 |
| A parameters file still says `Portfolio: Limits` | Refused, naming `Exposure` | 4 |
| A holiday with a handful of ticks, or a day with none | A short last bar, never an empty one | 5 |
| Monday opens ten boxes away | Several bricks on one tick, one decision | 6, 10 |
| The window holds no brick, or fewer bars than the warm-up | The run ends normally with no trades | 11 |

---

## Step 1: The names

The words "lane", "ledger" and "guard" leave the framework's code, texts and tests. They stay in `Library/Spotware/Client.py`, `Tests/Spotware/test_Client.py` and `Script/Data/History.py`, where a lane is a request queue of the Open API, and in the Connector (263 uses) until step 6 changes it anyway: only a number crosses the link, never the name.

### Task 1: `LaneAPI` becomes `MandateAPI`

**Files:** `Library/System/Lane.py` → `Mandate.py`; `System.py`, `Realtime.py`, `Backtesting.py`, `Lifecycle.py` in `Library/System`; `Library/Strategy/{Strategy,Machine}.py`, `Library/Strategy/Portfolio/*.py`, `Library/Protocol/Update/Portfolio.py`, `Library/Protocol/Action/Action.py`, `Library/Recovery/Reconcile.py`. Tests: `Tests/System/test_Lanes.py` → `test_Mandates.py`, and the 12 other test files that say lane.

| Today | Becomes |
|---|---|
| `system.lanes`, `system._lane_`, `engine.lane(i)`, `_lane_at_`, `_lane_of_`, `_lane_state_`, `_receive_update_lane_`, … | the same with `mandate` |
| `ProposalAPI(Lane=…)`, `StrategyAPI.Lane`, `MarketMachineAPI(Lane=…)` | `Mandate` |
| Snapshot key `"Lanes"` | `"Mandates"` |

**Produces:** `MandateAPI` with today's fields; `RealtimeAPI._renamed_(state: dict) -> dict`, static: the state with the old keys under their new names, unchanged when it has none.

- [ ] Test in `Tests/Recovery/test_Reconcile.py`, `test_a_snapshot_with_the_old_names_is_read`: `_renamed_({"Lanes": [1], "Targets": {}}) == {"Mandates": [1], "Targets": {}}`, and a second pass changes nothing. Watch it fail.
- [ ] Add `_renamed_`, called at the one place `_saved_` is loaded (`Realtime.py:794`).
- [ ] Rename. Then `grep -rniw "lanes\?" Library Script Tests --include=*.py` lists only the three files above.
- [ ] Gate. Commit `[Library][System] Renamed the Lane to Mandate`.

### Task 2: One book class

**Files:** `Library/Book/Book.py`; delete `Library/Book/Ledger.py`; `Library/Book/__init__.py`, `Library/System/{System,Realtime,Backtesting}.py`, `Library/Strategy/Portfolio/Portfolio.py`. Tests: `Tests/Book/test_Equity.py`, `test_Mandates.py`, `test_Guard.py`.

**Produces:** `BookAPI.join(ticker: str, book: BookAPI) -> None`; a book with joined books answers for all of them: equity, unrealized figures, `StopOuts`, `Orders`, `Positions`, `Trades` as `LedgerAPI` does today, **and** `BuyPositions`, `SellPositions`, `BuyOrders`, `SellOrders`, `position(uid)`, `order(uid)`, which come back empty today. `PortfolioAPI.Book` (the total) and `PortfolioAPI.Mandates` (the run's mandates) replace `system.ledger`; with one mandate, `Book` is that mandate's own.

- [ ] Test in `test_Equity.py`, `test_a_book_of_books_answers_for_all_of_them`: two books, one long position in the first and one waiting buy order in the second. The total returns one of each, finds both by UID, and returns `None` for an unknown UID. Watch it fail.
- [ ] Move the methods of `LedgerAPI` into `BookAPI`, `_ledger_` → `_total_`. The hot path (`Equity`, `BuyUnrealizedPnL`) pays one test of `self._books_`.
- [ ] `RealtimeAPI._guarded_` counts from `self.portfolio.Book`; its tests stay as they are.
- [ ] Speed: the loop of Golden 1 (2.70 s) moves by less than 5 %.
- [ ] Gate. Commit `[Library][Book] Merged the Ledger Into the Book`.

### Task 3: `LimitAPI` and `DispatcherAPI`

**Files:** `Library/System/Guard.py` → `Limit.py`, `Lifecycle.py` → `Dispatcher.py`, their importers, `Tests/System/test_Guard.py` → `test_Limit.py`, `test_Lifecycle.py` → `test_Dispatcher.py`.

| Today | Becomes |
|---|---|
| `_guard_`, `_guarded_`, log text `Deployment Guard` | `_limit_`, `_limited_`, `Deployment Limit` |
| Snapshot key `"Guard"` | `"Limits"`, added to `_renamed_` |
| `_lifecycle_()` | `_dispatcher_()` |

- [ ] Extend the test of Task 1 with `"Guard"` → `"Limits"`. Watch it fail.
- [ ] Rename. `grep -rn "GuardAPI\|LifecycleAPI" Library Script Tests` finds nothing.
- [ ] Gate. Commit `[Library][System] Renamed the Guard to Limit and the Lifecycle to Dispatcher`.

### Task 4: `ExposureAPI` and `RotationAPI`

**Files:** `Library/Strategy/Portfolio/Limits.py` → `Exposure.py`, `Portfolio/__init__.py`, `Library/Strategy/Catalog.py`, `Tests/Strategy/test_Portfolio.py`, `Tests/Golden/RESIDUALS.md`, and the 57 pinned parameter files of Golden 36 (`Portfolio: - Limits` → `- Exposure`, `Ranking: - Lane` → `- Mandate`). Only inputs change, no recorded output.

- [ ] Tests in `test_Portfolio.py`: `CatalogAPI.portfolio` returns `ExposureAPI` for `Exposure`, and `Limits` raises `ValueError` naming `Exposure` among the known. Watch them fail.
- [ ] Rename the class, the file, its key and `Ranking.Lane` → `Ranking.Mandate`.
- [ ] `ARCHITECTURE.md` and `PLAN.md` take the new names of tasks 1 to 4. They add about 250 bytes, so compress first.
- [ ] Gate. Commit `[Library][Strategy] Renamed the Limits Portfolio to Exposure and Shortened the Portfolio Names`.

**Going live after step 1** is the first restart on a snapshot saved with the old names. Check that it recovered, then nothing needs `_renamed_` and step 6 deletes it.

---

## Step 2: The core

| File | Holds |
|---|---|
| `Library/Market/Tape.py` | Cutting the tape: tick bars by day, Renko bricks, the clock's moments |
| `Library/Market/Cursor.py` (new) | `CursorAPI`: how much of a market is revealed |
| `Library/Market/Bars.py` (new) | `BarsAPI`: a run's bars as tick indexes, decoded in blocks |
| `Library/Market/Clock.py` (new) | `ClockAPI`: the moments of a run and which bars each one reveals |
| `Library/Indicator/Technical/*` | Each indicator's whole-run pass |
| `Library/System/Backtesting.py` | The walk over the clock; `ContextAPI` and its helpers go |

### Task 5: Tick bars start again at 17:00 New York

**Files:** `Library/Market/Tape.py`, `Tests/Market/test_Tape.py`.

**Produces:** `TapeAPI.bars` cuts each session day into groups of N ticks, the last one short; `span` and `before` accept tick timeframes. `_length_` gives a bar without a duration one day, the most it can span. `before(…, stop, count)` returns the last `count` bars complete at `stop`.

- [ ] `test_tick_bars_do_not_depend_on_where_the_read_starts`: `T10` over three session days, read from tick 0 and from tick 7: from the second day on every column is equal, on tick stamps.
- [ ] `test_tick_bars_equal_a_plain_loop`: against a loop over the ticks, across a day with 3 ticks, a day with none and a clock change; no bar is empty or crosses 17:00.
- [ ] `test_a_tape_cut_at_any_tick_keeps_its_bars`: at 200 random cuts, every bar complete before the cut is the same; run for time, tick and, from Task 6, Renko bars.
- [ ] `test_the_bars_before_a_moment_are_the_last_complete_ones`: `before(T10, stop, 50)` equals the tail of the whole tape's complete bars.
- [ ] Watch them fail, implement with the `D1` starts of `_starts_`, gate. `--resolution T5` runs move where a day starts; note it in `RESIDUALS.md` if a recorded number does.
- [ ] Commit `[Library][Market] Started Tick Bars Again Each Session Day`.

### Task 6: Renko bricks

**Files:** `Library/Universe/Timeframe.py`, `Library/Market/Tape.py`, their tests.

**Produces:** unit `R` with the words `R` and `RENKO` (`R10`, `Renko10`), `TimeframeAPI.IsRenko`, `Minutes` and `Seconds` `None`, ordered after ticks and before seconds. `TapeAPI.bars(…, pip: float = MISSING)`; a brick without a pip size is refused. Two extra columns, `OpenLevel` and `CloseLevel`, which `materialize` uses as the bid of the open and close points; the ask is the level plus that tick's spread. `Known`, on every kind of bar: the index of the tick at which it is known, the first tick after a time or tick bar, the completing tick of a brick.

- Built on the bid in whole points; levels are multiples of the box; two boxes to turn. Only ticks whose box differs from the previous tick's are visited.
- A brick's ticks run from the one after the previous brick's last to its own completing tick; one completed on the same tick as the previous holds that tick alone.
- What came before a read leaves at most six states (level and side) that fit its first price. All are followed until they agree; the bricks count from there, less the first, whose opening tick lies before.

- [ ] `test_bricks_equal_a_plain_loop` for 2 and 10 pips on a random walk with jumps of ten boxes; `test_bricks_do_not_depend_on_where_the_read_starts` for 100 random starts and one inside a pullback; `test_a_turn_takes_two_boxes`; `test_a_bricks_high_and_low_really_traded`.
- [ ] In `test_Timeframe.py`, `Renko10` moves from the refused names to `R10`; `Range10` stays refused.
- [ ] Watch them fail, implement, gate. Commit `[Library][Market] Added Renko Bars`.

### Task 7: One cursor per market

**Files:** `Library/Market/{Cursor,Market,Series,Tape}.py`, `Library/System/{System,Backtesting}.py`, `Tests/Market/test_Market.py`.

**Produces:** `CursorAPI` with `Count: int` and `advance() -> None`; `TapeAPI.column(bars, timeframe, name: str, base, quote) -> pl.Series`, one column of `materialize`; `MarketAPI.load(column: Callable[[str], pl.Series], size: int, count: int) -> None`, a run of `size` rows with `count` revealed; `MarketAPI.advance() -> None`. `init_data` and `update_data` stay for live and move the same cursor.

- [ ] `test_a_revealed_market_reads_as_one_built_bar_by_bar`: at every one of 60 bars, every public read (`last`, `tail`, `head`, `dataframe`, `over`, `under`, `crossover`, `crossunder`, on every series, shifts 0 to 3, offsets 1 and 2) equals that of a market fed with `update_data`.
- [ ] `test_the_future_cannot_be_read`: the same reads do not change when every row after the cursor is replaced by other values.
- [ ] `test_a_column_is_cut_once_and_only_when_read`: a run whose strategy reads only the closes asks for the close columns, once each. All 154 columns would take more than the 1 KB a bar of Task 12.
- [ ] Watch them fail, implement: a series keeps its column and cuts it at the cursor. The offline run loads and advances; live is untouched.
- [ ] Gate. Commit `[Library][Market] Revealed Offline Markets by a Cursor`.

### Task 8: Indicators in one pass

**Files:** `Library/Indicator/{Indicator.py,Technical/**}`, `Library/System/{Backtesting,Learning,Optimization}.py`, `Tests/Indicator/test_Indicator.py`.

**Produces:** `TechnicalAPI.scan(data, warmup: int) -> Union[pl.DataFrame, Missing]`: the first `warmup` rows as `batch` gives them, the rest as `stream` would, or `MISSING` when the indicator has no fast pass; `IndicatorAPI.load(market, warmup: int) -> None`, which scans, or streams once where `scan` is missing, and reads through the market's cursor. Results are kept in `DatasetAPI.IndicatorResults` by market, acronym and settings, so candidates of an optimization share them.

- `batch` cannot replace `stream`: DMA differs by 1.1e-6, TMA by 1.8e-7, SMA, TRIMA, ATR and RV by up to 4e-15.

- [ ] `test_a_pass_equals_the_stream_to_the_last_bit`, over every entry of `IndicatorAPI.catalog()` on 2,000 bars with a warm-up of 200: equal arrays, nulls included.
- [ ] `test_an_indicator_without_a_pass_is_streamed_once`: an indicator that defines only `batch` and `stream` gives the same values, and `stream` runs once per bar for two candidates.
- [ ] Watch them fail; implement `scan` for SMA, EMA and ATR first, then every indicator the profile of Golden 1 and Golden 36 shows.
- [ ] Learning uses `load`; `_FrozenResultAPI_`, `_FrozenIndicatorAPI_`, `_FrozenTechnicalAPI_` and `_capture_` are deleted. The `DDPG` golden is identical.
- [ ] Gate. Commit `[Library][Indicator] Computed Offline Indicators in One Pass`.

### Task 9: Bars as plain numbers

**Files:** `Library/Market/Bars.py`, `Library/System/Backtesting.py`, `Library/Book/Book.py`, `Tests/Market/test_Bar.py`, `Tests/System/test_Backtesting.py`.

**Produces:** `BarsAPI(tape, bars, security, timeframe, conversions)`: `len`, `opens` and `closes` (epoch milliseconds), `view(i)` (the names the engine and the book read, as plain numbers) and `bar(i) -> BarAPI`, built only when a strategy asks. It replaces the list of `ExecutionBars` and the copied `ExecutionRows`.

- [ ] `test_a_bar_built_on_demand_equals_todays`: for time, tick and Renko bars, `bar(i)` equals `BarAPI.row` of the materialized row, field by field, and `view(i)` holds the same numbers.
- [ ] `test_a_run_with_nothing_open_builds_no_bar`: the count of `BarAPI` built is zero for a strategy that never reads one.
- [ ] Watch them fail and implement. Building objects lazily was slower than today (536 µs a bar against 204); plain numbers took 142.
- [ ] Gate. Commit `[Library][System] Walked Bars as Plain Numbers`.

### Task 10: The merged clock

**Files:** `Library/Market/Clock.py`, `Library/System/{Backtesting,System,Realtime}.py`, `Tests/System/{test_Timeframes,test_Markets,test_Backtesting}.py`.

**Produces:** `ClockAPI(tape, bars: dict[str, pl.DataFrame], start, quiet)`, by timeframe: `Moments`, the distinct times at which a bar becomes known, `Known`, `Revealed` (how many bars are known at each), `known(timeframe)` (those known when the walk starts) and `steps(tape)` (the bars between moments). The walk goes from moment to moment: roll swaps, reveal every bar that ended, send `BarClosed` per market in today's settling order, then one `Complete`. A market no machine listens to makes no moment and sends nothing; it is brought up to date whenever something is sent.

- `ContextAPI`, `_contexts_`, `_closing_`, `_load_context_` and the "finest" and "runs alone" refusals go. `_nests_` moves to `RealtimeAPI`, which keeps refusing what it cannot feed until step 6.
- Equity keeps one point per bar of the run's timeframe.

- [ ] `test_one_market_is_its_own_clock` and `test_a_nested_mix_is_the_finest_markets_clock` (`H1`, `H4`, `D1`).
- [ ] `test_bars_that_end_together_give_one_decision`: `M30` with `M45` over a day; at 90 minutes both are revealed before the only decision.
- [ ] `test_a_gap_of_several_bricks_gives_one_decision`.
- [ ] `test_the_full_walk_gives_the_same_fills`: three strategies with orders, stops and trailing, once with the tick filter and once visiting every tick; the exports are identical.
- [ ] Watch them fail, implement, gate. Commit `[Library][System] Ran Every Mix of Bars on One Clock`.

### Task 11: Any bar, everywhere offline

**Files:** `Library/System/{Optimization,Learning}.py`, `Library/Strategy/{Markets,Hybrid/DDPG,Portfolio/Rotation}.py`, `Tests/System/test_Mixes.py`.

- [ ] In `test_Mixes.py`, part of every run of the suite: a backtest on `T100`, on `R10` and on `M30` with `M45` runs, reports and repeats itself; an optimization searches `M30` against `R10` and its winner equals a backtest of it; a learning run trains on `H1` with `R10`.
- [ ] `test_a_window_without_a_bar_ends_normally`: `R500` over one day gives a report with no trades.
- [ ] A learning strategy decides on its first market and observes the others; candidates on the same bars run together.
- [ ] `Rotation` counts by a duration, so it refuses a run on bars without one; live refuses `R` with "Renko runs offline only for now".
- [ ] Watch them fail, implement, gate. Commit `[Library][System] Ran Backtests, Optimization and Learning on Any Bar`.

### Task 12: Charts, speed and facts

**Files:** the report's plots in `Library/System/System.py`, `Docs/ARCHITECTURE.md`, `Docs/DESIGN.md`.

- [ ] `test_a_thinned_chart_keeps_every_peak_and_trough`: a curve of a million points drawn with the setting's number of points keeps its highest and lowest value and both ends; tables and exports keep every bar.
- [ ] Measure, each the median of three runs on an idle machine:

| Measure | Today | Must reach |
|---|---|---|
| EURUSD `H1` 2023, the loop | 2.70 s | 1.6 s |
| EURUSD `M1` a month, loading | 6.1 s | 1.0 s |
| EURUSD `M1` a month, a bar | 204 µs | 150 µs |
| Memory a bar | 25 KB | 1 KB |
| EURUSD `T10` a year | refused | 5 minutes |

- [ ] A target that is missed is reported with its profile, never met by dropping a check.
- [ ] The facts of step 2 move to `ARCHITECTURE.md`; section 3 of `DESIGN.md` keeps only what is left for live.
- [ ] Gate. Commit `[Library][System] Thinned the Charts and Recorded the New Speeds`.