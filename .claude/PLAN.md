# Plan

The single planning file for the framework, written 2026-09-10. Renumbered 2026-10-21: the open phases run 1 to 11
in the order they will be done, the finished ones are in the Done log at the end, and Appendix C maps every earlier
number to its current one.

**What belongs here:** work not yet done, in the order it will be done, with the evidence that
justifies it and the condition that closes it. **What does not:** the generic conventions (`CLAUDE.md`),
the cAlgo facts — state, invariants, traps and architecture (`ARCHITECTURE.md`) — and anything git history
already records. **A finished phase is reduced to one row of the Done log** — what it was, when it
closed, where its facts now live — and every detail of it is deleted from this file; **a finished item inside an
open phase is deleted when it closes**, once any fact that must survive has moved to `CLAUDE.md` or `ARCHITECTURE.md`.

Nothing below is a quick fix applied to make a result look better; every phase is a structural change that leaves the
framework permanently correct.

---

## Order of work

Phases run in number order; "Can start" says only what their gates allow.

| Phase | Scope | Gate | Can start |
|---|---|---|---|
| **0** | One codebase, two environments — commit the staged work, the Office changelist (design G1-G5, then 77 items), the documentation pass, the portability check | 0.2 onwards: 0.1 | **now, first** |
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

**On hold from 2026-10-26 for the thesis defense.** Nothing was left half-built: Phase 1 is built and drilled on demo
(1.1-1.7 remain), and 2.1 was measured and its reference decided (below). Resume with 2.1's demo recording, and with
1.1 once the notification credentials are stored.

**Five rules bind the order.**

1. **Nothing touches the engine without the goldens.** `Tests/Golden/Offline` and `Tests/Golden/Online` (the
   `Test` strategy's Goldens 1-10 and 16, and the matrix, Goldens 21-36) and `Tests/Golden/Consistency/DDPG`.
   `pytest Tests/Golden --golden` replays every offline golden byte for byte, each with its own parameters and
   contract pinned.
2. **A cTrader re-baseline is a versioned event, never part of a refactor.** The last ones re-based every
   `Test` golden for the swap time (2026-10-12) and Golden 36 for `Limits` (2026-10-20); each move is explained in
   `Tests/Golden/RESIDUALS.md`. An engine change
   that moves output deliberately needs its own session and its own section there. **Declared exception,
   2026-09-15:** the offline half was re-baselined once outside a session, when `shrink_dtype()` was removed from `DataframeAPI.frame` — every
   database read and preload tape had been downcasting `Float64` prices to `Float32`. That corrected an
   input, not engine logic; the pre-fix exports stay in commit `578c9a5`, and the before/after is in
   `Tests/Golden/RESIDUALS.md`, "Re-baselined 2026-09-15".
3. **Trained weights follow the engine.** Every engine change invalidates trained weights, so a model is trained
   only when it is needed, after the engine work that would move it.
4. **No secret lives anywhere but the credential store, and it travels by reference.** Not in code,
   git, a log line, a command line, a run artifact, an environment variable or a file in the repository —
   the store is a plain database table, so the discipline is what protects it. Every phase that talks to
   an external API — live trading and its notifications (1), the live panel (6), Interactive Brokers (8) — starts from the
   store instead of retrofitting it.
5. **One tape, one writer at a time.** The London-local tape was converted once into `Market.Tick`, in
   UTC — proven identical to what the Open API serves — and the old tables are gone (2026-09-25). From
   now on the market service is its only writer: the market data is dropped and refilled from `HORIZON`
   through the Market service. Two sources writing one table would move every engine number
   without raising a single error.

---

## Phase 0 — One codebase, two environments (opened 2026-12-11)

The Master (`cAlgo`, `Library`) and the Office (`Workarea/tooling`, `Tooling`) share `Utility`, `Database`,
`Logging`, `Bloomberg` and `App/V1`, byte-identical apart from the package name (`/sync`, `CLAUDE.md`
"ENVIRONMENTS & SYNC"). The aim: work the same way in either place and never think about syncing. The
Office's first changelist, `Office-To-Master.md` (1815 lines, 2026-12-11; kept outside the repo in
`Downloads`), holds every Office improvement the Master lacks; its standing rule: every Feature, Fix,
Problem and Seam is implemented unless its **Decided** bullet says otherwise.

### 0.1 Commit the staged work first
The changelist was cut against the Master of 2026-12-08/09, whose `ARCHITECTURE.md` already describes code
still staged here (`Library/Notification`, `Library/Book`, `Library/Recovery`, `Utility/Pipe.py`, the
Scheduler `AlertAPI`). Review, commit and push it, so the next Office download carries it. **Closes when**
the working tree holds nothing from before 2026-12-11.

### 0.2 Design G1-G5
`Library/Platform` (the Master's wiring: database name, connection presets, vault lookups, branding) ·
G3: `DatapointAPI` loses `Database`, the Scheduler loses its `"Quant"` defaults and fixed `choices` ·
G4: one-word names · G5: neutral shared branding (`app.css` font stack; logo and favicon checked).
**Closes when** the six shared modules pass the "never in a shared module" audit.

### 0.3 The changelist items
In the changelist's Summary order (High first: D2, L2, L8, L11, L15, A1, A7, A16, AC2), each checked
against the current code, implemented in its generic form matching the Office's implemented form, and
tested. Shared-module deletions (PLAN 3.4) need the Office's view: zero callers in the Master is not zero
callers, since Office consumers import the shared modules (`is_writable`, `is_python`, `HTML.py` and
`diffize` are in use there). **Closes when** every item is implemented or declined with a reason.

### 0.4 The documentation pass
`CLAUDE.md` rule 2 now asks a docstring on every module, class, method and function and a comment on
every non-trivial block, so the code reads without an assistant. Module by module, shared modules first
(so the next Office sync carries them): `Utility`, `Database`, `Logging`, `Bloomberg`, `App/V1`, then the
rest of `Library`, `Script`, `Tests` and the C# `Sources` (XML doc comments). Documentation only: no
behavior change, the suite and the goldens green after each module. **Closes when** every file complies.

### 0.5 Portability
Office deployments run on Linux JupyterHub pods (read-only filesystem, fork); the Master runs on Windows
only. Run the shared modules' tests on Linux (WSL or a container) and fix what breaks: case-exact asset
names, path separators, fork safety (L9), unwritable roots (U29). **Closes when** the shared tests pass on
Linux.

---

## Phase 1 — Live trading: deployment and recovery

**Requested 2026-10-04; built 2026-10-21** (`ARCHITECTURE.md`, "Live deployment and recovery" and "The link fails
loudly"): a deployment as a Scheduler service task (rebuilt on the Scheduler 2026-10-23), the runner, the snapshot after every
cycle with the actions it sends, recovery by reconciling with the broker and replaying through the live dispatch, the
link's heartbeat and timeouts, pre-flight, limits and the kill switch, notifications, and the crash laboratory
(`--revive`). Drilled on demo that day: Python killed, cTrader killed, the whole chain killed, a close by hand and a
stop loss hit while down, each recovered unattended. It is built for live accounts: a live account runs only from a task an
`Administrator` owns and only Administrators may run and edit. Recovery never adds a step the strategy did not take, so a position opened without a
stop stays without one (decided 2026-10-21).

What remains, in order; 1.7 runs alongside.

### 1.1 Notifications, live

The module and its service run in the `Notification` workflow, and the Scheduler's alerts write to it (`Failure` and
`Halted` on `Data`, `Environment`, `Web` and `Trading`, for `Operations`); nothing is sent until the credentials and
recipients exist.
Store `Google · Notification` (a Gmail address and its app password, kind `Password`), `Telegram · Notification` (a bot
token from @BotFather, kind `Token`) and `Healthchecks · Notification` (the check's ping URL, kind `Token`) with
`python -m Library.Credential.Main store … --secret`; add recipients with `python -m Library.Notification.Main add`;
then restart the service.

- **Done when:** a test message reaches every channel and audience; a message written with the internet off arrives
  once it is back; stopping the Scheduler raises the outside alert within five minutes.

### 1.2 A pinned deployment

The drills ran unpinned (no `--commit`), from the repository itself. Deploy one pinned to a commit, which needs a clean
tree, so the runner makes its git worktree, builds that copy's Connector and runs Python from it (`Root`); then check
that editing the repository leaves the running deployment untouched.

### 1.3 The internet drop

Not drilled: cutting this machine's line also cuts the session that drives the drill. Pull the network cable during a
demo deployment with a position open and its stop hit while the line is down. It also answers whether the cTrader
command line reads its password again to reconnect.

### 1.4 The downtime laboratory

`--revive` proves a crash with no downtime is invisible. Add the other half offline: stop the strategy for a span while
the backtester keeps the broker side alive, recover through `ReconcileAPI` from the simulator's own records, and require
the states and memory the policy implies. Scenarios: stop loss, take profit, close by hand, partial close, stop-out, a
pending order filled and one expired, an entry and an exit signal while down, a crash between sending an order and its
answer, two deployments on one account.

### 1.5 Demo before live

Only an Administrator's task runs a live account, but nothing checks yet that its demo runs agreed with their offline
twins. Before a live task may start, require a set period on demo in which a backtest of the same parameters over the same span opened every
position the deployment opened, as the goldens' twins do.

### 1.6 The Open API transport

Decided 2026-10-21: the command line trades first; the Open API reads the broker for every recovery and the kill
switch, an independent check on the cBot; then it learns to trade, and both run one strategy side by side on demo until
their update streams agree event by event. Which one becomes the main transport is then chosen by measured reliability.
A deployment never switches transport by itself: two transports that can both send orders is how a position gets
doubled.

**Requested 2026-09-24.** Everything the Connector cBot and `RealtimeAPI` do in `Live` must be doable
through `Library/Spotware`: market data (ticks and bars, historical and live), every Protocol action
(market, limit, stop and stop-limit orders; volume, price and SL/TP changes; closes; subscriptions) and
every Protocol update. `Simulation` and `Testing` run inside cTrader's backtester and have no Open API
equivalent, so parity is **`Live` only**. The design keeps `RealtimeAPI` untouched: a second transport
behind the same seam as the shared-memory one turns Protocol actions into Open API requests and Open API
events into Protocol updates, so a strategy cannot tell which one it runs on.

Mapped 2026-09-24, every `ActionID` and `UpdateID` against its Open API message: every action has a
request and every update can be derived, but five pieces are missing, most important first.

1. **A persistent event router.** A new order returns only its `ORDER_ACCEPTED` event and `_on_message_`
   feeds only blocking listeners, so fills, closes, SL/TP hits and amendments are dropped today. The
   router turns `ProtoOAExecutionEvent` (accepted · filled · partial fill · replaced · cancelled · expired
   · rejected) into Order, Position and Trade updates from a cache of the last state, close reason
   included (manual · stop loss · take profit · stop-out).
2. **Reconcile after a reconnect.** The lifecycle itself is done (`ARCHITECTURE.md`, `Library/Spotware`); on top of it, a live session replays
   `ProtoOAReconcileReq` plus the deals since the last one seen, so no fill is lost across a drop.
3. **The market-data half of a cBot bar.** A cBot bar is five complete ticks (gap · open · high · low ·
   close), each with ask, bid and four conversion rates; a trendbar is bid OHLC only. Build bars locally
   from the spot feed and emit BarOpened and BarClosed, fetch the conversion chain
   (`ProtoOASymbolsForConversionReq`), and evaluate the ask and bid price targets on every tick as the
   cBot does.
4. **The action translator.** Pips to a relative price; a target volume to the delta to open or close
   (an increase is a new order carrying `positionId`, unverified on a hedged account); a stop-limit's
   limit price to `slippageInPoints`; removing an SL or TP (how the Open API clears one is unverified);
   full-state SL/TP amends; and `clientOrderId`, so a refusal becomes a `Denied` update tied to its action.
5. **Account and contract updates.** Equity and margin computed, since the Open API trader carries no
   equity, credit, margin or stop-out field; gross and net P&L per position; one Security builder joining
   the symbol, symbol-list and asset requests (tick and pip size derived, commission types mapped to
   `CommissionMode`); and `ProtoOASymbolChangedEvent` re-snapshotting `Contract.yml`, which makes the
   contract-terms rule of `ARCHITECTURE.md` observable live.

Excluded by design: the `Init`, `Execution`, `Complete` and `Batch` messages, the shared-memory framing,
delay mode and the PID watchdog. The Open API also offers what the Protocol lacks — real rejections for
`Denied`, `Expired`, partial fills, balance events mid-run (the cBot sends Account once), margin-call
warnings, native trailing and guaranteed stops — and each is added to the Protocol deliberately, never
slipped in.

Several securities and the portfolio strategy run through it as through the cBot: every update and action
carries its lane, held proposals are reviewed at the same boundary, and a rejected action is never sent.

- **Done when:** one strategy runs `Live` through the cBot and through the Open API side by side, and the two update
  streams agree event by event — order, position, trade and bar — with every difference named.

### 1.7 Other brokers: terms, rules and tapes (alongside)

Decided 2026-10-21: Spotware for research, IC Markets EU for family and friends, FTMO for funded accounts, and more
later. Each broker traded gets its own symbols, dated terms and tape, so research and trading at a broker use that
broker's own prices and costs (`Accurate`); `Markup` is only for a broker whose tape we do not keep. **Built
2026-10-21:** the Universe service syncs every broker the cTrader ID reaches, each Market worker connects through an
account at its own security's broker, and a security in its first backfill no longer holds the Market service back
(and with it the Book service and a deployment's start). They took effect when the data services restarted on
2026-10-23, and a ticker is described only by the broker that listed it first (below, `ARCHITECTURE.md`).

- **Universe:** the Universe service reads each broker's symbols and dated contract terms through the Open API (one cTrader
  ID reaches accounts at several cTrader brokers), and a `Security` column holds the broker's own name beside a ticker
  common to every broker (`EURUSD.a` at one broker is `EURUSD` at another): decoding a cBot's symbol is then (provider,
  name) → ticker and encoding (provider, ticker) → name. Today decoding normalizes the name (`TickerAPI.normalize`:
  `US 500` is `US500`) and encoding returns the cBot's own spelling of every name it gave, so only a strategy's
  default ticker at another broker needs the new column.
- **Tapes:** the Market service keeps a tape per broker for the securities traded there. **Measured 2026-10-21 on
  EURUSD** (ten-minute probes, read-only): Spotware's ticks reach 2014, IC Markets EU's (352 symbols) start between 2014
  and 2016, Pepperstone UK's (6462 symbols) between 2016 and 2018. Find each broker's first day before tracking one,
  so the backfill does not ask for years that return nothing; the Universe service will sync both brokers' catalogs
  (untracked) at its next restart.
- **Rules:** each broker's stop-out rule, recorded beside the account, becomes the default of
  `--account-stop-out-mode`. FTMO's daily and total loss (to confirm with FTMO: 5 % and 10 %, the day ending at midnight
  in Prague) are enforced live by a deployment's limits (`--daily-loss 5 --total-loss 10 --zone Europe/Prague`) and are
  still to be modelled offline.
