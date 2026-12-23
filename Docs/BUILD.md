# Step 5 — Strategies That Talk Under One Portfolio

The build plan of `DESIGN.md`, step 5 (sections 4, 5, 6 and 7). It is deleted when the step closes.

- **Goal:** every order is answered in its own instant, strategies and the portfolio talk, the portfolio sizes and suspends each strategy, and every decision is on record.
- **Rules of every task:** its test first, seen failing; then the whole suite, the goldens and `test_Mirror.py`, since all of it runs in both engines. Without a portfolio, a weight or a message, every run stays byte for byte what it is.
- **Goldens that will move, and why:** 35 (`Rotation`), 36 (`Exposure`) and `Consistency/Mandates`, because orders no longer wait for the other products and a cap is divided into shares. 35 and 36 are recorded again in cTrader, once, at the end. Any other golden that moves stops the task.
- **Left out on purpose:** weights that follow performance (step 9, which must beat equal ones), a person suspending a mandate and `--portfolio` live (step 6), risk measures and news windows (step 8).

## How it fits today's code

| Today | Step 5 |
|---|---|
| Orders of a bar's close wait in `SystemAPI._review_` until every mandate of that timeframe has closed it | `_review_` judges what a cycle brought, at once |
| A refusal of the limits is put into each engine's own queue (`BacktestingAPI._enforce_` turns the queue around, `RealtimeAPI._queue_`) and told in a cycle of its own | One loop in `SystemAPI`, the same in both engines, tells every answer and message inside the cycle, until nobody adds anything; then everything leaves together |
| The portfolio's refusal is only logged | Told as `Denied`, with the order and the reason |
| `ExposureAPI` and `LimitAPI` each measure exposure | One place measures it, for the view, the portfolio and the limits |

## Tasks

### 1. Answers at once, and nobody waits
- `SystemAPI._decide_(engine, actions)`: the portfolio, then the limits, then each answer told to its mandate in the order the orders came; what it answers goes the same way. It ends when nothing is left to tell, and the orders let through leave together, before anything else happens. `_closures_`, `_proposed_`, `_boundary_`, `_released_`, `_frontier_`, `_refused_` and the queue turning in `BacktestingAPI` go.
- `ApprovedUpdateAPI(Action)`, `UpdateID.Approved = 93`: both let it through, and it leaves in this instant. `DeniedUpdateAPI` gains `Action`, `None` when the broker refuses. `ProposalAPI.Reason` is where a portfolio writes why.
- The same order sent again in answer to its own refusal is logged and not told, as today, whoever refused it.
- `RotationAPI` hears the bars itself: it rotates when every mandate has closed the due bar, without waiting for one that already missed the bar before it, or when a later bar closes.
- **Tests:** `test_an_order_is_judged_when_its_own_bar_closes` · `test_the_refusal_of_a_portfolio_is_told_with_its_reason` · `test_an_approval_is_told_before_the_fill` · `test_a_refused_order_can_be_replaced_in_the_same_instant` · `test_a_rotation_waits_for_every_mandate_but_a_silent_one` · mirror scenarios `approvals answered` and `a portfolio answered`.
- **Done when:** a run without a listener for `Approved` is as fast as today, and Goldens 1-34 are identical.

### 2. The view
- `update.Portfolio` on every event, set once by `DispatcherAPI`: `ViewAPI` with `Book`, `Mandates` by name (book, weight, whether suspended) and `Exposure` per product and per currency, longs and shorts apart. Worked out when read, so a strategy that never looks pays nothing.
- The measure of `_standing_` and that of `ExposureAPI` become one: volume in the account's currency, and risk at the stop.
- **Tests:** `test_the_view_adds_up_to_the_books` (random runs, against a sum by hand) · `test_a_view_costs_nothing_unread` · `test_the_limits_and_the_view_agree`.

### 3. Messages
- `MessageActionAPI(To, Subject, Value)` and `MessageUpdateAPI(From, To, Subject, Value)`: to a mandate, a strategy's name, `Portfolio` or everyone (never the sender), in the order sent, in the loop of task 1. The portfolio hears every message. A receiver that is not in the run is refused by name before it is lost.
- `RoundsPerInstant` in `Limits`: past it, orders are refused and messages dropped, with one warning. No limit unless set.
- **Tests:** `test_a_message_arrives_in_the_same_instant` · `test_a_message_reaches_whom_it_names` · `test_an_order_in_answer_to_a_message_passes_the_limits` · `test_rounds_stop_an_exchange_that_never_settles` · random runs that talk, twice each and identical.

### 4. Weights and shares
- `Weight` of a mandate in the file (1 by default). What it opens is multiplied by it and brought to the product's volume step before the portfolio sees it; a volume that falls below the smallest is refused with that reason. A change of volume of what it holds is not multiplied, since it starts from the weighted volume.
- `WeighActionAPI(Mandate, Weight)`: the portfolio moves a weight, within its `MinWeight` and `MaxWeight`; the next order feels it.
- `ExposureAPI`: `MaxCurrencyRisk` and `MaxMarginUsage` are divided by weight among the mandates that can use them, and an order is judged against its mandate's share alone. `MaxPositions` stays whole, with `Ranking`. `MaxNetCurrencyRisk` measures both sides of a currency together and refuses the close that would pass it.
- **Tests:** `test_a_weight_scales_what_a_mandate_opens` · `test_a_weight_of_one_changes_nothing` · `test_a_share_is_the_same_whoever_asks_first` (random orders, every permutation of the mandates) · `test_a_close_that_uncovers_a_hedge_is_refused` · `test_a_portfolio_halves_everyone_in_drawdown`.

### 5. Suspend and resume
- `SuspendActionAPI(Mandate, Reason)` and `ResumeActionAPI(Mandate)`, the portfolio's: a suspended mandate runs on, only reductions pass (`Denied` with the reason) and its waiting entries are cancelled. A loss limit that is reached cancels the waiting entries it holds for too, which today still fill.
- Weights and suspensions are in the live snapshot, so a restart finds them.
- **Tests:** `test_a_suspended_mandate_can_only_reduce` · `test_suspending_cancels_waiting_entries` · `test_a_reached_loss_leaves_no_entry_waiting` · `test_a_restart_finds_weights_and_suspensions`.

### 6. The decisions on record
- `Export/Decisions.csv` in both engines: one row for each order and each message, with the instant, who sent it, the volume asked and weighted, the portfolio's answer, the limits' and the broker's, and the reasons. Kept only when a run exports.
- **Tests:** `test_every_order_is_on_record_once` (against the orders and deals) · `test_a_run_that_does_not_export_records_nothing`.

### 7. A report per mandate
- `Export/Account/Mandates.csv` and the terminal: net result, return, worst drawdown, costs, share of the total, correlation with the others, orders refused, and the volume held against another mandate on the same product.
- **Tests:** `test_the_report_adds_up_to_the_account` · `test_the_correlation_equals_numpys`.

### 8. Close
- The golden `Mandates` with weights, messages and a suspension; Goldens 35 and 36 through cTrader's command line, both halves; an independent review; the speed of the five-product loop and of a single run against step 4; documents, push, cleanup.

## Review focus

- An order both approved by the portfolio and refused by the limits must be told once, as refused.
- A strategy that orders in answer to `Approved` and never stops: `RoundsPerInstant` is what ends it, and its warning must name the mandate.
- A message or an answer to a mandate that has not begun yet.
- A live restart between an approval and its fill.
- Two orders of one instant that each fit the cap alone and not together.