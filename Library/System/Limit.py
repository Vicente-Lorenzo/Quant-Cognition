"""Hard limits of a run, live and offline.

`LimitAPI` refuses an action that would break a configured limit and tells when a loss limit is reached. `StandingAPI` is what the
account holds as the limits count it, and `AdditionAPI` what one action adds to it.
"""
import math

from argparse import ArgumentParser, Namespace
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from Library.Book.Account import AccountType
from Library.System.News import NewsAPI
from Library.Utility.Math import EPSILON
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING, Missing

@dataclass(slots=True)
class AdditionAPI:
    """What one action adds to the account, and the quote it was decided on.

    `Volume` is in units and `Assets` are the two currencies its `Exposure` counts against; `Exposure` and `Margin` are in the account's
    currency, `Spread` in pips and `Age` in seconds. `Value` is what it adds of the product `Ticker`, a sale below zero, and `Waits` tells an order that may never fill.
    What closes adds nothing but such a `Value` the other way.
    """

    Assets: tuple = ()
    Volume: float = 0.0
    Exposure: float = 0.0
    Margin: float = 0.0
    Spread: float = 0.0
    Age: float = 0.0
    Ticker: str = ""
    Value: float = 0.0
    Waits: bool = False

@dataclass(slots=True)
class StandingAPI:
    """What the account holds at one moment, as the limits count it: waiting orders count as if they had filled.

    `Exposure` is each currency's, longs and shorts added. `Values` is what is held of each product and `Assess` measures it (`RiskAPI.values`, `RiskAPI.assess`),
    both given only when the value at risk is limited.
    """

    Positions: int = 0
    Equity: float = 0.0
    Margin: float = 0.0
    Exposure: dict = field(default_factory=dict)
    Values: dict = field(default_factory=dict)
    Assess: Union[Callable, Missing] = MISSING

    def _joined_(self, addition: AdditionAPI, waits: bool) -> dict:
        """Returns what is held of each product with what an action adds.

        Args:
            addition: What the action adds.
            waits: Whether it counts only on the days it would lose, since it may not fill.
        """
        held, buying, selling = self.Values.get(addition.Ticker, (0.0, 0.0, 0.0))
        if not waits: held += addition.Value
        elif addition.Value > 0.0: buying += addition.Value
        else: selling -= addition.Value
        return {**self.Values, addition.Ticker: (held, buying, selling)}

    def risk(self, addition: Union[AdditionAPI, None] = None) -> float:
        """Returns the value at risk of what is held, with what an action adds when one is given.

        Args:
            addition: What the action adds.
        """
        return self.Assess(self.Values if addition is None else self._joined_(addition, addition.Waits))[0]

    def grow(self, addition: Union[AdditionAPI, None], opening: bool) -> None:
        """Counts an action let through at once, so those sent together cannot pass a limit together.

        Args:
            addition: What the action adds, or `None` when no limit needs it.
            opening: Whether it takes a place, instead of raising the volume of one.
        """
        if opening: self.Positions += 1
        if addition is None: return
        self.Margin += addition.Margin
        if self.Assess is not MISSING: self.Values = self._joined_(addition, True)
        for asset in addition.Assets: self.Exposure[asset] = self.Exposure.get(asset, 0.0) + addition.Exposure

