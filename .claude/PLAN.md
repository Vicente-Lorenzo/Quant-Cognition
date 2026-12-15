# Plan

The single planning file, written 2026-09-10; renumbered 2026-10-21 (open phases 1-11 in the order they will be done, finished ones in the Done log, Appendix C maps old numbers).

**Here:** work not yet done, in order, with its evidence and closing condition. **Not here:** generic conventions (`CLAUDE.md`), cAlgo facts — state, invariants, traps, architecture (`ARCHITECTURE.md`) — and what git history records. **A finished phase becomes one Done-log row** (what, when, where its facts live) and its details are deleted; **a finished item is deleted when it closes**, once any surviving fact has moved to `CLAUDE.md` or `ARCHITECTURE.md`.

No quick fixes to make a result look better: every phase is a structural change that leaves the framework permanently correct.

---

## Order of work

Phases run in number order; "Can start" says only what their gates allow.

| Phase | Scope | Gate | Can start |
|---|---|---|---|
| **0** | One codebase, two environments — what the first changelist left, the rest of the documentation pass, the Linux run, the defects found while documenting | none | **now, first** |
| **1** | Live trading — built 2026-10-21; what remains: notifications live, a pinned deployment, the internet drop, the downtime laboratory, demo before live, the Open API transport; other brokers alongside (1.7) | none | **now** |
| **2** | Backtesting engine, round two — accuracy against live demo fills (2.1), the comparison with other engines (2.2), slippage and latency (2.3) | 2.3: the fills of Phase 1 | 2.1 and 2.2 now, 2.3 after 1 |
| **3** | The framework hard pass — speed and simplicity in every module, Logging first | none | now |
| **4** | Optimization and Learning methodology — the brainstorm (4.7) first, as it reshapes 4.6 and 4.8 | none | now |
| **5** | Web app, opened by the Research schema (5.0) | none | any time |
| **6** | Live trading panel at `/trading` | Phases 1 and 5 | after 1 and 5 |
| **7** | Indicator connector — Python indicators on cTrader charts | none | any time |
| **8** | Interactive Brokers provider | Phase 6 | after 6 |
| **9** | Option strategy pricer and backtester | Phase 8 (chain data) | last |
| **10** | Free-threaded Python — investigate | none | any time |
| **11** | Remaining — small items, each taken on its own | none | any time |

**Resumed 2026-12-11 with Phase 0** (on hold 2026-10-26 for the thesis; nothing was left half-built: Phase 1 is built and drilled on demo, 1.1-1.7 remain, and 2.1 was measured and its reference decided). After Phase 0: 2.1's demo recording, and 1.1 once the notification credentials are stored.

**Five rules bind the order.**

1. **Nothing touches the engine without the goldens:** `Tests/Golden/Offline` and `Tests/Golden/Online` (the `Test` strategy's Goldens 1-10 and 16, and the matrix, Goldens 21-36) and `Tests/Golden/Consistency/DDPG`; `pytest Tests/Golden --golden` replays every offline golden byte for byte, each with its own parameters and contract pinned.
2. **A cTrader re-baseline is a versioned event, never part of a refactor.** The last ones re-based every `Test` golden for the swap time (2026-10-12) and Golden 36 for `Limits` (2026-10-20), each explained in `Tests/Golden/RESIDUALS.md`; an engine change that moves output deliberately gets its own session and section there. **Declared exception, 2026-09-15:** the offline half was re-baselined once outside a session when `shrink_dtype()` was removed from `DataframeAPI.frame` (every database read and preload tape had downcast `Float64` prices to `Float32`) — an input fix, not engine logic; pre-fix exports in commit `578c9a5`, the before/after in `RESIDUALS.md`, "Re-baselined 2026-09-15".
3. **Trained weights follow the engine.** Every engine change invalidates them, so a model is trained only when needed, after the engine work that would move it.
4. **No secret lives anywhere but the credential store, and it travels by reference** (`ARCHITECTURE.md`, "Secrets"; nor in git or a repository file). The store is a plain database table, so discipline protects it. Every phase talking to an external API — live trading and its notifications (1), the live panel (6), Interactive Brokers (8) — starts from the store, never retrofits it.
5. **One tape, one writer at a time.** The London-local tape was converted once into `Market.Tick`, in UTC — proven identical to what the Open API serves — and the old tables are gone (2026-09-25). The Market service is its only writer: market data is dropped and refilled from `HORIZON` through it. Two writers on one table would move every engine number without an error.

---

## Phase 0 — One codebase, two environments (opened 2026-12-11)

Master (`cAlgo`, `Library`) and Office (`Workarea/tooling`, `Tooling`) share `Utility`, `Database`, `Logging`, `Bloomberg` and `App/V1` (`CLAUDE.md` "ENVIRONMENTS & SYNC", `/sync`). Aim: work the same way in either place and never think about syncing. The Office's first changelist, `Office-To-Master.md` (1815 lines, 2026-12-11; outside the repo in `Downloads`), holds every Office improvement the Master lacks; every Feature, Fix, Problem and Seam is implemented unless its **Decided** bullet says otherwise.

### 0.3 Left from the first changelist
- **The Scheduler, not shared yet (G3 part 3).** Decide with the user whether the Office wants it. Share what it needs, do not hook it: `Owner` and `Auditor` are foreign keys to `Auth.User` in four live tables, so a neutral default would change their structure, while `Auth` (`Role`, `Access`, `Team`, `Office`, `User`), `Engine` and `Notification.Severity` already hold nothing of an environment. Before sharing: the `"Quant"` defaults of `Auth/Auth.py` and `Notification`, and the `"Library.Scheduler.Runner"` literal in `Executor.py` (the rename covers it). It runs on Postgres only (`LISTEN`/`NOTIFY`, `DISTINCT ON`), so the Office needs a Postgres database for it.

### 0.4 The documentation pass
`CLAUDE.md` rule 2, module by module. **Done 2026-12-13:** the shared modules and their tests. **Left:** the rest of `Library` (`App/V2`, `System`, `Web`, `Book`, `Strategy`, `Protocol`, `Indicator`, `Scheduler`, `Market`, `Statistic`, `Spotware`, `Model`, `Universe`, then the small ones), `Script`, `Tests` and the C# `Sources` (XML doc comments), about 6,800 docstrings. Documentation only: compare each file's syntax tree without docstrings against its committed version, and run the suite after each module. **Closes when** every file complies.

### 0.5 Portability
**Done 2026-12-13 on Windows:** the shared modules import under another root name with no database driver, their tests pass in a renamed copy holding nothing else, asset names match case for case, and every text read or write names its encoding. **Left:** the same tests on Linux (fork, unwritable roots), on this PC's WSL 2 (Ubuntu 26.04, installed 2026-12-14; its login is in the vault): its own environment, clone and Postgres, then the full suite and the goldens. **Closes when** they pass there.

### 0.6 Defects found while documenting the shared modules
Found 2026-12-13 by reading, confirmed by running where marked ✓; none fixed. Each fix goes in with its own test.
- **Wrong result ✓:** `PathAPI` without `module` anchors on the working folder · `PruneAPI.stale` calls a just-created empty folder stale · `Parameter["path"] = x` (also `data`, `parent`, `parent_key`, `_cache_`) sets the node's attribute, not the data · `EnumerationAPI.parse` returns a member's string value unparsed · `join_arguments` loses a double quote, or a tab without a space · `htmlize(html.Br())` renders `<br></br>`, two breaks in HTML5 · V1 `Import.js` garbles accented text (`atob` without a UTF-8 decode).
- **Database, misdirected writes ✓:** Postgres `copy()` (and `merge()`) ignores `database` and writes to the handle's own · `execute()` with parameters and another target returns the wrong cursor.
- **Database, wrong result ✓:** Postgres `size()` finds nothing outside the administrative database · `list()` of the handle's own database returns one empty row · a DATE, TIME or INTERVAL column outside the structure raises · `flatten()` drops 0 and "" · an overridden `@overridefield` property is exported twice · copying or pickling `DatametaAPI` recurses · an aware `Datetime` other than microseconds UTC raises.
- **Database, by reading:** `kill()` and `sessions()` match names with LIKE, so `_` is a wildcard · `reorder()` drops a column left out · Postgres `realign()` misses lowercase names, `merge()` fails on a generated identity · SQL Server `Sessions.sql` reads a column that does not exist, and a one-column `insert(returning=)` can pass 1,000 rows · Oracle: templates end in `;`, the identity clause is out of order, the catalog checks look for upper-case names. Check the SQL Server ones at the Office, which has a server.
- **Hangs and lifetimes:** `StorageAPI` exit and `terminate()` call `flush()`, which waits with no limit, before `detach()`'s timeout applies · `Runtime.terminate` calls `children()` outside its `try` · `RemoteAPI._broadcast_` publishes before its `try` · `PipeAPI.start()` after `stop()` never serves · `BlockAPI` on POSIX may drop the parent's registration · `ServiceAPI.__del__` of a child disconnects the shared parent · the Web tray's Restart never relaunches.
- **V1 app:** a parent page linked after its child is merged but never indexed · `email=True` always outputs `no_update` · back and forward give a reenter event · trigger stores start non-empty, so the `not trigger` guards never block · `on_clean_*` counters are shared by every browser · a page without navigation keeps the previous page's · `ButtonAPI` opens a new tab even when internal · `ContainerAPI` drops a tuple or a single component · session `StorageAPI.progress` divides by a `total` of 0 · the login strips spaces from passwords · the tooltip icon and the identity-card rows probably render wrong (not seen rendered).
- **Dead or misleading:** `match_env_vars` needs the keyword in both name and value, no callers · `inspect_module` takes a dotted folder name for a file · `ComponentAPI.__repr__` never applies · `.seaborn` unused.
- **Tests weaker than their names:** `test_colors_are_distinct_across_levels`, `test_mirror_keys_are_distinct_per_host_process_and_start`, `test_lock_blocks_destination_changes`, storage `test_lock_blocks_the_setters` · `Tests/Logging`'s `isolate` does not restore `_color_` or `logging.raiseExceptions`.
- **The suite runs twice at once:** the tests share one `Tests` database, so a run during `Python.Upgrade`'s breaks both (2026-12-13: 37 false failures, `Quant.next` marked `Failed`). The suite should hold a machine-wide lock of its own.

---

## Phase 1 — Live trading: deployment and recovery

**Requested 2026-10-04; built 2026-10-21; drilled on demo** (`ARCHITECTURE.md`, "Live deployment and recovery" and "The link fails loudly"): deployment as a Scheduler service task (rebuilt on the Scheduler 2026-10-23), runner, per-cycle snapshot with its actions, recovery by broker reconciliation and replay through the live dispatch, link heartbeat and timeouts, pre-flight, limits, kill switch, notifications, the crash laboratory (`--revive`). Python killed, cTrader killed, the whole chain killed, a close by hand and a stop loss hit while down each recovered unattended. Built for live accounts and recovery never adds a step (Appendix B: a position opened without a stop stays without one).

What remains, in order; 1.7 runs alongside.

### 1.1 Notifications, live

The module and service run in the `Notification` workflow; the Scheduler's alerts write to it, for `Operations`. Nothing is sent until credentials and recipients exist, and a message nobody is to receive is marked `Sent`, which hides it: give it a status of its own. Store `Google · Notification` (a Gmail address and app password, kind `Password`), `Telegram · Notification` (a bot token from @BotFather, kind `Token`) and `Healthchecks · Notification` (the check's ping URL, kind `Token`) with `python -m Library.Credential.Main store … --secret`; add recipients with `python -m Library.Notification.Main add`; restart the service.

