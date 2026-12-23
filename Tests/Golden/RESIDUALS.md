# Golden runs — the record

Each section is dated, and a plan number in it is the plan's on that date (`PLAN.md`, Appendix C).

> **Two halves, two engines. `Online/` and `Offline/` hold different things.**
>
> **`Online/`** is `Simulation` — `RealtimeAPI`, the Connector cBot launched from cTrader's Backtesting
> tab with Python mirroring cTrader's stream. `Realtime.py:277-302` unpacks `gross_pnl`,
> `commission_pnl`, `swap_pnl` and `net_pnl` **from the wire**, so those figures are cTrader's own and
> agreement on them is largely tautological. It gates the wire decode, the portfolio bookkeeping, the
> trade-to-deal aggregation and `Library/Statistic` — and it found three real defects in exactly those
> places.
>
> **`Offline/`** is `Backtesting` — `BacktestingAPI`, which reads its own tick tape from Postgres and
> computes its own fills, spread, commission, swap and sizing. This is the engine under test, the
> one `Optimization` and `Learning` run on, and the only half whose agreement with cTrader means
> anything. Run 2026-09-11 with the contract terms then frozen in `Contract.json`, verified unchanged
> since the online half; since 2026-09-17 each folder carries those terms as its own `Contract.yml`,
> which the gate pins.
>
> Compare `Offline/` against cTrader for accuracy. Compare either against itself across a change for
> regression.
>
> **`Online/*/Net.csv` predates the 2026-09-11 `generate_net_report` fix** and still carries the four
> defects recorded below — aggregation disabled, holding time collapsed, the wrong drawdown denominator.
> Regenerating it needs a cTrader session, and `Net.csv` is outside the gate, so the files stand as the
> evidence that found the defects rather than as corrected output. `Offline/*/Net.csv` is post-fix, and was regenerated on 2026-09-17 for the redefinition of "Net Return (%)" as Σ NetPnL / opening balance (13 return and ratio rows changed; the four byte-gated exports replayed identically), and again the same day when every equity row moved onto per-column curves (Buy and Sell equity drawdown, volatility and ratios; the per-bar ratios and `Risk-free Rate (%)` rows added, 90 rows in all). No number below depends on those rows.

# The `Test` goldens — the cTrader session, 2026-09-29

The five folders under `Online/` and `Offline/` are now the `Test` strategy's; the `Trend` goldens
retired with this session and everything after this section records them (git history keeps their files). Each
`Online/Golden N` is the cTrader backtest as run (its `Run.json`, the parameters and contract terms it recorded, its
exports); each `Offline/Golden N` is `BacktestingAPI` on the same parameters and terms, and is what the gate replays.

| # | Symbol | TF | Window (cTrader From → To) | Account | Balance |
|---|---|---|---|---|---|
| 1 | EURUSD | H1 | 01/01/2023 → 01/01/2024 | EUR | 10 000 |
| 2 | EURUSD | H1 | 01/01/2023 → 01/01/2024 | USD | 10 000 |
| 3 | GBPJPY | H1 | 01/01/2023 → 01/01/2024 | CHF | 10 000 |
| 4 | AUDUSD | D1 | 01/01/2015 → 01/01/2026 | EUR | 10 000 |
| 5 | US500 | H1 | 01/01/2023 → 01/01/2024 | EUR | 10 000 |

**"To" is always the first day of the next period** (01/01/2024 for 2023, 01/03/2024 for January-February), never
the period's last day; decided 2026-10-07 for every cTrader run. cTrader's To is inclusive, so a window that reaches
1 January also runs into the market's reopen that evening, which closes the last bar of the year and values the open
position there; a symbol that trades on 1 January (crypto) trades through it. The re-run of 2026-10-07 used 31/12/2023
and 31/12/2025 by mistake: every trade, order and deal stayed identical, but the open position and the net report
moved, because the window ended a session earlier. Golden 5 was recorded to 31/12/2023 and is identical to
01/01/2024, since US500 does not reopen on 1 January.

**How they were run, to run them again.** cTrader's Backtesting tab · the Connector cBot · strategy `Test` ·
leverage 1:100 · accurate commission on · swap on · "download historical data for additional symbols" on · the
description `Golden N`, which names the run folder. The live runs: Automate · EURUSD m1 · 30-40 minutes each,
market open, on the EUR netted and the EUR hedged demo account, with the override
`Overrides/Spotware(cTrader)/Forex(Major)/EURUSD/M1/Realtime.yml` (volume 10 000, wider stops and targets, SMA 5).
Rebuild both Connectors with cTrader's Build first whenever `Enum.cs` changes. Afterwards: re-run each CLI twin
with the run's own `Input/Parameters.yml` and `Input/Contract.yml`, and replay each live account's mirrored fills
through `ReplayAPI.book` against the broker's closing deals.

**The protocol has two rules the Trend runs never needed.** The offline twin starts on the cBot's first bar and
stops at its last bar's close (`Phase Warmup: First Bar` and `Phase Execution: Last Bar` in the online `Run.log`):
the cBot activates on its first *full* bar, one bar after the window's first, and ATR is a Wilder mean seeded
from the first bar loaded, so a one-bar offset left about 23 % of the seed gap at the first trade and moved the
first volumes (47 000 against 48 000 on run 1). Aligned, the first twelve entries of run 1 equal cTrader's stop
distance and volume exactly. And cTrader's "To" is inclusive: its last bar is the window's last day.

**The data are equal.** Every bar the cBot sent over the wire equals the tape's on every bar of all five runs,
eleven years of AUDUSD D1 included (open, high, low and close to half a point). The account currencies were
confirmed from each run's own report.

**Result, on the engine as it stands** (positions matched on open time and side; net P&L in the account currency):

| # | Positions | Same close | Trades identical (open, close, side, volume) | cTrader net | Offline net | Δ |
|---|---|---|---|---|---|---|
| 1 | 908 / 908 | 846 | 925 / 1 201 | −3 543.65 | −3 558.12 | −14.48 |
| 2 | 908 / 908 | 845 | 885 / 1 201 | −3 483.67 | −3 567.31 | −83.64 |
| 3 | 953 / 953 | 949 | 1 192 / 1 226 | −6 289.88 | −6 309.67 | −19.80 |
| 4 | 476 / 476 | 467 | 609 / 620 | −3 815.19 | −3 814.24 | +0.95 |
| 5 | 494 / 494 | 483 | 303 / 643 | −2 548.86 | −5 099.42 | −2 550.56, the minimum commission (finding 3) |

The engine rounds commission half up per deal like the live broker (decided 2026-09-29, Live 2 below), where the
backtester truncates: that moved run 1's commission from −19.48 to −29.80 against cTrader and is by design. Before
the change the net gaps were −5.26, −66.46, −12.10, −1.05.

Every position opens at the same time on the same side in both engines. Net is closed trades only.

**Findings.**
1. **Closes take the oldest fills first (fixed 2026-09-29).** cTrader books each closing deal against the lots
   that opened the position in time order — one trade per closing deal, its entry price the volume-weighted price
   of the lots it consumed and its entry time the first of them — while the position's own entry price stays the
   average of every fill (break-even after a scale-out moved the stop to 1.0567 on run 1, the average of three
   lots, not 1.056715, the remaining two). The engine had booked every close at the position's average: position
   totals were equal, the split between trades was not (run 4's position 64: 7 000 at 0.76003 then 6 000 at
   0.757805 in cTrader, both legs at 0.759 before the fix). Identical trades rose on every run (run 1 895 → 920,
   run 3 1 173 → 1 198). The live broker books the same way (Live 1 below).
2. **The average entry is exact (fixed 2026-09-29).** The engine rounded a position's average to five digits
   after every increase; the broker keeps it exact (Live 1: 1.137063 for 10 M at 1.13706 and 5 M at 1.13707, 50 USD
   on one deal). The deal is booked on it; the entry the position reports is rounded half up (2026-10-11, at the end).
3. **US500's minimum commission — cTrader's backtester omits it, the live server charges it; the engine keeps
   it.** The backtester charged 0.72 EUR per contract round trip (0.01 % of value, two sides, no floor); a
   one-contract round trip on the live demo server cost 7.04 EUR, 2 × 4 USD. Spotware's own forum answers say
   backtesting takes only a commission per million and, at the time, no percentage commission at all; nothing
   documents a minimum in backtesting. Without the minimum the offline twin lands 31.44 from cTrader's net and
   630 of 643 trades are identical; with it, the committed golden, −5 093.07.
4. **A strict stop trigger is not cTrader's rule.** Half the stops cTrader fired a tick later than we did fit
   "strictly beyond the level", but firing only then moved every run away from cTrader (run 3's equal closes
   947 → 835). `≤`/`≥` stays.
5. **Bounded: trigger-boundary exits.** 2-7 % of closes differ by a tick or a trailing step: cTrader's trigger level
   sits a few millionths below ours where both are known exactly (run 1, 2023-01-03 08:31:53.256: ask 1.05582,
   our trailing trigger 1.055822, cTrader moved at 08:31:54.139), and once a trailing path differs the position's
   later P&L and every later volume follow. Investigated on 2026-09-29 and closed as not fixable from the exports:
   every one of cTrader's 3 070 exit fills equals the tape's price at its millisecond, the cBot checks every tick
   with the same `≤`/`≥`, the stop distances agree to the tenth of a pip cTrader prints, and neither a strict
   trigger (run 3's equal closes 947 → 835) nor an unrounded opening stop (run 1's 846 → 813) comes closer — the
   level cTrader held lies in a band of a few millionths that no rounding rule produces.
6. **By design: commission follows the broker, not cTrader's backtester.** Before the broker rounding, cTrader's commission was a cent under ours where the exact value lands on a cent. 48 000 units: 4.32
   exact, cTrader 4.30; 46 000: 4.14 against 4.12; but 43 000 (1.935 a side) truncates to 3.86 in both. No
   candidate rule — the base route, the documented USD route on either side of the spread — matches more than
   half the single-leg positions; about −21 EUR of 3 912 on run 1.
7. **Swap is charged at 20:59 UTC all year, each night rounded half up (fixed 2026-09-29).** `SwapTime` 1259 is
   minutes after 00:00 UTC (the Open API's definition), not 16:59 New York: in winter the engine rolled an hour late,
   which positions closed at 21:00 UTC showed on every run (run 1, 2023-11-16 18:00 → 21:00:00.173: cTrader −7.21,
   ours 0). Each night's charge is rounded half up to the cent. Positions whose swap equals cTrader's to the cent,
   before → after: run 1 86/103 → 92/99, run 2 79/87 → 82/83, run 3 129/151 → 135/145, run 4 348/441 → 400/441,
   run 5 without the minimum 102/121 → 114/121. **What remains is cTrader's partial-close split**: the closed part
   books the remaining fraction of the swap and the remainder keeps it too (run 4, a 7 000 position closing 4 000:
   3/7 of the accrued swap on the close where 4/7 was accrued), so cTrader's trades do not sum to the swap it
   charged; the engine keeps the pro-rata split, as it keeps the minimum commission (finding 3).

**Speed** (cTrader: the time Python was attached to its backtest, a lower bound on cTrader's own; offline: a new
process, the database read included):

| # | cTrader | Offline | Faster | Trading loop only |
|---|---|---|---|---|
| 1 | 41 s | 6.1 s | 6.7× | 39.9 → 1.2 s (33×) |
| 2 | 40 s | 6.0 s | 6.7× | 38.9 → 1.1 s (34×) |
| 3 | 2 min 50 s | 9.0 s | 19× | 167 → 1.2 s (140×) |
| 4 | 11 min 43 s | 20.3 s | 35× | 701 → 1.0 s (730×) |
| 5 | 46 s | 5.0 s | 9× | 44.7 → 0.7 s (68×) |

**The live check — Live 1, the EUR netted demo account, 2026-09-28.** Fifteen closing deals before the cBot
stopped, every one reproduced to the cent from the broker's own fills: an exact volume-weighted average for
increases, a reduce closing at that average, gross converted at 1 / ask at the close. The run stopped on a
refused amendment (`InvalidRequest`): M1 at night gave a 0.27-pip ATR, so risk sizing hit the 10 M maximum with
stops inside the spread that the broker dropped, a scale-out filled at or above entry so break-even was skipped
and the armed target fired three more partial closes, and the second break-even repeated the first. Fixed: the
live override trades 10 000 units with 4 × ATR stops, and the scale-out target is disarmed with the partial close
(`NNFXStrategyAPI`, byte-neutral on every offline golden).

**Live 2, the EUR hedged demo account, 2026-09-29.** 41 minutes on both fixes, ten entries, no error and no refused
amendment: **12 of 12 closing deals equal the oldest-first replay of the broker's fills in volume, entry price and
gross to the cent**, through eight increases, six partial closes, four take-profit changes, fourteen stop moves,
a take profit and a stop loss. Two findings: the live server **rounds each deal's commission half up** (5 000 units:
0.225 → 0.23, the opening fee split 0.23 + 0.22 across two partial closes; a 20 000 position opened in three fills
paid 1.81, not 1.80) where the backtester truncates — the engine follows the broker since the same day; and the mirror stamps a closing deal with its position's open time,
not its lot's (the prices are the lots'). **Not exercised:** two positions open at once — on M1 with SMA 5 the bar
after every fourth entry brought a reversal that closed the hedge scenario's primary before its first step; Live 1
exercised the same-side add and the opposite reduce on the netted account, and every backtest exercised both.

**DDPG was re-baselined** for findings 1 and 2: it increases and partly closes positions constantly and its
observation reads the realised P&L, so its path moved (net 3 600.07 → 3 950.62). It is a self-consistency golden.

---

The five `Trend` runs defined in `PLAN.md` §0.1, their artifacts, and the measured residual against cTrader.
This file exists so the runs never have to be repeated. Each folder holds `Run.json`,
`Parameters.yml` and the five exports; `trades`, `positions`, `orders` and `deals` are the gated
files, `Net.csv` is excluded from the gate by design.

Engine determinism is established: run 1 was executed twice on 2026-09-10 (19:03 and 19:10) and
reproduced to the cent on every aggregate.

## Protocol

Connector cBot inside cTrader's own Backtesting tab, strategy `Trend`, both Spotware demo accounts in
**Hedging** mode. Leverage 30, accurate commission, swap left on, and cTrader's "download historical
data for additional symbols to convert profit/margin" enabled. `--resolution` unset so auto-resolution
runs. The cBot's `Description` parameter carries the label into `Run.json`.

| # | Symbol | Timeframe | From | To | Account | Balance | Label |
|---|---|---|---|---|---|---|---|
| 1 | EURUSD | h1 | 2023-01-01 | 2024-01-01 | EUR | 10 000 | `Golden 1` |
| 2 | USDJPY | h1 | 2023-01-01 | 2024-01-01 | EUR | 10 000 | `Golden 2` |
| 3 | EURUSD | h1 | 2023-01-01 | 2024-01-01 | USD | 10 000 | `Golden 3` |
| 4 | USDJPY | h1 | 2023-01-01 | 2024-01-01 | EUR | 1 000 000 | `Golden 4` |
| 5 | EURUSD | Daily | 2015-01-01 | 2026-01-01 | EUR | 10 000 | `Golden 5` |

