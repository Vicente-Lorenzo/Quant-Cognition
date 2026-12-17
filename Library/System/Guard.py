"""Limits of a live deployment: `GuardAPI` refuses an opening action that would break a configured limit."""
from datetime import date, datetime
from typing import Union
from zoneinfo import ZoneInfo

class GuardAPI:
    """Refuses the opening actions of a deployment that would break its limits.

    The limits are the largest volume, the most open positions, the daily loss and the total loss (both a percent of a
    reference balance); a limit left `None` is not checked. The guard remembers the day and its opening balance, which a
    restart restores through `memory` and `recall`.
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

    def memory(self) -> dict:
        """Captures what the guard must keep across a restart.

        Returns:
            The current day (ISO text), its opening balance and the balance the total loss is measured from.
        """
        return {"Day": self._day_.isoformat() if self._day_ is not None else None, "Opening": self._opening_, "Start": self._start_}

    def recall(self, memory: dict) -> None:
        """Restores what `memory` captured.

        Args:
            memory: The dictionary `memory` returned; a start balance of `None` keeps the one the limits gave.
        """
        self._day_ = date.fromisoformat(memory["Day"]) if memory["Day"] else None
        self._opening_ = memory["Opening"]
        if memory["Start"] is not None: self._start_ = memory["Start"]

    @staticmethod
    def adds(action) -> bool:
        """Tells whether an action raises the exposure, which is the only kind the limits apply to.

        Args:
            action: Any action.

        Returns:
            `True` for an open or an increase.
        """
        return action.ActionID.name.startswith(("Open", "Increase"))

    def _today_(self, now: datetime, balance: float) -> float:
        """Returns the balance the current day opened with, starting a new day when the clock crosses midnight of the zone.

        Args:
            now: The current time, naive and in UTC.
            balance: The balance at this moment, taken as the opening one when a new day starts.

        Returns:
            The day's opening balance.
        """
        day = now.replace(tzinfo=ZoneInfo("UTC")).astimezone(self._zone_).date()
        # The day changes at midnight of the guard's zone, and the balance at that moment is the day's opening
        if day != self._day_: self._day_, self._opening_ = day, balance
        return self._opening_

    def refuse(self, action, positions: int, balance: float, equity: float, now: datetime) -> Union[str, None]:
        """Checks an action against the limits.

        Args:
            action: The action about to be sent.
            positions: The number of open positions.
            balance: The account balance.
            equity: The account equity.
            now: The current time, naive and in UTC.

        Returns:
            `None` when the action may go (it does not raise exposure, or every limit holds), otherwise the reason it breaks a limit.
        """
        if not self.adds(action): return None
        opening = self._today_(now, balance)
        if self._start_ is None: self._start_ = balance
        volume = getattr(action, "Volume", None)
        if self._volume_ is not None and volume is not None and volume > self._volume_ + 1e-9: return f"Volume {volume:g} above {self._volume_:g}"
        if self._positions_ is not None and action.ActionID.name.startswith("Open") and positions >= self._positions_: return f"Positions {positions} at {self._positions_}"
        if self._daily_ is not None and equity <= opening * (1.0 - self._daily_ / 100.0): return f"Daily Loss {self._daily_:g}% reached"
        if self._total_ is not None and equity <= self._start_ * (1.0 - self._total_ / 100.0): return f"Total Loss {self._total_:g}% reached"
        return None