class LimitAPI:
    """Refuses the actions of a run that raise its exposure and would break its limits.

    They come from the `LimitManagement` section of the parameter file and from flags, which win (`collect`), and are the same offline
    and live. The account has one of these and every mandate another, over what it alone holds, sends and earns (`MandateAPI.Limit`): it is
    held to its own as the account would be had it traded alone. A limit left `None` is not checked:

    - `Volume`: the largest volume of one order. `Positions`: the most open positions and waiting orders.
    - `Exposure`: the most one currency may hold, longs and shorts added, and `Margin`: the most margin used, waiting orders included; both a percent of the equity.
    - `VaR`: the most the account may lose in a day, a percent of the equity, at a confidence and over a number of days (`RiskAPI`). Above it only what lowers it goes; the account's only.
    - `Spread` in pips and `Age` in seconds: the widest and the oldest quote an order may be decided on, the last one the run has seen, and leave on, which the broker side checks.
    - `Requests`: the most a minute may hold. Changes stop too; exits count but always go.
    - `RoundsPerInstant`: how often what was answered may be answered again within one instant, orders and messages alike; the account's only, and kept by `SystemAPI._decide_`.
    - `News`: the smallest impact and the minutes before and after a release of it (`NewsAPI`, kept in the attribute of that name). In between nothing new opens on a product of its currency, the orders waiting are cancelled and, with `Close`, what is held closes; the account's only.
    - `DailyLoss` and `TotalLoss`: a percent of the day's opening balance and of the starting one. Reached, nothing new opens and, with `Close`, everything held closes.

    It follows the balance (`track`) and the equity (`breach`), and remembers the day and
    its opening balance, which a restart restores through `memory` and `recall`.
    """

    def __init__(self, limits: dict) -> None:
        """Reads the limits and starts with no day recorded.

        Args:
            limits: The limits (`collect`), any of which may be absent. `Volume` is in units of the base asset, not lots; `StartBalance`
                is what the total loss counts from (default the first balance seen) and `Zone` the time zone whose midnight starts a day (default `UTC`).
        """
        self._volume_: Union[float, None] = limits.get("Volume")
        self._positions_: Union[int, None] = limits.get("Positions")
        self._daily_, self._daily_closes_ = self._loss_("DailyLoss", limits.get("DailyLoss"))
        self._total_, self._total_closes_ = self._loss_("TotalLoss", limits.get("TotalLoss"))
        self._exposure_: Union[float, None] = limits.get("Exposure")
        self._margin_: Union[float, None] = limits.get("Margin")
        self._spread_: Union[float, None] = limits.get("Spread")
        self._age_: Union[float, None] = limits.get("Age")
        self._requests_: Union[int, None] = limits.get("Requests")
        self._rounds_: Union[int, None] = limits.get("RoundsPerInstant")
        self.News: Union[NewsAPI, None] = NewsAPI(limits["News"]) if limits.get("News") else None
        self.VaR: Union[list, None] = limits.get("VaR")
        self._sent_: deque = deque()
        self._given_: Union[float, None] = limits.get("StartBalance")
        self._start_: Union[float, None] = self._given_
        self._zone_ = ZoneInfo(limits.get("Zone") or "UTC")
        self._measuring_: bool = any(limit is not None for limit in (self._exposure_, self._margin_, self.VaR, self._spread_, self._age_))
        self._active_: bool = self._measuring_ or self.News is not None or any(limit is not None for limit in (self._volume_, self._positions_, self._daily_, self._total_, self._requests_))
        self._day_: Union[date, None] = None
        self._opening_: Union[float, None] = None
        self._balance_: Union[float, None] = None
        self._midnight_: Union[datetime, None] = None
        self._daily_reached_: bool = False
        self._total_reached_: bool = False

    def __bool__(self) -> bool:
        """Tells whether any limit is set that an order is checked against as it leaves."""
        return self._active_

    @property
    def Rounds(self) -> Union[int, None]:
        """How often what was answered may be answered again within one instant, or `None` for as often as it takes."""
        return self._rounds_

    @property
    def Measuring(self) -> bool:
        """Whether a limit needs to know what an action adds and the quote it was decided on."""
        return self._measuring_

    @property
    def Quoting(self) -> bool:
        """Whether the quote an order is decided on, and leaves on, is limited."""
        return self._spread_ is not None or self._age_ is not None

    @property
    def Watching(self) -> bool:
        """Whether a loss limit is set, so the equity must be followed at every tick."""
        return self._daily_ is not None or self._total_ is not None

    @property
    def Reached(self) -> bool:
        """Whether a loss limit has been reached, so nothing more may be opened."""
        return self._daily_reached_ or self._total_reached_

    @property
    def Closing(self) -> bool:
        """Whether a loss limit that closes has been reached, so nothing may stay held."""
        return (self._daily_reached_ and self._daily_closes_) or (self._total_reached_ and self._total_closes_)

    @staticmethod
    def _share_(amount: float, equity: float) -> float:
        """Returns an amount as a percentage of the equity, infinite without any.

        Args:
            amount: The amount.
            equity: The equity.
        """
        return amount / equity * 100.0 if equity > 0.0 else math.inf

    @classmethod
    def _loss_(cls, key: str, value: Union[float, list, tuple, None]) -> tuple[Union[float, None], bool]:
        """Reads a loss limit.

        Args:
            key: Its key, for the refusal.
            value: The percentage, alone or followed by what reaching it does: `Stop` (nothing new opens) or `Close` (what is held closes too).

        Returns:
            The percentage, and whether reaching it closes.

        Raises:
            ValueError: If it is no percentage of a balance that can be lost, or another word follows it.
        """
        if value is None: return None, False
        percent, *action = value if isinstance(value, (list, tuple)) else (value,)
        if action not in ([], ["Stop"], ["Close"]): raise ValueError(f"Limit {key}: Refused · {' '.join(map(str, action))} is not one of Stop · Close")
        if not 0.0 < cls._number_(percent) <= 100.0: raise ValueError(f"Limit {key}: Refused · {percent} is not a percentage above 0 and up to 100")
        return float(percent), action == ["Close"]

    @staticmethod
    def _number_(value: Any) -> float:
        """Reads a number, NaN for anything that is none.

        Args:
            value: What was given.
        """
        try: return math.nan if isinstance(value, bool) else float(value)
        except (TypeError, ValueError): return math.nan

    @classmethod
    def _read_(cls, key: str, kind: type, value: Any) -> Union[float, int, str]:
        """Reads a setting that is not a loss limit.

        Args:
            key: Its key, for the refusal.
            kind: Its type.
            value: What was given for it.

        Raises:
            ValueError: If it is a time zone nobody knows, a negative or endless number, or a part of something counted whole.
        """
        if kind is str:
            try: return ZoneInfo(str(value)).key
            except (ValueError, OSError, ZoneInfoNotFoundError) as error: raise ValueError(f"Limit {key}: Refused · {value} is not a time zone") from error
        number = cls._number_(value)
        if not 0.0 <= number < math.inf or (kind is int and not number.is_integer()): raise ValueError(f"Limit {key}: Refused · {value} is not a {'whole ' if kind is int else ''}number of zero or more")
        return kind(number)

    @classmethod
    def _tail_(cls, value: Any) -> list:
        """Reads the limit on the value at risk.

        Args:
            value: The percent of the equity, alone or followed by the confidence in percent (95) and by the days it is measured over (250).

        Returns:
            The three.

        Raises:
            ValueError: If one of them is no number it can be.
        """
        given = value if isinstance(value, (list, tuple)) else (value,)
        percent, confidence, days = (*map(cls._number_, given[:3]), *(95.0, 250.0)[max(len(given) - 1, 0):])
        if len(given) > 3 or not (0.0 <= percent < math.inf and 0.0 < confidence < 100.0 and 2.0 <= days < math.inf and days.is_integer()):
            raise ValueError(f"Limit VaR: Refused · {' '.join(map(str, given))} is not a percent of the equity, a confidence between 0 and 100 and two days or more")
        return [percent, confidence, int(days)]

    @staticmethod
    def _entries_() -> tuple:
        """Lists every setting as its key in the parameter file, its flag and its type; a `list` is one of several words (`_listed_`)."""
        return (("Volume", "--max-volume", float),
                ("Positions", "--max-positions", int),
                ("Exposure", "--max-exposure", float),
                ("Margin", "--max-margin", float),
                ("VaR", "--max-var", list),
                ("Spread", "--max-spread", float),
                ("Age", "--max-age", float),
                ("Requests", "--max-requests", int),
                ("RoundsPerInstant", "--max-rounds", int),
                ("News", "--news", list),
                ("DailyLoss", "--daily-loss", list),
                ("TotalLoss", "--total-loss", list),
                ("StartBalance", "--start-balance", float),
                ("Zone", "--zone", str))

    @classmethod
    def _listed_(cls, key: str, value: Any) -> Union[float, list]:
        """Reads a setting of several words.

        Args:
            key: Its key.
            value: What was given for it.

        Returns:
            The setting as the constructor reads it.
        """
        match key:
            case "News": return NewsAPI.read(value)
            case "VaR": return cls._tail_(value)
            case _:
                percent, closes = cls._loss_(key, value)
                return [percent, "Close"] if closes else percent

    @classmethod
    def declare(cls, parser: ArgumentParser) -> None:
        """Adds a flag for every setting to a command.

        Args:
            parser: The command's parser.
        """
        for _, flag, kind in cls._entries_():
            if kind is list: parser.add_argument(flag, type=str, nargs="+", default=None)
            else: parser.add_argument(flag, type=kind, default=None)

    @classmethod
    def collect(cls, settings: Union[Namespace, None] = None, section: Union[Parameter, None] = None) -> dict:
        """Collects the limits a run was given.

        Args:
            settings: The parsed flags, any of which may be absent.
            section: The `LimitManagement` section of the parameter file, each value alone or as a list's first element; the list of a loss limit may add `Close`, and `News` and `VaR` are lists of their own.

        Returns:
            The limits given, keyed as the constructor reads them; a flag wins over the file.

        Raises:
            ValueError: If the section holds a key that is no limit or a value that limit cannot have, which would otherwise be a limit not respected.
        """
        entries, limits = cls._entries_(), {}
        given = dict(section.items()) if section else {}
        unknown = [key for key in given if key not in {key for key, _, _ in entries}]
        if unknown: raise ValueError(f"Limit {unknown[0]}: Refused · Not one of {' · '.join(key for key, _, _ in entries)}")
        for key, flag, kind in entries:
            value = getattr(settings, flag.lstrip("-").replace("-", "_"), None)
            if value is None: value = given.get(key)
            if isinstance(value, (list, tuple)) and not value: value = None
            if value is None: continue
            if kind is list: limits[key] = cls._listed_(key, value)
            else: limits[key] = cls._read_(key, kind, value[0] if isinstance(value, (list, tuple)) else value)
        return limits

    @classmethod
    def flags(cls, settings: Namespace) -> list[str]:
        """Writes the limits a command was given as the flags of another one.

        Args:
            settings: The parsed flags.
        """
        values = ((flag, getattr(settings, flag.lstrip("-").replace("-", "_"), None)) for _, flag, _ in cls._entries_())
        return [word for flag, value in values if value is not None for word in (flag, *map(str, value if isinstance(value, list) else [value]))]

    def memory(self) -> dict:
        """Captures what the limits must keep across a restart.

        Returns:
            The current day (ISO text), its opening balance, the last balance seen, the balance the total loss is measured from and
            the one that was given for it, the percentage of each loss limit reached and the moments (ISO text) of the last requests.
        """
        return {"Day": self._day_.isoformat() if self._day_ is not None else None, "Opening": self._opening_, "Balance": self._balance_, "Start": self._start_, "Given": self._given_,
                "Daily": self._daily_ if self._daily_reached_ else None, "Total": self._total_ if self._total_reached_ else None, "Sent": [moment.isoformat() for moment in self._sent_]}

    def recall(self, memory: dict) -> None:
        """Restores what `memory` captured.

        A reached total loss stays until a person gives another percentage or another starting balance; giving none keeps the remembered one.

        Args:
            memory: The dictionary `memory` returned; a start balance of `None` keeps the one the limits gave, and an older one may lack the last balance and what follows it.
        """
        same = self._given_ is None or memory.get("Given", self._given_) == self._given_
        self._day_ = date.fromisoformat(memory["Day"]) if memory["Day"] else None
        self._opening_ = memory["Opening"]
        self._balance_ = memory.get("Balance")
        if memory["Start"] is not None and same: self._start_ = memory["Start"]
        self._daily_reached_ = self._daily_ is not None and memory.get("Daily") == self._daily_
        self._total_reached_ = same and self._total_ is not None and memory.get("Total") == self._total_
        self._sent_ = deque(datetime.fromisoformat(moment) for moment in memory.get("Sent", ()))
        self._midnight_ = None

    @staticmethod
    def held(action, book) -> Union[object, None]:
        """Finds the position or waiting order whose volume an action changes, or `None` for any other action.

        On a netted account a market order changes the position its security holds.

        Args:
            action: The action.
            book: The book of the action's security.
        """
        name = action.ActionID.name
        if name.endswith("OrderVolume"): return book.order(action.OrderID)
        if name.endswith("PositionVolume"): return book.position(action.PositionID)
        if name not in ("OpenBuyPosition", "OpenSellPosition") or book.Account is None or book.Account.AccountType is not AccountType.Netted: return None
        return next(iter((*book.BuyPositions, *book.SellPositions)), None)

    @classmethod
    def moves(cls, action, book) -> tuple[float, float]:
        """Returns the volume held before an action that names one and after it.

        Args:
            action: The action.
            book: The book of the action's security.

        Returns:
            Both volumes; the second is below zero when the action turns a netted position around, and both are zero when what it changes is not held.
        """
        held, opens = cls.held(action, book), action.ActionID.name.startswith("Open")
        if held is None: return 0.0, action.Volume if opens else 0.0
        if not opens: return held.Volume, action.Volume
        return held.Volume, held.Volume + (action.Volume if held.IsLong is (action.ActionID.name == "OpenBuyPosition") else -action.Volume)

    @classmethod
    def opens(cls, action, book) -> bool:
        """Tells whether an action takes a place among the positions and waiting orders, which one that joins or turns a netted position does not.

        Args:
            action: The action about to be sent.
            book: The book of the action's security.
        """
        return action.ActionID.name.startswith("Open") and cls.held(action, book) is None

    @classmethod
    def adds(cls, action, book) -> bool:
        """Tells whether an action raises exposure: it opens, turns a netted position around, or sets the volume of a position or a waiting order above the one held.

        Args:
            action: The action about to be sent.
            book: The book of the action's security.

        Returns:
            Whether it raises exposure.
        """
        if not action.ActionID.name.startswith("Open") and not action.ActionID.name.endswith("Volume"): return False
        before, after = cls.moves(action, book)
        return after > before + EPSILON or after < -EPSILON

    @classmethod
    def exits(cls, action, book) -> bool:
        """Tells whether an action only takes risk away: it closes, reduces or cancels, an opposite order of a netted account included.

        Args:
            action: The action about to be sent.
            book: The book of the action's security.
        """
        name = action.ActionID.name
        return name.startswith("Close") or (name.startswith("Open") or name.endswith("Volume")) and not cls.adds(action, book)

    def track(self, balance: float, now: datetime) -> None:
        """Follows the balance, so that a new day opens with the one the day before ended with.

        A day begins at midnight of the zone. What was won or lost while the program was down counts in the day it starts again.

        Args:
            balance: The balance at this moment.
            now: The current time, naive and in UTC.
        """
        if self._midnight_ is None or now >= self._midnight_:
            day = now.replace(tzinfo=ZoneInfo("UTC")).astimezone(self._zone_).date()
            # The first balance seen after midnight may already hold a loss of the new day, so the last one before it opens the day
            if day != self._day_: self._day_, self._opening_, self._daily_reached_ = day, balance if self._balance_ is None else self._balance_, False
            self._midnight_ = datetime.combine(day + timedelta(days=1), time(), tzinfo=self._zone_).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
        if self._start_ is None: self._start_ = balance
        self._balance_ = balance

    def roll(self) -> Union[datetime, None]:
        """Returns when the day ends and the daily loss counts anew, naive and in UTC, or `None` without a daily loss."""
        return self._midnight_ if self._daily_ is not None else None

    def level(self) -> Union[float, None]:
        """Returns the highest equity at which a loss limit has something to do.

        Returns:
            The level of the next limit to be reached, infinity from the moment one that closes was reached, or `None` when there is none.
        """
        if self.Closing: return math.inf
        levels = []
        if self._daily_ is not None and not self._daily_reached_ and self._opening_ is not None: levels.append(self._opening_ * (1.0 - self._daily_ / 100.0))
        if self._total_ is not None and not self._total_reached_ and self._start_ is not None: levels.append(self._start_ * (1.0 - self._total_ / 100.0))
        return max(levels, default=None)

    def breach(self, equity: float) -> Union[str, None]:
        """Marks the loss limits an equity has reached, which then hold whatever the equity does: a daily one until its day ends, a total one for good.

        Args:
            equity: The account's equity, after `track` was given the balance of the same moment.

        Returns:
            The limits reached now for the first time, or `None`.
        """
        reached = []
        if self._daily_ is not None and not self._daily_reached_ and equity <= self._opening_ * (1.0 - self._daily_ / 100.0) + EPSILON:
            self._daily_reached_ = True
            reached.append(f"Daily Loss {self._daily_:g}%")
        if self._total_ is not None and not self._total_reached_ and equity <= self._start_ * (1.0 - self._total_ / 100.0) + EPSILON:
            self._total_reached_ = True
            reached.append(f"Total Loss {self._total_:g}%")
        return " · ".join(reached) or None

    def count(self, now: datetime) -> None:
        """Counts a request sent to the broker.

        Args:
            now: The current time, naive and in UTC.
        """
        if self._requests_ is not None: self._sent_.append(now)

    def full(self, now: datetime) -> Union[str, None]:
        """Checks the requests of the last 60 seconds. Exits count among them, but nobody asks for one (`exits`).

        Args:
            now: The current time, naive and in UTC.

        Returns:
            `None` while there is room for another, otherwise the reason there is none.
        """
        if self._requests_ is None: return None
        while self._sent_ and self._sent_[0] <= now - timedelta(seconds=60): self._sent_.popleft()
        return f"Requests {len(self._sent_)} at {self._requests_} a minute" if len(self._sent_) >= self._requests_ else None

    def quoted(self, spread: float, age: float) -> Union[str, None]:
        """Checks the quote an action that raises exposure is decided on, or leaves on.

        Args:
            spread: Its spread in pips.
            age: Its age in seconds.

        Returns:
            `None` when both hold, otherwise the reason one does not.
        """
        if self._age_ is not None and age > self._age_: return f"Quote Age {age:.0f}s above {self._age_:g}s"
        if self._spread_ is not None and spread > self._spread_ + 1e-6: return f"Spread {spread:.3g} above {self._spread_:g}"
        return None

    def refuse(self, action, standing: StandingAPI, opening: bool = True, addition: Union[AdditionAPI, None] = None) -> Union[str, None]:
        """Checks an action that raises exposure (`adds`) against the limits, after `track` and `breach` were given the same moment.

        Args:
            action: The action about to be sent.
            standing: What the account holds.
            opening: Whether it takes a place (`opens`).
            addition: What the action adds, needed when `Measuring`; `None` without a quote to measure it with.

        Returns:
            `None` when every limit holds, otherwise the reason it breaks one.
        """
        volume = getattr(action, "Volume", None)
        if self._volume_ is not None and volume is not None and volume > self._volume_ + 1e-9: return f"Volume {volume:g} above {self._volume_:g}"
        if self._positions_ is not None and opening and standing.Positions >= self._positions_: return f"Positions {standing.Positions} at {self._positions_}"
        if self._daily_reached_: return f"Daily Loss {self._daily_:g}% reached"
        if self._total_reached_: return f"Total Loss {self._total_:g}% reached"
        if not self._measuring_: return None
        if addition is None: return "Quote Missing"
        reason = self.quoted(addition.Spread, addition.Age)
        if reason is not None: return reason
        # Written so that a share that cannot be measured, for want of equity or of a rate, is refused
        if self._exposure_ is not None:
            for asset in addition.Assets:
                share = self._share_(standing.Exposure.get(asset, 0.0) + addition.Exposure, standing.Equity)
                if not share <= self._exposure_ + 1e-9: return f"Exposure {asset} {share:.5g}% above {self._exposure_:g}%"
        if self._margin_ is not None:
            share = self._share_(standing.Margin + addition.Margin, standing.Equity)
            if not share <= self._margin_ + 1e-9: return f"Margin {share:.4g}% above {self._margin_:g}%"
        if self.VaR is not None:
            risk = standing.risk(addition)
            share = self._share_(risk, standing.Equity)
            if not (share <= self.VaR[0] + 1e-9 or risk <= standing.risk()): return f"VaR {share:.4g}% above {self.VaR[0]:g}%"
        return None