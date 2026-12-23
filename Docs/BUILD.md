# Step 5 — Strategies That Talk Under One Portfolio

The build plan of `DESIGN.md`, step 5 (sections 4, 5, 6 and 7). It is deleted when the step closes.

- **Goal:** every order is answered in its own instant, strategies and the portfolio talk, the portfolio sizes and suspends each strategy, and every decision is on record.
- **Rules of every task:** its test first, seen failing; then the whole suite, the goldens and `test_Mirror.py`, since all of it runs in both engines. Without a portfolio, a weight or a message, every run stays byte for byte what it is.
- **Goldens that will move, and why:** 35 (`Rotation`), 36 (`Exposure`) and `Consistency/Mandates`, because orders no longer wait for the other products and a cap is divided into shares. 35 and 36 are recorded again in cTrader, once, at the end. Any other golden that moves stops the task.
- **Left out on purpose:** weights that follow performance (step 9, which must beat equal ones), a person suspending a mandate and `--portfolio` live (step 6), risk measures and news windows (step 8).

## Tasks

### 3. Messages
- `MessageActionAPI(To, Subject, Value)` and `MessageUpdateAPI(From, To, Subject, Value)`: to a mandate, a strategy's name, `Portfolio` or everyone (never the sender), in the order sent, in the loop of `SystemAPI._decide_`. The portfolio hears every message. A receiver that is not in the run is refused by name before it is lost.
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