- **Check the broker rules Spotware never uses (2026-10-20).** Commission per lot (734 Spotware symbols, all at 0) and
  per lot in the quote currency, swap in points or as a percentage (its year taken as 365 days), swap on weekends and
  skipped nights are modelled but were never compared with cTrader. Record a golden at a broker that uses each.
- **The Market service's budget — measured 2026-10-21** (`Script/Data/Budget.py`, 36 workers, three minutes): a tick
  first visible in its row 1.5 s after its stamp at the median, 2.2 s at p90 and 2.7 s at worst; each worker about 1 %
  of a core, 34 MiB and one database connection. The 10-20 s tail of 2026-09-28 did not appear. Each live tick is
  rewritten about ten times by the poll's overlap, a Phase 3 item. Keep this budget as brokers are added.
- **Done when:** a backtest at each broker uses its own tape and terms, a demo run there agrees with its offline twin,
  and the Market service keeps its budget with every broker's securities tracked.

**Done when (the phase):** a pinned deployment on demo survives the internet drop as it survived the other failures;
notifications reach their recipients; the downtime laboratory passes; and the Open API transport agrees with the cBot.

---

## Phase 2 — Backtesting engine, round two

**Requested 2026-10-04.** The backtesting engine is the heart of the framework: every strategy, optimization and
model is only as good as the fills, costs and timing it is tested under. It matches cTrader today, on one security
or several. This phase makes it more accurate, measures it against the engines considered state of the art, and
models the slippage and delay of live fills; its speed is Phase 3's. Rule 1 binds every item: nothing here lands without the
goldens, and an item that moves them deliberately gets its own cTrader session and its own section in
`Tests/Golden/RESIDUALS.md`.

### 2.1 Accuracy against live trading — wider and tighter

The `Test` goldens cover a year per asset class, and the matrix (Goldens 21-36) five account currencies, a metal,
crypto, an index, a JPY account, the conversion chain, pending orders, stop-outs, several securities and the portfolio
strategies. Every `Test` position opens identically and 89.4-95.8 % close at the same time; the rest are a tick, a
trailing step or a break-even after a scale-out apart (`RESIDUALS.md`, finding 5).

- **Widen the evidence where it is still thin.** A strategy that scales in and out many times, the repeated New
  York hour of a 24/7 security (11.6), and the broker rules Spotware never uses (1.7). One session, versioned
  (rule 2).
- **Explain each residual or close it.** Finding 5 is bounded, not explained: find the level cTrader holds
  for a trailing stop and the rule that produces it. Every other difference must be named, as the swap split
  on a partial close and the minimum commission already are (both kept deliberately, `ARCHITECTURE.md`).
- **Left open on 2026-10-15.** Exits cTrader filled a tick or more after the twin: Golden 1's 11, ten on Goldens
  6-10, seven of 346 on Golden 36. A live check that a stock's overnight swap is converted at the rollover and not at
  the next open (a demo position in a US stock held over a summer night); one APPLE night charged two thirds by cTrader
  (2023-10-24). cTrader's backtester charges swap in a multi-symbol run on at most one symbol a night and some nights on
  none, with no rule found (Goldens 35 and 36); its command line has no switch to turn swap off.
- **Measured 2026-10-23** (`RESIDUALS.md`, "Where the closes part, and why"): 89.4-95.8 % of closes at cTrader's time on
  Goldens 1-10; putting cTrader's backtester level rules back in a scratch copy explains up to 44 more per golden, a
  new cause was found (a target change makes cTrader's backtester store the stop a point lower, which the `Test`
  strategy reads as break-even), and what remains is the commission rounding's cascade through risk sizing. 99 %
  against cTrader's backtester cannot be reached while the engine follows the live server.
- **Decided 2026-10-26: the reference is live execution.** The engine copies cTrader's backtester until it departs
  from live trading (`ARCHITECTURE.md`, "Live trading over cTrader's backtester"), so accuracy is measured against demo fills:
  run a strategy as a demo deployment for a span, backtest the same parameters and contract over the same span, and
  match them position by position as the goldens' twins do. The goldens against cTrader stay the regression gate and
  the record of each departure. The same recording serves 1.5 and 2.3.
