# Build plan: the same run live (step 6 of `DESIGN.md`)

**Goal:** what runs in a backtest runs live unchanged: several strategies under one portfolio, any bar, products only read, the portfolio's own markets, limits at the tick. **Proof:** cTrader's backtester and the engine's twin agree, a restart loses nothing, then a demo (waits for the user's yes).

**Rules:** test first, seen failing; the whole suite and the goldens before each push; one commit a task. The demo runs a pinned copy and is not touched.

## Decisions

- **The Connector knows products, feeds and mandates; no `lane`.** A product is a symbol. A feed is one timeframe of it. A mandate trades one product and hears feeds of any. Python lists them in `Init`, the portfolio's own markets as one more after the mandates.
- **Every record keeps its mandate byte.** The Connector sends each mandate its own exchange, in the backtest's order: bars only read, then the mandates in the run's order, each with its bars, tick and targets; the portfolio's bars go with the first.
- **Bars cTrader does not offer, or cuts differently** (`T…`, `R…`, `M7`, `M90`, `D2`, `D3`), **are built in Python** from the product's ticks, sent as bars of one tick (`T1`). One rule, tested against `TapeAPI.bars`. This replaces "in the Connector" of the design.
- **A live run starts from the stored tape at once,** without waiting for a bar of each mandate. The first bar of a feed, seen from its middle, is completed from the tape. In cTrader's backtester a run of one timeframe starts as before, so the goldens stand.
- **An order carries its mandate's name in its comment** when that is not the product's name: `Normal|<reference>|<mandate>`.
- **`Complete` carries the platform's time and each mandate's open result,** which the limits and the decisions record then follow.
- **A loss limit is a target on the open result** (`EquityBelowTarget`), of the run or of one mandate, which the Connector checks at every tick.

## Tasks

| # | What | Main files | Tests |
|---|---|---|---|
| 1 | `BuilderAPI`: closed and opened bars of any timeframe from ticks as they come, resumed from the last stored bar | `Library/Market/Builder.py` | Equal to `TapeAPI.bars` on real ticks: every kind of timeframe, over a daylight saving change, a weekend and a resume at any tick |
| 2 | The wire: `Init` with the mandates and their markets, streams and targets per mandate, the time and each mandate's open result in `Complete`, the comment; `_even_` goes | `Connector/*.cs`, `Protocol/Action/Action.py`, `Realtime.py` | Bytes both ways; a sample of online goldens recorded again, identical |
| 3 | The live engine: markets of its own for each mandate, products only read, built bars, the portfolio's markets, start from the tape | `Realtime.py` | Records fed by hand; `APART` loses `bricks` |
| 4 | `--portfolio` live, with weights: command line, cBot field, deployment, rehearsal | `Main.py`, `Connector.cs`, `Deployment.py`, `Script/Trading/Deployment.py` | `APART` loses `portfolio`; the launcher's arguments |
| 5 | Restart by mandate name: two mandates on one product, their own limits, the portfolio's memory; `_renamed_` goes. A bar of a read product missed while down takes that product's security, rates and tape, and `_behind_` learns to count tick and Renko bars | `Realtime.py`, `Reconcile.py`, `System.py`, `Portfolio/*.py` | Downtime and crash laboratories with a portfolio file |
| 6 | Loss limits at the tick, with `Close`; `Spread` and `Age` checked again as the order leaves | `Robot.cs`, `Realtime.py`, `Limit.py` | Mirror scenarios with `[x, Close]`, the run's and a mandate's |
| 7 | A person suspends one mandate (`--suspended`) | `Deployment.py`, `Mandate.py`, `Realtime.py` | Refused, cancelled, resumed; the portfolio cannot lift it |
| 8 | Twins in cTrader's backtester (portfolio file, `R5`, `T100`, `M90`, a product read, the portfolio's own markets, a loss limit), then review, documents, goldens, push, cleanup | `Tests/Golden` | Entries identical |