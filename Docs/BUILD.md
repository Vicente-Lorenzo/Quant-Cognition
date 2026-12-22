# Step 4 — Several Strategies in One Backtest

The build plan of `DESIGN.md`, step 4 (sections 2, 5 and 6). It is deleted when the step closes.

- **Goal:** one file runs several strategies, over any products and timeframes, on one account in one backtest.
- **Rules of every task:** its test first, seen failing; then the whole suite, the 36 goldens and `test_Mirror.py`. Without the file every run stays byte for byte what it is.
- **Left out on purpose:** messages, weights, suspending and answers told at once are step 5; the live engine is step 6, so `--portfolio` exists on `Backtesting` only and `APART` says why.

## How it fits today's code

| Today | Step 4 |
|---|---|
| A mandate is one security of the run; its ticker is its identity (`_mandate_at_`, `ActionAPI.Security`, the proposals, the books, the folders) | A mandate has a `Name`, unique in the run: its ticker without the file, `<name in the file> <product>` with it. Its `Ticker` stays what it trades |
| One strategy class, one timeframe, one list of markets for the run (`_strategy_`, `_timeframe_`, `_markets_`, `_settling_`, `_deciding_`, `_windows_`) | They belong to the mandate |
| One engine per security (`_executor_`), each reading its own prices | One engine per mandate still, but mandates share the prices and bars of a product, read once |
| Margin is held per engine | Margin is held per product, over every mandate that trades it |

## Tasks

### 1. Prices read once
- `BacktestingAPI._gather_()` lists every tape a run needs (traded products and conversion pairs, each over its widest window) and reads them together, at most `readers` connections in all; `_load_tape_` and the conversions cut from it.
- **Tests:** `test_a_run_reads_each_tape_once` (counts the reads of seven pairs: 13, not 19) · `test_shared_prices_change_no_trade`.
- **Done when:** seven majors over half a year take under 12 s (30 today), measured three times. Five securities walk 15 % slower since step 3, which prices each at the same instant for the stop-out (2026-12-22): look for it in `_lowest_`.

### 2. A mandate has a name
- `MandateAPI.Name`; `ActionAPI.Mandate` beside `Security`: an action goes to the mandate named, else to the only one trading the security named, else it is refused by name. `ProposalAPI`, `ProposalsUpdateAPI.Books/Markets/Securities`, the log tags and the export folders use the name.
- **Tests:** `test_without_a_file_a_mandate_is_its_ticker` · `test_an_action_reaches_the_mandate_it_names` · `test_a_security_traded_twice_must_name_its_mandate`.

### 3. Two mandates on one product
- A position belongs to the mandate that opened it. Margin of one product is worked out over its mandates together (`Max`: the larger side of all of them). A netted account refuses it until step 12.
- Ties of one instant go in the file's order.
- **Tests:** `test_two_mandates_that_never_meet_equal_their_single_runs` (trade for trade, with room to spare) · `test_opposite_mandates_share_their_margin` · `test_a_stop_out_closes_the_position_with_the_most_margin_whichever_mandate_holds_it` · `test_a_netted_account_refuses_a_product_traded_twice`.

### 4. A strategy, a timeframe and markets of its own
- `_declare_`, `_section_`, the warm-up windows, the settling and deciding ranks and the bar clock move from the run to the mandate. The run's timeframe becomes its finest.
- Orders that wait for their bar's boundary (`_review_`) wait only for mandates of the same timeframe.
- **Tests:** `test_three_strategies_on_three_timeframes_equal_their_single_runs` · `test_the_equity_curve_of_the_account_adds_up_to_the_cent`.

### 5. The file
- `PlanAPI` (`Library/System/Plan.py`): reads `--portfolio PATH`, checks it, and gives the mandates in order: name, strategy, product, timeframe, parameters (the ladder, then what the file changes).
- **Refused by name:** a name used twice, an unknown key or strategy, a mandate without products, two identical mandates, `--strategy` or `--ticker` beside the file.
- The run folder keeps the file as read and every mandate's resolved parameters, and a replay of that folder gives the same run.
- **Tests:** one per refusal · `test_a_file_of_one_mandate_equals_the_run_without_it` (every export byte for byte) · `test_a_run_folder_replays_itself`.

### 6. Limits of one mandate
- `Limits` under a mandate: `Volume`, `Positions`, `DailyLoss`, `TotalLoss`, `Requests`, checked after the account's, over that mandate's own book. `Close` closes what it holds and nothing else.
- **Tests:** one per limit · `test_a_mandates_loss_closes_only_its_own_positions` (at the exact tick).

### 7. Products that are only read
- A market may name other securities; they feed bars and indicators and are never traded. A strategy that names several gets one mandate over all of them.
- An opening on a product that is only read is refused by name.
- **Tests:** `test_a_filter_on_another_product_decides` · `test_a_read_product_adds_no_position_and_no_cost` · `test_a_read_bar_is_known_only_once_it_has_closed`.

### 8. The portfolio's own markets
- `PortfolioAPI` takes the sections of a strategy; a market with only a timeframe covers every product of the run. Its machine hears its bars after the mandates' bars of the same instant are applied and before anything is reviewed.
- **Tests:** `test_the_portfolio_hears_its_daily_bar_before_it_reviews` · `test_a_portfolio_in_drawdown_changes_state` · Goldens 34 to 36 unchanged.

### 9. Close
- A golden of four mandates, two on one product, replayed with the others.
- Independent review, documents, cleanup, push.

## Watch for
- The account's equity marks when two mandates price the same product at the same tick.
- A mandate whose bars end before the others' (a product with another session).
- `Optimization` and `Learning` share these paths and keep one mandate: their scores must not move.
- State left on an engine between two runs in one process.