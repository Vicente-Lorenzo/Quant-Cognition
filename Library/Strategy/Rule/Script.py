"""The scripted strategy: runs a fixed list of steps on given bars to exercise positions and orders on purpose.

Main class: `ScriptStrategyAPI`. Each step reads `<bar> <verb> <arguments> [options]` and runs on that bar number counted from the first closed bar.
"""
from __future__ import annotations

from typing import ClassVar, Union, TYPE_CHECKING
from datetime import timedelta

import Library.Protocol.Action as Actions
from Library.Engine import MachineAPI
from Library.Market.Price import Direction
from Library.Book.Order import OrderType
from Library.Book.Position import PositionType
from Library.Protocol.Update import UpdateID, BarUpdateAPI
from Library.Strategy.Strategy import StrategyAPI

if TYPE_CHECKING:
    from Library.Utility.Parameter import Parameter

class ScriptStrategyAPI(StrategyAPI):
    """
    Places, moves, resizes, protects, cancels and closes positions and orders at scripted bars, with no indicator or risk logic.

    The `Script` signal parameter lists the steps. Positions and orders are referred to as `P<n>` and `O<n>`, the n-th one opened or placed by the script.
    Prices are given as pips from the current bid or ask. `Defaults` holds an example script.
    """

    Defaults: ClassVar[dict] = {
        "Realtime": {
            'FundamentalManagement': None,
            'MarketManagement': None,
            'MoneyManagement': None,
            'PortfolioManagement': {
                'PositionMode': ['Native'],
            },
            'RiskManagement': None,
            'SentimentalManagement': None,
            'SignalManagement': {
                'Script': ['2 Buy 10000 Stop 30 Target 60', '4 Increase P1 20000', '6 StopLoss P1 15', '8 Decrease P1 15000', '10 Sell 10000', '12 TakeProfit P2 20', '14 Close P1',
                           '16 BuyLimit 10000 10 Stop 20 Target 40', '16 SellStop 10000 10 Stop 20 Target 40', '18 Move O1 5', '20 Volume O2 20000', '22 Cancel O2', '30 Close P2'],
            },
            'TechnicalManagement': None,
        },
    }

    def __init__(self,
                 money_management: Parameter,
                 risk_management: Parameter,
                 signal_management: Parameter,
                 technical_management: Parameter,
                 fundamental_management: Parameter,
                 sentimental_management: Parameter,
                 portfolio_management: Parameter,
                 market_management: Union[Parameter, None] = None) -> None:
        """
        Parses the script into its steps by bar number.

        Args:
            money_management: The money parameters.
            risk_management: The risk parameters.
            signal_management: The signal parameters; its `Script` entry lists the steps.
            technical_management: The technical indicator parameters.
            fundamental_management: The fundamental indicator parameters.
            sentimental_management: The sentimental indicator parameters.
            portfolio_management: The portfolio parameters.
            market_management: The market declaration; None for the run's own security alone.
        """
        super().__init__(money_management, risk_management, signal_management, technical_management, fundamental_management, sentimental_management, portfolio_management, market_management)
        self._script_: dict[int, list[list[str]]] = {}
        for step in (self.SignalManagement.Script if self.SignalManagement else None) or []:
            bar, *words = str(step).split()
            self._script_.setdefault(int(bar), []).append(words)
        self._count_: int = 0
        self._opened_: list[int] = []
        self._placed_: list[int] = []

    @staticmethod
    def _options_(words: list[str]) -> tuple[list[str], dict]:
        """
        Splits the words of a step into its arguments and its options.

        Args:
            words: The words after the verb.

        Returns:
            The positional arguments (before the first option word) and the options: `Stop`, `Target` and `Expiry` take a number (or `None`),
            `Trail` is a flag and `On` takes a security.
        """
        cut = next((index for index, word in enumerate(words) if word in ("Stop", "Target", "Expiry", "Trail", "On")), len(words))
        options, index = {}, cut
        while index < len(words):
            if words[index] == "Trail": options["Trail"], index = True, index + 1
            elif words[index] == "On": options["On"], index = words[index + 1], index + 2
            else: options[words[index]], index = None if words[index + 1] == "None" else float(words[index + 1]), index + 2
        return words[:cut], options

    @staticmethod
    def _round_(update: BarUpdateAPI, price: float) -> float:
        """
        Rounds a price to the digits of the security.

        Args:
            update: The bar update carrying the security.
            price: The price.

        Returns:
            The rounded price.
        """
        return round(price, update.Book.Security.Contract.Digits)

    @staticmethod
    def _pips_(update: BarUpdateAPI, pips: float) -> float:
        """
        Converts pips to a price distance.

        Args:
            update: The bar update carrying the security.
            pips: The distance in pips.

        Returns:
            The distance in price units.
        """
        return pips * update.Book.Security.Contract.PipSize

    def _protect_(self, update: BarUpdateAPI, side: str, price: float, pips: Union[float, None], loss: bool) -> Union[float, None]:
        """
        Computes a stop-loss or take-profit price from a reference price.

        Args:
            update: The bar update carrying the security.
            side: `Buy` or `Sell`.
            price: The reference price.
            pips: The distance in pips; None for no level.
            loss: True for the stop-loss (against the position), False for the take-profit.

        Returns:
            The rounded price, or None when no distance is given.
        """
        if pips is None: return None
        sign = (-1.0 if loss else 1.0) * (1.0 if side == "Buy" else -1.0)
        return self._round_(update, price + sign * self._pips_(update, pips))

    def _trigger_(self, update: BarUpdateAPI, side: str, kind: str, offset: float) -> float:
        """
        Computes the trigger price of a pending order from the current quote.

        A buy limit and a sell stop trigger below the reference (the ask for a buy, the bid for a sell), a buy stop and a sell limit above it.

        Args:
            update: The bar update carrying the closing quote.
            side: `Buy` or `Sell`.
            kind: `Limit`, `Stop` or `StopLimit`.
            offset: The distance from the reference in pips.

        Returns:
            The rounded trigger price.
        """
        bid, ask = update.Bar.ClosePoint.Bid.Price, update.Bar.ClosePoint.Ask.Price
        below = (kind == "Limit") == (side == "Buy")
        reference = ask if side == "Buy" else bid
        return self._round_(update, reference - self._pips_(update, offset) if below else reference + self._pips_(update, offset))

    def _limit_(self, update: BarUpdateAPI, side: str, stop: float, distance: float) -> float:
        """
        Computes the limit price of a stop-limit order from its stop price.

        Args:
            update: The bar update carrying the security.
            side: `Buy` or `Sell`.
            stop: The stop price.
            distance: The distance in pips: above the stop for a buy, below it for a sell.

        Returns:
            The rounded limit price.
        """
        return self._round_(update, stop + self._pips_(update, distance) if side == "Buy" else stop - self._pips_(update, distance))

    def _position_(self, update: BarUpdateAPI, reference: str):
        """
        Resolves a position reference.

        Args:
            update: The bar update carrying the book.
            reference: `P<n>`, the n-th position the script opened.

        Returns:
            The position, or None when the script has not opened that many.
        """
        index = int(reference[1:]) - 1
        return update.Book.position(self._opened_[index]) if index < len(self._opened_) else None

    def _order_(self, update: BarUpdateAPI, reference: str):
        """
        Resolves an order reference.

        Args:
            update: The bar update carrying the book.
            reference: `O<n>`, the n-th order the script placed.

        Returns:
            The order, or None when the script has not placed that many.
        """
        index = int(reference[1:]) - 1
        return update.Book.order(self._placed_[index]) if index < len(self._placed_) else None

    @staticmethod
    def _kind_(order) -> str:
        """
        Names the kind of an order.

        Args:
            order: The order.

        Returns:
            `Limit`, `Stop` or `StopLimit`.
        """
        return {OrderType.Limit: "Limit", OrderType.Stop: "Stop", OrderType.StopLimit: "StopLimit"}[order.OrderType]

    @staticmethod
    def _target_(order) -> float:
        """
        Returns the trigger price of an order.

        Args:
            order: The order.

        Returns:
            The limit price of a limit order, the stop price of any other.
        """
        return order.LimitPrice.Price if order.OrderType == OrderType.Limit else order.StopPrice.Price

    def _place_(self, update: BarUpdateAPI, verb: str, arguments: list[str], options: dict) -> list:
        """
        Builds the actions that place a pending order.

        Args:
            update: The bar update.
            verb: `Buy` or `Sell` followed by `Limit`, `Stop` or `StopLimit`.
            arguments: The volume, the trigger offset in pips and, for a stop-limit, the limit distance in pips.
            options: The step options: `Stop`, `Target` (pips from the trigger) and `Expiry` (minutes from the bar).

        Returns:
            The open-order action.
        """
        side = "Buy" if verb.startswith("Buy") else "Sell"
        kind, volume = verb[len(side):], float(arguments[0])
        trigger = self._trigger_(update, side, kind, float(arguments[1]))
        stop, target = self._protect_(update, side, trigger, options.get("Stop"), True), self._protect_(update, side, trigger, options.get("Target"), False)
        expiry = update.Bar.Timestamp.DateTime + timedelta(minutes=options["Expiry"]) if options.get("Expiry") else None
        match kind:
            case "Limit": return [getattr(Actions, f"Open{side}LimitOrderActionAPI")(Volume=volume, LimitPrice=trigger, StopLoss=stop, TakeProfit=target, Expiry=expiry)]
            case "Stop": return [getattr(Actions, f"Open{side}StopOrderActionAPI")(Volume=volume, StopPrice=trigger, StopLoss=stop, TakeProfit=target, Expiry=expiry)]
        return [getattr(Actions, f"Open{side}StopLimitOrderActionAPI")(Volume=volume, StopPrice=trigger, LimitPrice=self._limit_(update, side, trigger, float(arguments[2])), StopLoss=stop, TakeProfit=target, Expiry=expiry)]

    def _amend_(self, update: BarUpdateAPI, verb: str, arguments: list[str]) -> list:
        """
        Builds the actions that amend or cancel a placed order.

        Args:
            update: The bar update.
            verb: `Cancel`, `Volume`, `OrderStop`, `OrderTarget`, `Expire`, `Range` or `Move`.
            arguments: The order reference and the new value (pips, volume or minutes; `None` clears a level).

        Returns:
            The amending action, or no actions when the order is not placed yet.
        """
        order = self._order_(update, arguments[0])
        if order is None: return []
        side, kind, uid = order.Direction.name, self._kind_(order), order.UID
        value = float(arguments[1]) if len(arguments) > 1 and arguments[1] != "None" else None
        match verb:
            case "Cancel": return [getattr(Actions, f"Close{side}{kind}OrderActionAPI")(OrderID=uid)]
            case "Volume": return [getattr(Actions, f"Modify{side}{kind}OrderVolumeActionAPI")(OrderID=uid, Volume=value)]
            case "OrderStop": return [getattr(Actions, f"Modify{side}{kind}OrderStopLossActionAPI")(OrderID=uid, StopLoss=self._protect_(update, side, self._target_(order), value, True))]
            case "OrderTarget": return [getattr(Actions, f"Modify{side}{kind}OrderTakeProfitActionAPI")(OrderID=uid, TakeProfit=self._protect_(update, side, self._target_(order), value, False))]
            case "Expire": return [getattr(Actions, f"Modify{side}{kind}OrderExpiryActionAPI")(OrderID=uid, Expiry=None if value is None else update.Bar.Timestamp.DateTime + timedelta(minutes=value))]
            case "Range": return [getattr(Actions, f"Modify{side}StopLimitOrderLimitPriceActionAPI")(OrderID=uid, LimitPrice=self._limit_(update, side, order.StopPrice.Price, value))]
        trigger = self._trigger_(update, side, kind, value)
        if kind == "Limit": return [getattr(Actions, f"Modify{side}LimitOrderLimitPriceActionAPI")(OrderID=uid, LimitPrice=trigger)]
        return [getattr(Actions, f"Modify{side}{kind}OrderStopPriceActionAPI")(OrderID=uid, StopPrice=trigger)]

    def _manage_(self, update: BarUpdateAPI, verb: str, arguments: list[str]) -> list:
        """
        Builds the actions that manage an opened position.

        Args:
            update: The bar update.
            verb: `Close`, `Increase`, `Decrease`, `Resize`, `StopLoss` or `TakeProfit`.
            arguments: The position reference and the volume or the level in pips (`None` clears a level).

        Returns:
            The action, or no actions when the position is not opened yet.
        """
        position = self._position_(update, arguments[0])
        if position is None: return []
        side, uid = position.Direction.name, position.UID
        match verb:
            case "Close": return [getattr(Actions, f"Close{side}PositionActionAPI")(PositionID=uid)]
            case "Increase" | "Decrease": return [getattr(Actions, f"{verb}{side}PositionVolumeActionAPI")(PositionID=uid, Volume=float(arguments[1]))]
            case "Resize": return [getattr(Actions, f"Modify{side}PositionVolumeActionAPI")(PositionID=uid, Volume=float(arguments[1]))]
        price = update.Bar.ClosePoint.Bid.Price if position.Direction == Direction.Buy else update.Bar.ClosePoint.Ask.Price
        level = None if arguments[1] == "None" else self._protect_(update, side, price, float(arguments[1]), verb == "StopLoss")
        if verb == "StopLoss": return [getattr(Actions, f"Modify{side}PositionStopLossActionAPI")(PositionID=uid, StopLoss=level)]
        return [getattr(Actions, f"Modify{side}PositionTakeProfitActionAPI")(PositionID=uid, TakeProfit=level)]

    def _act_(self, update: BarUpdateAPI, words: list[str]) -> list:
        """
        Builds the actions of one step.

        Args:
            update: The bar update.
            words: The step's words after the bar number: the verb, its arguments and its options.

        Returns:
            The actions of the step.

        Raises:
            ValueError: The verb is unknown.
        """
        verb, (arguments, options) = words[0], self._options_(words[1:])
        if verb in ("Buy", "Sell"): return [getattr(Actions, f"Open{verb}PositionActionAPI")(PositionType=PositionType.Normal, Volume=float(arguments[0]), StopLoss=options.get("Stop"), TakeProfit=options.get("Target"), Trailing=bool(options.get("Trail")), Security=options.get("On"))]
        if verb in ("BuyLimit", "SellLimit", "BuyStop", "SellStop", "BuyStopLimit", "SellStopLimit"): return self._place_(update, verb, arguments, options)
        if verb in ("Cancel", "Volume", "OrderStop", "OrderTarget", "Range", "Move", "Expire"): return self._amend_(update, verb, arguments)
        if verb in ("Close", "Increase", "Decrease", "Resize", "StopLoss", "TakeProfit"): return self._manage_(update, verb, arguments)
        raise ValueError(f"Script Step: Refused · Unknown verb {verb}")

    def _remember_position_(self, update) -> None:
        """
        Remembers an opened position so later steps can refer to it.

        Args:
            update: The opened-position update.
        """
        self._opened_.append(update.Position.UID)

    def _remember_order_(self, update) -> None:
        """
        Remembers a placed order so later steps can refer to it.

        Args:
            update: The opened-order update.
        """
        self._placed_.append(update.Order.UID)

    def memory(self) -> dict:
        """
        Snapshots the script state a restart must recover.

        Returns:
            The base snapshot plus the bar count and the positions and orders the script has created.
        """
        return {**super().memory(), "Count": self._count_, "Opened": list(self._opened_), "Placed": list(self._placed_)}

    def recall(self, memory: dict) -> None:
        """
        Restores the script state from a snapshot.

        Args:
            memory: A snapshot taken by `memory`.
        """
        super().recall(memory)
        self._count_ = memory["Count"]
        self._opened_ = list(memory["Opened"])
        self._placed_ = list(memory["Placed"])

    def run(self, update: BarUpdateAPI) -> Union[list, None]:
        """
        Counts a closed bar and runs the steps scripted for it.

        Args:
            update: The bar update.

        Returns:
            The actions of the bar's steps, or None when none is scripted.
        """
        self._count_ += 1
        steps = self._script_.get(self._count_)
        return self._emit_(update, [action for words in steps for action in self._act_(update, words)] if steps else None)

    def risk_management(self) -> None:
        """
        Returns the risk machine.

        Returns:
            None: a script manages no risk.
        """
        return None

    def signal_management(self) -> MachineAPI:
        """
        Builds the signal machine, which runs the script on every closed bar and records the positions and orders it creates.

        Returns:
            The signal machine.
        """
        signal_engine = self.machine("Signal Management")

        initialization = signal_engine.state(name="Initialization")
        running = signal_engine.state(name="Running")
        termination = signal_engine.state(name="Termination", end=True)

        initialization.on(event=UpdateID.Execution, to=running, reason="Initialized")
        initialization.on(event=UpdateID.Shutdown, to=termination, reason="Abruptly Terminated")

        running.on(event=UpdateID.BarClosed, action=self.run)
        running.on(event=UpdateID.OpenedBuyPosition, action=self._remember_position_)
        running.on(event=UpdateID.OpenedSellPosition, action=self._remember_position_)
        running.on(event=UpdateID.OpenedBuyLimitOrder, action=self._remember_order_)
        running.on(event=UpdateID.OpenedSellLimitOrder, action=self._remember_order_)
        running.on(event=UpdateID.OpenedBuyStopOrder, action=self._remember_order_)
        running.on(event=UpdateID.OpenedSellStopOrder, action=self._remember_order_)
        running.on(event=UpdateID.OpenedBuyStopLimitOrder, action=self._remember_order_)
        running.on(event=UpdateID.OpenedSellStopLimitOrder, action=self._remember_order_)
        running.on(event=UpdateID.Shutdown, to=termination, reason="Safely Terminated")

        return signal_engine