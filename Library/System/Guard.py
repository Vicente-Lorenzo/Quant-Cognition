"""Limits of a live deployment: `GuardAPI` refuses an action that raises exposure and would break a configured limit."""
from datetime import date, datetime
from typing import Union
from zoneinfo import ZoneInfo

from Library.Utility.Math import EPSILON

class GuardAPI:
    """Refuses the actions of a deployment that raise its exposure and would break its limits.

    The limits are the largest volume, the most open positions and waiting orders, the daily loss and the total loss (both a percent of a
    reference balance); a limit left `None` is not checked. The guard follows the balance (`track`) and remembers the day and
    its opening balance, which a restart restores through `memory` and `recall`.
    """

    def __init__(self, limits: dict) -> None:
        """Reads the limits and starts with no day recorded.

        Args:
            limits: The deployment's limits (`DeploymentAPI.limits`): `Volume` (units of the base asset, not lots), `Positions`, `DailyLoss`, `TotalLoss`, `StartBalance` and `Zone`, any of which may be absent; `Zone` is the time zone whose midnight starts a day (default `UTC`).
        """
        self._volume_: Union[float, None] = limits.get("Volume")
        self._positions_: Union[int, None] = limits.get("Positions")
        self._daily_: Union[float, None] = limits.get("DailyLoss")
        self._total_: Union[float, None] = limits.get("TotalLoss")
        self._start_: Union[float, None] = limits.get("StartBalance")
        self._zone_ = ZoneInfo(limits.get("Zone") or "UTC")
        self._day_: Union[date, None] = None
        self._opening_: Union[float, None] = None
        self._balance_: Union[float, None] = None

    def memory(self) -> dict:
        """Captures what the guard must keep across a restart.

        Returns:
            The current day (ISO text), its opening balance, the last balance seen and the balance the total loss is measured from.
        """
        return {"Day": self._day_.isoformat() if self._day_ is not None else None, "Opening": self._opening_, "Balance": self._balance_, "Start": self._start_}

    def recall(self, memory: dict) -> None:
        """Restores what `memory` captured.

        Args:
            memory: The dictionary `memory` returned; a start balance of `None` keeps the one the limits gave, and an older one may lack the last balance.
        """
        self._day_ = date.fromisoformat(memory["Day"]) if memory["Day"] else None
        self._opening_ = memory["Opening"]
        self._balance_ = memory.get("Balance")
        if memory["Start"] is not None: self._start_ = memory["Start"]

    @staticmethod
    def adds(action, book) -> bool:
        """Tells whether an action raises exposure: it opens, increases, or sets the volume of a position or a waiting order above the one held.

        Args:
            action: The action about to be sent.
            book: The book of the action's security.

        Returns:
            Whether it raises exposure.
        """
        name = action.ActionID.name
        if name.startswith(("Open", "Increase")): return True
        if not name.endswith("Volume"): return False
        held = book.order(action.OrderID) if name.endswith("OrderVolume") else book.position(action.PositionID)
        return held is not None and action.Volume > held.Volume + EPSILON

    def track(self, balance: float, now: datetime) -> None:
        """Follows the balance, so that a new day opens with the one the day before ended with.

        A day begins at midnight of the zone. What was won or lost while the program was down counts in the day it starts again.

        Args:
            balance: The balance at this moment.
            now: The current time, naive and in UTC.
        """
        day = now.replace(tzinfo=ZoneInfo("UTC")).astimezone(self._zone_).date()
        # The first balance seen after midnight may already hold a loss of the new day, so the last one before it opens the day
        if day != self._day_: self._day_, self._opening_ = day, balance if self._balance_ is None else self._balance_
        if self._start_ is None: self._start_ = balance
        self._balance_ = balance

    def refuse(self, action, positions: int, balance: float, equity: float, now: datetime) -> Union[str, None]:
        """Checks an action that raises exposure (`adds`) against the limits.

        Args:
            action: The action about to be sent.
            positions: The number of open positions and waiting orders.
            balance: The account balance.
            equity: The account equity.
            now: The current time, naive and in UTC.

        Returns:
            `None` when every limit holds, otherwise the reason it breaks one.
        """
        self.track(balance, now)
        volume = getattr(action, "Volume", None)
        if self._volume_ is not None and volume is not None and volume > self._volume_ + 1e-9: return f"Volume {volume:g} above {self._volume_:g}"
        if self._positions_ is not None and action.ActionID.name.startswith("Open") and positions >= self._positions_: return f"Positions {positions} at {self._positions_}"
        if self._daily_ is not None and equity <= self._opening_ * (1.0 - self._daily_ / 100.0): return f"Daily Loss {self._daily_:g}% reached"
        if self._total_ is not None and equity <= self._start_ * (1.0 - self._total_ / 100.0): return f"Total Loss {self._total_:g}% reached"
        return None