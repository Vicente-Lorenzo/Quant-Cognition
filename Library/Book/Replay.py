"""
Replay of a broker account's mirror: `ReplayAPI` rebuilds positions, closes and equity curves from the stored orders, positions, trades and cash flows by running them through `BookAPI` over the tick tape.

The mirror's derivations never have a second implementation: every figure comes from the book.
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
from typing import Union

from Library.Database.Dataframe import np
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Market.Bar import BarAPI
from Library.Market.Download import DownloadAPI
from Library.Market.Price import Direction
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Book.Account import AccountAPI
from Library.Book.Cashflow import CashflowAPI
from Library.Book.Order import OrderAPI
from Library.Book.Book import BookAPI
from Library.Book.Position import PositionAPI, PositionType
from Library.Book.Trade import TradeAPI
from Library.Statistic.Curve import CurveAPI
from Library.Universe.Security import SecurityAPI
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Datetime import datetime_to_epoch, epoch_to_datetime, utc_now
from Library.Utility.Typing import MISSING, Missing

class ReplayAPI:
    """
    Replays one security's mirrored trades over its tape and derives the account's balance and equity curves.

    The static methods read and reshape the mirror; `replay` walks the tape, bar by bar, opening, changing, closing and
    charging swap at the instant each event happened, so a position's excursions see exactly its holding window.
    """

    def __init__(self, db: PostgresDatabaseAPI, security: SecurityAPI, asset: str, timeframe: TimeframeAPI, readers: int = 8) -> None:
        """
        Args:
            db: The database.
            security: The security.
            asset: The account currency.
            timeframe: The bar timeframe of the replay.
            readers: The workers that read the tape.
        """
        self._db_ = db
        self._security_ = security
        self._asset_ = asset
        self._timeframe_ = timeframe
        self._readers_ = readers
        self._tape_ = None
        self._sources_ = (None, None)

    def _load_(self, start: datetime, stop: datetime) -> tuple[list[BarAPI], list[tuple[int, int]]]:
        """
        Loads the tape and the bars of a period.

        Args:
            start: The start.
            stop: The end.

        Returns:
            The bars and the first and last tape index of each; empty when the tape has no ticks.
        """
        tape, frame = TapeAPI.span(self._db_, self._security_.UID, self._timeframe_, start, stop, workers=self._readers_)
        if not tape.Stamps.size or not frame.height: return [], []
        quote = TapeAPI.source(self._db_, self._security_, self._security_.Ticker.QuoteAsset, self._asset_, tape, workers=self._readers_)
        self._tape_, self._sources_ = tape, (None, quote)
        bars = [BarAPI.row(row, self._security_, self._timeframe_) for row in tape.materialize(frame, self._timeframe_, None, quote).to_dicts()]
        return bars, list(zip(frame["Open"].to_list(), frame["Close"].to_list()))

    def _ticks_(self, first: int, last: int) -> list[TickAPI]:
        """
        Picks the ticks of a tape slice that matter to a mark: the first and the last, and the highest and lowest ask and bid.

        Args:
            first: The first tape index.
            last: The index after the last.

        Returns:
            The ticks in time order, with their conversion rates.
        """
        if last <= first: return []
        tape = self._tape_
        asks, bids = tape.Asks[first:last], tape.Bids[first:last]
        index = np.unique(first + np.array([0, int(np.argmax(asks)), int(np.argmax(bids)), int(np.argmin(asks)), int(np.argmin(bids)), last - first - 1]))
        stamps = tape.Stamps[index]
        base, quote = TapeAPI.rates(stamps, self._sources_[0]), TapeAPI.rates(stamps, self._sources_[1])
        return [TickAPI(Security=self._security_, Timestamp=epoch_to_datetime(int(stamps[k])), Ask=float(tape.Asks[i]), Bid=float(tape.Bids[i]),
                        AskBaseConversion=float(base[0][k]), BidBaseConversion=float(base[1][k]), AskQuoteConversion=float(quote[0][k]), BidQuoteConversion=float(quote[1][k]))
                for k, i in enumerate(index)]

    def _quote_(self, moment: int) -> tuple[float, float, float]:
        """
        Reads the market at a moment.

        Args:
            moment: The time as an epoch.

        Returns:
            The ask, the bid and the rate from the quote currency to the account's; 1 when the rate is unknown.
        """
        tape = self._tape_
        index = max(int(np.searchsorted(tape.Stamps, moment, side="right")) - 1, 0)
        rate = float(TapeAPI.rates(np.array([moment], dtype=np.int64), self._sources_[1])[1][0])
        return float(tape.Asks[index]), float(tape.Bids[index]), rate if rate == rate else 1.0

    def _spread_(self, moment: datetime, volume: float) -> float:
        """
        Computes what the spread costs on a volume at a moment.

        Args:
            moment: The time.
            volume: The volume.

        Returns:
            The cost in the account currency, negative.
        """
        ask, bid, rate = self._quote_(datetime_to_epoch(moment))
        return (bid - ask) * volume * rate

    def _open_(self, book: BookAPI, position: PositionAPI) -> None:
        """
        Opens a position charged with its entry spread.

        Args:
            book: The book.
            position: The position.
        """
        position.SpreadPnL = self._spread_(position.EntryTimestamp.DateTime, position.Volume)
        book.open_position(None, position)

    def _change_(self, book: BookAPI, moment: datetime, position: PositionAPI) -> None:
        """
        Applies a change of a position: a position not yet held opens, otherwise the spread of the added volume is charged and the swap carried.

        Args:
            book: The book.
            moment: The time of the change.
            position: The position as it stands after the change.
        """
        held = book.position(position.UID)
        if held is None: return self._open_(book, position)
        added = position.Volume - held.Volume
        position.SpreadPnL = (held.SpreadPnL.PnL if held.SpreadPnL else 0.0) + self._spread_(moment, added)
        position.SwapPnL = held.SwapPnL.PnL if held.SwapPnL else 0.0
        book.modify_position(position)

    @staticmethod
    def _share_(value, volume: float, total: float) -> float:
        """
        Takes a part of a P&L record in proportion to a volume.

        Args:
            value: The record, or None.
            volume: The volume of the part.
            total: The volume of the whole.
        """
        return (value.PnL if value else 0.0) * volume / total if total else 0.0

    def _close_(self, book: BookAPI, trade: TradeAPI, remaining: Union[PositionAPI, None]) -> None:
        """
        Closes a position in the book, splitting its spread between the trade and what remains.

        Args:
            book: The book.
            trade: The trade of the close.
            remaining: What stays open, or None when the close is whole.
        """
        held = book.position(trade.Position.UID)
        trade.SpreadPnL = self._share_(held.SpreadPnL, trade.Volume, held.Volume)
        if remaining is not None:
            for name in ("CommissionPnL", "SpreadPnL", "SwapPnL"): setattr(remaining, name, self._share_(getattr(held, name), remaining.Volume, held.Volume))
        book.close_position(trade.Position.UID, remaining, trade)

    def _roll_(self, book: BookAPI, moment: int, days: int) -> None:
        """
        Charges the swap of one rollover on every position opened before it.

        Args:
            book: The book.
            moment: The time of the rollover as an epoch.
            days: The days of swap the rollover charges.
        """
        contract = self._security_.Contract
        if contract is None: return
        _, bid, rate = self._quote_(moment)
        skip = int(contract.SwapSkip or 0)
        for position in book.BuyPositions + book.SellPositions:
            if skip and len(contract.rolls(position.EntryTimestamp.DateTime, epoch_to_datetime(moment))) < skip: continue
            if datetime_to_epoch(position.EntryTimestamp.DateTime) < moment: book.charge(position, swap=contract.swap(position.IsLong, position.Volume, bid, days) * rate)

    @staticmethod
    def facts(db: PostgresDatabaseAPI, account: int) -> list[tuple[datetime, float, float]]:
        """
        Reads every balance change of an account.

        Args:
            db: The database.
            account: The account.

        Returns:
            The (time, balance before, balance after) of every cash flow and every close.
        """
        flows = db.records(schema=CashflowAPI.Schema, table=CashflowAPI.Table, condition='"Account" = :account:', parameters={"account": account})
        closes = db.records(schema=TradeAPI.Schema, table=TradeAPI.Table, condition='"Account" = :account: AND "ExitBalance" IS NOT NULL AND "NetPnL" IS NOT NULL', parameters={"account": account})
        return [(row["Timestamp"], row["Balance"] - row["Delta"], row["Balance"]) for row in flows] + [(row["ExitTimestamp"], row["ExitBalance"] - row["NetPnL"], row["ExitBalance"]) for row in closes]

    @staticmethod
    def balance(facts: list[tuple[datetime, float, float]]):
        """
        Builds a function that gives the balance at any moment.

        Args:
            facts: The balance changes.

        Returns:
            A function of a time: the balance after the last change at or before it, the first balance before them all, None without facts.
        """
        ordered = sorted(facts, key=lambda fact: fact[0])
        stamps = [fact[0] for fact in ordered]
        def at(moment: datetime) -> Union[float, None]:
            """Returns the balance at a moment."""
            if not ordered: return None
            index = bisect_right(stamps, moment)
            return ordered[index - 1][2] if index else ordered[0][1]
        return at

    @staticmethod
    def orders(db: PostgresDatabaseAPI, account: int, positions: list) -> list[dict]:
        """
        Reads the orders of positions.

        Args:
            db: The database.
            account: The account.
            positions: The UIDs of the positions.
        """
        return db.records(schema=OrderAPI.Schema, table=OrderAPI.Table, condition='"Account" = :account: AND "Position" = ANY(:positions:)', parameters={"account": account, "positions": sorted(positions)}) if positions else []

    @staticmethod
    def _position_(uid: int, security: SecurityAPI, side: str, volume: float, entry: datetime, price: float, commission: float = 0.0, stop: Union[float, None] = None, take: Union[float, None] = None, label: Union[str, None] = None) -> PositionAPI:
        """
        Builds an open position with its commission charged.

        Args:
            uid: The UID.
            security: The security.
            side: `Buy` or `Sell`.
            volume: The volume.
            entry: The entry time.
            price: The entry price.
            commission: The commission charged so far.
            stop: The stop loss price.
            take: The take profit price.
            label: The label.
        """
        return PositionAPI(UID=uid, Security=security, Type=PositionType.Normal, Direction=Direction[side], Volume=volume, EntryTimestamp=entry, EntryPrice=price, StopLossPrice=stop, TakeProfitPrice=take,
                           GrossPnL=0.0, CommissionPnL=commission, SwapPnL=0.0, NetPnL=commission, Label=label)

    @staticmethod
    def _trade_(row: dict, security: SecurityAPI) -> TradeAPI:
        """
        Builds a trade from a stored row.

        Args:
            row: The row.
            security: The security.
        """
        return TradeAPI(UID=row["UID"], Position=row["Position"], Security=security, Type=PositionType.Normal, Direction=Direction[row["Direction"]], Volume=row["Volume"], EntryTimestamp=row["EntryTimestamp"],
                        EntryPrice=row["EntryPrice"], ExitTimestamp=row["ExitTimestamp"], ExitPrice=row["ExitPrice"], GrossPnL=row["GrossPnL"], CommissionPnL=row["CommissionPnL"], SwapPnL=row["SwapPnL"], NetPnL=row["NetPnL"])

    @staticmethod
    def _rate_(trades: list[dict], live: Union[dict, None]) -> float:
        """
        Estimates the commission per unit of volume of one side: half of the round trip of the closed trades, or the live position's own.

        Args:
            trades: The closed trades of the position.
            live: The position's row while open, if any.
        """
        closed = sum(row["Volume"] for row in trades)
        if closed: return sum(row["CommissionPnL"] or 0.0 for row in trades) / closed / 2.0
        return (live.get("CommissionPnL") or 0.0) / live["Volume"] if live and live.get("Volume") else 0.0

    @staticmethod
    def _fills_(orders: list[dict]) -> dict[int, list[dict]]:
        """
        Groups the executed orders by position, in time order.

        Args:
            orders: The order rows.
        """
        fills = {}
        for row in sorted(orders, key=lambda row: (row.get("LastUpdateTimestamp") or row["EntryTimestamp"], row["UID"])):
            if row.get("Position") is not None and row.get("ExecutedVolume") and row.get("ExecutionPrice") is not None: fills.setdefault(row["Position"], []).append(row)
        return fills

    @staticmethod
    def _netted_(fills: list[dict]) -> bool:
        """
        Tells whether a position's fills show a netted position: one that increases or flips.

        Args:
            fills: The fills in time order.
        """
        side, volume = None, 0.0
        for fill in fills:
            if side is not None and (fill["Direction"] == side or fill["ExecutedVolume"] > volume + 1e-9): return True
            side, volume = (fill["Direction"], fill["ExecutedVolume"]) if side is None else (side, volume - fill["ExecutedVolume"])
            if volume <= 1e-9: side, volume = None, 0.0
        return False

    @classmethod
    def _net_(cls, uid: int, security: SecurityAPI, fills: list[dict], trades: list[dict], rate: float, label: Union[str, None], opened: dict, closes: list, changes: list) -> None:
        """
        Rebuilds a netted position from its fills as increases, reductions and flips, through the same book logic.

        Each reduction takes the broker's closing deal for its order, matched by order or, failing that, by time. The
        results are added to `opened`, `closes` and `changes`.

        Args:
            uid: The position UID.
            security: The security.
            fills: The fills in time order.
            trades: The position's closing deals.
            rate: The commission per unit of volume.
            label: The label.
            opened: The positions opened, by UID.
            closes: The closes, as the trade and what remains.
            changes: The changes in volume, as the time and the position after.
        """
        pending, side, volume, entry, start = list(trades), None, 0.0, 0.0, None
        for fill in fills:
            moment, quantity, direction, price = fill.get("LastUpdateTimestamp") or fill["EntryTimestamp"], fill["ExecutedVolume"], fill["Direction"], fill["ExecutionPrice"]
            if side is None or direction == side:
                entry, start = (entry * volume + price * quantity) / (volume + quantity), start if side is not None else moment
                side, volume = direction, volume + quantity
                position = cls._position_(uid, security, side, volume, start, entry, commission=rate * volume, label=label)
                if uid in opened: changes.append((moment, position))
                else: opened[uid] = position
                continue
            matched = [row for row in pending if row.get("Order") == fill["UID"]] or [row for row in pending if abs((row["ExitTimestamp"] - moment).total_seconds()) < 5.0]
            closed = sum(row["Volume"] for row in matched) if matched else min(quantity, volume)
            for row in matched:
                pending.remove(row)
                volume -= row["Volume"]
                closes.append((cls._trade_(row, security), cls._position_(uid, security, side, volume, start, entry, label=label) if volume > 1e-9 else None))
            if not matched: volume -= closed
            if volume > 1e-9: continue
            if quantity - closed > 1e-9:
                side, volume, entry, start = direction, quantity - closed, price, moment
                changes.append((moment, cls._position_(uid, security, side, volume, start, entry, commission=rate * volume, label=label)))
            else: side, volume, entry, start = None, 0.0, 0.0, None

    @classmethod
    def book(cls, security: SecurityAPI, trades: list[dict], positions: list[dict], orders: list[dict] = ()) -> tuple[dict, list[tuple[TradeAPI, Union[PositionAPI, None]]], list[tuple[datetime, PositionAPI]]]:
        """
        Derives the positions, closes and changes of a security from its mirrored rows.

        Args:
            security: The security.
            trades: The trade rows.
            positions: The position rows.
            orders: The order rows; a position whose fills increase or flip is rebuilt from them.

        Returns:
            The opened positions by UID, the closes as the trade and what remains open after it, and the changes as the time and the position.
        """
        rows = sorted(trades, key=lambda row: (row["ExitTimestamp"], row["UID"]))
        live = {row["UID"]: row for row in positions}
        fills = cls._fills_(orders)
        netted = {uid for uid, own in fills.items() if cls._netted_(own)}
        opened, closes, changes = {}, [], []
        for uid in sorted(netted):
            own = [row for row in rows if row["Position"] == uid]
            label = next((row.get("Label") for row in own + ([live[uid]] if uid in live else []) if row.get("Label")), None)
            cls._net_(uid, security, fills[uid], own, cls._rate_(own, live.get(uid)), label, opened, closes, changes)
        rows = [row for row in rows if row["Position"] not in netted]
        volumes = {}
        for row in rows: volumes[row["Position"]] = volumes.get(row["Position"], 0.0) + row["Volume"]
        for row in positions:
            if row["UID"] not in netted: volumes[row["UID"]] = volumes.get(row["UID"], 0.0) + row["Volume"]
        first = {}
        for row in rows + [{**row, "Position": row["UID"]} for row in positions if row["UID"] not in netted]: first.setdefault(row["Position"], row)
        for uid, row in first.items():
            if row["EntryTimestamp"] is None: continue
            rate = cls._rate_([other for other in rows if other["Position"] == uid], live.get(uid))
            opened[uid] = cls._position_(uid, security, row["Direction"], volumes[uid], row["EntryTimestamp"], row["EntryPrice"], commission=rate * volumes[uid], stop=row.get("StopLossPrice"), take=row.get("TakeProfitPrice"), label=row.get("Label"))
        left = dict(volumes)
        for row in rows:
            if row["Position"] not in opened: continue
            left[row["Position"]] -= row["Volume"]
            remaining = cls._position_(row["Position"], security, row["Direction"], left[row["Position"]], row["EntryTimestamp"], row["EntryPrice"]) if left[row["Position"]] > 1e-9 else None
            closes.append((cls._trade_(row, security), remaining))
        return opened, closes, changes

    @staticmethod
    def _events_(positions: list[PositionAPI], closes: list[tuple[TradeAPI, Union[PositionAPI, None]]], changes: list[tuple[datetime, PositionAPI]], rolls: list[tuple[datetime, int]]) -> list[tuple]:
        """
        Orders what happens to the book by time: opens, then closes, then changes, then swap rolls at the same instant.

        Args:
            positions: The positions to open.
            closes: The closes.
            changes: The changes of volume.
            rolls: The rollovers.

        Returns:
            The events as (epoch, kind, UID, item, extra).
        """
        opens = [(datetime_to_epoch(position.EntryTimestamp.DateTime), 0, position.UID, position, None) for position in positions]
        shuts = [(datetime_to_epoch(trade.ExitTimestamp.DateTime), 1, trade.UID, trade, remaining) for trade, remaining in closes]
        moves = [(datetime_to_epoch(moment), 2, position.UID, position, moment) for moment, position in changes]
        charges = [(datetime_to_epoch(moment), 3, 0, days, None) for moment, days in rolls]
        return sorted(opens + shuts + moves + charges, key=lambda event: event[:3])

    def replay(self, account: AccountAPI, positions: list[PositionAPI], closes: list[tuple[TradeAPI, Union[PositionAPI, None]]], balance, start: datetime, stop: datetime, marks: Union[list, None] = None, changes: list = ()) -> BookAPI:
        """
        Walks the tape and plays the events into a fresh book.

        Args:
            account: The account the book starts from; its balance follows `balance`.
            positions: The positions to open.
            closes: The closes.
            balance: A function of a time that gives the account's balance, as `balance` builds it.
            start: The start of the replay.
            stop: The end of the replay.
            marks: A list to append (bar time, bar end, unrealized P&L) to after every bar.
            changes: The changes of volume.

        Returns:
            The book.
        """
        book = BookAPI()
        book.Security = self._security_
        book.init_data(account)
        bars, spans = self._load_(start, stop)
        rolls = self._security_.Contract.rolls(start, stop) if self._security_.Contract is not None else []
        events, cursor = self._events_(positions, closes, changes, rolls), 0
        stamps = self._tape_.Stamps if self._tape_ is not None else np.empty(0, dtype=np.int64)
        for index, bar in enumerate(bars):
            first, last = spans[index][0], spans[index][1] + 1
            if cursor >= len(events) or events[cursor][0] > int(stamps[last - 1]): book.update_data(bar)
            else:
                position = first
                while cursor < len(events) and events[cursor][0] <= int(stamps[last - 1]):
                    moment, kind, _, item, extra = events[cursor]
                    cursor += 1
                    # A close is cut after the tick at its instant so the trade sees it, an open before it
                    cut = int(np.searchsorted(stamps, moment, side="right" if kind == 1 else "left"))
                    for tick in self._ticks_(position, max(position, cut)): book.update_data(tick)
                    position = max(position, cut)
                    known = balance(epoch_to_datetime(moment))
                    if known is not None: account.Balance = known
                    if kind == 0: self._open_(book, item)
                    elif kind == 1:
                        if item.Position is not None and book.position(item.Position.UID) is not None: self._close_(book, item, extra)
                    elif kind == 2: self._change_(book, extra, item)
                    # Swap is charged at the roll instant, after the opens and closes of the same moment
                    else: self._roll_(book, moment, item)
                for tick in self._ticks_(position, last): book.update_data(tick)
            if marks is not None: marks.append((bar.Timestamp.DateTime, epoch_to_datetime(int(stamps[last - 1])), book.UnrealizedPnL))
        return book

    @staticmethod
    def derived(item: Union[PositionAPI, TradeAPI]) -> dict:
        """
        Derives what the mirror stores for a position or a trade: balances, target P&Ls, spread and excursions.

        A trade the book did not mark takes its exit as both extremes.

        Args:
            item: The position or the trade, after a replay.
        """
        price = lambda value: value.Price if value is not None else None
        pnl = lambda value: value.PnL if value is not None else None
        unmarked = isinstance(item, TradeAPI) and item.MaxEquityDrawdownPrice is None
        exit, net = (price(item.ExitPrice), pnl(item.NetPnL)) if unmarked else (None, None)
        return {"EntryBalance": item.EntryBalance, "MidBalance": item.MidBalance, "StopLossPnL": pnl(item.StopLossPnL), "TakeProfitPnL": pnl(item.TakeProfitPnL), "SpreadPnL": pnl(item.SpreadPnL),
                "MaxEquityDrawdownPrice": exit if unmarked else price(item.MaxEquityDrawdownPrice), "MaxEquityRunupPrice": exit if unmarked else price(item.MaxEquityRunupPrice),
                "MaxEquityDrawdownPnL": net if unmarked else pnl(item.MaxEquityDrawdownPnL), "MaxEquityRunupPnL": net if unmarked else pnl(item.MaxEquityRunupPnL)}

    @staticmethod
    def _unrealized_(marks: list[tuple], grid: list[datetime]) -> list[float]:
        """
        Reads the unrealized P&L at each time of a grid: the last mark at or before it, 0 outside the marked window.

        Args:
            marks: The marks of one security.
            grid: The times.
        """
        stamps, values, window = [mark[0] for mark in marks], [mark[2] for mark in marks], (marks[0][0], marks[-1][0])
        return [values[bisect_right(stamps, stamp) - 1] if window[0] <= stamp <= window[1] else 0.0 for stamp in grid]

    @classmethod
    def curves(cls, db: PostgresDatabaseAPI, account: int, asset: str, timeframe: TimeframeAPI, label: Union[str, Missing] = MISSING, readers: int = 8) -> tuple[list, list, list, CurveAPI, list]:
        """
        Builds the balance and the equity per bar close of an account, or of one run's trades.

        Each security is replayed over its tape and its unrealized P&L is added to the balance. A security the tape does
        not cover is skipped and reported.

        Args:
            db: The database.
            account: The account.
            asset: The account currency.
            timeframe: The bar timeframe.
            label: The run's label to restrict to; every trade of the account when not given.
            readers: The workers that read the tape.

        Returns:
            The times, the balance and the equity at each, the equity curve and the skipped securities with the reason.
        """
        condition, parameters = '"Account" = :account: AND "Security" IS NOT NULL', {"account": account}
        if label is not MISSING: condition, parameters = f'{condition} AND "Label" = :label:', {**parameters, "label": label}
        trades = db.records(schema=TradeAPI.Schema, table=TradeAPI.Table, condition=condition, parameters=parameters)
        positions = db.records(schema=PositionAPI.Schema, table=PositionAPI.Table, condition=condition, parameters=parameters)
        orders = cls.orders(db, account, {row["Position"] for row in trades} | {row["UID"] for row in positions})
        balance = cls.balance(cls.facts(db, account))
        if label is not MISSING:
            entries = [row["EntryTimestamp"] for row in trades + positions if row["EntryTimestamp"] is not None]
            origin = (balance(min(entries)) if entries else None) or 0.0
            exits = sorted((row["ExitTimestamp"], row["NetPnL"] or 0.0) for row in trades)
            stamps, sums = [stamp for stamp, _ in exits], list(np.cumsum([net for _, net in exits])) if exits else []
            balance = lambda moment: origin + (float(sums[bisect_right(stamps, moment) - 1]) if bisect_right(stamps, moment) else 0.0)
        marks, skipped = [], []
        # Securities replay one after the other and their marks are summed afterwards
        for uid in sorted({row["Security"] for row in trades + positions}):
            security = SecurityAPI(UID=uid, db=db, autoload=True)
            opened, closes, changes = cls.book(security, [row for row in trades if row["Security"] == uid], [row for row in positions if row["Security"] == uid], [row for row in orders if row["Security"] == uid])
            if not opened: continue
            through = DownloadAPI.through(db, uid)
            if through is None:
                skipped.append(f"{security.Ticker.UID} (Not tracked)")
                continue
            start = min(position.EntryTimestamp.DateTime for position in opened.values())
            stop = max([trade.ExitTimestamp.DateTime for trade, _ in closes] + ([min(utc_now(), through)] if any(row["Security"] == uid for row in positions) else []), default=start)
            own = []
            try: cls(db, security, asset, timeframe, readers=readers).replay(AccountAPI(UID=account, Asset=asset, Balance=0.0), list(opened.values()), closes, lambda moment: None, start, stop, marks=own, changes=changes)
            except ValueError as error:
                skipped.append(f"{security.Ticker.UID} ({error})")
                continue
            if own: marks.append(own)
        grid = sorted({mark[0] for own in marks for mark in own})
        ends = {}
        for own in marks:
            for stamp, end, _ in own: ends[stamp] = max(ends.get(stamp, end), end)
        unrealized = [cls._unrealized_(own, grid) for own in marks]
        balances = [balance(ends[stamp]) or 0.0 for stamp in grid]
        equities = [balances[index] + sum(values[index] for values in unrealized) for index in range(len(grid))]
        curve = CurveAPI()
        for stamp, equity in zip(grid, equities):
            curve.record(stamp, equity)
            curve.observe(equity)
        return grid, balances, equities, curve, skipped