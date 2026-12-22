# Build Plan — Step 3, the mirror

**Goal:** the same sequence of prices and decisions gives the same answers in the backtest and live. **Design:** `DESIGN.md`, sections 6 and 8. Deleted when the step closes.

**How:** the hard limits move from the live engine to the base both engines share, so one piece of code answers for both. The backtest then sends what it leaves out today, and a test compares the two engines from then on.

## Rules of every task

- Its test first, seen failing; then the whole suite and the 36 goldens; then one commit.
- **With no limit given and no machine wired to ticks or bar opens, nothing changes:** every golden identical, and the H1 2023 loop stays at 1.63 s.
- The demo is only read. Nothing here goes live.

## To confirm

| # | Question the design left open | Proposed |
|---|---|---|
| 1 | How a person lifts a breached total loss | By giving the deployment a new `--start-balance` or a new `--total-loss`. A restart alone never lifts it |
| 2 | Which limits can `Close` | The two losses only. The others are checked before an order goes out, so an order never breaks them |
| 3 | Requests per minute | One number. Closes, reductions and cancellations count but always go; everything else stops at the number. The reserve for exits is what you leave below the broker's own cap |
| 4 | `Close` live | Refused at the start, by name, until step 6: only the Connector sees every tick, and a late close would not respect the limit. `Stop` works live from this step |
| 5 | Limits of one mandate alone | With step 4, whose file is the first place that can name them |

## Tasks

### 1. The demo difference

**Files:** `Library/System/Rehearsal.py` (read), `Docs/PLAN.md` 2.1. A fault found adds its test in `Tests/System`.

- [ ] Replay the whole demo, since 17/12 02:28 (304 trades by now, against the 20 of the first look), with `RehearsalAPI._opened_`, `_twin_` and `unmatched`.
- [ ] Every position without a twin gets a cause. The money apart is split into entry price, exit price, volume and costs, and the parts add up to the cent.
- [ ] A fault of the engine is fixed here, test first. Delay and slippage go to step 7 with their amounts.
- [ ] The causes go to `PLAN.md` 2.1, and the row leaves `DESIGN.md` section 8.

First, because a fault found here would change what the other tasks build on.

### 2. The same limits in both engines

**Files:** `Library/System/{Limit,System,Realtime,Backtesting,Deployment,Main}.py`. Tests: `test_Limit.py`, `test_Main.py`, `test_Deployment.py` in `Tests/System`.

| Piece | What it does |
|---|---|
| `LimitAPI.declare(parser)` | Adds today's flags (`--max-volume`, `--max-positions`, `--daily-loss`, `--total-loss`, `--start-balance`, `--zone`) to a deployment and to `Backtesting` |
| `LimitAPI.collect(settings, section) -> dict` | Reads the flags and the parameter file's new section `LimitManagement`; a flag wins. Replaces `DeploymentAPI.limits` |
| `SystemAPI._limited_(actions) -> list` | Today's live check, called once a cycle, after the portfolio. Live adds the pause and the unsaved snapshot on top |
| `SystemAPI._answer_(action, reason)` | Live as today; offline `_deny_` of the action's mandate |
| `SystemAPI._now_() -> datetime` | Live the clock; offline the tick of the instant |

- [ ] `test_a_backtest_refuses_what_a_deployment_refuses`: with `Positions: 1`, a script that opens twice on one bar gets one position and one `Denied` with the reason `Positions 1 at 1`.
- [ ] `test_a_flag_wins_over_the_file`: the file's `Volume: 1000` and `--max-volume 2000` give `{"Volume": 2000.0}`.
- [ ] `test_an_optimization_scores_its_candidates_under_the_files_limits`.
- [ ] The existing tests of `test_Limit.py` stay as they are, except for the names moved.

### 3. A loss limit fires at its tick

**Files:** `Limit.py`, `Backtesting.py` (`_exposure_`, `_expiry_`, `_walk_`), `Realtime.py`. Tests: `test_Limit.py`, `test_Margin.py`.

| Piece | What it does |
|---|---|
| `LimitAPI.level(now) -> float \| None` | The highest equity at which a loss limit fires. Joins the floor of `_exposure_`, so the tick filter finds the tick |
| `LimitAPI.roll(now) -> datetime` | The next midnight of the zone. Joins `_expiry_`, so the first tick of a day is always walked |
| `--total-loss 10 Close` | The flag's form of the file's `TotalLoss: [10.0, Close]`; without `Close` it stops, as today |
| `LimitAPI.breach(equity, now) -> bool` | Marks what fired, and tells whether to close. A daily breach lifts the next day; a total one is kept in `memory()` |