**Counting convention.** cTrader closes any position still open at the stop date and counts it, so its
"Total trades" is our closed trades plus the open one. Run 1: 1024 rows in `Trades.csv` plus 1 row in
`Positions.csv` equals the 1025 both sides report. `Net.csv` already reconciles the two, which is why
its totals — not `Trades.csv` alone — are what compare against cTrader.

## Run 1 — EURUSD h1 2023, EUR 10 000

Folder `Golden 1`, executed 2026-09-10T19:10:07, run uid `f05cfd64`.

Trade logic agrees with cTrader **exactly**. Every count, streak and extreme is identical:

| Metric | Ours | cTrader | Δ |
|---|---|---|---|
| Total trades | 1025 | 1025 | — |
| Long / Short | 513 / 512 | 513 / 512 | — |
| Winning trades | 514 | 514 | — |
| Losing trades | 511 | 511 | — |
| Max consecutive winning | 8 | 8 | — |
| Max consecutive losing | 12 | 12 | — |
| Largest winning trade | 366.53 | 366.53 | — |
| Largest losing trade | -135.28 | -135.28 | — |
| Max equity drawdown | 32.51% | 32.52% | 0.01pp |

Identical trade counts, streaks and extremes mean entries, exits, ordering and sizing all agree. The
residual is confined to money:

| Component | Ours | cTrader | Δ | Δ as % |
|---|---|---|---|---|
| Gross | 341.42 | 365.53 | **+24.11** | 6.6% of gross |
| Commission | -2 814.63 | -2 815.90 | -1.27 | 0.045% |
| Swap | -466.03 | -466.56 | -0.53 | 0.11% |
| **Net** | **-2 939.24** | **-2 916.93** | **+22.31** | 0.22% of opening balance |

cTrader's gross is derived as `net - commission - swap`; it is not reported directly.

**Gross, +24.11 — this is the open position, not a per-trade residual.** Read on its own it looks like
0.0235 EUR a trade, or 0.008 pips, and it was first recorded here as exactly that. The directional
decomposition in run 3 disproves it: the long side reconciles to the cent, the whole gap is short-side,
and it equals the open Sell position's mark-to-market gap precisely. See "The residual is one position,
not a per-trade bias" below.

**Commission, -1.27.** Accounted for: cTrader closes the final open position and charges the closing
side, 28 000 units at 45 per million is 1.26. Our export carries only that position's opening
commission. The agreement is therefore to about a cent over 31.4 M units of volume.

The naive figure — 31.409 M × 45 × 2 sides — is 2 826.81, and **both** engines come in below it
(2 814.63 and 2 815.90). cTrader quantises commission to the cent exactly as `truncate(x, 2)` at
`Backtesting.py:599` does. The `truncate` call is faithful, not a defect. It is worth re-checking on
run 2, where minimum-volume trades make the quantisation proportionally largest.

**Swap, -0.53.** Same cause as commission: cTrader carries the final position further.

## Defects found, both in `Net.csv`

`Net.csv` is outside the golden gate, so neither of these would ever be caught by it.

**1. `Max Balance Drawdown (%)` is wrong — 44.24% against cTrader's 31.64%**, and exceeds its own
equity drawdown (32.51%), which is impossible. **Root cause found, one line:**
`generate_net_report` sets `initial_balance = account.Balance`, which at report time is the *closing*
balance, not the opening one. `calculate_excursion` is correct — given the opening balance it returns
31.6415%, cTrader's figure exactly; given the closing balance it returns 44.2376%, which is what
`Net.csv` prints. Fixed 2026-09-11 (`PLAN.md` §2.6.1 before the 2026-09-18 renumbering).

**2. Holding time is wrong whenever a position is open at the stop date.** `Net.csv` reports avg 181.64
days for an H1 strategy inside one year where `Trades.csv` gives avg 4.85 hours.
`calculate_holding_times` is correct; the report path hands it a frame with **no `ExitTimestamp`
column**, so every exit fills with the run stop. Reconstructed exactly. Fixed 2026-09-11 (§2.6.3 before the renumbering).

**3. The Aggregated half of `Net.csv` silently degrades to a copy of Individual** whenever a position is
open — 85 of 85 rows identical in run 1, where the correct Aggregated trade count is 697 not 1025. The
concat takes the **intersection** of the trades and positions columns, `Position` is not declared on
`PositionAPI`, and `aggregate_items` returns its input unchanged without it. Fixed 2026-09-11 (§2.6 before the renumbering).

None of the three affects the gated files, so all are reporting defects rather than engine defects, and
the run 1 artifacts remain valid as a baseline.

## Run 2 — USDJPY h1 2023, EUR 10 000

Folder `Golden 2`, run uid `c9c939f3`. Window 2023-01-03 09:00:00 → 2023-12-29 09:15:08.

**All 709 trades sit at `VolumeMin` 1 000 — one distinct size, 100% at the floor.** Run 2 therefore
proves both engines clamp; it cannot validate raw sizing. `trades` equals `deals` at 709, so there are
no partial closes either and the scale-out path is untouched. Both facts are why run 4 exists.

| Metric | Ours | cTrader | Δ |
|---|---|---|---|
| Total trades | 710 | 710 | — |
| Long / Short | 355 / 355 | 355 / 355 | — |
| Winning trades | 313 | 312 | **1** |
| Losing trades | 397 | 398 | **1** |
| Max consecutive winning | 12 | 12 | — |
| Max consecutive losing | 13 | 13 | — |
| Largest winning trade | 4.19 | 4.19 | — |
| Largest losing trade | -4.83 | -4.83 | — |
| Average trade | -0.0855 | -0.08 | — |
| Profit factor | 0.8808 | 0.88 | — |
| Max balance drawdown | 0.83% | 0.82% | 0.01pp |
| Max equity drawdown | 0.83% | 0.84% | 0.01pp |

| Component | Ours | cTrader | Δ |
|---|---|---|---|
| Gross | 2.63 | 1.33 | **-1.30** |
| Commission | -56.76 | -56.79 | -0.03 |
| Swap | -6.58 | -6.88 | -0.30 |
| **Net** | **-60.71** | **-62.34** | **-1.63** |

**The gross residual changes sign.** Run 1 had cTrader higher by 24.11; here it is lower by 1.30. A
systematic error would keep its sign, so this is the sub-pip exit residual behaving as noise. Per
trade: 1.30 / 710 = 0.0018 EUR, and at 1 000 units a USDJPY pip is about 0.065 EUR, so **0.028 pips**
— larger than run 1's 0.008 pips, as expected on the 3-digit contract, and still well under a pip.

**The one-trade classification gap is the same residual.** No trade has a net of exactly zero, and our
smallest absolute net is -0.01. One trade sits inside the sub-pip band and lands on opposite sides of
zero in the two engines, moving it between the winning and losing counts. Not a logic difference.

**Commission settles the `truncate` question — it is faithful.** At 1 000 units a side is
`1000 × 45/1e6 = 0.045`, which `truncate(x, 2)` makes 0.04, an 11% reduction, and the naive figure for
the run would be 63.81. Ours is 56.76, which is exactly `709 × 2 × 0.04` plus the open position's
0.04 opening side. cTrader reports 56.79 against `710 × 2 × 0.04 = 56.80`. **cTrader quantises to the
cent identically.** `Backtesting.py:599` reproduces the platform and must not be changed.

**`Max Balance Drawdown (%)` is correct here.** 0.83% against cTrader's 0.82%, and correctly below the
equity drawdown. Run 1 had it at 44.24% against 31.64% and *above* its own equity drawdown. The
difference between the two runs is partial closes: run 1 has them (1024 trades over 696 deals), run 2
has none (709 over 709). **The balance-series defect is in how a partial close is recorded**, which is
a far narrower lead than run 1 alone gave.

## Run 3 — EURUSD h1 2023, USD 10 000

Folder `Golden 3`, run uid `29a2dc35`. The `account == quote` branch, which no golden had ever reached.

Same 1024 trades and the same window as run 1, so the trade logic is currency-independent as it should
be. Every count, streak and extreme matches cTrader, including the long/short split of the extremes
(largest win 381.12 long and 297.90 short; largest loss -115.82 long and -146.85 short).

| Component | Ours | cTrader | Δ |
|---|---|---|---|
| Gross | 300.73 | 326.38 | -25.65 |
| Commission | -3 003.98 | -3 005.32 | 1.34 |
| Swap | -493.92 | -494.48 | 0.56 |
| **Net** | **-3 197.17** | **-3 173.42** | **-23.75** |

**`account == quote` is correct.** The long side reconciles to the cent in USD — gross 333.06,
commission -1 499.18, swap -471.37, net -1 637.49, all exact. The conversion topology this run exists
to test passes.

## The residual is one position, not a per-trade bias

Decomposing all three runs by direction settles it. **The long side matches cTrader to the cent on
gross, commission, swap and net, in every run.** The entire discrepancy is short-side:

| Run | Long net (ours / cTrader) | Short net (ours / cTrader) | Short Δ |
|---|---|---|---|
| 1 | -1 525.35 / -1 525.34 | -1 413.89 / -1 391.59 | -22.30 |
| 2 | -11.25 / -11.25 | -49.46 / -51.09 | 1.63 |
| 3 | -1 637.49 / -1 637.49 | -1 559.68 / -1 535.92 | -23.76 |

The cause is the single position left open at the stop date, which is a **Sell** in all three runs, so
it lands entirely in the short column:

| Run | Open position | Our mark (gross) | cTrader implied | Δ | Short gross Δ |
|---|---|---|---|---|---|
| 1 | Sell 28 000 @ 1.10473 | 2.53 | 26.64 | 24.11 | 24.11 |
| 2 | Sell 1 000 @ 141.001 | 0.53 | -0.77 | -1.30 | -1.30 |
| 3 | Sell 27 000 @ 1.10473 | 2.70 | 28.35 | 25.65 | 25.65 |

The open position's discrepancy equals the short gross discrepancy **exactly**, in all three runs. So
every closed trade, long and short, agrees with cTrader to the cent, and the only thing that differs in
the entire comparison is how the still-open position is valued.

**Cause.** All three positions were entered 2023-12-29T16:00:00 while the backtest window runs to
2024-01-01. cTrader closes an open position at the final tick of the window; we mark it earlier. Run 1
implies cTrader marks about 9.5 pips further along than we do. The short commission Δ (1.27, 0.03,
1.34) and swap Δ (0.54, 0.30, 0.55) have the same cause — cTrader charges the position's closing side
and carries its swap to the end of the window.

**This supersedes the sub-pip reading recorded for runs 1 and 2.** Aggregate gross differences of
24.11 and 1.30 looked like a per-trade residual that changed sign; the directional decomposition shows
they are one position each. There is no measurable per-trade exit residual in these runs.

Item for Phase 2: value the position open at the stop date at the final tick of the window, and charge
its closing commission and full swap, so the two engines agree on the last mark as well.

## Balance drawdown, three runs in

| Run | Ours | cTrader | Partial closes? |
|---|---|---|---|
| 1 | 44.24% | 31.64% | yes — 1024 trades / 696 deals |
| 2 | 0.83% | 0.82% | no — 709 / 709 |
| 3 | 49.59% | 34.26% | yes — 1024 / 696 |

The defect appears only where partial closes exist, and where it appears the value also exceeds our own
equity drawdown, which is impossible. Equity drawdown matches cTrader in all three runs (32.51/32.52,
0.83/0.84, 35.18/35.18), so the equity series is right and the balance series is not. **The defect is
in how a partial close is written to the balance series.**

## Run 4 — USDJPY h1 2023, EUR 1 000 000

Folder `Golden 4`, run uid `dd8cd8e3`. The run that decides item 2.2.

**Run 4 does not decide item 2.2, and it corroborates the defect rather than clearing it.** In
`Simulation` the volume is computed by *our* sizer and sent to cTrader to execute, so agreement on
volumes is tautological exactly as it is for fees — cTrader executes what it is given. What run 4 does
show is the distribution: at a million the `VolumeMin` clamp stops binding and **68 distinct volumes
from 5 000 to 81 000 appear, only 4 of 1017 at the floor**, against run 2's single clamped size.

Those magnitudes are consistent with §5.2's diagnosis. At `RiskPercentage` 1.0 on a 1 000 000 balance,
a genuine 1% risk with a stop of roughly 50 pips on USDJPY implies volumes in the millions of units;
the sizer produced tens of thousands, two orders of magnitude smaller, which is the `1/price` factor
§5.2 predicts. **Item 5.2 still stands and still needs fixing.** Deciding it requires a
`BacktestingAPI` run where our sizer's output can be checked against intended risk directly, not a
`Simulation` run where cTrader merely executes our number.

| Metric | Ours | cTrader |
|---|---|---|
| Total trades | 1018 | 1018 |
| Long / Short | 514 / 504 | 514 / 504 |
| Max consecutive winning / losing | 12 / 14 | 12 / 14 |
| Largest winning trade | 162.46 | 162.46 |
| Largest losing trade | -104.66 | -104.66 |
| Profit factor | 0.7872 | 0.79 |

| Side | Component | Ours | cTrader | Δ |
|---|---|---|---|---|
| long | gross | -38.74 | -38.74 | — |
| long | commission | -986.72 | -986.72 | — |
| long | swap | -61.51 | -61.51 | — |
| long | **net** | **-1 086.97** | **-1 086.97** | **—** |
| short | gross | -1 099.98 | -1 129.52 | -29.54 |
| short | commission | -1 011.90 | -1 012.84 | 0.94 |
| short | swap | -179.52 | -186.29 | 6.77 |
| short | net | -2 291.39 | -2 328.65 | 37.26 |

The long side reconciles exactly for the fourth time. The open position is again a Sell — 23 000 @
141.001 — and our mark values its gross at 12.11 against cTrader's implied 41.65, a gap of **29.54 that
equals the short gross gap exactly**. The pattern from runs 1-3 holds without exception.

## Balance drawdown — the partial-close hypothesis was wrong

Run 4 has partial closes (1017 trades over 709 deals) and its balance drawdown is **correct**. The real
cause is the denominator, and it is now pinned:

| Run | Absolute DD | Initial | Peak balance | abs / peak | Ours % | cTrader |
|---|---|---|---|---|---|---|
| 1 | 3 267.67 | 10 000 | 10 327.15 | **31.64%** | 44.24% | 31.64% |
| 2 | 82.26 | 10 000 | 10 016.37 | **0.82%** | 0.83% | 0.82% |
| 3 | 3 544.35 | 10 000 | 10 345.82 | **34.26%** | 49.59% | 34.26% |
| 4 | 3 637.23 | 1 000 000 | 1 000 064.26 | **0.36%** | 0.36% | 0.36% |

