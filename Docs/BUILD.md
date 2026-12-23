# Build Plan: Real Costs

Step 7 of `DESIGN.md` (section 8). Deleted when the step closes. Everything new is off by default, so every golden stays as it is.

## Measured first (2026-12-23)

**The demo's fills,** 1,950 since September against the stored quotes:

| Part | Result |
|---|---|
| From the broker's receipt to the fill | 250 ms, steady (218 to 298 for nine of ten), for market orders, stops and targets alike; 50 to 65 ms more from the tick to the receipt |
| Price | the quote at the fill, exactly, on every product and up to half a lot |
| Size, on EURUSD | 1.4 points at 2 lots, 1.5 at 5 and at 8, 1.9 at 12, 4.5 at 72 |
| Best model of the size | 0.54 points by the square root of the lots, fitted on September and October: December comes out at 1.31 points against 1.57 measured; a fixed or a linear cost gives 0.26 and 0.36 |
| Stops | the quote after the delay, whatever it is |
| Targets | never beyond their level: when the price no longer holds after the delay, the order waits for it to come back |
| Not covered | the hour of the rollover: 9 points at a spread of 53 |

**Leverage tiers,** with a probe in cTrader's backtester (USDSGD, AUDSGD, EURSGD, BTCUSD):

- A tier counts units of the base asset, and only the part of a volume inside it takes its leverage: 25,000,000 at `1e+07:25|1e+08:30` hold 10M/25 + 15M/30.
- All positions of one side go through the tiers together, priced at the last change of that side; each position still shows what it would hold alone, at its own last change.
- The last tier goes on past its end. The account's leverage caps every tier.

## Decisions

- **One delay, `--delay` in milliseconds.** What a strategy sends takes effect that much later, at the last quote of its product by then. Two orders of one exchange wait for each other, as live, so the second takes twice as long. A stop, a target or a waiting order fills that much after the tick that reached it.
- **The answer comes at once, stamped with its moment.** Live, Python is held while an exchange runs and hears the ticks of that time afterwards; so what a strategy adds in answer leaves at the moment of that answer, never before it.
- **What is not in force yet cannot be reached:** a position or a waiting order is looked at from its own moment on.
- **It needs every tick:** with a coarser `--resolution` it is refused at the start.
- **A stop-out fills at its tick,** with slippage but no delay: nothing was measured.
- **Slippage is a fourth cost beside spread, commission and swap:** `Points`, `Percentage`, `Random`, `Impact` (points by the square root of the lots) and `Off`. It always costs, and never takes a target or a limit order beyond its level.
- **`SlippagePnL`** is what a deal lost between the price asked and the price got, delay included. Like the spread's it is already inside the gross result. It appears only when a run models it, and is not stored in the database.
- **Four classes,** `SpreadAPI`, `CommissionAPI`, `SwapAPI` and `SlippageAPI`, in `Library/System/Cost.py`. An engine takes today's tuples or an object, so a new model is one subclass.

## Tasks

| # | What | Proof |
|---|---|---|
| 1 | Leverage tiers: `ContractAPI.margin`, the engine's margin by side, what an order adds to it in the limits and the portfolio | The probe's figures, to the cent |
| 2 | Spread, commission and swap as classes | Every golden identical |
| 3 | Slippage: the class, the fills, the flags, the column and its row in the report | By hand for each type; a target never beyond its level; the gross and the column add up |
| 4 | Delay | By hand on a small tape: market, reversal, stop, target, waiting order, two mandates; no price known before its time |
| 5 | The demo since 17/12 against its twin with both on | The 4,608 USD between them explained within what was measured |
| 6 | Review, documents, whole suite and goldens, push, cleanup | |