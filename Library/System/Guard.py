from datetime import date, datetime
from typing import Union
from zoneinfo import ZoneInfo

class GuardAPI:

    def __init__(self, limits: dict) -> None:
        self._volume_: Union[float, None] = limits.get("Volume")
        self._positions_: Union[int, None] = limits.get("Positions")
        self._daily_: Union[float, None] = limits.get("DailyLoss")
        self._total_: Union[float, None] = limits.get("TotalLoss")
        self._start_: Union[float, None] = limits.get("StartBalance")
        self._zone_ = ZoneInfo(limits.get("Zone") or "UTC")
        self._day_: Union[date, None] = None
        self._opening_: Union[float, None] = None

    def memory(self) -> dict:
        return {"Day": self._day_.isoformat() if self._day_ is not None else None, "Opening": self._opening_, "Start": self._start_}

    def recall(self, memory: dict) -> None:
        self._day_ = date.fromisoformat(memory["Day"]) if memory["Day"] else None
        self._opening_ = memory["Opening"]
        if memory["Start"] is not None: self._start_ = memory["Start"]

    @staticmethod
    def adds(action) -> bool:
        return action.ActionID.name.startswith(("Open", "Increase"))

    def _today_(self, now: datetime, balance: float) -> float:
        day = now.replace(tzinfo=ZoneInfo("UTC")).astimezone(self._zone_).date()
        if day != self._day_: self._day_, self._opening_ = day, balance
        return self._opening_

    def refuse(self, action, positions: int, balance: float, equity: float, now: datetime) -> Union[str, None]:
        if not self.adds(action): return None
        opening = self._today_(now, balance)
        if self._start_ is None: self._start_ = balance
        volume = getattr(action, "Volume", None)
        if self._volume_ is not None and volume is not None and volume > self._volume_ + 1e-9: return f"Volume {volume:g} above {self._volume_:g}"
        if self._positions_ is not None and action.ActionID.name.startswith("Open") and positions >= self._positions_: return f"Positions {positions} at {self._positions_}"
        if self._daily_ is not None and equity <= opening * (1.0 - self._daily_ / 100.0): return f"Daily Loss {self._daily_:g}% reached"
        if self._total_ is not None and equity <= self._start_ * (1.0 - self._total_ / 100.0): return f"Total Loss {self._total_:g}% reached"
        return None