**`absolute / peak balance` reproduces cTrader exactly in all four runs.** Our absolute figure is
therefore right and only the percentage is wrong — it divides by something else. The error scales with
the ratio of drawdown to balance, so it vanishes when the drawdown is small (runs 2 and 4, both under
1%) and reaches 40% relative error when the drawdown is large (runs 1 and 3, both over 30%). That is
why it looked like a partial-close effect: runs 1 and 3 happen to have both properties.

Equity drawdown matches cTrader in all four runs, so only the balance percentage is affected.

## Holding time — the function is correct, the reporting path is not

`calculate_holding_times` at `Portfolio/Statistic.py:348` computes `exit - entry` per row and, called
directly on run 1's `Trades.csv`, returns **max 3.67 days, avg 0.20 days, min 0** — which matches a
manual computation exactly and is right for an H1 strategy.

`Net.csv` for the same run reports **max 360.71, avg 181.64**. So the defect is in what reaches the
function in the report path, not in the function itself. The `fill_null(stop_dt)` branch on
`ExitTimestamp` is the obvious suspect, since filling every exit with the stop date would produce
durations of exactly this shape, but `Trades.csv` has zero nulls in that column, so the frame the
report passes is not the one exported. **The earlier note that holding time is "measured from a fixed
origin" was a guess and is withdrawn** — the mechanism is unconfirmed, the symptom is not.

## Run 5 — EURUSD Daily 2015-2026, EUR 10 000

Folder `Golden 5`, run uid `77dd4367`, executed labelled `Golden 4`. Window 2015-02-12 → 2025-12-17,
510 trades over 359 deals, volumes 1 000-14 000 across 14 distinct sizes.

**`Positions.csv` is empty — no position was open at the stop date.** That makes run 5 the control for
every hypothesis the other four runs raised, and it is an exact match on every figure:

| Component | Ours | cTrader | Δ |
|---|---|---|---|
| Gross | -546.35 | -546.35 | — |
| Commission | -235.12 | -235.12 | — |
| Swap | **-1 198.88** | **-1 198.87** | — |
| **Net** | **-1 980.35** | **-1 980.34** | **—** |
| Long net | -1 653.40 | -1 653.40 | — |
| Short net | -326.95 | -326.94 | — |

Counts and extremes match as in every other run: 510 trades, 258/252 long/short, 242/268 winning and
losing, streaks 6 and 10, largest win 123.66, largest loss -101.22, and the same long/short split of
each. Profit factor 0.7685 against 0.77.

### What run 5 proves

**The residual in runs 1-4 was entirely the open position.** Remove it and the two engines agree to the
cent on gross, commission, swap and net, long and short, over eleven years.

**The old accuracy floor is unverified, not disproven.** Swap is the dominant cost here — -1 198.88
against -235.12 of commission — and it matches to the cent over eleven years, as does gross across 510
trades. But both figures arrive over the wire from cTrader, so the match measures the bookkeeping that
carries them, not a fill or fee computation. The "sub-pip intrabar exit residual, ~0.5%/y swap
residual" note can only be tested against `BacktestingAPI`, which none of these runs exercise.

**Holding time is correct here** — 5.4848 days reported against 5.485 measured — which is what pinned
the defect below.

## The two `Net.csv` defects, both now diagnosed

**Holding time — confirmed mechanism.** `calculate_holding_times` is correct; the report path passes it
a frame with **no `ExitTimestamp` column** whenever an open position exists, so `exits` becomes the run
stop date for every row and holding time collapses to `stop - entry`. Proven by reconstruction on run 1:
dropping the column yields max 363.71 / avg 184.82 against the 2024-01-01 argument, and using the run's
real stop of 2023-12-29 gives **max 360.71, avg 181.64, min 0** — exactly what `Net.csv` reports,
including the zero minimum, which arises because the last entry is later than the stop and clips.
Run 5 has no open position and reports correctly. Runs 1-4 each have one and report wrongly.

**Balance drawdown — confirmed denominator.** `absolute / peak balance` reproduces cTrader on every run:

| Run | Absolute DD | Peak balance | abs / peak | Ours % | cTrader |
|---|---|---|---|---|---|
| 1 | 3 267.67 | 10 327.15 | 31.64% | 44.24% | 31.64% |
| 2 | 82.26 | 10 016.37 | 0.82% | 0.83% | 0.82% |
| 3 | 3 544.35 | 10 345.82 | 34.26% | 49.59% | 34.26% |
| 4 | 3 637.23 | 1 000 064.26 | 0.36% | 0.36% | 0.36% |
| 5 | — | — | — | 26.63% | 21.43% |

The absolute figure is right; only the percentage divides by the wrong quantity. Equity drawdown
matches everywhere (run 5: 21.84% against 21.92%).

## Contract terms are a hidden input — freeze them

`Universe.Contract` holds `SwapLong`/`SwapShort` as **current** broker values, and they drift. Worse,
`UpdatedBy` on the EURUSD and USDJPY rows reads **`Autosave`** with timestamps matching the start of
runs 4 and 5 — **every cBot run overwrites the row**, so the values a golden used are not recoverable
from the database afterwards.

This is not confined to the swap column. Sizing is `SizingMode: Risk` at `RiskPercentage: 1.0`, a
percentage of **balance**, and swap feeds balance. A changed swap rate therefore moves every volume and
every number downstream, not just `SwapPnL`. Runs 1 and 3 demonstrate the mechanism: identical trades
in different account currencies produced different volumes (59 against 61 distinct) purely because the
balance differed.

The terms in force were frozen in `Contract.json` until 2026-09-17, when each golden folder took its
own `Contract.yml` and the gate began replaying with `--contract`. A golden replayed against a drifted
`Universe.Contract` row without that pin will not reproduce.
---

# The offline half — `BacktestingAPI` against cTrader

Run 2026-09-11, five `Backtesting` runs on the same configurations, `--resolution` unset so
auto-resolution runs, fees left on `Auto` so they resolve to `Accurate` against the contract terms in
`Contract.json` (verified unchanged from the online half before running).

**This is the first measurement of the offline engine against cTrader that has ever been taken.**

| Run | Offline net | cTrader net | Δ | Δ as % of net |
|---|---|---|---|---|
| 1 EURUSD H1 EUR 10k | -2 815.54 | -2 916.93 | +101.39 | 3.5% |
| 2 USDJPY H1 EUR 10k | -58.40 | -62.34 | +3.94 | 6.3% |
| 3 EURUSD H1 **USD** 10k | -2 299.58 | -3 173.42 | **+873.84** | **27.5%** |
| 4 USDJPY H1 EUR 1M | -3 313.99 | -3 415.62 | +101.63 | 3.0% |
| 5 EURUSD D1 EUR 11y | **-1 981.27** | **-1 980.34** | **-0.93** | **0.05%** |

## Re-baselined 2026-09-15 — the engine was reading Float32 prices

**The table above was measured on corrupted inputs, and the `Offline/` exports now hold the corrected
run.** `DataframeAPI.frame` ended with `shrink_dtype()` on every column, which silently downcast
`Float64` to `Float32` and integers to `Int8`. Every database read goes through it, and the preload
tape cache stored its intra-bar frames that way (`intra_H1.parquet`, `intra_M1.parquet`: every tick
price and conversion `Float32`). Proven both ways: restoring the downcast reproduces the old exports
byte for byte, and removing it plus a cache format bump (`BacktestingAPI._CACHE_FORMAT_`, so stale
tapes are rebuilt instead of read) produces the new ones, which a warm rerun reproduces byte for byte.

A pip size of `1e-05` became `9.99999974737875e-06`, which is why `Points` read `151.000003814571` for a
151-point move. On USDJPY it went further: a price near 134.718 carries too few significant digits in
`Float32` to resolve a 0.001 tick, so intra-bar targets were compared against the wrong price and
exits moved — golden 4 now closes 1 017 trades, not 1 018.

| Run | Offline net (Float32) | Offline net (Float64) | cTrader net | Δ before | Δ now |
|---|---|---|---|---|---|
| 1 EURUSD H1 EUR 10k | -2 815.54 | -2 814.49 | -2 916.93 | 101.39 | 102.44 |
| 2 USDJPY H1 EUR 10k | -58.40 | **-62.10** | -62.34 | 3.94 | **0.24** |
| 3 EURUSD H1 **USD** 10k | -2 299.58 | -2 293.90 | -3 173.42 | 873.84 | 879.52 |
| 4 USDJPY H1 EUR 1M | -3 313.99 | **-3 402.28** | -3 415.62 | 101.63 | **13.34** |
| 5 EURUSD D1 EUR 11y | -1 981.27 | -1 981.27 | -1 980.34 | -0.93 | -0.93 |

**Both USDJPY runs moved toward cTrader, by 16× and 7.6×.** Runs 1 and 3 did not move materially:
their gaps are the open position, the descend gate and the account-currency conversion diagnosed
below, none of which a dtype touches. Run 5 is Daily and moves only in the fifth decimal
(-1 981.271972 → -1 981.272019). The Δ columns are offline minus cTrader, so run 5's is negative where
runs 1-4 are positive: it is the only run that lands below cTrader. The sections below were written
against the `Float32` runs; their mechanisms stand, but any tick count or exit count they quote belongs
to the old exports. The old exports are preserved in git at commit `578c9a5`.

`Offline/Golden 1-5/Run.json` still carries `StartedAt` 2026-09-11: the manifests and `Parameters.yml`
are from the original runs, while the five exports are from the 2026-09-15 rerun with identical
parameters.

**Run 5 is the result to read first.** Eleven years, 512 trades, swap the dominant cost, and the
offline engine lands **0.93 EUR** from cTrader — 0.009% of the opening balance. Its components:
gross -531.52 against -546.35, commission -235.98 against -235.12, swap **-1 213.78 against
-1 198.87**. The swap gap is 1.24% over eleven years, about **0.11% a year**, which is the first
honest measurement of the figure the old note put at ~0.5%/y.

## The divergence has one shape: entries agree, exits do not

Every first divergence, in all five runs, is on `ExitTimestamp` and `ExitPrice` with
`EntryTimestamp`, `Direction`, `Volume` and `EntryPrice` identical.

**Run 2 isolates it** because every volume is clamped at `VolumeMin`, so sizing cannot drift with
balance and the two paths stay aligned:

| | |
|---|---|
| Identical entry timestamps | **709 / 709** |
| Identical exit timestamps | **703 / 709** |
| Identical exit prices | **703 / 709** |
| Exit price gap | median **0.000 pips**, mean 0.078 |
| Trades off by more than 5 pips | **1** |

**99.2% of exits are exact.** Six differ, one badly, and that single trade carries essentially the
whole gross gap (5.96 against 2.10).

**The other runs are not like-for-like comparisons.** The divergence is path-dependent: one different
exit changes the balance, which changes the next volume, which changes every subsequent decision. Run 1
keeps only 473 of 1024 identical entry timestamps after diverging at trade 2. Only run 2 stays aligned,
and only because clamping makes sizing balance-independent.

## The failing case, diagnosed

Run 2, trade 236. Sell USDJPY entered 2023-05-10 14:00:00.217 at 134.397.

| | |
|---|---|
| cTrader exit | 14:35:11.798 at **134.724** |
| Offline exit | 18:40:09.578 at 134.178 |
| Difference | 4h05m late, 54.6 pips |

The hour 14:00-15:00 holds **9 337 ticks** with a maximum bid of **134.718**. A Sell exits at the ask,
and 134.718 plus the spread is 134.724 — exactly cTrader's exit. So cTrader stopped the position out at
the intrabar high, the offline engine did not, and it rode the position to a profit four hours later.

**The tick is in the tape.** This is not missing data. The stop comparison itself is correct —
`Backtesting.py:799` tests a Sell stop against the **ask**. The fault is upstream, in the
auto-resolution gate.

`_intrabar_source_` (`Backtesting.py:1007`) only walks a bar's interior when
`_should_descend_(bids, asks)` passes; otherwise the bar is **skipped whole** and none of its ticks are
examined. `_should_descend_` decides from the bar's four OHLC bid and ask values plus a spread pad. A
bar whose stored high ask under-represents the true maximum ask inside it therefore fails the test, and
an armed stop that the tape could have triggered is never checked.

Next step is to instrument the gate on this exact bar: log the bar's `HighTick.Ask`, the pad, and the
position's armed stop, and compare against the maximum ask over the 9 337 ticks. Do not change the gate
before that measurement — it is also the mechanism that makes auto-resolution fast.

## Run 3 is the outlier, and it is the account currency

27.5% off, far worse than any other run, on the `account == quote` branch. Its volumes run 6.3% above
the online half (32.926M against 30.967M) where run 4's match to 0.01%.

`_conversions_` (`Backtesting.py:494`) reads `tick.BidBaseConversion` and `tick.BidQuoteConversion`
**unconditionally**, falling back to a computed value only when they are null. Those stored columns are
**EUR-denominated**. A USD account therefore reads EUR conversions and scales its P&L and its sizing by
the wrong factor.

This is direct empirical support for dropping the hardcoded conversion columns from the `Tick` table
(`PLAN.md` §3.6) and for the generic account currency work (§5.4). It is the largest single accuracy defect
the golden set has found.

## Structural notes

**Runs 1, 3, 4 and 5 each produce one or two more closed trades offline than online**; run 2 produces
exactly the same number. Run 2 is the only run with no partial closes (709 trades over 709 deals), so
the extra split is in the scale-out path.

**Run 5's volumes** are 2.6460M against 2.6400M with 14 distinct sizes on both sides — 0.23% apart over
eleven years, which is the closest sizing agreement in the set.

## The switch — 2026-09-25

The engine moved to the UTC tape (`PLAN.md`, Done log, "The market database"), and the offline goldens tripped, as rule 2
of the plan expects. Every number below is from a fresh run of the switched code with each golden's own
`Parameters.yml` and `Contract.yml`, compared with cTrader's own result for the same run
(`Online/Golden N/Trades.csv`, closed trades only, so the open position of 5.6 is outside all three columns).

| Run | cTrader | Before | After | Gap before | Gap after | Trades matching cTrader, before → after |
|---|---|---|---|---|---|---|
| 1 EURUSD H1 EUR | -2 940.52 | -2 836.06 | **-2 946.19** | +104.46 | **-5.67** | 584 → **924** of 1 024 |
| 3 EURUSD H1 USD | -3 198.53 | -2 317.01 | **-3 187.25** | +881.52 | **+11.28** | 154 → **905** of 1 024 |
| 5 EURUSD D1 EUR | -1 980.35 | -1 981.27 | -1 999.51 | -0.92 | -19.16 | 482 → 484 of 510 |
| 2 USDJPY H1 EUR | -61.20 | -61.12 | **-61.17** | +0.08 | **+0.03** | 704 → 702 of 709 |
| 4 USDJPY H1 EUR 1 000 000 | -3 389.54 | -3 379.80 | **-3 386.28** | +9.74 | **+3.26** | 1 010 → 1 006 of 1 017 |
| DDPG consistency | | +3 344.09 | +4 387.29 | | | self-consistency only |