- **Done when:** a demo deployment and its offline twin open every position identically and close at least 99 % at
  the same time and level, the fill price apart (2.3's slippage), and every remaining difference, with every
  departure of cTrader's backtester from live, has a named cause.

### 2.2 Comparison with state-of-the-art engines

Measure the engine against the engines practitioners and researchers use, on the same data and the same
strategy, so its accuracy and speed are stated against more than cTrader.

- **Candidates, verified against their current documentation and licences first:** NautilusTrader
  (event-driven, Rust core, tick-level, FX-capable — the closest peer), QuantConnect LEAN (event-driven, C#,
  widely used in industry), vectorbt (vectorised, the reference for bar-level speed) and backtrader (the most
  common Python reference).
- **Protocol:** one tape exported from `Market.Tick`, one deterministic strategy simple enough to port exactly
  (a moving-average cross with fixed stop and target), the same account, spread and commission, no swap.
  Compare entries and exits (time, side, price), trade count, net result and wall time, and name the cause of
  every difference (fill rule, intrabar handling, cost model).
- **Isolation:** the other engines live in their own environment (`Bench.yml`), never in `Quant`, and the
  harness is a script, not a dependency of `Library`.
- **Done when:** a written comparison per engine, with its measured accuracy and speed, in
  `Tests/Golden/RESIDUALS.md` or a sibling document.

### 2.3 Slippage and latency (asked 2026-10-05, again 2026-10-20 and 2026-10-27)

Every offline fill is at the exact tick price with no delay: a market order at the tick it was sent on, a stop at the
first tick at or beyond it. cTrader's backtester does the same, so the goldens cannot see either. Live fills come later
and can be worse, most on news and in thin hours, so every offline result is optimistic by what it leaves out.
Measure first: compare each fill, demo and live, with the quote at the moment its order was sent (the Book service mirrors the
fills, the run log has the moment), for the delay and the price moved, by security, hour, order type and size. Then
model what the data shows, a number of points or a share of the spread, fixed or drawn, by hour, as a fourth cost
beside spread, commission and swap, and a delay. Both default to `Off`, so the goldens stay as they are. Market impact
too: an order larger than the volume quoted at the best price fills partly at worse prices, which the tape alone does
not show; measure whether retail sizes on the majors ever reach it before modelling it. Report the slippage as its own
column of the P&L, beside the spread and the commission.

- **Done when:** the model's slippage matches the measured distribution on a month it was not fitted on.

---

## Phase 3 — The framework hard pass: speed and simplicity

**Asked 2026-10-21.** Every module measured and simplified once, with the goldens as the gate: the engines, the
services that run all day, the web app and first the logger, which every line of the framework calls. This machine
runs everything at once — the data services, the live deployments, research and the web app (11.11) — so what each part
costs at rest and under load is a budget, not a detail.

**Reaffirmed 2026-12-02 — simplicity is the standing standard, not a one-time pass:** keep every module, script and doc as simple as it can be. The repository was decluttered that day as the no-logic first step: the rules split into the generic `CLAUDE.md` (byte-identical in the Master and the Office) and the cAlgo facts in `ARCHITECTURE.md`, and the tracked root reduced to `MOTTOS.md`, `Quant.yml` and the git and Claude configuration. The code pass below is gated by the goldens and measured as ever.

- **Profile first** (`cProfile` by cumulative and own time, then a micro-benchmark of the one function), on the real
  paths: an online backtest with a real strategy, a live deployment, a day of the data services.
- **Keep only what is measured:** each change carries its before and after and leaves every golden byte-identical.
- **Done when:** every module has a recorded profile, every change kept has its measurement, the speed table in
  `ARCHITECTURE.md` is measured again, and the lists of 3.4-3.6 are empty or each entry is kept on purpose.

### 3.1 Logging

The logger is on every path, so it goes first. Measured in September: a suppressed record 128 ns, an emitted one
1188 ns, a timestamp 234 ns (Appendix A). Measure again across the three sinks and under several threads.
Notifications never pass through the logger (`ARCHITECTURE.md`, `Library/Notification`).

`StorageAPI` is unit-tested against a fake record but has never been exercised against a live Postgres run
end to end, and the Scheduler still writes durable rows through `ExecutorAPI._open_log_`. Close both.
Measured dead end, do not retry: a drain thread for the console and file sinks. Async is a per-sink
property — console and file synchronous, `StorageAPI` not.

### 3.2 The engine

Measured 2026-09-29, before several securities: the offline engine 6.7-35× faster than cTrader end to end and 33-730× in the trading
loop; eleven years of EURUSD H1 about 23 s at `Auto` and 13 s on a dataset already in memory. Re-measure first, with
a run of many lanes (Golden 36's 28) beside the single-security ones. Optimize the online
backtest with a real strategy, never a synthetic loop (coding philosophy 6), and profile first.

- **Indicator streaming:** `Technical.update_data` builds a one-row Polars frame per
  indicator per bar — about 39 of 90 s under cProfile on the DDPG golden. Update on numpy scalars, keep the
  frame path for the warmup.
- **`MarketAPI.update_data`** is linear in its 154 columns, 42 µs a bar; build only the series a strategy reads.
- **The strategy layer and the state machines**, measured on the `Test` and `Trend` strategies.
- **Done when:** each change is measured on the goldens' runs with every golden byte-identical, and the speed
  table in `ARCHITECTURE.md` is re-measured.

### 3.3 The services

The Market, Book and calendar services, the Scheduler daemon and the web app run all day beside the deployments.
Measure each one's CPU, memory, database connections and wake-ups at rest and under load, and cut what does not earn
its cost. The Market service's own budget is set in 1.7; this pass holds the rest to the same standard, and starts
with its live poll, which rewrites each tick about ten times.

### 3.4 Dead surface

Zero callers outside the package `__init__`. Delete, or keep deliberately as a library offering.

`Utility/Path.py` 28 of the 36 `traceback_*` and `inspect_*` grid, about 120 lines; `Utility/Datetime.py`
`datetime_to_iso` and `iso_to_datetime`;
`Utility/Runtime.py` `is_local`, `is_service`, `is_python`, `is_ipython`, `is_terminal`, `is_console`,
`match_env_vars`; `Utility/IO.py` `is_readable`, `is_writable`, `smartlink`, `symlink`, `hardlink`;
`Utility/Typing.py` `findvariable` and `getvariable`; `Utility/HTML.py` entirely. **Not dead, despite an
earlier listing here:** `string_to_datetime` (`Web/Core/Artifact.py` parses run stamps with it) and
`find_user` (`StorageAPI.attach`).

Called only by their own tests (rechecked 2026-09-17 across `.py`, `.js`, `.sql`, `.yml`, `.cs`):
`Typing` `hasmember`, `hasmethod`, `getmethod`, `hasproperty`, `getproperty`; `Runtime`
`find_caller_module`, `find_caller_class`, `find_caller_package`; `DataclassAPI.tuple` and `list`.
`DataclassAPI.fields` and `json` have no caller at all — deleting those four also settles 3.5's note that
they forward seven keyword arguments.

`Book.py` the five statics that remain of the original 16: `pull_accounts` and `push_accounts`,
`push_orders`, `push_positions`, `push_trades` — plus `calculate_statistics`, `BuyOrders` and `SellOrders`;
`Book/Statistic.py` `generate_realized_report` and `generate_unrealized_report`; `Market.py`
`load_ticks`, `save_ticks`, `count_ticks`, `load_bars`, `save_bars`; `Universe.py` all 12 `save_` and
`load_` plus `pull_timeframes`.

Convenience properties never read and not emitted by `dict()`: `Account` IsDemo, IsHedged, IsNetted,
UnrealizedReturn, MarginRatio, FreeMarginRatio, CreditRatio; `Order` IsAccepted, IsFilled, IsRejected,
IsExpired, IsCancelled, ExecutionRatio, UnfilledVolume; `PnL.LogPnL`; `Position.MarginUtilization`;
`Trade` DurationDays and IsClosed; `Bar.RangeTick`; `Price.LogPrice`; `Tick.InvertedMid`; `Timestamp` Sin,
Cos, Epoch, Yearday, Millisecond; `Contract` IsSpot, IsDerivative, IsLinear, IsNonLinear; `Ticker` Dashed,
Slashed, Underscored; `Timeframe.Hours`. Plus about 25 `@overridefield` Position columns computed by every
`dict()` and dropped by `reporting_view`.

`IndicatorAPI.init_data` and `update_data` (the one instance is read only for its three members);
`App/V2/Assets/Scripts/Paginate.js`, which targets the retired `.dash-table-container` yet keeps a
`MutationObserver` on the whole body of every page, and the 11 `app.css` rules still styling
`.dash-table-container`, `.dash-spreadsheet` and `.cell-markdown`.

`Database.structured`, `ManagerAPI.delete_run`, `ManagerAPI.retained`, `OptimizationAPI.trials`,
`BrownianNoiseAPI`, `GeometricBrownianNoiseAPI` (no factory; DDPG hardcodes OU), the empty
`Sources/Plugins/Plugin`, and `Requirements.txt` at 0 bytes. `Sources/Indicators/Connector/Connector.cs` is
still the cTrader hello-world template — Phase 7 either makes it real or it goes.

`Library/Formulas/` stays — an xlwings Excel UDF feature with zero callers that you intend to renovate.
The `xlwings` pin stays with it.

`Script/Python/Conda.py` builds no environment since 2026-12-02, yet `Script/Python/System.py` and `UV.py` still
point users at it.

### 3.5 Simplifications

Behaviour-preserving, provable by AST body hash plus the suite and the goldens.

- `Position.py`: about 40 `@overridefield` properties are four body shapes — `pnl/(Volume*unit)`, a signed
  price difference over unit, `min`/`max(0, x)`, and `_max_equity_*_pnl_.<attr> or 0` — so one helper each.
  `Order` and `Position` share `_unwrap_price_`, `_make_price_` and `_assign_price_`, timestamp assignment
  and the Session and Account property pairs, which is a Book mixin with two hooks.
- Indicators: a `BaselineAPI(TechnicalAPI)` carrying the four `filter_` and `signal_` rules plus `batch` —
  9 classes times 4 identical methods, 6 identical `batch`, about 125 lines; `MAC`, `DMAC` and `TMAC`
  collapse to one `_AVERAGE_` class attribute; ROC, ATR and RV have identical rules; `FundamentalAPI`
  equals `SentimentalAPI` equals `TechnicalAPI`'s composite half; `MA.py` builds the six-way `match` twice.
- `SystemAPI._process_updates_` is about 190 lines of `match` arms rebuilding the same seven-key context.
  `CLAUDE.md` keeps one `case` per `UpdateID` deliberately, so the lever is the shared `context()`, not a
  dispatch table. `_fitness_()` is byte-identical in `LearningAPI` and `OptimizationAPI`, so it belongs on
  `BacktestingAPI`. `Realtime._binary_*_` are `_lower_` class constants.
- `Strategy.py` `strategy_management`: `update_closed`, `stop_loss`, `take_profit`, `margin_call`, the
  `update_modified_*` family and `update_closed_order`, `filled` and `expired` differ only in the log line —
  but `CLAUDE.md` prefers explicit named handlers, so only a shared log helper is in scope. `Hybrid/DDPG.py`:
  `Defaults["Realtime"]` equals `Defaults["Learning"]` for 35 lines, the 12-field state block appears in
  both `__init__` and `_initialize_`, the optional-parameter idiom repeats ten times, and
  `_hedge_(update, close)` never uses `update`.
- `Model`: the `memorize`, `remember`, `_soft_update_` and `decide` scaffold is copied into the DDPG, SAC
  and TD3 agents and belongs on `AgentAPI`; SAC and TD3 `Critic.forward` are byte-identical; the whole
  module uses `_name` privates where `CLAUDE.md` says `_name_`; `remember()` annotates a tuple literal instead
  of `tuple[np.ndarray, ...]`.
- `Market.py`: `init_data`, `update_data` and `update_offset` list the same series three times; `Series.py` `last()` and `tail()`
  share a 500-character row-to-`TickAPI` expression, and `over`, `under`, `crossover` and `crossunder`
  share a five-line prelude; `Tick.py` has seven same-shape setters. `Universe.py` has 11 live `pull_` and
  `push_` of one shape; `Timeframe.py` has five comparison dunders that are `total_ordering`.
- `Database.py`: the seven-line target-validation block is copied into `exists`, `diff`, `create`,
  `delete` and `migrate`; `executeone` and `executemany` share a 12-line prelude; `search` repeats an
  empty-catalog literal three times; `executemany` logs a failure via `.error` then `.exception`, the same
  double-log as `Service`, `Bloomberg.Streaming` and `Remote`. `Dataclass.py` `tuple`, `list`, `dict` and
  `json` forward seven kwargs explicitly. In `Auth`, Cloudflare `_verify_` and OIDC `authenticate` share
  the JWKS and `jwt.decode` block, which is a `_claims_()`.
- `Runner.load` and `SchedulerAPI._task_` both build a detached `TaskAPI`, which is a
  `TaskAPI.fetch(db, uid)`; `Logging.File.FileAPI` and `Utility.File.FileAPI` share a name, so consider
  renaming the sink `FileSinkAPI`.
- Tests: `Tests/Strategy/test_Strategy.py` imports `MagicMock` inside six tests and `test_Workspace.py`
  imports `json` inside three; comments appear in seven test files; the `test_Sizing.py` derivations could
  move into the assertions; `Tests/Benchmark/IPC.py` is a benchmark script living under `Tests/`.

### 3.6 Measured but not taken — the hard passes of 2026-09-17 and 2026-09-28

Each was measured, each left the goldens byte-identical in a throwaway process, and each was left out for
the reason given. Take them with the golden gate in hand.

| Opportunity | Measured | Why not yet |
|---|---|---|
| `_build_intra_arrays_` gathers 18 arrays from the tape per candidate | 6-11ms per 369k M1 rows before the UTC tape | A scope-keyed memo is wrong for Learning's mirrored tapes, which share the scope but not the prices |
| Whole-table polling fingerprint (`n_tup_*` on `Scheduler.Run`) | Service heartbeats every 15s make every open page rebuild: research pages ~every 15s, Scheduler pages ~every 20s | A narrower token (0.4-2.9ms, filtered `COUNT(*)` + `MAX`) must still catch Progress and Status without catching service beats |
| 78 KB of the 135 KB index page is duplicate inline JS (87 inline scripts, 33 distinct) | first load only | The fix is `dash.Dash._inline_scripts`, a private attribute Dash drains at index time. Not worth coupling the composition root to it |
| The "admin connect → create `Tests` → disconnect" block is copied in 5 test modules | — | One session fixture in `Tests/conftest.py` |
| The three drivers repeat `__init__`, `_driver_`'s name resolution, `_quote_` and the description mapping | ~100 lines | Only Postgres is proven against a live server |
| `_commission_`/`_swap_` carry a second conversion path (1/mid) that only tests reach | — | Production always passes `_conversions_(tick)`; making them required arguments deletes the fallback and the test that exercises it |
| `None` where `CLAUDE.md` wants `MISSING` | — | `LoggingAPI.install(logger)`, `StorageAPI.attach(source, path)`, `find_caller_frame(skip)`, `MarketAPI.pull_bars(start, stop)`, `System._transition_(start)`, `_label_(suffix)`, `Strategy._emit_(raw)`, `Backtesting._stitch_(equity)`. Each needs its body read, not a blind swap |
| `Library/Statistic/Composition.py` wraps 21 calls across lines with several arguments each | — | `CLAUDE.md` says one line or one name per line; mechanical but large |

---

## Phase 4 — Optimization and Learning

Goal: out-of-sample numbers that survive scrutiny, from a walk-forward protocol that is what it claims to be.

### Rules that bind every item in this phase

Each of these cost a wasted run or a wrong conclusion. Apply before believing any result.

- **Never rank arms on a single promoted model.** Training is bit-exactly reproducible only at
  `threads=1` and `worker_threads=1`; multi-threaded it is not — the same config and seed gave -3.1 and
  -26.3. Thread reduction order is the confirmed cause. A manifest's `FullRange`, `BuyTrades` and
  `SellTrades` describe **one checkpoint**, not the arm. Compare per-seed distributions.
- **Arms sharing a seed set are paired.** Never compare them with independent-sample tests. An invalid
  Welch comparison on exactly this data produced a "significant variance collapse" finding that had to be
  retracted.
- **Power: seed sigma is 20 to 25 points.** Detecting a 10-point mean difference needs about 100 seeds an
  arm. Two to four seeds resolve only seed variance ratios, structural outcomes such as trade counts and
  direction collapse, and catastrophes such as divergence or NaN. **Pre-register which of those decides
  the arm before launching it.** A +4.80% headline died at n=10, t=0.79.
- **The frictionless cost decomposition is the decisive diagnostic.** Replay the same trained model with
  zero spread, commission and swap against normal costs. It separates "no edge" from "edge destroyed by
  costs" in about ten minutes. Run it **before** building any turnover-reduction, deadband or
  slower-timeframe fix. The 2026-07-21 result: gross Sharpe about 0.05 across three models with all costs
  removed, so no edge existed and costs were real but not binding.
- **Beta before alpha on any positive result.** A one-sided policy earns leverage times instrument drift,
  which looks like alpha. EURUSD H1 2015 to 2026 drifted -2.92%; the best-returning model, +31.54% gross,
  was a permanent short at about 10x, and 10 times 2.92% is about +29% — fully explained, with a Sharpe
  of 0.11. Rank by Sharpe and buy/sell
  balance, never by raw return.
- **`balance=N` does not enforce two-sidedness.** The gate is `min(buys, sells) >= N`, so a 41-buy,
  1891-sell model at 2.1% buys passes `balance=3` trivially. Judge by ratio.
- **Silent-zero traps.** Any `x or fallback` on a config value turns a legitimate 0 into a fallback —
  `SizingATRScale` falls back to `StopLossScale`, so a no-risk arm that zeroes it yields zero volume
  silently under `SizingMode: Risk`. Always verify an arm actually traded before interpreting its return.
- **Config travels as a Parameter, never a class attribute.** Spawn workers rebuild the strategy from the
  payload, so a class attribute set in the parent process silently does not propagate. Read new knobs via
  `getattr(self.SignalManagement, "X", None)` with a class-attribute fallback.
- **`DifferentialSortino` and `DifferentialSharpe` are exactly scale-invariant** — numerator and
  denominator both scale with k cubed — so leverage cannot act through the reward, only through the
  observation. Sizing tuning is legitimately replay-only, but replaying at a different size is **not** a
  pure scaling: different account features give different actions. Measure, never extrapolate.
- **Reward clipping is occupancy-driven, and diagnosis is not cure.** The clip rate tracks market
  occupancy; relieving it did not improve learning.
- **Gradient clipping is not an anti-collapse mechanism.** Clipping at norm 1.0 on both critic and actor bounds
  the update norm against exploding gradients. Collapse is prevented by the scale-*sensitive* reward, since a
  scale-invariant one shrinks the actor to about 3% of the size available, and by `ActorRegularization` at 0.001.
- **Record the netting knobs yourself.** The manifest records none of `SignalMode`, `TurnoverCost`,
  `PositionMode` or the sizing settings, so arms become indistinguishable unless the sweep results carry
  them.

### 4.1 Purging and embargo at fold boundaries

`--purge` and `--embargo` exist (days trimmed from each training window's end, days skipped after each
validation window), and in this engine a fold cannot leak through a position: every training and validation
window is its own backtest, started flat and settled at its stop, so no position crosses a boundary (checked
2026-09-29). What is left is to record the purge and embargo used in every run's manifest.

### 4.2 Probability of backtest overfitting and a deflated Sharpe

**The overfitting budget compounds; it does not reset per stage.** Staging turns a product into a sum —
6, 2, 2, 1 is 24 combinations flat but 11 staged — and coarse-to-fine turns a sweep into a funnel, so both
genuinely cut trials. But stage three is conditioned on winners already fitted to the same data, so the
effective trial count is the **accumulated total across every stage, round and fold**. A run already
records that number, so the deflated metric can be computed against the real one.

### 4.3 True walk-forward with `--continuous`, reported honestly

Continuity makes folds path-dependent — every fold starts near the previous winner — so `Frequency`
election becomes near-tautological. With `--continuous`, `Last` or `Mean` is the honest choice, and the
run must record which it used. `SplitAPI.walk_forward_folds` takes the single-split branch when
`training <= 0` rather than entering the rolling loop. A fold's model is scored on its **validation**
window, never its training window, and the held-out `--testing` pass is the only unbiased number.

### 4.4 One untouched holdout, used exactly once

Structural discipline rather than code. Decide the window now, write it down here, and do not look at it
until the study is otherwise finished.

### 4.5 A real risk-free rate curve

`--risk-free` is a single constant applied across every ratio and Jensen's alpha — and since 2026-09-17 it
reaches Learning and its workers too. A constant is wrong over 2014 to 2026 — it flatters every ratio in
the ZIRP years and penalises them after 2022. Backfill the **ECB deposit facility rate** from 2014: the
right reference for a EUR account, published daily, free. Store it as a dated series beside the market
data and have the statistics read the rate in force at each period. Keep the flag as an override for
reproducibility.

### 4.6 Search beyond three free parameters

TPE or random search once the space exceeds three free dimensions; the grid stops being the right tool
there. **The trap that would silently corrupt every sweep:** `DatasetAPI` carries `IndicatorResults`.
Learning caches them safely because its indicators never change between episodes. **Optimization varies
indicator parameters**, so reusing a cached tape wholesale evaluates every candidate with the *first*
candidate's indicators — the sweep completes, produces plausible numbers, and is meaningless. Rule: reuse
the market-data tape, always `inject(replace(tape, IndicatorResults=None))`. Do **not** warm every
candidate to the grid's worst-case window (`ARCHITECTURE.md`).

### 4.7 One system for rules and weights — to brainstorm (asked 2026-10-20)

Optimization searches a strategy's rule parameters (indicator windows, thresholds) over a grid; Learning trains a
model's weights by gradient descent. Both answer one question, which settings to trade out of sample, and already
share the walk-forward folds, `--fitness`, `--selection`, `--election`, `--purge`, `--embargo` and `--workers`.
Brainstorm one system, or one core under both commands, that reads a strategy's space and picks how to search each
part of it:

- **Rule parameters** (few, discrete or small ranges): a grid, then TPE or random search past three free
  dimensions (4.6).
- **Model weights** (thousands of continuous values): gradient training, as Learning does today.
- **Both in one strategy** (DDPG over indicators): an outer search over the rules, an inner training of the
  weights per candidate. The cost multiplies, so it needs a budget: successive halving or early stopping on
  `--patience`, measured before it is built.

To settle before any code: one command or two over one core; how the space says which part is which (a sweep is
marked by the parameter syntax, weights are not parameters); whether the frozen indicators Learning needs survive
an outer search over indicators; how a rule sweep and a training run report on the same fitness so they compare.
Read first: Optuna (TPE, pruning), Ray Tune (ASHA, population-based training). It reshapes 4.6 and 4.8, so settle
it before either.

### 4.8 Testing across many securities against overfitting

A strategy tuned on one pair may only fit that pair's past. Run one parameter set across many securities — the
28 tracked pairs, then other asset classes — and periods, and report the whole distribution, never the best
case. The per-security results feed the deflated metrics of 4.2, and an Optimization may score a candidate on
a universe instead of one security.

- **Several securities in Optimization and Learning.** Both refuse several securities by name today.
  Decided 2026-10-05: a lane's sections resolve down to its own security, and `PortfolioManagement` down to the
  deepest level every lane shares (category, provider or global); an Optimization writes its winner at the level it
  tuned, jointly across lanes at the shared level and per lane at each security; a more specific file still wins, and
  `Run.json` records which file each section came from.
- **Done when:** one command runs a strategy over a universe and reports, per security and pooled, the
  distribution of its results.

---

## Phase 5 — Web app

Opened by 5.0, which is where the data comes from.

### 5.0 Research schema — DB-only inputs and outputs

Every input a model consumes and every output it produces moves from scattered files into Postgres.
Today the two most valuable series — the timestamped equity curve and the per-bar signal tape — are
persisted only *inside* a plot or result artifact. Nothing is queryable and nothing links a run to the
exact inputs that produced it.

Target: results in a `Research` schema, weights as rows, one `Run` row tying them together, identical
CLI behaviour, a thin web UI on top. Parameters are already done — `Library/Strategy/Ladder.py` replaced
the YAML tree — and the contract snapshot (`Input/Contract.yml`) belongs in the run row beside them.

**Layout**

| File | Contents |
|---|---|
| `Run.py` | `ResearchStatus`, `ResearchRunAPI` — `UID` primary key, `System`, `Status`, `Arguments`, `Command`, scope columns, `Parameters` and `Contract` as JSON snapshots at launch (what makes a run reproducible), `Owner` foreign key to `Auth.User`, `PID`, `ExitCode`, `Log`, timing, headline metrics |
| `Result.py` | all with `RID` foreign key to Run **ON DELETE CASCADE**: `TradeResultAPI`, `DealResultAPI`, `PositionResultAPI`, `OrderResultAPI`, `StatisticResultAPI` (long form: RID, Report in Net / Realized / Unrealized, Metric, six values), `EquityResultAPI`, `SignalResultAPI`, `EpisodeResultAPI`, `BenchmarkResultAPI`, `WeightResultAPI`, plus `ResultAPI` as the writer and reader facade |
| `Model.py` | `ModelAPI` — a named deployable weights registry. The `Weights:` parameter holds a Model UID instead of a folder path |
| `Research.py` | `ResearchAPI`, shaped like `Library/Scheduler/Manager.py`: `command()`, `launch()`, `run()` and `runs()`, `reap()`, `cancel()`, `delete()`, `promote()`, `materialize()`, `fingerprint()` |
| `Runner.py` | `python -m Library.Research.Runner <uid>` — Popen the CLI, persist Running and the PID, wait, **reload the row so a Cancelled status wins**, write the terminal state |

`Script/Setup/Research.py` provisions after `setup_auth` for the foreign keys, with indexes on
`Run(Status)`, `Run(System, StartedAt)` and `(RID, Timestamp)` on the series tables.

**Backend contract**

1. `--rid <uid>` on the shared base parser, threaded into `SystemAPI` like `iid`. Absent means the writer
   auto-creates its own Run row, so console runs still enter history.
2. At `_report_` time call `ResultAPI`. The import direction is one-way — `System` may import `Research`,
   `Research` must never import `System`. Write `.trades`, `.deals`, `.positions`, `.orders`,
   `.statistics(rid, report, df)` for **all three** reports, `.equity(rid, df)` **keeping the
   timestamps** (the three `CurveAPI` tracks), `.benchmarks` and `.headline`.
3. **Ungate the signal tape** so it records independently of `--plot`, then flush via `.signals`. Today
   `StrategyAPI._emit_` appends only when recording, only two strategies call it, and `Signals` resets per
   `deploy()`.
4. Learning: `.episode(...)` per episode, replacing log parsing; `.manifest`; `.weights` at completion.
   Parallel seed workers need the rid in their payload. Weight loading moves to a Model UID plus
   `materialize()` into the local cache.
5. Retire the CSV export once the DB path is verified (5.6).

**Measured gotchas**

- **Payload size binds.** A full 11-year H1 run is roughly 34 MB of JSON across about ten series, some
  68k points each. Thin to about 2k points a series, roughly 4 MB, before shipping to a browser; over
  8 MB wedges the Dash dev server. **Decimation must use one shared time grid** or cross-pane crosshair
  lookups break.
- `Net.csv` is 90 metric rows by 6 value columns with the label column `Statistical Metrics`, and
  historical files drift — `Annualised` against `Annualized`. **Key by normalised label, never by row
  index.**
- Cancel and finish race: the Runner must reload before writing terminal state.
- PID reuse: guard reaping with `psutil.Process(pid).create_time() <= StartedAt + grace`. Never kill on a
  reap, only mark.
- Bars stay in the `Market` schema. Do not persist them per run.
- DB parameters plus materialized weights change the deployed path. Verify on a Simulation run **before**
  archiving anything.

**Reading list, in order:** `Library/System/System.py` for `_report_`, `_export_`, `_plot_`, `_curves_`,
`_bars_` and `deploy`; `Library/Book/Book.py` for `EquityCurve` (a `CurveAPI`, whose `Track` is the stamped series) and
`_record_equity_`;
`Library/Strategy/Strategy.py` for `_emit_`, `Recording` and `Signals`; `Library/Scheduler/Run.py` with
`Manager.py` and `Executor.py`; `Script/Setup/Scheduler.py` with `Script/Install.py`;
`Library/App/V2/Lightweight/Lightweight.py` for the consumer contract.

**Done when:** `python -m Script.Setup.Research` provisions cleanly; a console run goes Waiting to Running
to Success with result rows and non-null headline metrics; a second run cancelled mid-flight lands
Cancelled with its process tree dead; a real short backtest produces equity and signal row counts
matching bar counts; a one-seed one-episode Learning run records episodes, stores its manifest, and
`promote()` plus `materialize()` round-trips byte-identically in torch; the full suite is green; and the
DDPG consistency golden still replays.

### 5.1 Move the pages onto the Research schema

`Library/Web/Research/` reads run rows and result series instead of parsing artifacts. A result detail page
renders an immutable artifact and therefore **does not poll** — polling re-mounted the grid and discarded
sheet tabs and chart zoom.

### 5.2 Profit, risk and ratio columns on `/backtesting` rows

Build as a DB read once 5.0 lands, never by re-parsing each run's stored artifacts.

### 5.3 Signal and plot refactor

Direction and Volume signal on the Strategy **base** class; thresholds default **off** and one-sided
capable; eight toggleable lines; `Parameter` returns None for a missing key; a `--plot` hardcode audit;
optional markers and a deal map. **Land it as a no-op first, prove the suite and the goldens, then tune
the bounds.**

### 5.4 Payload thinning on one shared time grid

See the measured note in 5.0. This is what makes an 11-year H1 run openable in a browser at all.

### 5.5 iPad pass

`Library/Web` is used from a Windows desktop browser **and an iPad 12.9 inch**; both are first-class.

- **Charts must not capture touch gestures** (`ARCHITECTURE.md` has the exact Plotly settings, and why never
  `staticPlot: True`).
- **Prefer fits-without-interaction.** The workflow DAG should render every task and edge visible at once;
  the only interaction wanted is tapping a node to open that task's page.
- Touch targets, sticky headers and virtualized grids all need checking at iPad width. `LightweightTableAPI`
  is virtualized, so verify momentum scrolling behaves. Playwright emulates the viewport at 1024 by 1366
  CSS pixels.

### 5.6 Retire the CSV export

Once 5.0 is verified end to end.

### 5.7 Known and unfixed

- An ordinal pane with very few points does not fill the width — a three-fold generalization chart leaves
  space at the right edge. Lightweight clamps bar spacing and setting it explicitly is overridden.
  Cosmetic and legible.
- Multi-tab `Open` depends on the browser, not the code. Browsers permit one popup per gesture. The button
  opens the first in place, attempts the rest, and reports how many were blocked. No code-only fix.

### 5.8 A portfolio view

A run of several securities exports every lane's tables and series and the account's (`Account/Net`, `Account/Margin`,
`Account/Equity`), but the plot draws the chart lane's prices beside the account curve. Add each security's curve,
the exposure per currency, the margin track and the portfolio strategy's rejections to `Result.json`, and a page that reads
them.

### 5.9 The launch form takes every argument (2026-10-20)

The launch form has no `--chart`, `--parameters`, `--contract`, `--account-type`, `--account-margin-mode`,
`--account-stop-out-level`, `--account-stop-out-mode`, `--account-margin-call` or `--account-digits`, and shows
`--risk-free`, `--benchmark` and `--description` among the market fields. Give it every argument the engines take,
grouped and ordered as `--help` lists them, so the page can launch any run the command line can.

---

## Phase 6 — Live trading panel at `/trading`

`Library/Web/Trading/Trading.py` is a 910-byte placeholder today. This phase replaces it with the console
the framework is actually for. It consumes almost everything else: broker sessions and tokens come from the
credential store; per-tick updates from the Spotware session and the Market service; the deployments it controls,
their transports and their recovery come from Phase 1; and the run and result surfaces it
links into come from 5.0.

### 6.1 The transport seam

Every other page either polls on a timer or renders an immutable artifact. **A live panel is neither.**
It needs push, and it needs to stay correct when push drops.

- Build on the Scheduler's existing listen, notify and wait seam rather than inventing a second one.
- **Connection count is a correctness budget, not a tuning knob.** A per-viewer subscription needs a hard
  ceiling and a return path — verify with a soak where `pg_stat_activity` plateaus.
- Degrade explicitly. If the push channel drops, the panel says so in the header and falls back to a slow
  poll — never silently shows stale prices as though they were live.
- **Share a subscription between streams** before two consumers need one symbol: `SpotwareAPI._listen_`
  subscribes and unsubscribes per stream, so the first one's exit removes the server's subscription for both.
  Count listeners per symbol and unsubscribe on the last (found 2026-09-25).

### 6.2 Account header

Balance, equity, margin used, free margin, margin level, unrealized P&L, and open exposure broken out by
currency. Equity and margin level update per tick; balance only on a closed deal. Margin level gets a
status treatment — good, warning, serious, critical — with an icon and a label, never colour alone.

### 6.3 Position and order blotters

Two virtualized `LightweightTableAPI` grids. **Positions:** symbol, side, volume, entry price, current
price, stop loss, take profit, swap, commission, spread paid (`SpreadPnL`), gross and net unrealized P&L,
duration, and the strategy that owns it; row actions modify stop and target, close partially, close
fully. **Orders:** symbol, side, type, volume, limit or stop price, expiry, state; row actions modify,
cancel. Both need a totals row computed server-side, not summed in the browser from a thinned payload.

### 6.4 Order ticket

Market, limit and stop, with the volume field driven by the **same** sizing path the engine uses — there
is exactly one correct sizing formula and this ticket must call it. Show the derived
risk in account currency and as a percentage of balance before the button is armed. Stops and targets
accept pips or price, and convert visibly.

### 6.5 Strategy control and the kill switch

Which strategies are deployed, on which securities and timeframes, what state each Signal and Risk machine
is in, and how long since the last update. Per-strategy start, stop and flatten.

**The kill switch is the deployment command's `kill`; the panel is one more place to press it, and it must work when
everything else is degraded.** Flatten-all and disconnect must not depend
on the chart layer, the push channel, a payload having loaded — or the credential store being reachable at
that moment: the live session already holds its resolved token in memory, and the kill switch uses that
session. Confirm destructively, and log the outcome where `Run.log` will capture it even if the process
dies immediately after. Mutations are `Editor` and above through the existing router gate.

### 6.6 Live chart

One Lightweight chart per watched security: price, the open position with its entry, stop and target as
price lines, and fill markers as they arrive, with the live signal tape from 5.0 as its own pane. Reuse
`Library/Statistic/Workspace.py` for the spec, so the same definition serves the panel and the backtest
view.

### 6.7 Connection health

Connector state, last heartbeat, tick latency, ticks a second, reconnect count, the current subscription
per strategy, and the token's expiry from the credential store. The panel that answers "is it actually
running".

### 6.8 iPad

The whole panel is subject to 5.5, and more strictly: blotter rows need touch-sized targets, the order
ticket must be usable one-handed, and the kill switch must be reachable without a precise tap.

**Done when:** a Simulation deployment drives the full panel end to end — positions open and close, orders
fill and cancel, the account header tracks, the kill switch flattens — and then the same against a live
demo account, with the push channel deliberately severed mid-session to prove the degrade path.

---

## Phase 7 — Indicator connector

`Sources/Indicators/Connector` is the untouched cTrader indicator template today. This is what it becomes:
**a bridge that plots a Python-implemented indicator directly onto a cTrader chart, so it can be compared
against cTrader's own built-in by eye and by value.**

That makes it a **validation instrument, not a feature.** `Library/Indicator/Technical` is the input half
of every strategy in the framework — the DDPG feature bank alone is 16 indicators — and nothing has ever
proven those implementations agree with the platform's. A silent disagreement in, say, `ATR` or `ER` does
not crash anything; it quietly changes every observation the agent ever sees.

### 7.1 The bridge

Mirror the Robots connector rather than inventing a second mechanism: shared memory, single-slot
request/response lockstep, the same `Protocol` vocabulary. An indicator needs bars in and a series out,
with no orders, positions or account state, so the subscription is minimal. **`Script/Setup/Enum.py`
must emit into both projects** once this starts; `OUTPUT_PATH` is a single hardcoded path into the Robots
project today. The two `.algo` artefacts must always be generated from the same enum source, or the wire
mis-decodes exactly as it would between mismatched robot builds.

### 7.2 The comparison harness

The point of the phase, and worth designing before the bridge:

- Plot the Python series and cTrader's native equivalent on the same chart, and a **difference series**
  beneath. Eyeballing two overlapping lines hides small persistent offsets; a difference pane does not.
- Report the maximum absolute difference, and the bar index where it occurs, over the loaded range.
- **Warmup is where these will actually disagree.** A rolling indicator's first N bars depend on how the
  seed is chosen; a difference that vanishes after N bars is a warmup convention mismatch rather than a
  formula error. Report the two regimes separately or the diagnosis is wrong.
- Where the framework has no native counterpart, the comparison is against a hand-computed fixture
  instead, not skipped.

### 7.3 Coverage

Start with the DDPG feature bank, since those are the implementations carrying published results:
`ATR 14`, `ER 120`, `RV 16/480`, the `SMA` family and the `ROC` family. Then the rest of
`Library/Indicator/Technical`. Record each verdict — agrees, agrees after warmup, or disagrees with the
measured magnitude. **A disagreement is a finding, not a bug to rush.** Decide per indicator whether to
match the platform or document the difference — do not reflexively change an implementation the
published results depend on.

**Done when:** the connector plots any registered Python indicator on a cTrader chart beside its native
counterpart with a difference pane, and the feature-bank indicators each carry a recorded verdict.

---

## Phase 8 — Interactive Brokers provider

**Requested 2026-09-15.** A second broker adapter in the shape of Spotware, standalone, with no provider
base class (Appendix B). Its login lives in the credential store from the first line (rule 4). What it
changes, to be verified against its current documentation before design:

- **Transport.** Its API talks to a running Trader Workstation or IB Gateway process over a local socket,
  not a cloud endpoint. A provider that needs a desktop application alive is a different lifecycle, and the
  Scheduler service must supervise that dependency.
- **Multi-asset.** Stocks, futures, options and FX under one account. A security is a contract
  description, not a numeric id.
- **Historical pacing.** It documents strict limits on historical data requests — a poor bulk tick-history
  source and a good live-and-reference source.
- **Options chains and greeks.** One of the few retail-accessible sources for listed option chains, which
  is what makes this phase the data gate for Phase 9.

**Cross-provider tickers.** Brokers name one instrument differently (`GERMANY 40`, `GER40`); a second
provider needs a mapping onto one ticker before its securities can share the framework's `Ticker` rows
(1.7 starts it for the cTrader brokers). `@Provider` on a security (`Forex(Major)@ICMarkets`) then reads another
provider's data in every engine, live through the tape the `Data` workflow keeps; trading stays on the run's provider
and is refused otherwise.

**Done when:** the provider fetches reference data, historical bars and a live stream for at least one
security per asset class it supports, with its own suite green.

---

## Phase 9 — Option strategy pricer and backtester

**Requested 2026-09-15.** A new asset class for the framework. **The data gate comes first:** cTrader lists
no vanilla options, so chains come from Bloomberg — already integrated — or from Interactive Brokers.
`Universe.Contract` already carries `Variant`, `Payoff`, `Strike`, `Maturity` and `Exercise`; the contract
model needs populating, not redesigning.

1. **The pricer.** Closed form where it exists (Black-Scholes for European equity-style, Black-76 on
   futures and forwards), lattices for early exercise (binomial or trinomial for American and Bermudan),
   an implied-volatility solver, the greeks, and a volatility surface built from observed chains. A
   multi-leg strategy is priced as the sum of its legs. Validate every model against a published reference
   value, not against itself.
2. **The backtester.** Very likely a **third engine**, a sibling of `RealtimeAPI` and `BacktestingAPI`. Its
   state is a chain and a surface evolving through time; its fills are per leg and per strike; and it must
   handle expiry, exercise and assignment. It should still reuse `Library/Book`, `Library/Statistic`
   and `Workspace`.

A new top-level package when it starts, likely `Library/Derivative` or `Library/Option`, named and added
to `ARCHITECTURE.md` at that point.

**Done when:** the pricer reproduces reference values for European and American vanillas and their greeks,
and a multi-leg strategy backtests across at least one expiry cycle with exercise handled.

---

## Phase 10 — Free-threaded Python

**Requested 2026-09-26:** investigate whether the framework can move to a free-threaded (no-GIL) CPython.
The motivation is measured here: every row-wise path stalls near 1.3 M rows a second on the GIL, the tape
decode and the bar build use threads only where numpy releases it, a CPU-bound Python thread starved a
concurrent log writer 253×, and Optimization and Learning pay for processes — spawn, imports, shared memory —
to get parallelism at all. Try it in a Python 3.14 free-threading environment built
beside `Quant`.

Answer, with measurements: which dependencies ship free-threaded wheels (numpy, polars, torch, psycopg,
Twisted, Dash …); how much single-thread speed the free-threaded build costs on the engine's hot path;
whether the tape decode, the bar build and the engine scale with threads once the GIL is gone; and whether
Optimization and Learning could run their candidates and seeds on threads instead of processes.

**Done when:** a written verdict with those measurements, and a migration plan or a stated reason not to.

---

## Phase 11 — Remaining

Small items with no phase of their own, each taken on its own.

### 11.1 Test coverage gaps

`Statistic` 1 file for 1889 lines; `Scheduler` 1 for 1700; `Model` 2 for 1654; `Web` 3 for 3449; `Auth` 1
for 460; `Indicator` 4 files for 43 modules.

**A race in `Tests/Scheduler/test_Access.py::test_a_runner_whose_run_was_closed_elsewhere_stands_down`** — it
failed under a full-suite load on 2026-09-28 and twice more by 2026-10-05, and passed alone every time: the test
closes the run as soon as the child has written its marker, and under load the executor's own `Initializing` write
can land after that close. Wait for the runner's first write, not the marker.

### 11.2 Blocked

- **Huge pages for Postgres — yours.** They need the Windows privilege *Lock pages in memory* for
  `NT AUTHORITY\NetworkService` (`secpol.msc` → Local Policies → User Rights Assignment), then a restart
  of `postgresql-x64-18`; `huge_pages = try` picks them up, and 16 GB of `shared_buffers` is worth
  measuring again (8 GB today: 16 GB gained nothing without them, the whole tape being 7 GB).
- **`Script/Install.py` and `Script/Task.py` both define `provision()`** — different modules, different
  jobs, no collision today. Rename one if it ever confuses.

### 11.3 Move the `Data` tier under OneDrive

The delivered thesis models (`Archive/Campaign DDPG 2026-09.zip`, 39 MB) exist **only** in `<Data>` on one
machine's local AppData. Verified safe from pruning, but not pruned is not backed up.

| tier | files | size | pruned by | verdict |
|---|---|---|---|---|
| `Temp` | 1 122 | 1.21 GB | retention, by age | **no** — sync locks make deletion unreliable |
| `Data` | 431 | 2.01 GB | never | **yes** — write-once, the only copy of every saved run and model |
| `Cache` | 0 | 0 | retention, by last use | **no** — Files On-Demand can dehydrate a cached file to a placeholder |

Measured 2026-10-04, after the campaign data (129 GB) and the old model stores were deleted.

**Resolve first:** does anything assume `Data` and `Temp` share a volume? Save and Release move a run
folder between tiers as a rename; across volumes that becomes copy-and-delete — slower, and no longer
atomic. Also open: whether `inspect_root()` stays derived with only `Data` redirected.

### 11.4 Exercise the authorization-code sign-in once

`Script/Setup/Spotware.py` signs a cTrader ID in through the browser, and has never run
end to end — the playground's tokens made it unnecessary, and the refresh grant has kept the token alive
since. It is the only way back if the refresh chain ever breaks. With the https redirect it runs in paste
mode; a `/openapi/callback` page on the web app would make it one click.

### 11.5 Replace the WSGI bridge before Starlette drops it

Found 2026-09-26, the suite's one third-party warning: Starlette deprecated `starlette.middleware.wsgi`,
which `fastapi.middleware.wsgi` re-exports and both `App/V1/App.py` and `App/V2/App.py` mount the Dash
server through. Nothing is pinned, so the release that removes it fails every web import — the updater's
suite catches it on the candidate and keeps the live environment, but every upgrade after it is blocked
until the bridge moves to `a2wsgi`, the named replacement.

**In progress, 2026-10-04:** `a2wsgi` is declared in `Quant.yml`, and `Environment.Update` — disabled for the campaign
since 2026-09-29 — is enabled again, so the next run builds and validates `Quant.next` with it. Once a logon has
applied it, the two `App.py` imports switch to `from a2wsgi import WSGIMiddleware`; switching earlier breaks every web
import on the live environment.

### 11.6 Data workflow follow-ups

Each needs a date or an event that has not come yet.

- **The calendar's Sunday evening.** A Monday week reads both Forex Factory pages it spans since
  2026-09-28; confirm on the first Sunday evening after (2026-10-04) that the NZD, AUD and JPY actuals land
  within a minute or two of release.
- **`SwapTime` at the clock changes** (2026-10-25 Europe, 2026-11-01 US). The engine reads Spotware's 1259 as
  minutes after 00:00 UTC, fixed all year — the winter positions of the `Test` goldens proved cTrader rolls at
  20:59 UTC in winter as in summer (2026-09-29). Confirm the row does not move at either change; if it does,
  the Universe service records a dated row and `ContractAPI.rolls` follows it.
- **A 24/7 security and the repeated hour.** `TapeAPI.bars` buckets on New York time, so the hour New York
  repeats when its clocks go back is one bucket and an H1 bar there holds two hours; the first weekend-trading
  security tracked (a crypto pair, an index CFD) must choose between one long bar and two bars sharing a label.
- **The mirror after a week offline.** With the PC off for a week and demo trades placed meanwhile, the next
  logon backfills the tape first and then the mirror with correct derived fields. Verified over a nine-hour
  outage (the crash of 2026-09-28 05:17 UTC): the tape resumed, and every derived trade equals the tick truth.
- **`task run` on a service prints "dispatched" and does nothing.** `ManagerAPI.run_task` returns `None` for
  `Kind.Service` and `Scheduler.Main` prints "dispatched" for any `None`; refuse a service by name, and give the CLI a
  way to restart one (stop it so the daemon respawns it).

### 11.7 Categories in `--ticker` (2026-10-15)

`--ticker` takes tickers only. Give it the syntax of `MarketManagement`: a category (`Forex(Major)`), a primary
category (`Forex`), `-Term` to exclude, in declaration order without duplicates, only tracked securities. The resolved
list goes into `Input/Parameters.yml` as today, so a replay never picks up a security tracked later.

### 11.8 What the cBot's `Timeframe (Text)` and `Timeframe (Picker)` mean

A lane per symbol and timeframe, or markets the strategy names. Until it is decided, the cBot refuses any timeframe but
the chart's (placed 2026-10-13).

### 11.9 Markets on securities of their own

`Index: [US500, D1]` in `MarketManagement`: context every lane reads and none trades. Today a market naming its own
securities is refused by name. Offline it needs its own tape on the run's clock; live, the cBot subscribes to a symbol
no lane trades.

### 11.10 Several accounts offline — future work (decided 2026-10-15)

Live already runs several accounts at once: one cTrader instance per account, nothing shared on the Python side
(four demo accounts together on 2026-10-09, each run's orders only on its own account, the twins opening all 140
closed positions as the broker did). Offline, several accounts trading independently are several runs over one window,
sharing the tape through `ShareAPI`, plus one combined report in a common currency. One strategy allocating across
accounts needs several books in one engine, the lanes' mechanism one level up. **Done when** an offline run over two
accounts equals the two single-account runs trade for trade, with a combined report.

### 11.11 This machine as the host

Decided 2026-10-21: this machine hosts everything for good — the web app, the database, research and live trading.
Its own reliability is part of live trading.

- **Power:** set to start again by itself when power returns, and a UPS that rides out short cuts and shuts Windows
  down cleanly on long ones.
- **Starting without a hand:** automatic logon (the Scheduler starts at logon); no sleep and no hibernation.
- **Windows Update:** restarts only in a set window outside market hours, announced to `Operations`.
- **Internet:** the stops on the broker protect during a cut; a second line (a mobile router) shortens it.
- **Backups:** the database copied off this disk every day. The tape can be refilled; deployments, snapshots, actions
  and the Book mirror cannot.
- **OneDrive:** a pinned deployment runs from its own copy of the code (1.2), so editing or syncing the repository never
  touches a running strategy.
- **Done when:** pulling the plug with a deployment running brings everything back, recovered, with no hand on the
  keyboard.

---

## Done

A finished phase keeps one row here; its details are gone from this file. "Was" is its number before 2026-10-21.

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

- **The stored tick tape is sampled by era — measured 2026-09-18 on `Market.TickReload`.** The minimum
  spacing between consecutive ticks, identical on all seven pairs:

  | Period | Minimum spacing | Ticks a month (EURUSD) |
  |---|---|---|
  | 2014-01 → 2016-02 | none — 1 ms gaps occur | ~60 000 |
  | 2016-03 → 2017-06 | **150 ms** | ~1.8 M |
  | 2017-07 → 2017-08 | none — 1 ms gaps occur | ~2.1 M |
  | 2017-09 → 2024-08 | **150 ms** | ~1.75 M |
  | 2024-09 → today | **300 ms** | ~1.35 M |

  One busy day (USDJPY, 192 258 ticks) has its 1st percentile gap at 150 ms and not one pair of ticks
  closer. Half the ticks change one side only; none repeats both sides; `Volume` is 1.0 on every tick; and
  every row reads `UpdatedBy = 'Autosave'`. The eras change on the same dates for every pair, which points
  at how cTrader's own tick store holds history — the store its backtester replays — rather than at the
  download. Confirmed 2026-09-24: the Open API serves exactly these sampled ticks. It is the reason for rule 5.
- **Performance.** Warm NNFX H1 year about 1.5 s; D1 ten years about 3.2 s; H1 ten years about 25 s.
  Learning frozen-tape replay about 3.12x a pass. **No cold path since the UTC tape (2026-09-25):** run 5 (EURUSD D1, eleven
  years) 17 s at `Auto` and 12 s at `Tick` against 568 s cold before; EURUSD's 221 M ticks read and built
  into D1 bars in 7.6 s, H1 and M1 intrabar bars in 4.4 s; a dense day 10 ms.
- **Dead ends, do not retry.** A numpy ring buffer for `SeriesAPI`; mypyc and Cython; a drain thread for
  the console and file sinks (a CPU-bound Python thread starves a concurrent writer 253 times over).
- **Logging cost.** Suppressed record 128 ns, emitted 1188 ns, timestamp 234 ns — down from 271, 4961 and
  1990.
- **The warmup window is read per run; the tape is not.** `BacktestingAPI._tape_` memoises the execution
  tape, its bars and conversions on a window-free key, and each window reads only its own warmup
  (`TapeAPI.before`, 0.2-1 s), so six windows read the tape once.
  `OptimizationAPI._ordered_` keeps the cheap per-window rebuild consecutive — 192 EURUSD D1 candidates
  went 26.96 s to 19.09 s with identical scores.
- **Market data, audited 2026-08-25.** Seven majors — AUDUSD, EURUSD, GBPUSD, NZDUSD, USDCAD, USDCHF,
  USDJPY — carry D1, H1, M1 and MN1 from 2014-01 to 2026-08, about 78k H1 and 4.6M M1 each. EURJPY and
  US500 have `Security` rows but no data; 1000 defined, 7 populated. Security ids: EURUSD 1, USDJPY 6,
  GBPUSD 11, USDCHF 16, AUDUSD 21, USDCAD 26, NZDUSD 31.
- **2016-01-11 to 2016-01-25 is absent in all seven pairs, ticks and bars, and is not repairable** through
  the cBot — proven 2026-08-25 by a re-download that visited the month and wrote zero rows — nor through the
  Open API, whose tick endpoint returned nothing for it on 2026-09-24 (its trendbars do cover it). Do not
  spend another download on it.
- **Stored conversions are accurate across the whole history.** Implied cross rates track the real rate to
  within -0.001% to -0.009%, consistently bid-side, with zero static stretches. The cTrader "download
  historical data for additional symbols to convert profit/margin" option must stay **on** — with it off,
  the live cBot path freezes the cross-pair spot and the conversion goes stale.
- **Fee flags cannot reproduce broker terms — which is why every run pins `Contract.yml`.** `CommissionType.Amount` is
  a **flat** charge per trade, not per million, and `SwapType.Points` multiplies by `PointSize` where
  `Accurate` with `SwapMode.Pips` multiplies by `PipSize`, ten times apart on all seven majors.
- **Line endings are not mixed.** The working tree looks mixed, but `.gitattributes` carries
  `* text=auto eol=lf`, so the repository is uniform and the CRLF warnings on `git add` are checkout
  artifacts. `Sources/` builds warning-free in Debug and Release; the old `CA1416`/`CS0618` backlog is
  stale.
- **Postgres.** PostgreSQL 18 on Windows, service `postgresql-x64-18`, data directory
  `C:/Program Files/PostgreSQL/18/data`. `synchronous_commit = on` globally (never lose a committed
  trade). `shared_buffers` is deliberately 8 GB rather than the Linux 25% rule — on Windows large
  shared-memory segments are less effective and the OS file cache does the heavy lifting. For heavy
  connection scale use PgBouncer rather than raising `max_connections` further.

## Appendix B — Decided, do not re-litigate

| Decision | Rationale |
|---|---|
| Credentials are their own module, built on `Auth` | `Auth` authenticates people; the store decides what a person or a process acting for them may use. One-way dependency, like `Scheduler` on `Logging` |
| Credentials are stored in plain text, with `ViewRole`/`EditRole` thresholds | decided 2026-09-21. Database access already reads everything, so encryption and a master key buy nothing and cost a key to lose; the thresholds are a UI and bookkeeping control. Keeping secrets in the Windows Credential Manager instead would lose the page, the roles and the stamps |
| A run uses its task owner's credentials | permission to run is not permission to read. The starter is recorded as `Run.Auditor`, and a task's `EditRole` is a statement about who you trust with those credentials |
| The database logins stay in the drivers | the store lives in Postgres, so the Postgres login cannot come from it |
| `timestamptz`, with the server and every session pinned to `UTC`, converted at the driver | the column declares an absolute instant; the driver loads it back as naive UTC, so `ARCHITECTURE.md`'s one in-memory convention stands and every export stays byte-identical. Emitting aware datetimes framework-wide would touch every `utc_now()` caller, Polars dtype and CSV stamp for nothing the column type does not already give |
| The tick hypertable is partitioned on `UID` | keeps the primary key and the existing `UID`-range reads; one chunk per security-month |
| No shared provider base class until many providers pull genuinely different data | decided 2026-09-15; an attempt (a provider package, `ResultAPI`, `ServiceAPI._listen_`) was built and stripped because none of it had a production caller |
| A block-extremes index over the tape for long-bar segments | About 5 % of a warm D1 decade (0.73 s), 2026-09-28 | New machinery for a small share; a D1 bar holds about 70 000 ticks and the scan already reads only the sides the open positions need |
| `_row_to_bar_` built lazily | Eager today | The dataset is memoised across candidates, so an eager build is paid once per scope |
| `Auto` stays the default resolution and must equal `Tick` byte for byte | a lossless optimization; since 2026-09-25 equal by construction, the gate asking the tick filter's own question of the bar's extremes |
| DB-first for 5.0, no CSV interim | the backend must be touched anyway to capture equity and signals |
| Weights in the DB as bytea, with `materialize()` | self-contained and atomic with results; nets are kilobytes to megabytes |
| Reuse the Scheduler executor, plus a `Task.Arguments` column | `ExecutorAPI` and `Runner` already own spawn, heartbeat leases, PID tracking, tree-kill, retry, peak RSS, reaping and log capture. `Research.Run` **references** a `Scheduler.Run` rather than reimplementing it, exactly as `Scheduler.Run` references `Logging.Log` |
| `Library/Research` owns the domain | parameter snapshots, result series, headline metrics and `KeptAt` are research concepts the Scheduler must not learn |
| Retention as a nullable `KeptAt` on the Run row | null means eligible for the 30-day sweep, set means retained with its full series |
| `UpdatedAt` and `UpdatedBy` stay on every datapoint | part of the `DatapointAPI` contract; removing them would have to be a `Library/Database` capability |
| Conversions rebuilt from full tick streams, not H1 bars | accuracy over convenience — by cTrader's direct-pair rule at run time, validated against the cBot's stored columns on 2026-09-24 (`ARCHITECTURE.md`, "Currency conversion") |
| Market data comes from the Open API historical endpoint — bid and ask requested separately, merged on the millisecond, each side carried forward — fetched by one service | decided 2026-09-24: identical to the cBot's tape on thirteen windows, 2014-2025 (`ARCHITECTURE.md`, "Market data"). Live spots never enter the tape; they drive the live panel and the Open API transport |
| A tick is time, bid and ask, in UTC, keyed `security << 42 \| epoch_ms`, with its source named | no conversion columns (rebuilt at run time), no `Mid` (derivable); `Volume` null unless a provider reports sizes, the reader counting the sides that moved; no millisecond is shared in either source, so the key holds |
| Bars are labelled by their own open, in UTC, every timeframe on the 17:00 New York clock | the platform's convention, verified against its trendbars at the switch (2026-09-25); the old tape's one-bar-early London label went with it |
| The Spotware allowance is found by measurement, not by asking | decided 2026-09-24: spaced sends, per-connection limits and a stop at the first refusal on demo (`ARCHITECTURE.md`, "`Library/Spotware`") |
| `Library/Formulas` stays | the xlwings Excel UDF surface is to be renovated, not deleted |
| Paper-mapping docstrings stay | `Library/Model/Method/DDPG`, `SAC`, `TD3`, `Model/Core/Noise`, `Strategy/Model`, `Strategy/Hybrid/DDPG.py` including the reward-clipping comment in `Strategy/Model/Reward.py` |
| The search space lives in a sibling `Optimization.yml` | it cannot live in `Backtesting.yml`, whose list arity is **structural** — `RiskPercentage: [1.0]` unpacks with `self._risk_percentage_, = ...` |
| One leverage tier, the first, capped by the account's leverage | decided 2026-10-14: the accounts in use are 1:100 and 1:30 and the strategies stay well inside a symbol's first tier; volumes beyond its first boundary are not modelled |
| The stop-out mode is the run's choice (`Fair` by default, `Smart`, `Loss`, `All`) | decided 2026-10-14: the Open API does not say which rule an account has and brokers differ, so every rule is modelled and the run names one; a broker's own rule becomes its default once known (1.7) |
| The `Test` goldens 1-10 and 16 stay beside the matrix | decided 2026-10-14: the matrix does not replace a year of `Test` per asset class |
| Several accounts offline is future work | decided 2026-10-15: live already runs several accounts at once; offline it waits for a strategy that allocates across accounts (11.10) |
| The portfolio strategy approves or rejects; a rejected action is never sent | decided 2026-10-20: plain words for what the review does; the lane is not told and proposes again |
| `Limits` checks every proposal that adds risk or margin | decided 2026-10-20: an open, a larger volume and a wider or removed stop count what they add; a stop beyond its entry risks nothing |
| `Rotation` passes the lanes' protective actions | decided 2026-10-20: it drops their opens and larger volumes and passes closes, smaller volumes and stop and target changes, as a portfolio construction model leaves risk management to the lanes |
| A position belongs to its security's lane, whoever opened it | decided 2026-10-20: a netted account has one position per security, so no other owner works on both account types |
| Engine arguments keep their short names | decided 2026-10-20: only `--account-margin-mode`, `--account-stop-out-level` and `--gradient-frequency` were renamed, `Auto` left the three cost types (it was `Accurate`), and `--help` lists identity, period, resolution, inputs, account, costs, walk-forward, scoring, learning, resources, output and logging, in that order |
| No `Win` stop-out mode | decided 2026-10-20: closing a winner frees no more margin than closing a loser of the same size, and it leaves the account holding the positions that drain it; no broker does it |
| Each cost can be switched off with `Off` | decided 2026-10-20: `--spread-type Off` fills both sides at the bid, `--commission-type Off` and `--swap-type Off` charge nothing |
| Spread `Markup` and swap `Lots` | decided 2026-10-20: a standard account quotes the raw spread plus a markup, and brokers quote swap money per lot; slippage waits for a measurement (2.3) |
| This machine hosts everything, for good | decided 2026-10-21: the web app, the database, research and live trading; nothing assumes a rented server, so the machine's own reliability is part of live trading (11.11) |
| Live accounts are in scope | decided 2026-10-21: every phase is built for live accounts; development and tests run on demo, and a live account runs only from a task an `Administrator` owns and only Administrators may run and edit |
| The cTrader command line trades first, the Open API reads from the start | decided 2026-10-21: the command line is built and validated by the goldens; the Open API gives recovery the broker's own state and trades once it matches the command line event for event; a deployment never switches between them by itself (1.6) |
| Notifications are their own module, by e-mail and Telegram | decided 2026-10-21: the web app stays the control center, for moderators and administrators only; a notification is an explicit call written to a table and sent by a service, never a log handler, so the logger keeps its speed |
| A deployment is a Scheduler task; recovery is its own module | decided 2026-10-23: the Scheduler already starts, stops, restarts, logs and guards tasks, so a deployment is a service task whose arguments are its settings; what the Scheduler lacked — alerts on run statuses, a `Halted` status, stopping a service turned off — was added to it generically; the snapshot, the broker comparison and the broker reader are `Library/Recovery` |
| Notifications are generic | decided 2026-10-23: audiences are names, not an enumeration, and the Scheduler's alerts reach any workflow, task or every task, so nothing in the module knows about trading |
| Recovery never adds protection | decided 2026-10-21: recovery restores the lost state and replays what was missed, never adding or removing a step; a strategy that opens without a stop accepts that a failure leaves the position uncovered |
| Each broker traded has its own tape | decided 2026-10-21: Spotware for research, IC Markets EU for family and friends, FTMO for funded accounts; research and trading at a broker use its own prices and terms (`Accurate`), and `Markup` is only for a broker without a tape (1.7) |

## Appendix C — Renumbering, 2026-10-21

The open phases were numbered in the order they will be done, Phases 16 and 17 merged into Phase 1, the hard pass
added as Phase 3, and finished items deleted. A plan number written earlier — in a dated section of
`ARCHITECTURE.md` or `Tests/Golden/RESIDUALS.md`, or in git history — is the plan's on that date; this table resolves
the last scheme, and `git log -p PLAN.md` the ones before it.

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