- **Done when:** a test message reaches every channel and audience; one written with the internet off arrives once it is back; stopping the Scheduler raises the outside alert within five minutes.

### 1.2 A pinned deployment

The drills ran unpinned (no `--commit`), from the repository. Deploy one pinned to a commit (needs a clean tree: the runner makes its git worktree, builds that copy's Connector and runs Python from it, `Root`), then check that editing the repository leaves it untouched.

### 1.3 The internet drop

Not drilled: cutting the line also cuts the session driving the drill. Pull the network cable during a demo deployment with a position open and its stop hit while down. Also answers whether the cTrader command line re-reads its password to reconnect.

### 1.4 The downtime laboratory

`--revive` proves a crash with no downtime is invisible. Add the other half offline: stop the strategy for a span while the backtester keeps the broker side alive, recover through `ReconcileAPI` from the simulator's records, and require the states and memory the policy implies. Scenarios: stop loss, take profit, close by hand, partial close, stop-out, a pending order filled and one expired, an entry and an exit signal while down, a crash between sending an order and its answer, two deployments on one account.

### 1.5 Demo before live

Nothing yet checks that an Administrator's live task had demo runs agreeing with their offline twins. Before a live task may start, require a set period on demo in which a backtest of the same parameters over the same span opened every position the deployment opened, as the goldens' twins do (the recording is 2.1's).

### 1.6 The Open API transport

Decided 2026-10-21 (Appendix B): the command line trades first; the Open API reads the broker for every recovery and the kill switch, an independent check on the cBot; then it learns to trade, and both run one strategy side by side on demo until their update streams agree event by event. Measured reliability then picks the main transport. A deployment never switches transport by itself: two transports that can both send orders is how a position gets doubled.

**Requested 2026-09-24.** Everything the Connector cBot and `RealtimeAPI` do in `Live` must be doable through `Library/Spotware`: market data (ticks and bars, historical and live), every Protocol action (market, limit, stop and stop-limit orders; volume, price and SL/TP changes; closes; subscriptions) and every Protocol update. `Simulation` and `Testing` run inside cTrader's backtester, so parity is **`Live` only**. `RealtimeAPI` stays untouched: a second transport behind the shared-memory one's seam turns Protocol actions into Open API requests and Open API events into Protocol updates, so a strategy cannot tell which it runs on.

Mapped 2026-09-24 (every `ActionID` and `UpdateID` against its Open API message): every action has a request and every update can be derived, but five pieces are missing, most important first.

1. **A persistent event router.** A new order returns only its `ORDER_ACCEPTED` event and `_on_message_` feeds only blocking listeners, so fills, closes, SL/TP hits and amendments are dropped today. The router turns `ProtoOAExecutionEvent` (accepted · filled · partial fill · replaced · cancelled · expired · rejected) into Order, Position and Trade updates from a cache of the last state, close reason included (manual · stop loss · take profit · stop-out).
2. **Reconcile after a reconnect.** On the done lifecycle (`ARCHITECTURE.md`, `Library/Spotware`), a live session replays `ProtoOAReconcileReq` plus the deals since the last one seen, so no fill is lost across a drop.
3. **The market-data half of a cBot bar.** A cBot bar is five complete ticks (gap · open · high · low · close), each with ask, bid and four conversion rates; a trendbar is bid OHLC only. Build bars locally from the spot feed and emit BarOpened and BarClosed, fetch the conversion chain (`ProtoOASymbolsForConversionReq`), and evaluate ask and bid price targets on every tick as the cBot does.
4. **The action translator.** Pips to a relative price; a target volume to the delta to open or close (an increase is a new order carrying `positionId`, unverified on a hedged account); a stop-limit's limit price to `slippageInPoints`; removing an SL or TP (how the Open API clears one is unverified); full-state SL/TP amends; `clientOrderId`, so a refusal becomes a `Denied` update tied to its action.
5. **Account and contract updates.** Equity and margin computed (the Open API trader carries no equity, credit, margin or stop-out field); gross and net P&L per position; one Security builder joining the symbol, symbol-list and asset requests (tick and pip size derived, commission types mapped to `CommissionMode`); `ProtoOASymbolChangedEvent` re-snapshotting `Contract.yml`, making `ARCHITECTURE.md`'s contract-terms rule observable live.

Excluded by design: the `Init`, `Execution`, `Complete` and `Batch` messages, the shared-memory framing, delay mode and the PID watchdog. What the Open API offers beyond the Protocol — real rejections for `Denied`, `Expired`, partial fills, mid-run balance events (the cBot sends Account once), margin-call warnings, native trailing and guaranteed stops — is each added to the Protocol deliberately, never slipped in.

Several securities and the portfolio strategy run through it as through the cBot: every update and action carries its lane, held proposals are reviewed at the same boundary, a rejected action is never sent.

- **Done when:** one strategy runs `Live` through the cBot and the Open API side by side, and the two update streams agree event by event — order, position, trade and bar — with every difference named.

### 1.7 Other brokers: terms, rules and tapes (alongside)

Decided 2026-10-21 (Appendix B, "Each broker traded has its own tape"). **Built 2026-10-21, in effect since the data services restarted 2026-10-23:** the Universe service syncs every broker the cTrader ID reaches, each Market worker connects through an account at its own security's broker, and a security in its first backfill no longer holds back the Market service (nor the Book service and a deployment's start); a ticker is described only by the broker that listed it first (`ARCHITECTURE.md`).

- **Universe:** the Universe service reads each broker's symbols and dated contract terms through the Open API (one cTrader ID reaches accounts at several cTrader brokers); a `Security` column holds the broker's own name beside a ticker common to every broker (`EURUSD.a` at one is `EURUSD` at another), so decoding a cBot's symbol is (provider, name) → ticker and encoding (provider, ticker) → name. Today decoding normalizes the name (`TickerAPI.normalize`: `US 500` is `US500`) and encoding returns the cBot's own spelling of every name it gave, so only a strategy's default ticker at another broker needs the new column.
- **Tapes:** a tape per broker for the securities traded there. **Measured 2026-10-21 on EURUSD** (ten-minute read-only probes): Spotware's ticks reach 2014, IC Markets EU's (352 symbols) start between 2014 and 2016, Pepperstone UK's (6462 symbols) between 2016 and 2018. Find each broker's first day before tracking one, so the backfill does not ask for empty years.
- **Rules:** each broker's stop-out rule, recorded beside the account, becomes the default of `--account-stop-out-mode`. FTMO's daily and total loss (to confirm with FTMO: 5 % and 10 %, the day ending at midnight in Prague) are enforced live by a deployment's limits (`--daily-loss 5 --total-loss 10 --zone Europe/Prague`), still to be modelled offline.
- **Broker rules Spotware never uses (2026-10-20):** commission per lot (734 Spotware symbols, all at 0) and per lot in the quote currency, swap in points or as a percentage (year of 365 days), swap on weekends and skipped nights are modelled but never compared with cTrader. Record a golden at a broker that uses each.
- **The Market service's budget — measure again on the two processes** (`Script/Data/Budget.py`); on 2026-10-21 the 36 workers gave a tick visible in its row 1.5 s after its stamp at the median, 2.7 s at worst, each about 1 % of a core and 34 MiB. Keep it as brokers are added; each broker gets its own two history connections.
- **Done when:** a backtest at each broker uses its own tape and terms, a demo run there agrees with its offline twin, and the Market service keeps its budget with every broker's securities tracked.

**Done when (the phase):** a pinned deployment on demo survives the internet drop as it survived the other failures; notifications reach their recipients; the downtime laboratory passes; the Open API transport agrees with the cBot.

---

## Phase 2 — Backtesting engine, round two

**Requested 2026-10-04.** Every strategy, optimization and model is only as good as the fills, costs and timing it is tested under. The engine matches cTrader today, on one security or several; this phase makes it more accurate, measures it against state-of-the-art engines and models live slippage and delay (speed is Phase 3's). Rules 1 and 2 bind every item.

### 2.1 Accuracy against live trading — wider and tighter

The `Test` goldens cover a year per asset class; the matrix (Goldens 21-36) five account currencies, a metal, crypto, an index, a JPY account, the conversion chain, pending orders, stop-outs, several securities and the portfolio strategies. Every `Test` position opens identically and 89.4-95.8 % close at the same time; the rest are a tick, a trailing step or a break-even after a scale-out apart (`RESIDUALS.md`, finding 5).

- **Widen the evidence where thin:** a strategy that scales in and out many times, the repeated New York hour of a 24/7 security (11.6), the broker rules Spotware never uses (1.7). One session, versioned (rule 2).
- **Explain each residual or close it.** Finding 5 is bounded, not explained: find the level cTrader holds for a trailing stop and the rule that produces it. Name every other difference, as the swap split on a partial close and the minimum commission already are (kept deliberately, `ARCHITECTURE.md`).
- **Left open on 2026-10-15.** Exits cTrader filled a tick or more after the twin: Golden 1's 11, ten on Goldens 6-10, seven of 346 on Golden 36. A live check that a stock's overnight swap is converted at the rollover, not the next open (a demo US-stock position held over a summer night); one APPLE night charged two thirds by cTrader (2023-10-24). cTrader's backtester charges swap in a multi-symbol run on at most one symbol a night and some nights on none, no rule found (Goldens 35 and 36); its command line cannot turn swap off.
- **Measured 2026-10-23** (`RESIDUALS.md`, "Where the closes part, and why") on Goldens 1-10: putting cTrader's backtester level rules back in a scratch copy explains up to 44 more closes per golden; a new cause (a target change makes cTrader's backtester store the stop a point lower, which the `Test` strategy reads as break-even); the rest is the commission rounding's cascade through risk sizing. 99 % against cTrader's backtester is unreachable while the engine follows the live server.
- **Decided 2026-10-26: the reference is live execution** (`ARCHITECTURE.md`, "Live trading over cTrader's backtester"). Run a strategy as a demo deployment for a span, backtest the same parameters and contract over the same span, match position by position as the goldens' twins do. The goldens against cTrader stay the regression gate and the record of each departure. The same recording serves 1.5 and 2.3.
- **Done when:** a demo deployment and its offline twin open every position identically and close at least 99 % at the same time and level, the fill price apart (2.3), and every remaining difference, with every departure of cTrader's backtester from live, has a named cause.

### 2.2 Comparison with state-of-the-art engines

State accuracy and speed against more than cTrader: same data, same strategy.

- **Candidates, verified against current documentation and licences first:** NautilusTrader (event-driven, Rust core, tick-level, FX-capable — the closest peer), QuantConnect LEAN (event-driven, C#, widely used in industry), vectorbt (vectorised, the bar-level speed reference), backtrader (the most common Python reference).
- **Protocol:** one tape exported from `Market.Tick`, one deterministic strategy simple enough to port exactly (a moving-average cross with fixed stop and target), same account, spread and commission, no swap. Compare entries and exits (time, side, price), trade count, net result and wall time; name the cause of every difference (fill rule, intrabar handling, cost model).
- **Isolation:** other engines in their own environment (`Bench.yml`), never in `Quant`; the harness is a script, not a `Library` dependency.
- **Done when:** a written comparison per engine, with measured accuracy and speed, in `Tests/Golden/RESIDUALS.md` or a sibling document.

### 2.3 Slippage and latency (asked 2026-10-05, again 2026-10-20 and 2026-10-27)

Every offline fill is at the exact tick price with no delay (a market order at its send tick, a stop at the first tick at or beyond it), as in cTrader's backtester, so the goldens see neither. Live fills come later and can be worse, most on news and in thin hours: every offline result is optimistic by that much.

- **Measure first:** each fill, demo and live, against the quote when its order was sent (the Book service mirrors the fills, the run log has the moment): delay and price moved, by security, hour, order type and size.
- **Then model** what the data shows — points or a share of the spread, fixed or drawn, by hour — as a fourth cost beside spread, commission and swap, plus a delay. Both default to `Off`, so the goldens stay as they are. Report slippage as its own P&L column beside spread and commission.
- **Market impact:** an order larger than the volume quoted at the best price fills partly worse, which the tape does not show; measure whether retail sizes on the majors ever reach it before modelling it.
- **Done when:** the model's slippage matches the measured distribution on a month it was not fitted on.

---

## Phase 3 — The framework hard pass: speed and simplicity

**Asked 2026-10-21.** Every module measured and simplified once, goldens as the gate: the engines, the all-day services, the web app, and first the logger. This machine runs everything at once (11.11), so each part's cost at rest and under load is a budget.

**Reaffirmed 2026-12-02 — simplicity is the standing standard, not a one-time pass:** every module, script and doc as simple as it can be. That day's declutter was the no-logic first step: the rules split into `CLAUDE.md` and `ARCHITECTURE.md`, the tracked root reduced to `MOTTOS.md`, `Quant.yml` and the git and Claude configuration.

- **Profile first** (`CLAUDE.md` philosophy 3 and 6) on the real paths: an online backtest with a real strategy, a live deployment, a day of the data services.
- **Keep only what is measured:** each change carries its before and after and leaves every golden byte-identical.
- **Done when:** every module has a recorded profile, every kept change its measurement, the `ARCHITECTURE.md` speed table is re-measured, and the lists of 3.4-3.6 are empty or each entry kept on purpose.

### 3.1 Logging

On every path, so first. Measured in September (`ARCHITECTURE.md`, "Logging performance"): suppressed 128 ns, emitted 1188 ns, timestamp 234 ns. Measure again across the three sinks and under several threads. Notifications never pass through the logger (`ARCHITECTURE.md`, `Library/Notification`).

`StorageAPI` is unit-tested against a fake record but never run against a live Postgres end to end, and the Scheduler still writes durable rows through `ExecutorAPI._open_log_`: close both. Async is per sink — console and file synchronous, `StorageAPI` not; a drain thread is a measured dead end.

### 3.2 The engine

Measured 2026-09-29, before several securities: offline 6.7-35× faster than cTrader end to end, 33-730× in the trading loop; eleven years of EURUSD H1 about 23 s at `Auto`, 13 s on a dataset in memory. Re-measure first, with a many-lane run (Golden 36's 28) beside single-security ones.

- **Indicator streaming:** `Technical.update_data` builds a one-row Polars frame per indicator per bar — about 39 of 90 s under cProfile on the DDPG golden. Update on numpy scalars; keep the frame path for the warmup.
- **`MarketAPI.update_data`** is linear in its 154 columns, 42 µs a bar; build only the series a strategy reads.
- **The strategy layer and the state machines**, measured on the `Test` and `Trend` strategies.
- **Done when:** each change is measured on the goldens' runs with every golden byte-identical, and the `ARCHITECTURE.md` speed table is re-measured.

### 3.3 The services

The Market, Book and calendar services, the Scheduler daemon and the web app run all day beside the deployments. Measure each one's CPU, memory, database connections and wake-ups at rest and under load; cut what does not earn its cost. Same standard as the Market service's budget (1.7).

### 3.4 Dead surface

Zero callers outside the package `__init__`. Delete, or keep deliberately as a library offering (shared modules: 0.3 first).

- `Utility/Path.py` 28 of the 36 `traceback_*` and `inspect_*` grid, about 120 lines; `Utility/Datetime.py` `datetime_to_iso` and `iso_to_datetime`; `Utility/Runtime.py` `is_python`, `is_ipython`, `is_terminal`, `is_console`, `match_env_vars`; `Utility/IO.py` `is_readable`, `smartlink`, `symlink`, `hardlink`; `Utility/Typing.py` `findvariable` and `getvariable`. **Shared modules (Phase 0):** zero Master callers is not zero callers, so these go only with the Office's agreement. **Not dead, despite an earlier listing:** `string_to_datetime` (`Web/Core/Artifact.py` parses run stamps), `find_user` (`StorageAPI.attach`), `is_writable` (the U29 root probe) and `Utility/HTML.py` (`htmlize`, `diffize`, used at the Office).
- Called only by their own tests (rechecked 2026-09-17 across `.py`, `.js`, `.sql`, `.yml`, `.cs`): `Typing` `hasmember`, `hasmethod`, `getmethod`, `hasproperty`, `getproperty`; `Runtime` `find_caller_module`, `find_caller_class`, `find_caller_package`; `DataclassAPI.tuple` and `list`. `DataclassAPI.fields` and `json` have no caller — deleting those four also settles 3.5's seven forwarded keyword arguments.
- `Book.py`: the five statics left of the original 16 (`pull_accounts` and `push_accounts`, `push_orders`, `push_positions`, `push_trades`) plus `calculate_statistics`, `BuyOrders` and `SellOrders`; `Book/Statistic.py` `generate_realized_report` and `generate_unrealized_report`; `Market.py` `load_ticks`, `save_ticks`, `count_ticks`, `load_bars`, `save_bars`; `Universe.py` all 12 `save_` and `load_` plus `pull_timeframes`.
- Convenience properties never read and not emitted by `dict()`: `Account` IsDemo, IsHedged, IsNetted, UnrealizedReturn, MarginRatio, FreeMarginRatio, CreditRatio; `Order` IsAccepted, IsFilled, IsRejected, IsExpired, IsCancelled, ExecutionRatio, UnfilledVolume; `PnL.LogPnL`; `Position.MarginUtilization`; `Trade` DurationDays and IsClosed; `Bar.RangeTick`; `Price.LogPrice`; `Tick.InvertedMid`; `Timestamp` Sin, Cos, Epoch, Yearday, Millisecond; `Contract` IsSpot, IsDerivative, IsLinear, IsNonLinear; `Ticker` Dashed, Slashed, Underscored; `Timeframe.Hours`. Plus about 25 `@overridefield` Position columns computed by every `dict()` and dropped by `reporting_view`.
- `IndicatorAPI.init_data` and `update_data` (the one instance is read only for its three members); `App/V2/Assets/Scripts/Paginate.js`, which targets the retired `.dash-table-container` yet keeps a `MutationObserver` on the whole body of every page; the 11 `app.css` rules still styling `.dash-table-container`, `.dash-spreadsheet` and `.cell-markdown`.
- `Database.structured`, `ManagerAPI.delete_run`, `ManagerAPI.retained`, `OptimizationAPI.trials`, `BrownianNoiseAPI`, `GeometricBrownianNoiseAPI` (no factory; DDPG hardcodes OU), the empty `Sources/Plugins/Plugin`. `Sources/Indicators/Connector/Connector.cs` is still the cTrader hello-world template: Phase 7 makes it real or it goes.
- `Script/Python/Conda.py` builds no environment since 2026-12-02, yet `Script/Python/System.py` and `UV.py` still point users at it.
- **Kept:** `Library/Formulas/` and its `xlwings` pin (Appendix B).

### 3.5 Simplifications

Behaviour-preserving, provable by AST body hash plus the suite and the goldens.

- `Position.py`: about 40 `@overridefield` properties are four body shapes — `pnl/(Volume*unit)`, a signed price difference over unit, `min`/`max(0, x)`, `_max_equity_*_pnl_.<attr> or 0` — one helper each. `Order` and `Position` share `_unwrap_price_`, `_make_price_` and `_assign_price_`, timestamp assignment and the Session and Account property pairs: a Book mixin with two hooks.
- Indicators: a `BaselineAPI(TechnicalAPI)` carrying the four `filter_` and `signal_` rules plus `batch` (9 classes times 4 identical methods, 6 identical `batch`, about 125 lines); `MAC`, `DMAC` and `TMAC` collapse to one `_AVERAGE_` class attribute; ROC, ATR and RV have identical rules; `FundamentalAPI` equals `SentimentalAPI` equals `TechnicalAPI`'s composite half; `MA.py` builds the six-way `match` twice.
- `SystemAPI._process_updates_`: about 190 lines of `match` arms rebuilding the same seven-key context; one `case` per `UpdateID` stays (`CLAUDE.md` philosophy 7), so the lever is a shared `context()`. `_fitness_()` is byte-identical in `LearningAPI` and `OptimizationAPI`: move it to `BacktestingAPI`. `Realtime._binary_*_` are `_lower_` class constants.
- `Strategy.py` `strategy_management`: `update_closed`, `stop_loss`, `take_profit`, `margin_call`, the `update_modified_*` family and `update_closed_order`, `filled` and `expired` differ only in the log line; named handlers stay, so only a shared log helper is in scope. `Hybrid/DDPG.py`: `Defaults["Realtime"]` equals `Defaults["Learning"]` for 35 lines, the 12-field state block is in both `__init__` and `_initialize_`, the optional-parameter idiom repeats ten times, `_hedge_(update, close)` never uses `update`.
- `Model`: the `memorize`, `remember`, `_soft_update_` and `decide` scaffold is copied into the DDPG, SAC and TD3 agents and belongs on `AgentAPI`; SAC and TD3 `Critic.forward` are byte-identical; the module uses `_name` privates where `CLAUDE.md` says `_name_`; `remember()` annotates a tuple literal instead of `tuple[np.ndarray, ...]`.
- `Market.py`: `init_data`, `update_data` and `update_offset` list the same series three times; `Series.py` `last()` and `tail()` share a 500-character row-to-`TickAPI` expression, and `over`, `under`, `crossover` and `crossunder` a five-line prelude; `Tick.py` has seven same-shape setters; `Universe.py` 11 live `pull_` and `push_` of one shape; `Timeframe.py` five comparison dunders that are `total_ordering`.
- `Database.py`: the seven-line target-validation block is copied into `exists`, `diff`, `create`, `delete` and `migrate`; `executeone` and `executemany` share a 12-line prelude; `search` repeats an empty-catalog literal three times; `executemany` logs a failure via `.error` then `.exception`, the same double-log as `Service`, `Bloomberg.Streaming` and `Remote`. `Dataclass.py` `tuple`, `list`, `dict` and `json` forward seven kwargs explicitly. In `Auth`, Cloudflare `_verify_` and OIDC `authenticate` share the JWKS and `jwt.decode` block: a `_claims_()`.
- `Runner.load` and `SchedulerAPI._task_` both build a detached `TaskAPI`: a `TaskAPI.fetch(db, uid)`. `Logging.File.FileAPI` and `Utility.File.FileAPI` share a name; consider renaming the sink `FileSinkAPI`.
- Tests: `Tests/Strategy/test_Strategy.py` imports `MagicMock` inside six tests, `test_Workspace.py` `json` inside three; the `test_Sizing.py` derivations could move into the assertions; `Tests/Benchmark/IPC.py` is a benchmark script under `Tests/`.

### 3.6 Measured but not taken — the hard passes of 2026-09-17 and 2026-09-28

Each measured, each left the goldens byte-identical in a throwaway process, each left out for the reason given. Take them with the golden gate in hand.

| Opportunity | Measured | Why not yet |
|---|---|---|
| `_build_intra_arrays_` gathers 18 arrays from the tape per candidate | 6-11ms per 369k M1 rows before the UTC tape | A scope-keyed memo is wrong for Learning's mirrored tapes, which share the scope but not the prices |
| Whole-table polling fingerprint (`n_tup_*` on `Scheduler.Run`) | Service heartbeats every 15s make every open page rebuild: research pages ~every 15s, Scheduler pages ~every 20s | A narrower token (0.4-2.9ms, filtered `COUNT(*)` + `MAX`) must still catch Progress and Status without catching service beats |
| 78 KB of the 135 KB index page is duplicate inline JS (87 inline scripts, 33 distinct) | first load only | The fix is `dash.Dash._inline_scripts`, a private attribute Dash drains at index time; not worth coupling the composition root to it |
| The "admin connect → create `Tests` → disconnect" block is copied in 5 test modules | — | One session fixture in `Tests/conftest.py` |
| The three drivers repeat `__init__`, `_driver_`'s name resolution, `_quote_` and the description mapping | ~100 lines | Only Postgres is proven against a live server |
| `_commission_`/`_swap_` carry a second conversion path (1/mid) only tests reach | — | Production always passes `_conversions_(tick)`; making them required deletes the fallback and its test |
| `None` where `CLAUDE.md` wants `MISSING` | — | `LoggingAPI.install(logger)`, `StorageAPI.attach(source, path)`, `find_caller_frame(skip)`, `MarketAPI.pull_bars(start, stop)`, `System._transition_(start)`, `_label_(suffix)`, `Strategy._emit_(raw)`, `Backtesting._stitch_(equity)`; each needs its body read, not a blind swap |
| `Library/Statistic/Composition.py` wraps 21 calls across lines with several arguments each | — | Breaks `CLAUDE.md` style rule 5; mechanical but large |
| A block-extremes index over the tape for long-bar segments | about 5 % of a warm D1 decade (0.73 s), 2026-09-28 | New machinery for a small share; a D1 bar holds about 70 000 ticks and the scan reads only the sides the open positions need |
| `_row_to_bar_` built lazily | Eager today | The dataset is memoised across candidates, so the eager build is paid once per scope |

---

## Phase 4 — Optimization and Learning

Goal: out-of-sample numbers that survive scrutiny, from a walk-forward protocol that is what it claims to be.

### Rules that bind every item in this phase

Each cost a wasted run or a wrong conclusion. Apply before believing any result.

- **Never rank arms on a single promoted model.** Training is bit-exactly reproducible only at `threads=1` and `worker_threads=1`; multi-threaded it is not (thread reduction order, confirmed): the same config and seed gave -3.1 and -26.3. A manifest's `FullRange`, `BuyTrades` and `SellTrades` describe **one checkpoint**, not the arm. Compare per-seed distributions.
- **Arms sharing a seed set are paired** — never use independent-sample tests. An invalid Welch comparison on exactly this data produced a "significant variance collapse" finding that had to be retracted.
- **Power: seed sigma is 20 to 25 points.** A 10-point mean difference needs about 100 seeds an arm. Two to four seeds resolve only seed variance ratios, structural outcomes (trade counts, direction collapse) and catastrophes (divergence, NaN). **Pre-register which decides the arm before launching it.** A +4.80% headline died at n=10, t=0.79.
- **The frictionless cost decomposition is the decisive diagnostic.** Replay the trained model with zero spread, commission and swap against normal costs: it separates "no edge" from "edge destroyed by costs" in about ten minutes. Run it **before** any turnover-reduction, deadband or slower-timeframe fix. The 2026-07-21 result: gross Sharpe about 0.05 across three models with all costs removed — no edge; costs real but not binding.
- **Beta before alpha on any positive result.** A one-sided policy earns leverage times instrument drift, which looks like alpha. EURUSD H1 2015 to 2026 drifted -2.92%; the best-returning model, +31.54% gross, was a permanent short at about 10x, and 10 times 2.92% is about +29% — fully explained, Sharpe 0.11. Rank by Sharpe and buy/sell balance, never raw return.
- **`balance=N` does not enforce two-sidedness.** The gate is `min(buys, sells) >= N`, so a 41-buy, 1891-sell model at 2.1% buys passes `balance=3` trivially. Judge by ratio.
- **Silent-zero traps.** Any `x or fallback` on a config value turns a legitimate 0 into the fallback: `SizingATRScale` falls back to `StopLossScale`, so a no-risk arm zeroing it trades zero volume silently under `SizingMode: Risk`. Verify an arm traded before reading its return.
- **Config travels as a Parameter, never a class attribute.** Spawn workers rebuild the strategy from the payload, so a class attribute set in the parent does not propagate. Read new knobs via `getattr(self.SignalManagement, "X", None)` with a class-attribute fallback.
- **`DifferentialSortino` and `DifferentialSharpe` are exactly scale-invariant** (numerator and denominator both scale with k cubed): leverage acts only through the observation, never the reward. Sizing tuning is legitimately replay-only, but replaying at another size is **not** a pure scaling (different account features, different actions). Measure, never extrapolate.
- **Reward clipping is occupancy-driven, and diagnosis is not cure.** The clip rate tracks market occupancy; relieving it did not improve learning.
- **Gradient clipping is not an anti-collapse mechanism.** Norm 1.0 on critic and actor bounds the update against exploding gradients. Collapse is prevented by the scale-*sensitive* reward (a scale-invariant one shrinks the actor to about 3% of the size available) and `ActorRegularization` at 0.001.
- **Record the netting knobs yourself.** The manifest records none of `SignalMode`, `TurnoverCost`, `PositionMode` or the sizing settings; arms become indistinguishable unless the sweep results carry them.

### 4.1 Purging and embargo at fold boundaries

`--purge` and `--embargo` exist (days trimmed from each training window's end, days skipped after each validation window), and no fold leaks through a position: every window is its own backtest, started flat and settled at its stop (checked 2026-09-29). Left: record the purge and embargo in every run's manifest.

### 4.2 Probability of backtest overfitting and a deflated Sharpe

**The overfitting budget compounds; it does not reset per stage.** Staging turns a product into a sum (6, 2, 2, 1 is 24 combinations flat, 11 staged) and coarse-to-fine turns a sweep into a funnel — both genuinely cut trials. But stage three is conditioned on winners already fitted to the same data, so the effective trial count is the **accumulated total across every stage, round and fold**. A run already records it; compute the deflated metric against it.

### 4.3 True walk-forward with `--continuous`, reported honestly

Continuity makes folds path-dependent (each starts near the previous winner), so `Frequency` election becomes near-tautological: with `--continuous`, use `Last` or `Mean` and record which. `SplitAPI.walk_forward_folds` takes the single-split branch when `training <= 0` instead of the rolling loop. A fold's model is scored on its **validation** window, never its training window; the held-out `--testing` pass is the only unbiased number.

### 4.4 One untouched holdout, used exactly once

Discipline, not code. Decide the window now, write it here, and do not look at it until the study is otherwise finished.

### 4.5 A real risk-free rate curve

`--risk-free` is one constant across every ratio and Jensen's alpha (since 2026-09-17 also in Learning and its workers). Over 2014 to 2026 it flatters every ratio in the ZIRP years and penalises them after 2022. Backfill the **ECB deposit facility rate** from 2014 (the EUR-account reference, published daily, free) as a dated series beside the market data; the statistics read the rate in force each period. Keep the flag as an override for reproducibility.

### 4.6 Search beyond three free parameters

TPE or random search once the space exceeds three free dimensions. **The trap that would silently corrupt every sweep:** `DatasetAPI` carries `IndicatorResults`. Learning caches them safely (its indicators never change between episodes); **Optimization varies indicator parameters**, so reusing a cached tape wholesale scores every candidate with the *first* candidate's indicators — plausible, meaningless numbers. Rule: reuse the market-data tape, always `inject(replace(tape, IndicatorResults=None))`. Never warm every candidate to the grid's worst-case window (`ARCHITECTURE.md`).

### 4.7 One system for rules and weights — to brainstorm (asked 2026-10-20)

Optimization searches rule parameters (indicator windows, thresholds) over a grid; Learning trains weights by gradient descent. Both pick which settings to trade out of sample, and already share the walk-forward folds, `--fitness`, `--selection`, `--election`, `--purge`, `--embargo` and `--workers`. Brainstorm one system, or one core under both commands, that reads a strategy's space and picks how to search each part:

- **Rule parameters** (few, discrete or small ranges): a grid, then TPE or random search past three free dimensions (4.6).
- **Model weights** (thousands of continuous values): gradient training, as Learning does.
- **Both** (DDPG over indicators): an outer search over rules, an inner training per candidate. The cost multiplies, so it needs a budget: successive halving or early stopping on `--patience`, measured before it is built.

Settle before any code: one command or two over one core; how the space marks which part is which (a sweep by the parameter syntax; weights are not parameters); whether Learning's frozen indicators survive an outer search over indicators; how a rule sweep and a training run report on the same fitness. Read first: Optuna (TPE, pruning), Ray Tune (ASHA, population-based training). It reshapes 4.6 and 4.8, so settle it before either.

### 4.8 Testing across many securities against overfitting

A strategy tuned on one pair may only fit that pair's past. Run one parameter set across many securities (the 28 tracked pairs, then other asset classes) and periods; report the whole distribution, never the best case. Per-security results feed the deflated metrics of 4.2, and an Optimization may score a candidate on a universe.

- **Several securities in Optimization and Learning.** Both refuse them by name today. Decided 2026-10-05: a lane's sections resolve down to its own security, `PortfolioManagement` down to the deepest level every lane shares (category, provider or global); an Optimization writes its winner at the level it tuned, jointly across lanes at the shared level and per lane at each security; a more specific file still wins; `Run.json` records which file each section came from.
- **Done when:** one command runs a strategy over a universe and reports, per security and pooled, the distribution of its results.

---

## Phase 5 — Web app

Opened by 5.0, where the data comes from.

### 5.0 Research schema — DB-only inputs and outputs

Every model input and output moves from scattered files into Postgres. Today the two most valuable series — the timestamped equity curve and the per-bar signal tape — persist only *inside* a plot or result artifact: nothing is queryable, nothing links a run to its exact inputs.

Target: results in a `Research` schema, weights as rows, one `Run` row tying them together, identical CLI behaviour, a thin web UI on top. Parameters are done (`Library/Strategy/Ladder.py` replaced the YAML tree); the contract snapshot (`Input/Contract.yml`) belongs in the run row beside them.

| File | Contents |
|---|---|
| `Run.py` | `ResearchStatus`, `ResearchRunAPI` — `UID` primary key, `System`, `Status`, `Arguments`, `Command`, scope columns, `Parameters` and `Contract` as JSON snapshots at launch (what makes a run reproducible), `Owner` foreign key to `Auth.User`, `PID`, `ExitCode`, `Log`, timing, headline metrics |
| `Result.py` | all with `RID` foreign key to Run **ON DELETE CASCADE**: `TradeResultAPI`, `DealResultAPI`, `PositionResultAPI`, `OrderResultAPI`, `StatisticResultAPI` (long form: RID, Report in Net / Realized / Unrealized, Metric, six values), `EquityResultAPI`, `SignalResultAPI`, `EpisodeResultAPI`, `BenchmarkResultAPI`, `WeightResultAPI`, plus `ResultAPI` as the writer and reader facade |
| `Model.py` | `ModelAPI` — a named deployable weights registry; the `Weights:` parameter holds a Model UID instead of a folder path |
| `Research.py` | `ResearchAPI`, shaped like `Library/Scheduler/Manager.py`: `command()`, `launch()`, `run()` and `runs()`, `reap()`, `cancel()`, `delete()`, `promote()`, `materialize()`, `fingerprint()` |
| `Runner.py` | `python -m Library.Research.Runner <uid>` — Popen the CLI, persist Running and the PID, wait, **reload the row so a Cancelled status wins**, write the terminal state |

`Script/Setup/Research.py` provisions after `setup_auth` (foreign keys), with indexes on `Run(Status)`, `Run(System, StartedAt)` and `(RID, Timestamp)` on the series tables.

**Backend contract**

1. `--rid <uid>` on the shared base parser, threaded into `SystemAPI` like `iid`. Absent: the writer auto-creates its Run row, so console runs still enter history.
2. At `_report_` time call `ResultAPI` (one-way: `System` may import `Research`, never the reverse). Write `.trades`, `.deals`, `.positions`, `.orders`, `.statistics(rid, report, df)` for **all three** reports, `.equity(rid, df)` **keeping the timestamps** (the three `CurveAPI` tracks), `.benchmarks` and `.headline`.
3. **Ungate the signal tape** so it records independently of `--plot`, then flush via `.signals`. Today `StrategyAPI._emit_` appends only when recording, only two strategies call it, and `Signals` resets per `deploy()`.
4. Learning: `.episode(...)` per episode, replacing log parsing; `.manifest`; `.weights` at completion. Parallel seed workers need the rid in their payload. Weight loading moves to a Model UID plus `materialize()` into the local cache.
5. Retire the CSV export once the DB path is verified (5.6).

**Measured gotchas**

- **Payload size binds.** A full 11-year H1 run is roughly 34 MB of JSON across about ten series, some 68k points each. Thin to about 2k points a series (roughly 4 MB) before shipping to a browser; over 8 MB wedges the Dash dev server. **Decimation must use one shared time grid** or cross-pane crosshair lookups break (5.4).
- `Net.csv` is 90 metric rows by 6 value columns, label column `Statistical Metrics`, and historical files drift (`Annualised` against `Annualized`). **Key by normalised label, never row index.**
- Cancel and finish race: the Runner must reload before writing terminal state.
- PID reuse: guard reaping with `psutil.Process(pid).create_time() <= StartedAt + grace`. Never kill on a reap, only mark.
- Bars stay in the `Market` schema; never persist them per run.
- DB parameters plus materialized weights change the deployed path: verify on a Simulation run **before** archiving anything.

**Reading list, in order:** `Library/System/System.py` (`_report_`, `_export_`, `_plot_`, `_curves_`, `_bars_`, `deploy`); `Library/Book/Book.py` (`EquityCurve`, a `CurveAPI` whose `Track` is the stamped series, and `_record_equity_`); `Library/Strategy/Strategy.py` (`_emit_`, `Recording`, `Signals`); `Library/Scheduler/Run.py` with `Manager.py` and `Executor.py`; `Script/Setup/Scheduler.py` with `Script/Install.py`; `Library/App/V2/Lightweight/Lightweight.py` for the consumer contract.

**Done when:** `python -m Script.Setup.Research` provisions cleanly; a console run goes Waiting to Running to Success with result rows and non-null headline metrics; a second run cancelled mid-flight lands Cancelled with its process tree dead; a real short backtest's equity and signal row counts match its bar counts; a one-seed one-episode Learning run records episodes, stores its manifest, and `promote()` plus `materialize()` round-trips byte-identically in torch; the full suite is green; the DDPG consistency golden still replays.

### 5.1 Move the pages onto the Research schema

`Library/Web/Research/` reads run rows and result series instead of parsing artifacts. A result detail page renders an immutable artifact and **does not poll** — polling re-mounted the grid and discarded sheet tabs and chart zoom.

### 5.2 Profit, risk and ratio columns on `/backtesting` rows

A DB read once 5.0 lands, never re-parsing each run's stored artifacts.

### 5.3 Signal and plot refactor

Direction and Volume signal on the Strategy **base** class; thresholds default **off** and one-sided capable; eight toggleable lines; `Parameter` returns None for a missing key; a `--plot` hardcode audit; optional markers and a deal map. **Land it as a no-op first, prove the suite and the goldens, then tune the bounds.**

### 5.4 Payload thinning on one shared time grid

5.0's payload gotcha; what makes an 11-year H1 run openable in a browser at all.

### 5.5 iPad pass

`Library/Web` is used from a Windows desktop browser **and an iPad 12.9 inch**, both first-class.

- **Charts must not capture touch gestures** (`ARCHITECTURE.md`: the Plotly settings, and why never `staticPlot: True`).
- **Prefer fits-without-interaction.** The workflow DAG shows every task and edge at once; the only interaction wanted is tapping a node to open its task's page.
- Check touch targets, sticky headers and virtualized grids at iPad width; `LightweightTableAPI` is virtualized, so verify momentum scrolling. Playwright emulates the viewport at 1024 by 1366 CSS pixels.

### 5.6 Retire the CSV export

Once 5.0 is verified end to end.

### 5.7 Known and unfixed

- An ordinal pane with very few points does not fill the width (a three-fold generalization chart leaves space at the right). Lightweight clamps bar spacing and overrides an explicit setting. Cosmetic and legible.
- Multi-tab `Open` depends on the browser: one popup per gesture. The button opens the first in place, attempts the rest, and reports how many were blocked. No code-only fix.

### 5.8 A portfolio view

A run of several securities exports every lane's tables and series and the account's (`Account/Net`, `Account/Margin`, `Account/Equity`), but the plot draws only the chart lane's prices beside the account curve. Add each security's curve, the exposure per currency, the margin track and the portfolio strategy's rejections to `Result.json`, and a page that reads them.

### 5.9 The launch form takes every argument (2026-10-20)

The form lacks `--chart`, `--parameters`, `--contract`, `--account-type`, `--account-margin-mode`, `--account-stop-out-level`, `--account-stop-out-mode`, `--account-margin-call` and `--account-digits`, and shows `--risk-free`, `--benchmark` and `--description` among the market fields. Give it every engine argument, grouped and ordered as `--help` lists them, so it can launch any run the command line can.

### 5.10 The brand (asked 2026-12-14)

- **A new app logo**, replacing the "No Nonsense Trading" one, and new tray icons for the Scheduler and the app (`_draw_` in each `Tray.py`), all from one design. Show the user several options before building any.
- **The logo in 1Password and bookmarks.** The site declares one 15 KB `.ico`, and `/favicon.ico`, `/apple-touch-icon.png` and `/manifest.json` answer the HTML page with a 200 instead of an image, so nothing that looks for a site's logo finds one. Serve them as real files without a login (`.ico`, SVG, 180 px touch icon, 192 and 512 px in a web manifest) and declare them in the page head. **Closes when** 1Password shows the logo on the admin login.

### 5.11 The web hard pass (asked 2026-12-14)

Every page and component of `App/V2` and `Library/Web`: speed, payloads, code and design, by Phase 3's rules.

---

## Phase 6 — Live trading panel at `/trading`

`Library/Web/Trading/Trading.py` is a 910-byte placeholder; this phase makes it the console the framework is for. It consumes almost everything: broker sessions and tokens from the credential store; per-tick updates from the Spotware session and the Market service — **the panel reacts to the rows the Market service writes** (the user's preference, 2026-12-14); a direct feed only if that proves too slow; deployments, transports and recovery from Phase 1; run and result surfaces from 5.0.

### 6.1 The transport seam

Other pages poll on a timer or render an immutable artifact. **A live panel is neither:** it needs push, and must stay correct when push drops.

- Build on the Scheduler's listen, notify and wait seam; never invent a second one.
- **Connection count is a correctness budget** (`ARCHITECTURE.md`): a per-viewer subscription needs a hard ceiling and a return path — verify with a soak where `pg_stat_activity` plateaus.
- Degrade explicitly: if push drops, the header says so and the panel falls back to a slow poll — never stale prices shown as live.
- **Share a subscription between streams** before two consumers need one symbol: `SpotwareAPI._listen_` subscribes and unsubscribes per stream, so the first one's exit removes the server's subscription for both. Count listeners per symbol, unsubscribe on the last (found 2026-09-25).

### 6.2 Account header

Balance, equity, margin used, free margin, margin level, unrealized P&L, open exposure by currency. Equity and margin level update per tick, balance only on a closed deal. Margin level gets a status — good, warning, serious, critical — with icon and label, never colour alone.

### 6.3 Position and order blotters

Two virtualized `LightweightTableAPI` grids. **Positions:** symbol, side, volume, entry price, current price, stop loss, take profit, swap, commission, spread paid (`SpreadPnL`), gross and net unrealized P&L, duration, owning strategy; row actions modify stop and target, close partially, close fully. **Orders:** symbol, side, type, volume, limit or stop price, expiry, state; row actions modify, cancel. Both need a server-side totals row, not summed in the browser from a thinned payload.

### 6.4 Order ticket

Market, limit and stop; the volume field uses the engine's **same** sizing path (one correct sizing formula, and the ticket calls it). Show the derived risk in account currency and as a percentage of balance before the button is armed. Stops and targets accept pips or price and convert visibly.

### 6.5 Strategy control and the kill switch

Which strategies are deployed, on which securities and timeframes, each Signal and Risk machine's state, time since the last update. Per-strategy start, stop and flatten.

**The kill switch is the deployment command's `kill`; the panel is one more place to press it, and it must work when everything else is degraded.** Flatten-all and disconnect must not depend on the chart layer, the push channel, a loaded payload — or the credential store being reachable: the live session already holds its resolved token in memory, and the kill switch uses that session. Confirm destructively; log the outcome where `Run.log` captures it even if the process dies right after. Mutations are `Editor` and above through the existing router gate.

### 6.6 Live chart

One Lightweight chart per watched security: price, the open position's entry, stop and target as price lines, fill markers as they arrive, and 5.0's live signal tape as its own pane. Reuse `Library/Statistic/Workspace.py` for the spec, so one definition serves the panel and the backtest view.

### 6.7 Connection health

Connector state, last heartbeat, tick latency, ticks a second, reconnect count, current subscription per strategy, and the token's expiry from the credential store — the panel that answers "is it actually running".

### 6.8 iPad

5.5 applies, more strictly: touch-sized blotter rows, a one-handed order ticket, a kill switch reachable without a precise tap.

**Done when:** a Simulation deployment drives the full panel end to end — positions open and close, orders fill and cancel, the account header tracks, the kill switch flattens — then the same on a live demo account, with the push channel severed mid-session to prove the degrade path.

---

## Phase 7 — Indicator connector

`Sources/Indicators/Connector` is the untouched cTrader indicator template (3.4). It becomes **a bridge plotting a Python-implemented indicator onto a cTrader chart, to compare it with cTrader's built-in by eye and by value** — a **validation instrument, not a feature.** `Library/Indicator/Technical` is the input half of every strategy (the DDPG feature bank alone is 16 indicators), and nothing has proven it agrees with the platform. A silent disagreement in, say, `ATR` or `ER` crashes nothing; it quietly changes every observation the agent sees.

### 7.1 The bridge

Mirror the Robots connector: shared memory, single-slot request/response lockstep, the same `Protocol` vocabulary. An indicator needs bars in and a series out, no orders, positions or account state, so the subscription is minimal. **`Script/Setup/Enum.py` must emit into both projects** once this starts; `OUTPUT_PATH` is a single hardcoded path into the Robots project today. Both `.algo` artefacts must come from the same enum source, or the wire mis-decodes as between mismatched robot builds.

### 7.2 The comparison harness

The point of the phase; design it before the bridge.

- Plot the Python series and cTrader's native one on one chart, a **difference series** beneath: overlapping lines hide small persistent offsets, a difference pane does not.
- Report the maximum absolute difference and its bar index over the loaded range.
- **Warmup is where they will disagree.** A rolling indicator's first N bars depend on how the seed is chosen; a difference vanishing after N bars is a warmup convention mismatch, not a formula error. Report the two regimes separately or the diagnosis is wrong.
- With no native counterpart, compare against a hand-computed fixture; never skip.

### 7.3 Coverage

First the DDPG feature bank, which carries published results: `ATR 14`, `ER 120`, `RV 16/480`, the `SMA` family, the `ROC` family; then the rest of `Library/Indicator/Technical`. Record each verdict: agrees, agrees after warmup, or disagrees with the measured magnitude. **A disagreement is a finding, not a bug to rush:** decide per indicator whether to match the platform or document the difference; never reflexively change an implementation published results depend on.

**Done when:** the connector plots any registered Python indicator on a cTrader chart beside its native counterpart with a difference pane, and every feature-bank indicator carries a recorded verdict.

---

## Phase 8 — Interactive Brokers provider

**Requested 2026-09-15.** A second broker adapter shaped like Spotware, standalone, no provider base class (Appendix B), login in the credential store from the first line (rule 4). What it changes, to verify against current documentation before design:

- **Transport.** Its API talks to a running Trader Workstation or IB Gateway process over a local socket, not a cloud endpoint: a different lifecycle, and the Scheduler service must supervise that desktop dependency.
- **Multi-asset.** Stocks, futures, options and FX under one account; a security is a contract description, not a numeric id.
- **Historical pacing.** Strict documented limits on historical requests: a poor bulk tick-history source, a good live-and-reference one.
- **Options chains and greeks.** One of the few retail-accessible sources of listed option chains: the data gate for Phase 9.

**Cross-provider tickers.** Brokers name one instrument differently (`GERMANY 40`, `GER40`); a second provider needs a mapping onto one ticker before its securities can share the framework's `Ticker` rows (1.7 starts it for the cTrader brokers). `@Provider` on a security (`Forex(Major)@ICMarkets`) then reads another provider's data in every engine, live through the tape the `Data` workflow keeps; trading stays on the run's provider and is refused otherwise.

**Done when:** the provider fetches reference data, historical bars and a live stream for at least one security per asset class it supports, with its own suite green.

---

## Phase 9 — Option strategy pricer and backtester

**Requested 2026-09-15.** A new asset class. **The data gate comes first:** cTrader lists no vanilla options, so chains come from Bloomberg (integrated) or Interactive Brokers. `Universe.Contract` already carries `Variant`, `Payoff`, `Strike`, `Maturity` and `Exercise`: the model needs populating, not redesigning.

1. **The pricer.** Closed form where it exists (Black-Scholes for European equity-style, Black-76 on futures and forwards), lattices for early exercise (binomial or trinomial for American and Bermudan), an implied-volatility solver, the greeks, a volatility surface from observed chains. A multi-leg strategy is the sum of its legs. Validate every model against a published reference value, not itself.
2. **The backtester.** Very likely a **third engine**, sibling of `RealtimeAPI` and `BacktestingAPI`: its state a chain and a surface evolving through time, fills per leg and strike, expiry, exercise and assignment handled. It still reuses `Library/Book`, `Library/Statistic` and `Workspace`.

A new top-level package when it starts, likely `Library/Derivative` or `Library/Option`, named and added to `ARCHITECTURE.md` then.

**Done when:** the pricer reproduces reference values for European and American vanillas and their greeks, and a multi-leg strategy backtests across at least one expiry cycle with exercise handled.

---

## Phase 10 — Free-threaded Python

**Requested 2026-09-26:** investigate a free-threaded (no-GIL) CPython. Measured motivation: every row-wise path stalls near 1.3 M rows a second on the GIL; the tape decode and bar build use threads only where numpy releases it; a CPU-bound Python thread starved a concurrent log writer 253×; Optimization and Learning pay for processes (spawn, imports, shared memory) to get parallelism at all. Try a Python 3.14 free-threading environment built beside `Quant`.

Answer with measurements: which dependencies ship free-threaded wheels (numpy, polars, torch, psycopg, Twisted, Dash …); the single-thread cost on the engine's hot path; whether the tape decode, the bar build and the engine scale with threads without the GIL; whether Optimization and Learning could run candidates and seeds on threads instead of processes.

**Done when:** a written verdict with those measurements, and a migration plan or a stated reason not to.

---

## Phase 11 — Remaining

Small items with no phase of their own, each taken on its own.

### 11.1 Test coverage gaps

`Statistic` 1 file for 1889 lines; `Scheduler` 1 for 1700; `Model` 2 for 1654; `Web` 3 for 3449; `Auth` 1 for 460; `Indicator` 4 files for 43 modules.

**A race in `Tests/Scheduler/test_Access.py::test_a_runner_whose_run_was_closed_elsewhere_stands_down`** — failed under full-suite load on 2026-09-28 and twice more by 2026-10-05, passed alone every time: the test closes the run once the child has written its marker, and under load the executor's own `Initializing` write can land after that close. Wait for the runner's first write, not the marker.

### 11.2 Blocked

- **Huge pages for Postgres — yours.** Needs the Windows privilege *Lock pages in memory* for `NT AUTHORITY\NetworkService` (`secpol.msc` → Local Policies → User Rights Assignment), then a restart of `postgresql-x64-18`; `huge_pages = try` picks them up, and 16 GB of `shared_buffers` is worth measuring again (8 GB today: 16 GB gained nothing without them, the whole tape being 7 GB).
- **`Script/Install.py` and `Script/Task.py` both define `provision()`** — different modules and jobs, no collision today. Rename one if it ever confuses.

### 11.3 Move the `Data` tier under OneDrive

The delivered thesis models (`Archive/Campaign DDPG 2026-09.zip`, 39 MB) exist **only** in `<Data>` on one machine's local AppData: safe from pruning, but not backed up.

| tier | files | size | pruned by | verdict |
|---|---|---|---|---|
| `Temp` | 1 122 | 1.21 GB | retention, by age | **no** — sync locks make deletion unreliable |
| `Data` | 431 | 2.01 GB | never | **yes** — write-once, the only copy of every saved run and model |
| `Cache` | 0 | 0 | retention, by last use | **no** — Files On-Demand can dehydrate a cached file to a placeholder |

Measured 2026-10-04, after the campaign data (129 GB) and the old model stores were deleted.

**Resolve first:** does anything assume `Data` and `Temp` share a volume? Save and Release move a run folder between tiers as a rename; across volumes it becomes copy-and-delete, slower and no longer atomic. Also open: whether `inspect_root()` stays derived with only `Data` redirected.

### 11.4 Exercise the authorization-code sign-in once

`Script/Setup/Spotware.py` signs a cTrader ID in through the browser and has never run end to end (the playground's tokens made it unnecessary; the refresh grant has kept the token alive since). It is the only way back if the refresh chain breaks. With the https redirect it runs in paste mode; a `/openapi/callback` page on the web app would make it one click.

### 11.5 Replace the WSGI bridge before Starlette drops it

Found 2026-09-26, the suite's one third-party warning: Starlette deprecated `starlette.middleware.wsgi`, which `fastapi.middleware.wsgi` re-exports and both `App/V1/App.py` and `App/V2/App.py` mount Dash through. Nothing is pinned, so the release removing it fails every web import — the updater's suite catches it on the candidate and keeps the live environment, but every later upgrade is blocked until the bridge moves to `a2wsgi`, the named replacement.

**In progress, 2026-10-04:** `a2wsgi` is declared in `Quant.yml`, so the next `Python.Upgrade` builds and validates `Quant.next` with it. Once a logon has applied it, the two `App.py` imports switch to `from a2wsgi import WSGIMiddleware`; switching earlier breaks every web import on the live environment.

### 11.6 Data workflow follow-ups

Each waited on a date or an event.

- **The Economic Calendar is blocked (asked 2026-12-14).** Forex Factory answers every request with a Cloudflare bot challenge (403), so nothing has been stored since 2026-11-27. The challenge is not to be worked around: compare licensed and official sources that carry the actual, forecast and previous values with history, choose one with the user, move `CalendarAPI` to it, then refill the weeks since 2026-11-23. The first read in `CalendarServiceAPI.work` is unguarded, so one refused request ends the service. The task is off until then. **Closes when** the current week is stored and stays fresh for a week, Sunday evening's NZD, AUD and JPY actuals within two minutes of release.
- **`SwapTime` at the clock changes** (2026-10-25 Europe, 2026-11-01 US). The engine reads it as fixed UTC all year (`ARCHITECTURE.md`, "Swap"; proven on the `Test` goldens' winter positions, 2026-09-29). Confirm the row does not move at either change; if it does, the Universe service records a dated row and `ContractAPI.rolls` follows it.
- **A 24/7 security and the repeated hour.** `TapeAPI.bars` buckets on New York time, so the hour New York repeats when its clocks go back is one bucket and an H1 bar there holds two hours; the first weekend-trading security tracked (a crypto pair, an index CFD) must choose one long bar or two bars sharing a label.
- **The mirror after a week offline.** With the PC off a week and demo trades placed meanwhile, the next logon backfills the tape, then the mirror with correct derived fields. Verified over a nine-hour outage (the crash of 2026-09-28 05:17 UTC): the tape resumed, every derived trade equals the tick truth.
- **`task run` on a service prints "dispatched" and does nothing.** `ManagerAPI.run_task` returns `None` for `Kind.Service` and `Scheduler.Main` prints "dispatched" for any `None`; refuse a service by name, and give the CLI a way to restart one (stop it so the daemon respawns it).

### 11.7 Categories in `--ticker` (2026-10-15)

`--ticker` takes tickers only. Give it `MarketManagement`'s syntax: a category (`Forex(Major)`), a primary category (`Forex`), `-Term` to exclude, in declaration order without duplicates, only tracked securities. The resolved list goes into `Input/Parameters.yml` as today, so a replay never picks up a security tracked later.

### 11.8 What the cBot's `Timeframe (Text)` and `Timeframe (Picker)` mean

A lane per symbol and timeframe, or markets the strategy names. Until decided, the cBot refuses any timeframe but the chart's (placed 2026-10-13).

### 11.9 Markets on securities of their own

`Index: [US500, D1]` in `MarketManagement`: context every lane reads and none trades. Today a market naming its own securities is refused by name. Offline it needs its own tape on the run's clock; live, the cBot subscribes to a symbol no lane trades.

### 11.10 Several accounts offline — future work (decided 2026-10-15)

Live already runs several accounts at once, one cTrader instance each, nothing shared on the Python side (four demo accounts together on 2026-10-09, each run's orders only on its own account, the twins opening all 140 closed positions as the broker did). Offline, independent accounts are several runs over one window sharing the tape through `ShareAPI`, plus one combined report in a common currency. One strategy allocating across accounts needs several books in one engine, the lanes' mechanism one level up. **Done when** an offline run over two accounts equals the two single-account runs trade for trade, with a combined report.

### 11.11 This machine as the host

Decided 2026-10-21 (Appendix B): this machine hosts everything for good, so its reliability is part of live trading.

- **Power:** restarts by itself when power returns; a UPS rides out short cuts and shuts Windows down cleanly on long ones.
- **Starting without a hand:** automatic logon (the Scheduler starts at logon); no sleep, no hibernation.
- **Windows Update:** restarts only in a set window outside market hours, announced to `Operations`.
- **Internet:** the broker-side stops protect during a cut; a second line (a mobile router) shortens it.
- **Maintenance (agreed 2026-12-14, after the Linux run):** `Machine`: Disk Cleanup (conda packages, pip, npm, stale browser profiles: 36 GB that day), Startup Check (reports new entries, removes none), Health Check. `Database`: Database Backup (daily, 14 kept, encrypted into OneDrive without the ticks, restored once as proof; its password also in the user's 1Password, as the vault is inside it), finished runs and sent notifications over 90 days in Record Cleanup (never a kept run), Table Optimization.
- **OneDrive:** a pinned deployment runs from its own code copy (1.2), so editing or syncing the repository never touches a running strategy.
- **Done when:** pulling the plug with a deployment running brings everything back, recovered, with no hand on the keyboard.

---

## Done

A finished phase keeps one row here; its details are gone. "Was" is its number before 2026-10-21.

| Done | Was | What it delivered | Facts in |
|---|---|---|---|
| 2026-09-17 | 0 | **Safety net** — the online and offline goldens, the DDPG self-consistency golden, the `Contract.yml` pin | `ARCHITECTURE.md`, `Tests/Golden/RESIDUALS.md` |
| 2026-09-23 | 1 | **Credential manager** — the vault, owner and threshold access on credentials, workflows and tasks, the credential page and CLI | `ARCHITECTURE.md` |
| 2026-09-24 | 2 | **The Spotware module** — the Open API client, verified live and proven to serve exactly the cBot's tape | `ARCHITECTURE.md`, Appendix B |
| 2026-09-25 | 3 | **The market database** — `Market.Tick` in UTC, 1.66 billion ticks in 7 GB, every timeframe built on demand and equal to the platform's trendbars | `ARCHITECTURE.md`, `Tests/Golden/RESIDUALS.md` ("The switch") |
| 2026-09-27 | 4 | **Speed and a current environment** — workers share tapes through shared memory, the Spotware client is our own, upgrades are built as `Quant.next`, tested and applied at logon | `ARCHITECTURE.md` |
| 2026-09-28 | 5 | **The data workflow** — the Universe, Market, Book and calendar services; the tape repaired and checked against the cBot's | `ARCHITECTURE.md` |
| 2026-09-29 | 6 | **Backtesting engine accuracy** — fills, costs, swap, sizing and conversions as cTrader's, the `Test` strategy, the goldens re-based | `ARCHITECTURE.md`, `Tests/Golden/RESIDUALS.md` |
| 2026-10-04 | — | **The DRL thesis** — one DDPG model per major, delivered with the thesis and its summary | `Papers/2026-IST-MEIC-Thesis`, `inspect_persistent("Archive")/Campaign DDPG 2026-09.zip` |
| 2026-10-15 | 18 | **Several markets** — several timeframes and securities on one account, margin and stop-out, the portfolio strategies, the position modes, the golden matrix, cTrader's command line | `ARCHITECTURE.md`, `Tests/Golden/RESIDUALS.md`, `Tests/Golden/Matrix.yml` |

---

## Appendix A — Measured, do not re-derive

In `ARCHITECTURE.md`, not repeated here: logging cost ("Logging performance"; 128 · 1188 · 234 ns, down from 271 · 4961 · 1990), the dead ends (numpy ring buffer for `SeriesAPI`, mypyc and Cython, a console/file drain thread) and the warm-run figures (warm NNFX H1 year 1.5 s, D1 ten years 3.2 s, H1 ten years 25 s, Learning frozen-tape replay 3.12x a pass) under "Performance", the warmup-window memo (`BacktestingAPI._tape_`), and the unrepairable 2016-01-11 → 2016-01-25 gap ("Market data").

- **The stored tick tape is sampled by era — measured 2026-09-18 on `Market.TickReload`.** Minimum spacing between consecutive ticks, identical on all seven pairs:

  | Period | Minimum spacing | Ticks a month (EURUSD) |
  |---|---|---|
  | 2014-01 → 2016-02 | none — 1 ms gaps occur | ~60 000 |
  | 2016-03 → 2017-06 | **150 ms** | ~1.8 M |
  | 2017-07 → 2017-08 | none — 1 ms gaps occur | ~2.1 M |
  | 2017-09 → 2024-08 | **150 ms** | ~1.75 M |
  | 2024-09 → today | **300 ms** | ~1.35 M |

  One busy day (USDJPY, 192 258 ticks) has its 1st percentile gap at 150 ms and no pair of ticks closer. Half the ticks change one side only; none repeats both sides; `Volume` is 1.0 on every tick; every row reads `UpdatedBy = 'Autosave'`. The eras change on the same dates for every pair: cTrader's own tick store (the one its backtester replays) holds history this way, not the download. Confirmed 2026-09-24: the Open API serves exactly these sampled ticks. The reason for rule 5.
- **Performance, beyond `ARCHITECTURE.md`** (since the UTC tape, 2026-09-25): run 5 (EURUSD D1, eleven years) 17 s at `Auto` and 12 s at `Tick` (`ARCHITECTURE.md` now records 9 s at `Auto`); EURUSD's 221 M ticks read and built into D1 bars in 7.6 s, H1 and M1 intrabar bars in 4.4 s; a dense day 10 ms. Each window reads only its own warmup (`TapeAPI.before`, 0.2-1 s); `OptimizationAPI._ordered_` took 192 EURUSD D1 candidates from 26.96 s to 19.09 s, scores identical.
- **Market data, audited 2026-08-25** (before the 28-pair refill of 2026-09-27). Seven majors — AUDUSD, EURUSD, GBPUSD, NZDUSD, USDCAD, USDCHF, USDJPY — carried D1, H1, M1 and MN1 from 2014-01 to 2026-08, about 78k H1 and 4.6M M1 each; EURJPY and US500 had `Security` rows but no data; 1000 defined, 7 populated. Security ids: EURUSD 1, USDJPY 6, GBPUSD 11, USDCHF 16, AUDUSD 21, USDCAD 26, NZDUSD 31. The 2016-01 gap was proven unrepairable through the cBot on 2026-08-25 (a re-download visited the month and wrote zero rows).
- **Stored conversions are accurate across the whole history:** implied cross rates within -0.001% to -0.009% of the real rate, consistently bid-side, zero static stretches. The cTrader "download historical data for additional symbols to convert profit/margin" option must stay **on** — off, the live cBot path freezes the cross-pair spot and the conversion goes stale.
- **Fee flags cannot reproduce broker terms — why every run pins `Contract.yml`.** `CommissionType.Amount` is a **flat** charge per trade, not per million, and `SwapType.Points` multiplies by `PointSize` where `Accurate` with `SwapMode.Pips` multiplies by `PipSize`, ten times apart on all seven majors.
- **Line endings are not mixed.** `.gitattributes` carries `* text=auto eol=lf`, so the repository is uniform and the CRLF warnings on `git add` are checkout artifacts. `Sources/` builds warning-free in Debug and Release; the old `CA1416`/`CS0618` backlog is stale.
- **Postgres.** PostgreSQL 18 on Windows, service `postgresql-x64-18`, data directory `C:/Program Files/PostgreSQL/18/data`. `synchronous_commit = on` globally (never lose a committed trade). `shared_buffers` deliberately 8 GB, not the Linux 25% rule — on Windows large shared-memory segments are less effective and the OS file cache does the heavy lifting (11.2). For heavy connection scale use PgBouncer, not a higher `max_connections`.

## Appendix B — Decided, do not re-litigate

| Decision | Rationale |
|---|---|
| Credentials are their own module, built on `Auth` | `Auth` authenticates people; the store decides what a person or a process acting for them may use. One-way dependency, like `Scheduler` on `Logging` |
| Credentials are stored in plain text, with `ViewRole`/`EditRole` thresholds | 2026-09-21 (`ARCHITECTURE.md`): encryption and a master key buy nothing and cost a key to lose; the Windows Credential Manager would lose the page, the roles and the stamps |
| A run uses its task owner's credentials | permission to run is not permission to read; the starter is recorded as `Run.Auditor`, and a task's `EditRole` states who you trust with those credentials |
| The database logins stay in the drivers | the store lives in Postgres, so the Postgres login cannot come from it |
| `timestamptz`, with the server and every session pinned to `UTC`, converted at the driver | the column declares an absolute instant; the driver loads it back as naive UTC, so the one in-memory convention stands and every export stays byte-identical. Aware datetimes framework-wide would touch every `utc_now()` caller, Polars dtype and CSV stamp for nothing the column type does not already give |
| The tick hypertable is partitioned on `UID` | keeps the primary key and the `UID`-range reads; one chunk per security-month |
| No shared provider base class until many providers pull genuinely different data | 2026-09-15; an attempt (a provider package, `ResultAPI`, `ServiceAPI._listen_`) was built and stripped: none of it had a production caller |
| `Auto` stays the default resolution and must equal `Tick` byte for byte | a lossless optimization; since 2026-09-25 equal by construction, the gate asking the tick filter's own question of the bar's extremes |
| DB-first for 5.0, no CSV interim | the backend must be touched anyway to capture equity and signals |
| Weights in the DB as bytea, with `materialize()` | self-contained and atomic with results; nets are kilobytes to megabytes |
| Reuse the Scheduler executor, plus a `Task.Arguments` column | `ExecutorAPI` and `Runner` already own spawn, heartbeat leases, PID tracking, tree-kill, retry, peak RSS, reaping and log capture; `Research.Run` **references** a `Scheduler.Run`, as `Scheduler.Run` references `Logging.Log` |
| `Library/Research` owns the domain | parameter snapshots, result series, headline metrics and `KeptAt` are research concepts the Scheduler must not learn |
| Retention as a nullable `KeptAt` on the Run row | null: eligible for the 30-day sweep; set: retained with its full series |
| `UpdatedAt` and `UpdatedBy` stay on every datapoint | part of the `DatapointAPI` contract; removing them would have to be a `Library/Database` capability |
| Conversions rebuilt from full tick streams, not H1 bars | accuracy over convenience; validated against the cBot's stored columns on 2026-09-24 (`ARCHITECTURE.md`, "Currency conversion") |
| Market data from the Open API historical endpoint — bid and ask requested separately, merged on the millisecond, each side carried forward — fetched by one service | 2026-09-24: identical to the cBot's tape on thirteen windows, 2014-2025 (`ARCHITECTURE.md`, "Market data"). Since 2026-12-14 the live ticks come from the stream, equal to the history tick for tick, and the history checks them |
| A tick is time, bid and ask, in UTC, keyed `security << 42 \| epoch_ms`, with its source named | no conversion columns (rebuilt at run time), no `Mid` (derivable); `Volume` null unless a provider reports sizes, the reader counting the sides that moved; no millisecond is shared in either source, so the key holds |
| Bars are labelled by their own open, in UTC, every timeframe on the 17:00 New York clock | the platform's convention, verified against its trendbars at the switch (2026-09-25); the old tape's one-bar-early London label went with it |
| The Spotware allowance is found by measurement, not by asking | 2026-09-24: spaced sends, per-connection limits, a stop at the first refusal on demo (`ARCHITECTURE.md`, "`Library/Spotware`") |
| `Library/Formulas` stays, with its `xlwings` pin | the xlwings Excel UDF surface (zero callers) is to be renovated, not deleted |
| Paper-mapping docstrings keep their content | `Library/Model/Method/DDPG`, `SAC`, `TD3`, `Model/Core/Noise`, `Strategy/Model`, `Strategy/Hybrid/DDPG.py` and the reward-clipping comment in `Strategy/Model/Reward.py` map the code to its paper; the 0.4 documentation pass extends them, never replaces them |
| The search space lives in a sibling `Optimization.yml` | not in `Backtesting.yml`, whose list arity is **structural** — `RiskPercentage: [1.0]` unpacks with `self._risk_percentage_, = ...` |
| One leverage tier, the first, capped by the account's leverage | 2026-10-14: the accounts in use are 1:100 and 1:30 and the strategies stay well inside a symbol's first tier; volumes past its first boundary are not modelled |
| The stop-out mode is the run's choice (`Fair` by default, `Smart`, `Loss`, `All`) | 2026-10-14: the Open API does not say which rule an account has and brokers differ, so every rule is modelled and the run names one; a broker's own rule becomes its default once known (1.7) |
| The `Test` goldens 1-10 and 16 stay beside the matrix | 2026-10-14: the matrix does not replace a year of `Test` per asset class |
| Several accounts offline is future work | 2026-10-15: live already runs several accounts at once; offline it waits for a strategy allocating across accounts (11.10) |
| The portfolio strategy approves or rejects; a rejected action is never sent | 2026-10-20: plain words for what the review does (`ARCHITECTURE.md`, `Library/System`) |
| `Limits` checks every proposal that adds risk or margin | 2026-10-20 (`ARCHITECTURE.md`, `Library/System`) |
| `Rotation` passes the lanes' protective actions | 2026-10-20: as a portfolio construction model leaves risk management to the lanes (`ARCHITECTURE.md`, `Library/System`) |
| A position belongs to its security's lane, whoever opened it | 2026-10-20 (`ARCHITECTURE.md`, `Library/System`) |
| Engine arguments keep their short names | 2026-10-20: only `--account-margin-mode`, `--account-stop-out-level` and `--gradient-frequency` were renamed, `Auto` left the three cost types (it was `Accurate`), and `--help` lists identity, period, resolution, inputs, account, costs, walk-forward, scoring, learning, resources, output and logging, in that order |
| No `Win` stop-out mode | 2026-10-20: closing a winner frees no more margin than closing a loser of the same size and leaves the positions that drain the account; no broker does it |
| Each cost can be switched off with `Off` | 2026-10-20: `--spread-type Off` fills both sides at the bid, `--commission-type Off` and `--swap-type Off` charge nothing |
| Spread `Markup` and swap `Lots` | 2026-10-20: a standard account quotes the raw spread plus a markup, and brokers quote swap money per lot; slippage waits for a measurement (2.3) |
| This machine hosts everything, for good | 2026-10-21: the web app, the database, research and live trading; nothing assumes a rented server (11.11) |
| Live accounts are in scope | 2026-10-21: every phase is built for live accounts; development and tests run on demo; a live account runs only from a task an `Administrator` owns and only Administrators may run and edit |
| The cTrader command line trades first, the Open API reads from the start | 2026-10-21: the command line is built and validated by the goldens; the Open API gives recovery the broker's own state and trades once it matches the command line event for event; a deployment never switches between them by itself (1.6) |
| Notifications are their own module, by e-mail and Telegram | 2026-10-21: the web app stays the control center, for moderators and administrators only; a notification is an explicit call written to a table and sent by a service, never a log handler, so the logger keeps its speed |
| A deployment is a Scheduler task; recovery is its own module | 2026-10-23: the Scheduler already starts, stops, restarts, logs and guards tasks, so a deployment is a service task whose arguments are its settings; what it lacked — alerts on run statuses, a `Halted` status, stopping a service turned off — was added generically; the snapshot, the broker comparison and the broker reader are `Library/Recovery` |
| Notifications are generic | 2026-10-23: audiences are names, not an enumeration, and the Scheduler's alerts reach any workflow, task or every task, so nothing in the module knows about trading |
| Recovery never adds protection | 2026-10-21: recovery restores the lost state and replays what was missed, never adding or removing a step; a strategy that opens without a stop accepts that a failure leaves the position uncovered |
| Each broker traded has its own tape | 2026-10-21: Spotware for research, IC Markets EU for family and friends, FTMO for funded accounts, more later; research and trading at a broker use its own prices and terms (`Accurate`); `Markup` only for a broker whose tape we do not keep (1.7) |

## Appendix C — Renumbering, 2026-10-21

Open phases were numbered in the order they will be done, Phases 16 and 17 merged into Phase 1, the hard pass added as Phase 3, finished items deleted. A plan number written earlier — in a dated section of `ARCHITECTURE.md` or `Tests/Golden/RESIDUALS.md`, or in git history — is the plan's on that date; this table resolves the last scheme, `git log -p PLAN.md` the ones before it.

| Before | Now |
|---|---|
| Phases 0-6, 18 and the thesis | done — the Done log |
| Phases 16 and 17, 9.2, 9.3 | Phase 1, built 2026-10-21; what remains is listed there |
| 16.6 | 1.4, the part not built |
| 17.2, 17.6, 11.0 | 1.6 |
| 17.0 | 1.7 |
| Phase 15 | Phase 2 |
| 15.1, 15.3, 15.8 | 2.1, 2.2, 2.3 |
| 9.1 | 3.1 |
| 15.2, 9.13 | 3.2 |
| 9.5, 9.6, 9.8 | 3.4, 3.5, 3.6 |
| 15.4, 15.5, 15.6, 9.14, 9.15 | done |
| Phase 7, 7.1-7.7 | Phase 4, 4.1-4.7 |
| 15.7 | 4.8 |
| Phase 8, 8.0-8.9 | Phase 5, 5.0-5.9 |
| Phase 11, 11.1-11.8 | Phase 6, 6.1-6.8 |
| Phase 10, 10.1-10.3 | Phase 7, 7.1-7.3 |
| Phases 12, 13, 14 | Phases 8, 9, 10 |
| Phase 9 | Phase 11 |
| 9.4, 9.7 | 11.1, 11.2 |
| 9.9, 9.10, 9.11, 9.12 | 11.3, 11.4, 11.5, 11.6 |
| 9.16-9.19 | 11.7-11.10 |