"Matching" is by direction, entry price, exit price and volume in order — timestamps cannot be compared,
because the online files carry the London-local stamps of the pre-2026-09-11 decoder. Trade counts now
equal cTrader's on all three runs (1 024, 1 024, 510), where the old engine closed one or two more.

**What moved them, in the order it was found.**

1. **The two-sided bar.** The gate that decides whether to walk a bar's ticks, and the equity marks, read
   `HighTick.Ask` — the ask at the tick where the bid peaked, not the highest ask. The bar now carries both
   (`HighPoint.AskTick`, `HighPoint.BidTick`), and the gate reads the true bounds with no pad: `Auto` and
   `Tick` give byte-identical exports on runs 1, 3 and 5. This is the run 2 trade-236 defect above, fixed
   by construction. It moved runs 1 and 3 most.
2. **Swap at the 17:00 New York roll.** The rollover hours (`SwapSummerTime` 22, `SwapWinterTime` 21 with
   European daylight saving) were tuned while every stamp was London time. Read in UTC they charged an
   extra night on trades opened just after 17:00 New York — the first switched run 5 read -1 329.40 of
   swap against cTrader's -1 198.88. Counting New York rolls brought it to -1 213.65, the same
   -14.8 residual as before (each night is converted at the exit rate, not the night's own).
3. **Run 5's old agreement was a cancellation.** Before, gross was +14.83 off and swap -14.90; now gross is
   -4.33 off and swap -14.77. The net moved away from cTrader while both components got better or stayed.
4. **Run 3's 27.5 % gap is gone.** The section above traced it to EUR-denominated conversion columns read
   by a USD account; the switch dropped those columns and rebuilds conversions at run time from the pair's
   own quotes.
5. **UTC stamps and the platform's labels** move every summer timestamp by an hour and every bar label to
   the bar's own open. They change no price path on these runs.

**Runs 2 and 4, measured 2026-09-28** once the refill put EURJPY on the tape: both replay, and both moved
closer to cTrader (gross 2.35 against 2.10 and -1 152.54 against -1 150.83; commission -56.71 against -56.72 and
-1 989.09 against -1 997.68; swap -6.81 against -6.58 and -244.65 against -241.03). Run 1 replayed the same day
at -2 946.19, exactly the figure above, so nothing in the engine moved between the two measurements.

**Carry to 6.13.** Re-baseline all five pairs of runs in one cTrader session. The run 1 and 3 remainders (-5.67 and +11.28) and run 5's swap residual are the
expected starting points.

## Phase 6 — the offline half re-baselined, 2026-09-28

The engine changes of Phase 6 are in, and the offline goldens, the DDPG self-consistency golden and a new
**Golden 6** were regenerated on them, each with its own pinned `Parameters.yml` and `Contract.yml`.
`pytest Tests/Golden --golden` replays all seven byte for byte again (with the in-process sequence test and
the account-currency matrix, 10 passed). **The online half is not regenerated:** the cBot runs the same Python
strategies, so its sizing moved with this change too, and the pairs are re-run together in the cTrader
session (2026-09-29, above). Until then, compare a closed trade with cTrader only on run 3, whose sizing did not
move. "Before" below is a fresh run of the code as it stood this morning.

| Run | Trades | Closed-trade net | Open position net | `Net.csv` net | Max equity drawdown % | Distinct volumes | Swap |
|---|---|---|---|---|---|---|---|
| 1 EURUSD H1 EUR | 1024 → 1024 | -2 946.19 → -3 200.55 | 25.38 → 25.27 | -2 920.81 → -3 175.28 | 33.37 → 35.23 | 60 → 65 | -461.21 → -491.59 |
| 2 USDJPY H1 EUR | 709 → 1017 | -61.17 → -4 173.69 | -0.80 → -23.80 | -61.96 → -4 197.49 | 0.88 → 43.88 | 1 → 69 | -6.81 → -291.03 |
| 3 EURUSD H1 USD | 1024 → 1024 | -3 187.25 → -3 187.25 | 27.01 → 25.10 | -3 160.24 → -3 162.14 | 35.84 → 35.11 | 59 → 59 | -490.19 → -490.75 |
| 4 USDJPY H1 EUR 1 000 000 | 1017 → 1017 | -3 386.28 → -420 938.00 | -18.36 → -2 410.48 | -3 404.63 → -423 348.48 | 0.37 → 44.25 | 68 → 786 | -244.65 → -29 507.85 |
| 5 EURUSD D1 EUR | 510 → 510 | -2 000.00 → -2 244.25 | -0.54 → -1.18 | -2 000.54 → -2 245.43 | 22.05 → 25.07 | 14 → 14 | -1 213.65 → -1 358.77 |
| 6 GBPJPY H1 **CHF** (new) | 1052 | -5 224.66 | 22.37 | -5 202.29 | 54.82 | 41 | -275.78 |
| DDPG consistency | 1076 → 1051 | +4 327.32 → +3 600.07 | -4.16 → -5.30 | +4 323.16 → +3 594.77 | 24.53 → 34.35 | 53 → 60 | 0 |

**What moved each run, and why.**

1. **Risk sizing through the quote conversion (6.2)** moved every account that is not the quote currency — runs
   1, 2, 4, 5, 6. The risk amount is in the account currency and the stop distance in the quote currency; the
   volume is now `amount / (stop × pip × quote-to-account rate)`, so a trade risks the configured 1 % on every
   pair. On USDJPY with a EUR account the old sizing risked 0.0067 %: run 2 traded the 1 000-unit floor 709
   times with one distinct volume and lost 0.6 % of the account; at a true 1 % the same Trend strategy loses
   42 %, and run 4 has the full volume distribution (786 distinct volumes) that it exists to cover. Run 3 (USD
   account, the quote) is the control: its closed trades are identical, so its gap to cTrader stays **+11.28**.
2. **The open position is settled at the stop (6.6).** It was already marked at the final tick offline (run 1's
   gross 26.64 is cTrader's implied 26.64); it now also pays its closing commission and the swap of every roll
   up to `--stop`. Run 3: commission -1.34 → -2.68 and swap 0 → -0.57, where cTrader charged 1.34 and 0.55 more than we did.
3. **Swap is accrued at each roll (6.15, 6.17)**, from the contract's schedule and at the roll's own rate, and a
   close takes its share. Per trade on run 5's volumes (the baseline's, which are cTrader's), each night at its
   own rate equals cTrader's swap to the cent on **245 of 438** swapped trades, against **187** for one rate at
   exit; the total moves only -1 213.65 → -1 212.73 against cTrader's -1 198.88. Truncating each night to the
   cent would put the total at -1 202.05 but matches only 105 trades, so it is not cTrader's rule; the -13.9
   residual stays open for 6.13.
4. **Intrabar segmentation (6.16)** moved every excursion column and the curve's drawdown rows, never a fill.
   Checked against the tape tick by tick, run 3's trades went from **483 of 1 024** equal to the tick truth
   (worst gap 855 points) to **1 024 of 1 024**, and every run is exact (1 024, 1 017, 1 024, 1 017, 510 and
   the live-contract twin of run 1, whose 16:59 New York roll falls inside an H1 bar). Feeding the exports back
   through the mirror's `ReplayAPI` reproduces every excursion price and entry balance, and the drawdown P&L
   to a cent (runs 1, 3, 5).
5. **`SpreadPnL`** is a new column on every export and a new `Net.csv` row (Spreads Profit/Loss), between gross
   and commission. It is part of gross — never add it to net.
6. **DDPG** moved because its exposure feature is now normalised by the order sizer's own reference volume
   (6.3): the weights are stale by design and the golden only proves determinism until Phase 7 retrains.

**Golden 6** is the cross-currency case: a CHF account on GBPJPY, where neither side of the pair is the account
— profit converts through CHFJPY and the commission's base through GBPCHF, both direct pairs on the tape. It
has no cTrader twin yet: a CHF demo account now exists, so it joins the 6.13 session.

## cTrader's level rules — the offline half re-baselined, 2026-10-08

Every stop and target the strategy asks for is now logged as sent (`Position Operation: Requested`) and as cTrader
stored it (`Position Operation: Modified…`, the exact double). Paired over about 7 000 changes and 3 000 openings
across FX, a JPY cross, gold, oil, two indices, crypto and a stock, cTrader's rule is not one rounding but four:

| Level | cTrader stores | Matched |
|---|---|---|
| Opening stop | entry ± round(pips, k) × pip, kept as that double (k = the decimals between pip and point) | every one but a few on indices and a stock, where pairing requests to positions by time slips |
| Opening target | the same sum, then cut down to whole points: `trunc(x × 10^d) / 10^d` | 856 of 862 |
| Changed stop | the price rounded to the point, then cut down: `trunc(round(p, d) × 10^d) / 10^d` | every one |
| Changed target | the price rounded to the point | every one |

The cut-down step is why a stop sometimes lands one point below the nearest: 1.06313 is held as 1.06312999…, so
it becomes 1.06312. A buy stop kept as 1.0514299999999999 is not hit by a bid of exactly 1.05143; the trigger
compares the doubles. `BacktestingAPI` now computes all four the same way (`_span_pips_`, `_truncate_`), and the
earlier flooring experiments (all stops, or changed stops only) were worse because they missed this split.

The same day the offline window learnt to end at `--stop` and to leave its last bar unclosed (`ARCHITECTURE.md`),
which changed no stored golden. The level rules did, so the five offline goldens were regenerated on their own
pinned commands; the DDPG consistency golden did not move. Against the cTrader recordings:

| Golden | Positions | Same open | Same close before → after |
|---|---|---|---|
| 1 EURUSD H1 EUR | 908 | 908 | 846 → 892 (93.2 % → 98.2 %) |
| 2 EURUSD H1 USD | 908 | 908 | 845 → 893 (93.1 % → 98.3 %) |
| 3 GBPJPY H1 CHF | 953 | 953 | 949 → 951 (99.6 % → 99.8 %) |
| 4 AUDUSD D1 EUR | 476 | 476 | 467 → 471 (98.1 % → 98.9 %) |
| 5 US500 H1 EUR | 494 | 494 | 483 → 487 (97.8 % → 98.6 %) |

The new runs of the session agree as far: XTIUSD 834 of 843, XAUUSD 923 of 926, GERMANY40 493 of 508 (its
minimum commission moves volumes), BTCUSD 1 395 of 1 400, APPLE 210 of 212, EURUSD H4 237 of 241 and W1 96 of 96,
and the multi-timeframe `Context` runs 15 of 15, 37 of 37 and 60 of 60. **What is left on Golden 1 (16 closes):**
5 are the volume drift of the commission policy (by design); 11 exit at another time, a few by one tick and a few
by hours, and are the next thing to diagnose. Golden 13 (a netted account) proved that cTrader's backtester hedges
regardless of the account's mode: it equals Golden 1 byte for byte, with buys and sells open together 198 times.
Golden 14 (EUR 1 000) and 15a (JPY 10 000) are margin-bound in cTrader (634 and 189 refused orders) and wait for
the margin model (Phase 18, built 2026-10-13).

## Levels follow the live server — the offline half re-based again, 2026-10-09

`Netted Live` (EURUSD M1, a EUR netted demo account, 2026-10-08 22:04-23:33 UTC) logged 13 changes and 7 openings
as asked and as the live server stored them. The live server keeps every level on the point grid: all 20 equal
`round(x, d)`, where x is the opening sum (entry ± round(pips, k) × pip) or the changed price. Six of them tell the
two rule sets apart, and all six go against cTrader's backtester:

| Level | Asked | Backtester's rule | Live server |
|---|---|---|---|
| Opening stop | buy at 1.12136, 1.8 pips | 1.1211799999999998 | 1.12118 |
| Opening stop | sell at 1.12136, 1.3 pips | 1.1214899999999999 | 1.12149 |
| Opening stop | buy at 1.12126, 1.5 pips | 1.1211099999999998 | 1.12111 |
| Opening target | buy at 1.12126, 3.0 pips | 1.12155 | 1.12156 |
| Changed stop | 1.12136 (break-even, buy) | 1.12135 | 1.12136 |
| Changed stop | 1.12136 (break-even, sell) | 1.12135 | 1.12136 |

So the four rules above are cTrader's backtester's, not the broker's. Under the invariant "Live trading over
cTrader's backtester" the engine follows the live server: every level is rounded to the point (`_round_`;
`_truncate_` is gone), and a stop fires at the first tick at or beyond that price. The five offline goldens were
regenerated on their own pinned commands (DDPG did not move) and return to the closes they had before the four
rules; the 46 closes Golden 1 had gained were the backtester's doubles, which live trading does not have:

| Golden | Same close, backtester's rules → live rules | Net, cTrader / offline |
|---|---|---|
| 1 EURUSD H1 EUR | 892 → 846 (98.2 % → 93.2 %) | −3 543.65 / −3 558.12 |
| 2 EURUSD H1 USD | 893 → 845 (98.3 % → 93.1 %) | −3 483.67 / −3 567.31 |
| 3 GBPJPY H1 CHF | 951 → 949 (99.8 % → 99.6 %) | −6 289.88 / −6 309.67 |
| 4 AUDUSD D1 EUR | 471 → 467 (98.9 % → 98.1 %) | −3 815.19 / −3 814.24 |
| 5 US500 H1 EUR | 487 → 483 (98.6 % → 97.8 %) | −2 548.86 / −5 099.42 |

**Netting on the live server.** Three adds (positions 296318003, 296318801 and 296320406) moved the position's stop
and target to the add's own fill ± the add's own pips (1.12148 − 1.8 and + 3.5 pips gave 1.1213 and 1.12183); the
levels of a reducing order were ignored; every reduction closed the oldest fill first, as recorded on 2026-09-29.
`BacktestingAPI` now moves the levels on an add that carries them; an add without levels keeps the position's, which
no run has measured yet. **Open:** after an opposite order reduced 296318003, the live position's entry was its
remaining fill (1.12148), not the average of all its fills (1.12142) that cTrader's backtester keeps after a
scale-out (finding 1 of 2026-09-29). It is one case, and the operation differs (an opposite order, not a partial
close), so the engine keeps the average until a live run settles it.

**The Connector reported one change twice.** On a volume change it returned before remembering the position's new
levels, so the next change of the stop also sent a `Modified…TakeProfit` for the target the add had already moved
(1.12183 → 1.12183, three times in the run). Fixed in `OnPositionModified`; it takes a Connector rebuild.

## Money in the account currency's digits — the offline half re-based, 2026-10-09

cTrader books every amount in the account currency's own decimals: Golden 15a's JPY account (EURUSD H1, 1 500 000
JPY) has every trade's gross, commission and net in whole yen, and Golden 1's EUR account every trade's gross in
cents (33.95 where the engine had 33.953249). `BacktestingAPI` now rounds each fee, each night's swap and each trade's
gross half up to the account currency's digits (`AssetDigits`, cTrader's; 2 for every stored golden). Positions and
closes did not move; the amounts did, so the five offline goldens and the DDPG consistency golden were regenerated
(DDPG makes the same 1 056 trades, its net 3 945.63 → 3 945.66). Against the cTrader recordings, positions identical to
the cent:

| Golden | Before | After |
|---|---|---|
| 1 EURUSD H1 EUR | 99 | 101 |
| 2 EURUSD H1 USD | 159 | 159 |
| 3 GBPJPY H1 CHF | 432 | 452 |
| 4 AUDUSD D1 EUR | 282 | 290 |
| 5 US500 H1 EUR | 0 | 0 |

**Golden 15a, the JPY test.** The twin (offline over cTrader's window, same parameters and contract) at 1 500 000 JPY,
with the cent and with whole yen: 908 positions open identically and 845 close identically either way; positions
identical to the yen 0 → 106; of the 942 trades that match, gross equal 56 → 924.

**Still open: JPY commission is 0.46 % higher than cTrader's.** Of those 942 trades, 196 have cTrader's commission to
the yen, 438 are 1 or 2 yen off, the rest more (−590 191 against −587 944 for the year). The rate cTrader's commission
implies follows EURJPY but sits 0.45 % below it on average and up to 1 % on a single trade (the first: 138.56 against
140.00 at the fill). It is not the entry, exit, cross or previous daily close rate, nor rounding. A JPY account run live
would tell whether the broker does the same; until then the engine converts at the fill's own rate. (Settled the same
day, below: the broker converts at the market, as the engine does.)

## The four-account live rows — the entry after a reduction, the offline half re-based, 2026-10-09

Four Connector runs of the `Test` strategy at once, 16:54-19:00 UTC, each on its own demo account in its own cTrader
instance: `Netted Live 2` (EUR netted, EURUSD m1), `Hedged Live` (EUR hedged, EURUSD m1), `Hybrid Live` (GBP hedged,
GBPUSD m1, `Hybrid`) and `JPY Live` (JPY hedged, EURUSD m1). 165 trades, no error, no `Late`; each run's orders only on
its own account; the Book mirror's trades equal each cBot's count (38 · 41 · 45 · 41).

**The entry after a reduction is the average of the fills still open.** A reduction closes the oldest fills first —
known since 2026-09-29 — and the position's own entry becomes the volume-weighted price of what is left, on the netted
and the hedged account alike:

| Position | Fills | Reduced by | Closed part's entry | Entry of the rest |
|---|---|---|---|---|
| `Netted Live 2` …808 | 10 000 at 1.11964 · 5 000 at 1.11950 · 5 000 at 1.11940 | 10 000 | 1.11964 | 1.11945 |
| `Hedged Live` …810 | the same fills | 10 000 | 1.11964 | 1.11945 |
| `Netted Live 2` …403 | 10 000 at 1.11925 · 5 000 at 1.11925 · 5 000 at 1.11931 | 10 000 | 1.11925 | 1.11928 |
| `Netted Live 2` …949 | 10 000 at 1.11977 · 5 000 at 1.11982 | 5 000 | 1.11977 | 1.119795 |
| `Netted Live 2` …993 | 10 000 at 1.11979 · 5 000 at 1.11975 | 5 000 | 1.11979 | 1.11977 |

cTrader's backtester keeps the average of every fill, so its break-even after a scale-out sits elsewhere.
`BacktestingAPI` now follows the live server (`_emit_reduce_`). Every position still opens as cTrader's, and every
close that moved belongs to a position closed in parts at more than one entry. Against the cTrader recordings:

| Golden | Identical closes before | After | Moved |
|---|---|---|---|
| 1 EURUSD H1 EUR | 846 (93.2 %) | 813 (89.5 %) | 33 |
| 2 EURUSD H1 USD | 845 (93.1 %) | 811 (89.3 %) | 34 |
| 3 GBPJPY H1 CHF | 949 (99.6 %) | 906 (95.1 %) | 43 |
| 4 AUDUSD D1 EUR | 467 (98.1 %) | 442 (92.9 %) | 25 |
| 5 US500 H1 EUR | 483 (97.8 %) | 469 (94.9 %) | 15 lost, 1 gained |

The DDPG consistency golden makes the same 1 056 trades with the same gross and net (3 945.66); the excursion returns
of 465 trades and the entry of the position still open at the end moved.

**The JPY commission is the broker's market rate — the 0.46 % gap was cTrader's backtester's.** `JPY Live` paid
160 JPY per 10 000 round trip and 80 per 5 000: each side 45 EUR per million, converted at EURJPY at the fill and
rounded half up to the yen (0.45 EUR × 177.2 = 79.7 → 80). All 28 whole round trips match that rule to the yen with
EURJPY's bid, ask or mid at entry and exit (−3 840 JPY either way). That is the engine's rule, so the gap against
Golden 15a is cTrader's backtester converting below the market, a residual we accept.

**`Hybrid` live.** Each `Net` open of the Hedge scenario became a decrease of the oldest opposite position (17:15,
17:35 and 17:39 UTC among others), never a hedge: over 93 fills the GBP account never held a buy and a sell together.

**A `--stop` with a time was run to the end of its day.** `parse_datetime(stop, end_of_day=True)` replaced any time
with 23:59:59.999999, so the offline twins of the live rows walked past 19:00:29 to the end of the tape, and Goldens
1-3 (stopped at 2024-01-01 23:00) marked their last open position an hour late. A time is now kept; a bare date still
means the whole day. Goldens 1-3's last open position, before and after, against cTrader's:

| Golden | Gross before | After | cTrader |
|---|---|---|---|
| 1 | 27.59 | 2.63 | 2.53 (29 000 against 28 000 units) |
| 2 | 27.30 | 2.60 | 2.60 |
| 3 | 19.47 | 25.97 | 25.97 |

No trade moved; Goldens 4, 5 and DDPG are byte-identical.

**The twins of the live rows, with the stop kept.** Each twin replays its run's own parameters and contract from the
run's first bar to 19:00:29, against the broker's own records (the Book mirror):

| Run | Positions (live / twin) | Same open | Same close (±3 s) | Commission (live / twin) | Net (live / twin) |
|---|---|---|---|---|---|
| `Netted Live 2` | 29 / 29 | 29 | 29 | −32.54 / −32.54 EUR | −30.98 / −31.96 |
| `Hedged Live` | 36 / 36 | 36 | 36 | −32.11 / −32.11 EUR | −31.62 / −31.99 |
| `Hybrid Live` | 39 / 39 | 39 | 36 | −36.60 / −36.60 GBP | −53.99 / −53.97 |
| `JPY Live` | 36 / 36 | 36 | 36 | −5 678 / −5 678 JPY | −5 654 / −5 664 |

The nets differ by the live fills, a few hundred milliseconds after the bar close. Two of the three `Hybrid Live` closes
that differ are that too (a break-even one point away). The third is a rule: **cTrader reports a position's entry rounded
half up to the point** while it books the deal on the exact average — 5 000 at 1.32331 and 5 000 at 1.32338 reach the
cBot as 1.32335, not 1.323345 (and 1.119795 as 1.1198 on `Netted Live 2`). The strategy's break-even went to 1.32335
live and to 1.32334 offline, where `round` takes the float 1.32334499… down. In the engine since 2026-10-11 (below).

## The entry a position reports — rounded half up, the offline half re-based, 2026-10-11

The live server books each deal on the exact average of the fills it closes, but reports the position's entry rounded
half up to the point (above). The engine had one entry for both. `BacktestingAPI` now keeps the exact average beside
the position (`_average_price_`) for all the money: each trade from its lots, the open position's marks, and its stop
and target P&L. The position's `EntryPrice`, which the strategy reads, is rounded half up whenever it averages more
than one fill; a single fill is left as it is.

| Golden | Trades changed | Positions | Net before | After | Identical closes against cTrader |
|---|---|---|---|---|---|
| 1 EURUSD H1 EUR | 6 | 6 | −3 459.67 | −3 457.93 | 813 (89.5 %), unchanged |
| 2 EURUSD H1 USD | 4 | 4 | −3 430.12 | −3 431.52 | 811 (89.3 %), unchanged |
| 3 GBPJPY H1 CHF | 4 | 3 | −6 188.16 | −6 189.15 | 906 (95.1 %), unchanged |
| 4 AUDUSD D1 EUR | 2 | 2 | −3 851.63 | −3 851.34 | 442 (92.9 %), unchanged |
| 5 US500 H1 EUR | 0 | 0 | | | byte-identical |

Each changed trade is a break-even on an average that ends in a half point: Golden 1's sell of 2023-02-24 07:00
averaged 1.059365, and its break-even now goes to 1.05937, where it went to 1.05936. In six positions the strategy
also traded one volume step more or less, because its break-even check compares a partial close with the entry it
reads (`Test.py`). The count of closes identical to cTrader's did not move, but three positions that matched cTrader
to the cent with the exact entry now differ by that step, one in each of Goldens 1-3. So cTrader's backtester seems to
hand the strategy the unrounded average, where the live server rounds it: a residual we accept. DDPG is
byte-identical.