- [ ] `test_a_loss_limit_fires_at_the_same_tick_whatever_the_resolution`: `Auto` and `Tick` give the same moment, with the equity at or below 9,000 there and above it one tick before (balance 10,000, `TotalLoss: [10.0, Close]`).
- [ ] `test_a_breach_closes_every_product_and_cancels_every_waiting_order` at that tick, on two securities.
- [ ] `test_a_gap_beyond_the_level_closes_at_the_first_price_after_it`.
- [ ] `test_a_recovered_equity_does_not_lift_a_breach`; `test_the_daily_limit_lifts_at_the_next_day`, over a weekend too.
- [ ] `test_a_total_loss_stays_through_a_restart_until_a_person_lifts_it` (question 1).
- [ ] `test_closing_is_refused_live_by_name` (question 4).

### 4. The new limits

**Files:** `Limit.py`, `System.py`, `Library/Strategy/Portfolio/Exposure.py` (its conversion and margin helpers move where both can use them). Tests: `test_Limit.py`.

| Key · flag | Refuses an opening or a raised volume when |
|---|---|
| `Exposure` · `--max-exposure` | one currency, longs and shorts added, would pass this percent of the equity |
| `Margin` · `--max-margin` | the margin used would pass this percent of the equity |
| `Spread` · `--max-spread` | the quote's spread is wider, in pips |
| `Age` · `--max-age` | the quote is older, in seconds |
| `Requests` · `--max-requests` | the last 60 seconds hold this many requests. Changes stop too; exits never do |

`StandingAPI`, a small record in `Limit.py`, holds what the account has at that moment: positions, balance, equity, margin, exposure per currency and requests. It is built once a cycle and grows with every order let through, so orders sent together cannot pass a limit together. `LimitAPI.refuse(action, standing, weight)` reads it; `weight` is what the order adds, worked out only when one of these limits is set.

- [ ] One test per row, each just under and just over its number. For exposure: 10,000 EURUSD long and 10,000 EURUSD short add up to 20,000 EUR.
- [ ] `test_an_exit_goes_when_the_requests_are_spent`.
- [ ] `test_orders_sent_together_count_together`, for exposure and margin.

### 5. Each event shows its own state

**Files:** `Backtesting.py` (`send_action`). Tests: `test_Order.py`.

An event waiting in the queue keeps the live position, so a second change in the same cycle rewrites what the first one shows. `_freeze_(uid)`, called before an action changes a position or an order, gives a waiting event a copy of it. The last event still carries the live object, so the books end as today, and a cycle with one change copies nothing.

- [ ] `test_two_changes_in_one_cycle_show_two_states`: a stop moved, then a volume raised. The first event has the old volume, the second the new.
- [ ] The same for a waiting order.

### 6. Ticks and bar opens

**Files:** `System.py` (`_wire_`), `Backtesting.py` (`_traverse_`, `_stream_`, `_walk_`, `_quiet_`). Tests: `test_Markets.py`, `test_Mixes.py`, `test_Walk.py`.

- `_wire_` keeps which of the two events a machine waits for. Neither: nothing changes.
- **Order, as the Connector sends it:** the bars that closed, the bars that opened, the tick, the price targets.
- With several timeframes the closes and the opens share one cycle, with one timeframe they are two, as live.

- [ ] `test_a_bar_that_opened_shows_only_its_first_tick`: open, high, low and close are one price, so no strategy sees ahead.
- [ ] `test_every_tick_arrives_once_and_in_order`: as many as the tape holds in the span, on time, tick and Renko bars.
- [ ] `test_a_run_wired_to_neither_walks_the_same_ticks_as_before`: the same count of walked bars and the same trades.
- [ ] `test_ticks_need_the_tape`: a coarser `--resolution` is refused by name.
- [ ] Measure a month of ticks, and write the speed in `ARCHITECTURE.md`.

### 7. The order of one instant

**Files:** `Tests/System/test_Instant.py` (new), `ARCHITECTURE.md`, `DESIGN.md` section 8.

- [ ] `test_the_order_of_one_instant`: two securities, a portfolio and a limit. The recorded sequence is: bars applied, mandates in order, portfolio, limits, orders out, refusals back.
- [ ] `test_a_bar_is_decided_before_the_orders_its_next_tick_fills`. The design puts fills first, but the backtest decides first today, and its goldens match cTrader's own runs. If the test confirms it, the design's sentence is corrected, not the engine.

### 8. The test that compares both engines

**Files:** `Tests/System/test_Mirror.py` (new). It uses the live engine over the offline broker that `Tests/Recovery/test_Downtime.py` already has, with no downtime.

- [ ] `test_both_engines_give_the_same_answers`, one case per scenario: every order kind and change, stops, targets, expiry, stop-out, margin call, trailing, ticks, bar opens, two securities, a portfolio, each limit. The events, their states, the refusals and their reasons, the trades and the balance are equal.
- [ ] `test_every_event_and_control_exists_in_both_engines`: every `UpdateID`, every `ActionID`, every deployment setting and every limit is met in the scenarios above, or stands in `APART` with its reason (a person's button, a lost connection). A name in `APART` that the backtest does have fails too, so the list never goes stale.

### 9. Close the step

- [ ] An independent review of the whole step; its findings fixed.
- [ ] `ARCHITECTURE.md` updated, the built parts cut from `DESIGN.md`, this file deleted, the cleanup done.