**The twins of the live rows.** `Hybrid Live` now closes 37 of 39 positions within 3 s (36 before), and 40 of its 45
closes are at live's exact price (39 before). The 17:56 buy (10 000 at 1.32319, 5 000 at 1.32331, 5 000 at 1.32338,
reduced by 10 000) has its break-even at 1.32335 and closes at 17:58:52, as live. `Netted Live 2` moved one close the
other way (32 to 31 at live's price). The twin's own fills averaged 1.119775, so its break-even now goes half up to
1.11978; live filled a few hundred milliseconds later at 1.11979 and 1.11975, an average of exactly 1.11977. Both
remaining `Hybrid Live` differences and this one come from the fill prices. `Hedged Live` and `JPY Live` did not change.

## The asset-class goldens — the twins diagnosed and gated, 2026-10-11

Goldens 6-10 are the `Test` strategy in cTrader, H1, 2023, on a EUR account at 10 000, recorded on 2026-10-08 and
identical to the recordings of the day before: XAUUSD (a metal), XTIUSD (energy), GERMANY 40 (an index quoted in EUR),
BTCUSD (crypto, through both clock changes) and APPLE (a stock). Each twin replays its run's own parameters and
contract. It ends just after the tick that closes cTrader's last bar, which cTrader processes before it stops: gold's
last bar of 2023-12-29 closes at the reopen, 2024-01-01 23:01:00.252, where cTrader closed its buy and opened a sell.
Ending one bar after the last bar left that position open on Goldens 6 and 10.

| Golden | Positions | Same open | Same close | Closes that differ: in parts · volume · one entry |
|---|---|---|---|---|
| 6 XAUUSD | 926 | 926 | 887 (95.8 %) | 30 · 1 · 8 |
| 7 XTIUSD | 843 | 843 | 761 (90.3 %) | 31 · 8 · 43 |
| 8 GERMANY 40 | 508 | 508 | 474 (93.3 %) | 21 · 10 · 3 |
| 9 BTCUSD | 1 400 | 1 400 | 1 340 (95.7 %) | 56 · 2 · 2 |
| 10 APPLE | 212 | 212 | 195 (92.0 %) | 11 · 6 · 0 |

"In parts" is a position closed in parts at more than one entry, where the engine follows the live server (2026-10-09).
"Volume" is a position sized from a balance that had already drifted, or, on GERMANY 40, moved by the minimum
commission (residual 3). Each of the 56 closes at one entry was traced to cTrader's own log:

| Cause | 6 | 7 | 8 | 9 |
|---|---|---|---|---|
| A changed stop cut down one point (cTrader's backtester, 2026-10-08) | 1 | 17 | 0 | 1 |
| An opening stop kept as a double just beyond the point (74.41999999999999 is not hit by a bid of 74.42) | 4 | 14 | 0 | 0 |
| A change of target re-stored the stop one point lower (`Stop 74.6 → 74.59 · Target 76.77 → 77.25`); the strategy took that as its break-even and skipped the scale-out | 0 | 5 | 1 | 0 |
| An opening target cut down one point | 0 | 3 | 0 | 0 |
| Left: seven filled by cTrader one tick after the twin's trigger, three further apart | 3 | 4 | 2 | 1 |

The first four rows are cTrader's backtester's level rules, which the live server does not have (levels on the point,
2026-10-09). The last row is the same as Golden 1's 11 exits and stays open with them.

**The money on identical trades.** Gross is equal to the cent on 1 014 of 1 020 gold trades, all 872 oil trades, all
1 071 BTCUSD trades and all 135 APPLE trades: cTrader converts USD to EUR at EURUSD's ask at the exit, as the engine
does. Commission (gold and oil only) differs by one cent on about one trade in seven, as often up as down; it is equal in
sum within 0.2 %. Swap is equal to the cent on 82 of 82 whole gold trades and 72 of 73 oil trades, and equal in sum on
GERMANY 40.

**APPLE's swap is charged at the next tick in cTrader's backtester.** The twin matches 6 of 30 whole trades with swap.
cTrader's backtester charges a night's swap at the symbol's first tick at or after the roll, and converts it at that
moment: that rule matches 29 of 30. In US summer time APPLE stops trading at 20:00 UTC, so the night is charged and
converted at the next 13:30 open. The live server charges at the rollover whether the symbol trades or not, so the
engine keeps the roll's own moment: a residual we accept, to confirm with a demo position in a US stock held over a
summer night. One trade (2023-10-24) was charged two thirds of a night by cTrader; it is not explained.

The five twins now join the byte-identical gate (`Offline/Golden 6-10`, their recordings in `Online/Golden 6-10`).

## The swap time moved — every golden re-based, and Golden 16 gated, 2026-10-12

**What moved.** Spotware changed the symbols' swap time from 1259 to 1290 minutes, 20:59 to 21:30 UTC; the Universe
recorded it on 2026-10-09. The cTrader session of 2026-10-12, on the Connector built for several securities (Phase 18), ran every golden again.
Goldens 5, 8, 9 and 10 and Contexts 1-4 came out identical to their last runs. The others opened every position as
before and changed from their first swap night on: a night charged at 21:30 instead of 20:59 changes the balance, the
balance changes the risk-sized volume of a later position by one step, and the rest follows. On Golden 1 the first
different swap is trade 130 and the first different volume trade 152. Nothing in the Connector or `RealtimeAPI` moved
a figure: the swap comes from cTrader on the wire. The twin of Golden 1 on the new terms charges the same swap as
cTrader on 548 of 559 positions that close alike, so the engine's UTC schedule follows the new time.

**Re-based.** Both halves of Goldens 1-10 now come from the runs of 2026-10-12: each `Online/` folder is the cTrader run
as recorded, each `Offline/` folder its twin on that run's own parameters and terms, from its first bar to the tick that
closes cTrader's last bar. The exports gained a `Security` column that day, first in every row of positions, trades,
deals and orders; before the re-base every recorded golden and the DDPG golden replayed byte for byte once that column
was dropped, so the column changed nothing else.

| Golden | Positions | Same open | Same close | Same to the cent |
|---|---|---|---|---|
| 1 EURUSD H1 EUR | 908 | 908 | 813 (89.5 %) | 88 |
| 2 EURUSD H1 USD | 908 | 908 | 812 (89.4 %) | 179 |
| 3 GBPJPY H1 CHF | 953 | 953 | 906 (95.1 %) | 412 |
| 4 AUDUSD D1 EUR | 476 | 476 | 442 (92.9 %) | 252 |
| 5 US 500 H1 EUR | 494 | 494 | 469 (94.9 %) | 0 |
| 6 XAUUSD H1 EUR | 926 | 926 | 887 (95.8 %) | 686 |
| 7 XTIUSD H1 EUR | 843 | 843 | 761 (90.3 %) | 502 |
| 8 GERMANY 40 H1 EUR | 508 | 508 | 474 (93.3 %) | 0 |
| 9 BTCUSD H1 EUR | 1 400 | 1 400 | 1 340 (95.7 %) | 803 |
| 10 APPLE H1 EUR | 212 | 212 | 195 (92.0 %) | 64 |
| 16 EURUSD | 908 | 908 | 813 (89.5 %) | 20 |
| 16 USDJPY | 906 | 906 | 865 (95.5 %) | 85 |
| 16 AUDUSD | 945 | 944 | 879 (93.0 %) | 35 |

The closes are those of the last record; Golden 2 gained one. Goldens 5 and 8 match no position to the cent because of
the minimum commission (residual 3).

**Golden 16** is the first golden of several securities: `Test` on EURUSD, USDJPY and AUDUSD, H1, 2023, one EUR account
at 10 000, chart EURUSD. Every mandate opens every position as cTrader did, and closes as often alike as a single golden
does. The one AUDUSD position the twin lacks closed in cTrader at 23:48 on 1 January 2024, after the twin's end at the
chart's closing tick (23:00:00.167); the twin keeps it open.

**cTrader's backtester charges each night's swap to one symbol only.** In Golden 16 cTrader charged 483 EUR of swap
where the twin charges 1 381. On the 118 nights where two or more mandates held a position over one night, cTrader charged
exactly one mandate on 90 and none on 28, never two; where it charges, the amount equals the twin's (per unit, a ratio of
1.000). In Golden 1, the same EURUSD positions alone, it charges every night. The live server charges every position
at the rollover, so the engine keeps the live rule: a residual we accept, to confirm with two demo positions on two
symbols held over one night. The shared balance then moves the mandates' volumes apart, which is why so few positions
match to the cent. In cTrader's History of Golden 16, the EURUSD buy opened 2023-01-10 17:00 UTC and closed 22:05
shows no swap, where Golden 1 charges it 9.11.

**`Lanes Live 1` did not finish.** The two-mandate live demo (EURUSD and GBPUSD m1) hung at 15:59 UTC, its first trade
that met the other mandate's bar close in the same second, and cTrader terminated the cBot as not responding. It is a
defect in the Connector, fixed that day (Phase 18); the run is to repeat on the rebuilt Connector.


## cTrader's command line — every golden again, 2026-10-13

**What ran.** `AutomateAPI` (`Library/System/Automate.py`) drove `ctrader-cli` 5.10.18 with the Connector rebuilt that
day: tick data, each symbol's own commission, precise conversions, 10 000 on the account of each golden's currency,
the description `Golden N`. No file under `Online/` changed: this is a re-run, not a re-baseline.

**Every online golden came out as recorded.** Trades, positions, orders, deals and the net report are byte-identical
to the recordings once the `Security` column, which the recordings do not carry, is dropped; Golden 16's account net
report too. `pytest Tests/Golden --ctrader` now repeats this.

| Golden | Exports | Seconds end to end |
|---|---|---|
| 1 EURUSD H1 EUR | identical | 30 |
| 2 EURUSD H1 USD | identical | 30 |
| 3 GBPJPY H1 CHF | identical | 96 |
| 4 AUDUSD D1 EUR, 2015-2026 | identical | 346 |
| 5 US 500 H1 EUR | identical | 33 |
| 6 XAUUSD H1 EUR | identical | 61 |
| 7 XTIUSD H1 EUR | identical | 37 |
| 8 GERMANY 40 H1 EUR | identical | 20 |
| 9 BTCUSD H1 EUR | identical | 78 |
| 10 APPLE H1 EUR | identical | 32 |
| 16 EURUSD · USDJPY · AUDUSD H1 EUR | identical | 124 |

**Goldens 5 and 8 found a defect first.** Both stopped at their first bar: Python returned the run's tickers in the
init action as the Universe names them (`US500`, `GERMANY40`), the cBot found no mandate by that name and stopped. Every
run on a symbol whose name holds a space failed this way since the merged ticker list went back to the cBot
(2026-10-12), in cTrader's window as well. Python now sends back the cBot's own spelling (ARCHITECTURE, "The run's
tickers"); both goldens then ran identically.

**The other runs of the session, the same way.**

| Run | Against | Result |
|---|---|---|
| Context 1-5 (`Context`, M1 or M15 with H1/H4 and D1) | their cTrader runs of 2026-10-12/13 | identical on every export |
| Chart 1 (three benchmarks) | its cTrader run of 2026-10-13 | identical on every export |
| Text 1 (`GBPUSD, AUDUSD; NZDUSD,USDJPY`) and Picker 1 (the same four picked) | each other | byte-identical; mandates EURUSD · GBPUSD · AUDUSD · NZDUSD · USDJPY |
| Typo 1 (`GBPUSD, EURUSDX`) | — | refused by name before Python started |
| A watchlist name the account lacks | — | refused by name: the command line reads watchlists |
| Golden 1 Optimization (`Profile` swept, two passes) | Golden 1 | both passes identical |
| Layout 1 (`Context`, EURUSD M1 and GBPUSD, two benchmarks, USD, January 2024) | — | `EURUSD/`, `GBPUSD/` with `Prices/Signal·Daily·Minute`, `Account/Net·Benchmark·Equity` |

Text 1 and Defaults 1 now trade the chart's EURUSD beside their other mandates, so they no longer match their runs of
2026-10-13, which did not; both still meet cTrader's margin refusals (`NoMoney`), so their twins part after the first
one (Phase 18's margin model).

**The twins.** Each run's offline twin on its own parameters and terms, from its first bar to the tick that closes its
last:

| Run | Positions cTrader / engine | Same open | Same close |
|---|---|---|---|
| Layout 1 EURUSD | 9 / 9 | 9 | 6 |
| Layout 1 GBPUSD | 18 / 18 | 18 | 16 (88.9 %) |
| Context 1 | 22 / 22 | 22 | 19 (86.4 %) |
| Chart 1 | 86 / 86 | 86 | 76 (88.4 %) |

**The live rows.** `Lanes Live 1` (EURUSD and GBPUSD m1 on the EUR hedged demo) and `Netted Live 3` (EURUSD m1 on the
EUR netted demo) ran at once from 18:15 to 18:50 UTC, two command-line instances on two accounts, and ended through the
cBot's stop event: no error, no `Late`, Python's reports written. Against the broker's mirror, every position the runs
opened appears in their twins at the same second, side and volume: 19 of 19 on two mandates and 8 of 8. All of them close
alike within three seconds but one GBPUSD buy, whose first half both closed at 18:43:00 and whose second half was still
open at the stop. The positions still open at the stop were closed afterwards by their label; in the twins they stay
open.

## Take profits fill at the tick — the offline half re-based, 2026-10-13

**The finding.** cTrader fills a take profit at the price of the tick that reaches it, not at the level: in Golden 1,
21 of its 40 take profits that closed at the same tick in both engines closed better than the level and 19 at it; on
the live demo, 2 of 5 closed better and 3 at it. The engine filled every take profit at the level. When it walks the
tape (`Auto` or `T1`) it now fills at the tick, as it already did for stops (`_fill_stop_`); at a coarser resolution,
where the tick is a bar's synthetic point, the level stays the price.

**The re-base.** Every offline golden was replayed and its exports replaced (49 files; the 17 that did not move are the
13 orders files, which the `Test` strategy leaves empty, and four positions files). Against
cTrader, every position opens identically as before and every position that closes at the same tick now closes at the
same price:

| Golden | Same close | Same exit price | Net to the cent, before → after |
|---|---|---|---|
| 1 EURUSD H1 EUR | 813 (89.5 %) | 813 | 88 → 90 |
| 2 EURUSD H1 USD | 812 | 812 | 179 |
| 3 GBPJPY H1 CHF | 906 | 906 | 412 → 431 |
| 4 AUDUSD D1 EUR | 442 | 442 | 252 → 257 |
| 5 US 500 H1 EUR | 469 | 469 | 0 (the minimum commission) |
| 6 XAUUSD H1 EUR | 887 | 887 | 686 → 697 |
| 7 XTIUSD H1 EUR | 761 | 761 | 512 |
| 8 GERMANY 40 H1 EUR | 475 | 475 | 0 (the minimum commission) |
| 9 BTCUSD H1 EUR | 1 340 | 1 340 | 803 → 818 |
| 10 APPLE H1 EUR | 195 | 195 | 55 |
| 16 EURUSD · USDJPY · AUDUSD | 813 · 865 · 879 | the same | 24 · 85 → 110 · 46 |

The positions whose net still differs by a few cents differ by commission alone: cTrader's backtester truncates each
side (0.225 → 0.22) where the live server and the engine round half up (Live 2, 2026-09-29). On the 549 Golden 1
positions closed at the same tick and volume, gross differs on one and swap on eleven.

## Scripted orders and positions — the `Script` strategy against cTrader, 2026-10-13

**What ran.** `ScriptStrategyAPI` (`Library/Strategy/Rule/Script.py`) acts on fixed bars from steps in its parameters
(`2 Buy 10000 Stop 30 Target 60`, `4 Move O1 20`, `6 Range O5 10`), so one run exercises every order and position
action on purpose. Each script ran through `ctrader-cli` on a demo account, 2023-01-09 to 2023-01-21, and against its
offline twin event by event: positions on H1, orders on H4, on EURUSD (EUR), USDJPY (JPY), GBPJPY (CHF), XAUUSD (USD),
US 500 (EUR) and BTCUSD (GBP).

**What the engine did not do, and now does.**

| Finding | cTrader | The engine before | Now |
|---|---|---|---|
| A stop or target set to none | removed | kept the old level (`PriceAPI.assign` ignored `None`) | removed, on positions and orders |
| A pending order's price moved | its stop and target move with it | stayed | shifted by the same amount, and a stop-limit's limit too (`_shift_`) |
| A moved order fills with slippage | stop and target set from the fill, at their distances | absolute | relative after a move, absolute otherwise; a stop or target set after the move is absolute again |
| A triggered order the account cannot afford | the order is removed (`Closed…Order`), no position | `Filled…Order` and a `Denied` open | the order is closed as `Rejected`, no fill, no denial |
| `Cancel O2` while O2 is pending | — | the script read `O2` as a number | fixed |
| A trailing stop | the stop follows the closing price (bid for a buy, ask for a sell) at its distance from that price when the position opened, a point at a time; a stop set by hand trails at its new distance | no trailing stop existed | `Trailing` on the open-position actions (cAlgo's `hasTrailingStop`), `Trail` in the scripts, the engine's `_trail_` at every walked tick: 212 of 212 and 128 of 128 events against cTrader, every step of the stop equal |
| An order's expiry changed | the order expires at its new time, or never once removed (`Modified…OrderExpiry`) | no action carried it | `Modify…OrderExpiry` actions (wire IDs 62-67, updates 83-88), cAlgo's `ModifyExpirationTime`, `Expire On M` in the scripts: 13 of 13 events against cTrader, no difference |
| An order with an expiry | expires at its time (`Expired…Order`) | no action carried one; the Connector reported an expiry as `Closed…Order` | `Expiry` on every open-order action, sent as epoch milliseconds and passed to cAlgo's `expiration`; the engine expires the order at the first tick at or after it, before its trigger |
| A volume beyond the contract (GERMANY 40 above 25, BTCUSD above 50) | `Denied` `BadVolume` | an error in the log, no update | `Denied` `BadVolume` on opens, orders, order volumes and position volumes |

**The Connector.** It sent a stop-limit's trigger as its limit price and never reported a range change: the wire now
carries the range (`StopLimitRangePips`) and Python derives the limit (`RealtimeAPI.receive_update_order`); a range
change emits `Modified…StopLimitOrderLimitPrice`, an expiry `Expired…Order` (it was `Closed…Order` for every reason),
and the range is rounded to the point, since cTrader kept 4.99999 pips as 4.9.

**After the fixes** (positions twins re-run against the same recordings):

| Script | Events cTrader / engine | Differing | What differs |
|---|---|---|---|
| Positions EURUSD | 17 / 17 | 5 | commission truncation (0.02), the entry of a reduced position (cTrader's backtester averages every fill) |
| Positions USDJPY | 6 / 6 | 0 | — |
| Positions GBPJPY | 10 / 10 | 3 | commission truncation, a stop at exactly its level (cTrader's unrounded double, 2026-10-09) |
| Positions XAUUSD | 11 / 11 | 0 | — |
| Positions US 500 | 18 / 18 | 9 | the minimum commission, the averaged entry |
| Orders EURUSD | 24 / 24 | 6 | the range rounding (fixed after this run), a filled target one point lower (cTrader truncates) |
| Orders USDJPY | 16 / 16 | 3 | the range rounding; every fill unaffordable on 10 000 JPY, closed alike |
| Orders GBPJPY | 27 / 27 | 5 | the range rounding, truncated target, commission, one margin a cent apart |
| Orders XAUUSD | 27 / 27 | 1 | a truncated target |
| Orders US 500 | 15 / 15 | 0 | — |
| Expiry EURUSD (M30) | 14 / 14 | 1 | a truncated target; three orders expire and two fill before their expiry, alike |

Every order and position event happens at the same tick, on the same side and volume, in both engines.

**Leverage tiers.** Two scripts held growing positions on 100 000 accounts: BTCUSD on USD from 1 to 20 BTC (about
344 000 USD) at 1:25, GERMANY 40 on EUR from 5 to 20 at 1:20; every margin equals cTrader's to the cent. These accounts
never leave the first tier (its volume is measured under the rule of 2026-10-14 below): EURUSD's are all at or above
1:100, GERMANY 40 and US 500 have one, and BTCUSD's first ends at 10 000 000. On the 1:30 account the
user opened the same day (EUR hedged, …258) the account's leverage caps the symbol's and a lower tier still wins:
EURUSD at 1:30 (333.33 for 10 000), XAUUSD at 1:30 where the symbol allows 1:100, BTCUSD at its 1:25 and US 500 at its
1:20 — every margin to the cent.

**Orders in the exports.** `Orders.csv` now lists every order a run placed with its final status (`Filled`,
`Cancelled`, `Rejected`, `Expired`, or `Accepted` when still pending), where it listed only the orders open at the end;
the book keeps them (`BookAPI._history_`) and the strategy's order handlers set the status in both engines.

## Stop-out — 2026-10-13

**cTrader's backtester,** on 1 000 EUR at 1:100 with a 30 % stop-out:

- netted, one sell of 90 000: closed at 2023-01-09 15:37:42.395 at 1.07483, net −734.04, and the backtest stopped
  ("Margin Level dropped below Stop Out Level");
- hedged, sells of 50 000 and 40 000 and a buy of 10 000: all three closed at 2023-01-11 14:28:43.940 (the sells at
  1.07649, the buy at 1.07645), the 50 000 first, and the backtest stopped — although closing the 50 000 alone lifted
  the margin level to about 67 %.

**The live server** has two stop-outs, set per account (cTrader help, "Trading conditions"): fair closes the position
using the most margin in full, then the next while the level stays at or below the stop-out; smart closes just enough
of it, rounded up to the volume step. The Open API does not say which an account has.

**The engine** follows the live fair stop-out: at every tick where the margin level (equity over used margin) is at or
below the account's stop-out, it closes the position holding the most margin as `MarginCall…Position` and checks
again (`BacktestingAPI._liquidate_`); the walk visits such ticks through the gate, which bounds equity linearly in bid
and ask (`_exposure_`). Equity is the ledger's balance with each position's gross at the tick plus its opening
commission and swap. Both scripts stop out **at cTrader's tick, at cTrader's price, with cTrader's gross and swap to the
cent**; the commission differs by the truncation above (8.10 against 8.06). After that the hedged twin keeps the 40 000
sell and the buy open, as the live rule does, where cTrader's backtester closed them and ended the run. In a run of
several securities, each other mandate's positions count at that mandate's latest tick.

## The server's conversion chain — Golden 6 re-based, 2026-10-13

**The finding.** A margin of BTCUSD on a GBP account missed cTrader by up to 0.1 % on five of five positions: the
engine converted bitcoin through the traded pair (BTCUSD, then GBPUSD), the server through BTCEUR and EURGBP. Asked
directly (`ProtoOASymbolsForConversionReq`), the server takes the direct pair, and otherwise two pairs through the bridge
asset first in alphabetical order: 29 of 29 cases where another rule would choose differently (gold, silver, bitcoin,
the yuan, the lira, the rand, the peso, the krona and the krone into the majors). With that rule the five margins match
to the cent (`ARCHITECTURE.md`, "Currency conversion").

**The data.** Gold and bitcoin reach every account outside USD through XAUEUR and BTCEUR, which the tape did not hold.
Both are tracked since 2026-10-13 and their 2022-11 to 2024-01 days were fetched at once (the Data service backfills the
rest from 2014); without them Goldens 6 and 9 are refused by name.

**The re-base.** Golden 6 (XAUUSD on EUR) charges commission on the base, so its fees moved: every position still opens
as cTrader's and the same 887 close alike; 696 positions are equal to the cent against 697 before, and 132 differ in
commission against 131, all by the backtester's truncation or by a cent. Golden 9 (BTCUSD, no commission, no margin
refusal) did not move. Whether cTrader reckons this commission in US dollars first (it names the mode
`usdPerMillionUsdVolume`) was tested on five goldens: the direct conversion matches cTrader's commission on more trades
in four of them (683 against 666 on Golden 1), and on Golden 6 the two readings differ by one trade in 1 190, so the
commission stays on the server's chain like the margin.

**Market data.** On every scripted run the bars cTrader built and the engine built are identical on every common bar:
1 815 bars over EURUSD, USDJPY, GBPJPY, XAUUSD, US 500 and BTCUSD on M15, M30, H1 and H4 (`Prices.csv`).

## The golden matrix — Goldens 21-31, 2026-10-13

**What it is.** Eleven runs recorded through cTrader's command line on the demo accounts, each with its offline twin,
chosen so that every axis meets the others at least once (Phase 18): five account currencies and a 1:30 account,
forex on its base, its quote and a third currency, a metal, crypto through the server's chain, an index, three
securities in one run, several timeframes, the `Script` strategy's positions and orders (expiry included), the `Test`
strategy for a quarter, and two stop-outs. `Tests/Golden/Matrix.yml` lists them, each run's parameters are pinned in
`Tests/Golden/Matrix/` (the Connector's `Parameters` field passes the file to Python), and
`python -m Script.Setup.Golden [--only "Golden 21,…"]` records cTrader's half into `Online/` and the twin into `Offline/`
in one step; `pytest Tests/Golden --ctrader` re-runs them from the same spec (24 and 27 again: identical).

| Golden | Run | Trades cTrader / engine | Same close | To the cent | What differs |
|---|---|---|---|---|---|
| 21 | EURUSD H1 · EUR 1:100 · `Hedging` | 7 / 7 | 7 | 4 | commission truncation |
| 22 | GBPJPY H4 · CHF | 10 / 10 | 9 | 2 | a stop at exactly its level (unrounded double); commission |
| 23 | USDJPY H1 · JPY 2 000 000 | 10 / 10 | 10 | 6 | commission to the yen |
| 24 | XAUUSD M30 · USD · expiry | 8 / 8 | 8 | 8 | — |
| 25 | BTCUSD H1 · GBP | 7 / 7 | 7 | 7 | — |
| 26 | US 500 H1 · EUR 1:30 | 5 / 5 | 5 | 0 | the minimum commission |
| 27 | EURUSD · USDJPY · EURGBP H1 · GBP | 12 / 12 | 12 | 4 | swap on one symbol only in cTrader's multi-symbol backtest; commission |
| 28 | `Test` EURUSD H1 · EUR 1:30 · a quarter | 225 / 225 | 199 (88.4 %) | 21 | as Golden 1: commission, levels, the averaged entry |
| 29 | stop-out · EURUSD M15 · 1 000 EUR netted | 0 / 1 | — | — | cTrader ends the run at the stop-out before Python sees the close |
| 30 | stop-out · EURUSD M30 · 1 000 EUR hedged | 0 / 1 | — | — | the same, and the twin closes only the position holding most margin |
| 31 | `Context` EURUSD M1 with H1, H4, D1 · USD | 7 / 7 | 4 | 0 | levels a fraction of a point apart (rounded live, unrounded in the backtester) |
| 32 | trailing stops · EURUSD M30 · EUR | 3 / 3 | 3 | 1 | commission truncation (added 2026-10-14) |
| 33 | an order's expiry moved, removed, extended · EURUSD M30 · EUR | 2 / 2 | 2 | 2 | — (added 2026-10-14) |
| 34 | actions on another mandate's security · EURUSD and GBPUSD M30 · EUR | 3 / 3 | 3 | 3 | — (added 2026-10-14) |
| 35 | the rotation portfolio strategy · four majors H1 · EUR | 29 / 29 | 29 | 8 | swap on one symbol only in cTrader's multi-symbol backtest; commission (added 2026-10-14) |
| 36 | `Trend` on the 28 pairs under `Limits` · H1 · EUR | 263 opens / 262 | 44 opens identical | — | the first night's swap uncharged by cTrader moves the balance, then the volumes and decisions (added 2026-10-14) |

Every position opens at the same tick on the same side and volume in both halves; every difference above is a residual
already recorded in this file. When cTrader ends a backtest early (a stop-out), the twin runs to just past cTrader's
last close in its report rather than to its last bar, so it covers what cTrader covered.

**Not in the matrix.** Netting: inside its backtester cTrader hedges a netted account (the Connector reports
`Hedged`), so a `Netting` run is refused there; it is covered by the unit tests and the live rows of 2026-10-09.
`Hybrid` likewise. Goldens 1-10 and 16 stay beside the matrix: a year each, they cover what short scripts cannot.

## Every engine choice end to end — `--modes`, 2026-10-14

**What it checks.** `pytest Tests/Golden/test_Modes.py --modes` runs the offline engines through their command line on the
Quant tape, choice by choice, and checks every exported trade against the formula the choice names, recomputed from the
tape and the run's own contract rather than from the engine's code.

| Choice | How it is checked | Result |
|---|---|---|
| Spread `Accurate` | every fill at the tape's ask or bid | exact |
| Spread default | the same exports as `Accurate`, byte for byte | identical; `Approximate`, which had meant `Accurate` since it was added, was removed the same day, and `Auto`, the same again, on 2026-10-20; both are refused |
| Spread `Points`, `Percentage` | every fill that pays the ask at the bid plus the spread, rounded to the point | exact |
| Spread `Markup` (2026-10-20) | every fill that pays the ask at the tape's ask plus the markup, rounded to the point; every other at the tape's bid | exact |
| Spread `Random` | inside its bound; the same run again with `--spread-seed` (new), another seed differs | exact |
| Commission `Points`, `Percentage`, `Amount`, `Units`, `Lots` | each side by its formula, rounded half up to the cent | exact |
| Commission `Accurate` | the contract's per million on the base, each side rounded, with its minimum | exact |
| Swap `Points`, `Amount`, `Lots` (`Lots` 2026-10-20) | each night by its formula on the contract's schedule (`SwapTime`, weekends, triple day), each night rounded | exact |
| Swap `Percentage` | each night on that night's price | within 2 % |
| Swap `Accurate` | charged exactly on the nights held | exact |
| Spread, commission and swap `Off` (2026-10-20) | every fill at the tape's bid; no spread, commission or swap on any trade, though positions are held over nights; net equal to gross | exact |
| `--resolution` `Auto` | the same exports as `T1`, byte for byte | identical |
| `--resolution` `T10`, `M1`, `M5`, `H1` | every opening fill on a real tick | exact |
| `--account-leverage`, `--account-margin-mode` | an open beyond the free margin denied as `NoMoney`; a hedge free under `Max` and `Net`, charged under `Sum` | as stated |
| `--account-stop-out-level` | Golden 29 at 30 % closes at cTrader's tick, at 60 % sooner | as stated |
| `--account-asset`, `--account-digits` | money in the account's currency and digits | as stated |
| `--account-type` | a `Hedging` strategy refused on a netted account; a netted account nets | as stated |
| `--bridge` | forces its chain where no pair exists (BTC → GBP through USD: other margins), a bridge without a chain refused by name | as stated |
| Output flags | `--report`, `--plot`, `--profile`, `--risk-free`, `--benchmark`, `--description`, `--user` each write what they name | as stated |
| Optimization `--fitness` (6), `--selection` (5), `--election` (7) | each delivers the exports a backtest of its elected parameters produces | identical, 18 of 18 |
| Optimization folds, `--rolling`, `--continuous`, `--purge`, `--embargo`, `--workers` | each runs and elects | 5 of 5 |
| Learning `--reward` (3), `--mirror`, `--final`, `--epochs`, `--gradient-frequency`, `--gradient-steps`, folds, `--patience`, `--activity`, `--balance`, `--ratio`, `--seeds`, `--workers`, `--threads` | each runs and delivers its result | 10 of 10 |
| Learning `--seed` | the same run twice, byte for byte | identical |

**The realtime systems** take the same output flags and, since 2026-10-13, `--parameters` (the Connector's `Parameters`
field); `Simulation` ran all day through the command line, and a `Live` run on the EUR hedged demo (EURUSD M1, a trailing
buy, a buy limit with a three-minute expiry, a close) behaved as the scripts say on the live server — the stop trailed a
point, the limit expired, the position closed — and its offline twin from the tape repeats every event, price and net to
the cent, the fills 0.4 s earlier on the tape than at the server.

## Margin figures, and how cTrader prices used margin — 2026-10-14

**The figures.** Every run now writes `Margin.csv` (`Account/Margin.csv` with several securities): the most margin used,
the lowest free margin and margin level, and the positions stopped out. The account's `Equity.csv` carries Used Margin,
Free Margin and Margin Level at each point it records. The lows are taken at each bar's equity low, the same
excursions as the drawdowns. `Net.csv` is unchanged, so no recording moved.

**Online, the margin is the broker's.** The cBot sent the account once, at the start, so the online engine never saw
a margin. Every position update now carries the account's used margin after the position's own (eight bytes; the
Connector rebuilt). Four matrix goldens ran again in cTrader and were compared with their offline twins.

**cTrader's rule, read from those runs.**

- A side of a symbol (its buys, or its sells) is priced again at the current rate when its volume changes. The other
  side and the other symbols keep their price. On Golden 25 (BTCUSD, GBP), position 6 held 57.87 at its open and the
  account held 118.24 = 2 × 59.12 once position 7 opened on the same side, while a sell held 141.39 through four buy
  events. EURUSD on a EUR account never moves, since its base is the account's currency.
- Each position shows its margin truncated to the cent; the account sums the unrounded margins and truncates once
  (Golden 27: 329.42 + 351.71 shown, 681.14 held).

The engine now does both (`BacktestingAPI._hold_`, `_side_`, `_priced_`). A margin check for an open prices the side
it joins at the current rate.

| Golden | Most margin used, cTrader · engine | Margin changes, cTrader · engine | Remaining difference |
|---|---|---|---|
| 25 BTCUSD H1 GBP | 169.82 · 169.82 | 14 · 14, identical | — |
| 26 US 500 H1 EUR (1:30) | 1097.40 · 1097.40 | 10 · 10, identical | — |
| 27 three securities GBP | 1021.36 · 1021.36 | 21 · 21, same values | events in one bar grouped in another row |
| 29 stop-out EURUSD M15 EUR | 900.00 · 900.00 | 2 · 3 | cTrader's backtester ends the run at the stop-out and sends no close |

Two residuals remain. An open on the first tick of a bar lands, online, in the row of the bar that just closed, so the
rows move by one bar around events while the values match. The lowest free margin and margin level differ by the
equity lows of each engine (Golden 27: 8925.04 against 8914.20 GBP), the same sampling as their drawdowns. Every
offline golden stayed byte-identical (33 of 33), since no export carries a position's margin and no denial or
stop-out moved. The figures cost about 20 ms of Golden 1's 3.7 s.

**Removed:** `SpreadType.Approximate`, which had meant `Accurate` since it was added (asked 2026-10-14). The other
values keep their numbers; no stored task or run used it, and the command line refuses it.

## Stop-out modes and margin calls — 2026-10-14

**Stop-out modes** (`--account-stop-out-mode`, asked 2026-10-14; the broker's setting, so the online engine only
observes it). Each mode looks across every mandate of the account.

| Mode | At the first tick at or below the stop-out level | Source |
|---|---|---|
| `Fair` (default) | closes the position holding the most margin, then again while the level stays there | cTrader's Fair Stop Out |
| `Smart` | closes the least volume of that position, in its volume step, that lifts the level above the stop-out; all of it when a part cannot, or when what is left would fall under the minimum | cTrader's Smart Stop Out (Spotware, 2017: 1,000 units on forex or the lowest step) |
| `Loss` | closes the position with the largest floating loss first | MetaTrader's rule |
| `All` | closes every position at once | cTrader's backtester |

A partial close by `Smart` is its own update (`MarginCallDecreased…PositionVolume`, 89-90). Live, cTrader shows it to a
cBot as a plain decrease, so a live run counts it as one. Golden 29 kept open over four days: `Fair`, `Loss` and `All`
close the 90 000 sell at cTrader's tick; `Smart` sheds 49 parts of 1 000 to 8 000 as the price climbs. `Margin.csv`
counts each close as a `Stop-Out Close`.

**Found on the way:** a decrease left the rest of the position with the P&L of its full volume until the next price
mark, so two decreases on one tick counted the first one's loss twice in the account's equity. The engine now marks
the rest at the tick (`_emit_reduce_`); every golden stayed byte-identical.

**Margin calls** (`--account-margin-call 100 60` offline, the cBot's `Margin Calls` parameter online). A level raises
`MarginCallTrigger` (91) at the first tick at or below it and arms again at a bar close above it. Offline the engine's
level decides; online the cBot reads cTrader's `Account.MarginLevel`. On Golden 29 with 100 % and 60 % both engines
raise the same ten calls at the same levels (99.79 %, 99.98 %, … 59.06 %). `Margin.csv` counts them.

**Leverage tiers** (measured 2026-12-23): a probe cBot in cTrader's backtester held up to 25 000 000 of USDSGD and AUDSGD a
side (tiers `1e+07:25|1e+08:30|1e+09:40`) and asked for estimates up to 5 000 000 000, on a 1:100 and a 1:30 account. A tier
counts units of the base asset and its leverage holds for the units inside it alone (25 000 000 hold 900 000.00); the last
tier has no end; the account's leverage caps each. All positions of a side go through the tiers together, at the price of
that side's last change, while a position keeps showing what it held alone at its own. The engine does the same.

## Actions on another mandate, and the portfolio strategy — Goldens 34-36, 2026-10-14

**Another mandate's action.** cTrader fills an action on another symbol at the moment of the event that sent it, at that
symbol's latest quote; a tick of that symbol in the same millisecond has not arrived yet. The engine now does the
same (`_catch_up_`), and the mandate announces its next event again from that moment, so a stop set by the late open is
walked. The `Script` strategy names the security with `On` (`3 Buy 10000 On GBPUSD Stop 15 Target 30`).

**The portfolio strategy** reviews every mandate's actions before they are sent. Actions from a bar close wait until every
active mandate has closed that boundary, then go out together (`UpdateID.Proposals`). `ExposureAPI` caps the
positions, the risk to the stop per currency and side (as % of the balance) and the margin usage (as % of equity),
approving opens in `Ranking` order. `RotationAPI` holds the strongest and weakest securities by return,
rebalancing on a fixed calendar.

| Golden | What | Opens and closes | Difference |
|---|---|---|---|
| 34 | EURUSD mandate trades GBPUSD; GBPUSD mandate closes | 3 / 3, every price and net to the cent | — |
| 35 | Rotation on EURUSD, GBPUSD, USDJPY, AUDUSD, H1, January 2023 | 29 / 29 open and close at the same tick and price, gross identical | swap (cTrader's backtester charges at most one symbol a night, and some nights none); commission truncation on 3 |
| 36 | `Trend` on the 28 pairs, `Limits` (5 positions, 2 % per currency), H1, 10-21 January 2023 | the first 44 opens identical in time, side and volume, the rejections identical | from 11 January 01:00: cTrader charged no swap on the first night (the twin 23.09 EUR) and truncated 0.73 EUR of commission; the balance gap moves one risk-sized volume a step (EURAUD 20 000 against 19 000), the currency risk with it, and every later decision |

**Golden 36 replayed with cTrader's money, 2026-10-15.** cTrader's command line has no switch to turn swap off, so the
twin ran again offline with cTrader's own money: no nightly swap, and each closed trade booked with the commission,
swap and gross cTrader recorded for it (a diagnostic, not an engine option). With swap and commission alone, all 132
opens up to 13 January 00:00 are identical (44 before); the next difference is an EURUSD stop cTrader filled 1.2 s and a
point later (0.39 EUR), which flips one `Limits` decision at the next boundary (GBPNZD against GBPCHF). With each
trade's whole net replayed, the twin decides as cTrader did to the end: 298 of 298 opens at the same moment, side and
volume, 339 of 346 closes at the same tick and price, and the same five positions open at the stop. Every difference
in Golden 36 is money (swap, commission truncation, an exit a tick later), none a decision.

**cTrader's swap with several symbols has no rule we can copy.** Of Golden 35's 23 positions held over exactly one
night, cTrader charged 8, never two on the same night; on 2023-01-05, with a single position open, it charged nothing,
and on 2023-01-11 neither of the two. The live server charges every position, as the twin does.

**Found on the way, and fixed.**

- **Warm-up history.** The online engine warmed a mandate from the 20 database bars before its first cTrader bar, then
  added cTrader's bars. A mandate given two cTrader bars before trading started (CADCHF, NZDCHF on a Monday) began its ATR a
  bar earlier than the twin, so its stop and volume differed. Each mandate now keeps the last window plus one bar,
  as a mandate with one cTrader bar and the offline engine do.
- **The twin's start.** With several mandates, the recorder starts the twin one bar before cTrader's first trading bar,
  since cTrader starts trading when every mandate is warm and mandates prime at different times.
- **The rotation's calendar.** Rebalancing every `Period` bars counted from the first review made the schedule depend
  on the start; it now counts bars since the epoch.

**Not to be judged on a holiday.** On 2 January 2023 cTrader's data starts hours apart across the pairs, so mandates
warm on different bars; the matrix windows start on an ordinary day.

## `Limits` counts risk from the entry — Golden 36 recorded again, 2026-10-20

`ExposureAPI` now checks every proposal that adds risk or margin, not only opens: a larger volume and a wider
or removed stop count what they add. That needs the risk to a stop measured from the entry, on the losing side only, so
a stop moved beyond its entry risks nothing. Before, the distance counted on either side: a trailing stop in profit
counted as risk, and with the new check every later trailing move would have been rejected (20 190 in Golden 36). The
fix moves Golden 36's decisions, the only golden with `Limits`, so it was recorded again in cTrader and twinned the same
day; every other golden replays byte for byte.

| Golden 36, recorded 2026-10-20 | Result |
|---|---|
| Trades | cTrader 340 · twin 340 |
| Opens identical before the first difference | 46 of 46, to 11 January 01:00 (EURAUD, the night cTrader charged no swap, as before) |
| Opens identical over the run | 221 of 296 |
| cTrader's swap and commission replayed per trade | 296 of 296 opens, 332 of 340 closes at the same tick and price, the same 5 positions open at the stop; net of closed trades -3380.02 EUR against -3380.17 EUR |
| cTrader's whole net replayed per trade | the same opens and closes; net of closed trades -3380.02 EUR on both |

With cTrader's swap and commission alone the twin now decides as cTrader did to the end; the 0.39 EUR exit that
flipped one decision in the previous recording no longer does. The eight closes that differ are exits a tick later.

## Where the closes part, and why — 2026-10-23

Plan item 2.1 asks for 99 % of closes at cTrader's time and a named cause for every other one. Positions are matched on
open time and side, and a close is the same when the position's last exit is the same to the millisecond. Every open
still matches on every golden.

**The engine as it stands, and with cTrader's backtester level rules put back for the diagnosis only.** The four rules
of 2026-10-08 (an opening stop kept as entry ± the rounded pips, an opening target cut down to the point, a changed stop
rounded then cut down) were patched into a copy of the engine in a scratch script and each golden replayed on its own
pinned command; the engine and the goldens were not changed.

| Golden | Same close, live rules | With the backtester's rules | Closes the level rules account for |
|---|---|---|---|
| 1 EURUSD H1 EUR | 813 / 908 (89.5 %) | 856 (94.3 %) | 43 |
| 2 EURUSD H1 USD | 812 / 908 (89.4 %) | 856 (94.3 %) | 44 |
| 3 GBPJPY H1 CHF | 906 / 953 (95.1 %) | 908 (95.3 %) | 2 |
| 4 AUDUSD D1 EUR | 442 / 476 (92.9 %) | 445 (93.5 %) | 3 |
| 5 US500 H1 EUR | 469 / 494 (94.9 %) | 473 (95.7 %) | 4 |
| 6 XAUUSD H1 EUR | 887 / 926 (95.8 %) | 893 (96.4 %) | 6 |
| 7 XTIUSD H1 EUR | 761 / 843 (90.3 %) | 805 (95.5 %) | 44 |
| 8 GERMANY40 H1 EUR | 475 / 508 (93.5 %) | 475 (93.5 %) | 0 |
| 9 BTCUSD H1 EUR | 1 340 / 1 400 (95.7 %) | 1 340 (95.7 %) | 0 |
| 10 APPLE H1 EUR | 195 / 212 (92.0 %) | 200 (94.3 %) | 5 |

The matrix goldens close identically but for Golden 22 (9 of 10), 28 (199 of 225), 31 (2 of 5, the trailing-stop
golden) and 36 (239 of 247). Since 2026-10-08, when the same rules gave Golden 1 98.2 %, later changes that follow the
live server (take profits at the tick, money in the account's digits, the entry after a reduction, the swap time)
moved closes too; each was recorded with its own section above.

**A new cause: a take-profit change moves cTrader's stop.** On Golden 1, the short of 2023-01-30 16:00 at 1.08707 opened
with its stop at 1.0897 kept as 1.0896999…; the strategy then changed only the target, and cTrader stored the stop again
by its changed-stop rule, cut one point down to 1.08969, and the Connector reported `ModifiedSellPositionStopLoss`. The
`Test` strategy reads a stop change while it waits for its scale-out as the move to break-even, so in cTrader it never
scaled out and trailed instead; the twin scaled half out at 18:13:53 at 1.08516, on the very tick cTrader moved the stop.
The live server keeps every level on the point grid, so a target change cannot move its stop: this is cTrader's
backtester, and the engine keeps the live behavior. Emulating it in the scratch copy turned 8 of Golden 1's skipped or
extra scale-outs into 2, but moved Golden 3 back by 7, so the emulation is not yet cTrader's exact rule on a 3-digit
symbol.

**Money, where the volumes agree.** On Golden 1's 815 trades of equal volume the gross is identical to the cent on every
one; commission differs on 645 (ours 1 or 2 cents more, finding 6: the engine rounds each side half up as the live
broker does, and no rule found reproduces cTrader's backtester) and swap on 15 (the partial-close split, kept
deliberately). Those cents move the balance, the balance moves risk sizing by one 1 000-unit step, and a different
volume changes the scale-out and every later exit of that position: most of what remains after the level rules is this
cascade, and the rest is trailing exits seconds to hours apart that follow from it or from finding 5.

**What it means for the plan.** 99 % of closes at cTrader's backtester's time cannot be reached while the engine follows
the live server where the two differ — the level rules and the commission rounding alone stand between them — and every
cause found so far is one of those or follows from one. Measuring against the live server, or against the backtester
with its known artefacts emulated in a diagnostic, would measure what the plan means; the choice is the user's
(`PLAN.md`, 2.1).

**The Golden 7 drift of the same day was data.** The Universe service had let every broker rewrite every ticker, and
XTIUSD's base asset became `XTI`; repaired the same day (`ARCHITECTURE.md`, "Every broker rewrote every ticker"), and all
36 goldens replay byte for byte.

---

## Golden 36's trades numbered again, 2026-12-22

The portfolio is now handed the orders of one bar close in the run's order (`SystemAPI._judge_`), where it had them in the
order in which the pairs happened to tick first. The closes of one instant therefore go out in another order and take each
other's trade numbers: 37 trades of 17 pairs changed `UID` in `Trades.csv` and `Deals.csv`, and nothing else in them. The
account's average balance run-ups moved by at most 0.5 %, since they follow the order in which trades of one instant are booked.
No price, time, volume or result changed.

---

## Orders at once and caps in shares — Goldens 35 and 36 recorded again, 2026-12-23

A run of several mandates now answers every order in its own instant instead of waiting for the other products' bars, and
`ExposureAPI` divides `MaxCurrencyRisk` among the mandates by weight. A share of the old 2 % over 28 pairs is less than one
position risks, so Golden 36 would never have traded: its caps are now 5 positions, 30 % per currency (1.07 % each) and 2 %
net per currency.

| Golden | Trades in cTrader · engine | Difference |
|---|---|---|
| 35 | 29 · 29, every open and close at the same second, price and volume | swap and commission |
| 36 | 327 · 334 | money, as before: the first 52 opens are identical in time, side and volume |

**The first decision apart in Golden 36** is USDCAD's buy of 11 January 18:00, on the 2 % net cap of the dollar. The engine
measures 1.989 % and approves it. cTrader charged no swap on the first night, so its balance is 15.84 EUR higher and its
GBPUSD short was sized 27 000 instead of 26 000, which makes 2.024 %: refused. Replayed without swap the engine refuses it
too, and the first 72 opens are identical, up to a volume one step apart from commission truncation.

Products that tick in the same millisecond are answered in the run's order by the engine and in cTrader's own order by
cTrader; before that first decision it changed no answer.

## The averages of the several mandates' golden — recorded again, 2026-12-23

`Consistency/Mandates` moved in its average run-up, average drawdown and Sterling ratio, by 0.13 % at most; no trade,
decision, equity point or maximum did. Each moment a mandate has to look again hands the account one more part of a bar,
whose high and low enter the averages. A loss limit now moves its level at the end of a cycle, not inside it, which makes
338 such moments instead of 330 beside the 9 483 closed bars.

## Slippage and delay, measured on the demo — 2026-12-23

cTrader's backtester fills at once and at the quote; the live server does not. 1 950 fills of the demo since September
against the stored tape:

| Part | Result |
|---|---|
| From the tick to the broker's receipt | 50-65 ms at the median; about 390 ms for an order that waits for the answer to another, as in a reversal |
| From the receipt to the fill | 250 ms, 218 to 298 for nine of ten, for market orders, stops and targets alike |
| Price | the quote at the fill, exactly, on every product up to half a lot |
| Beyond that, on EURUSD | 1.4 points at 2 lots, 1.5 at 5 and at 8, 1.9 at 12, 4.5 at 72 |
| Stops | the quote after the delay, 2.7 points beyond their level on average |
| Targets | never beyond their level: when the price no longer holds after the delay, the order waits for it, up to 4 s |
| The hour of the rollover (22:00 UTC) | 9 points at a spread of 53 |

**The model** is 0.54 points times the root of the lots, fitted on September and October. December then comes out at 1.31
points against 1.57 measured; a fixed or a linear cost gives 0.26 and 0.36.

**The demo against its twin,** each stretch the PC was awake, started from the demo's own saved state. "Before" is exact fills,
"after" `--delay 300 --slippage-type Impact --slippage-value 0.54`:

| Stretches | Positions paired | Demo less twin, before | After |
|---|---|---|---|
| 17 to 22 December, eight | 202 | −4 671 USD | +146 USD |
| The same, and from the evening of the 22nd to noon of the 23rd | 322 · 303 | −8 985 USD | −687 USD |

After it, entries and exits differ by 0 points in the median, and entries by 0.02 s instead of 0.35. The delay alone moves
the times, not the money: the price goes either way in 300 ms. The two part during that night, after an order of 11 lots that
filled without slippage, 2 points better than the average the model charges: the target set from it was reached on one side
alone, and the volumes that follow depend on it.