from typing import Any, Callable, Union
from typing_extensions import Self
from dataclasses import dataclass, field

from Library.Engine import MachineAPI, StateAPI
from Library.Logging import LoggingAPI
from Library.Protocol.Update import UpdateID
from Library.Strategy.Markets import MarketsAPI
from Library.Utility.Typing import MISSING, Missing

@dataclass(slots=True)
class MarketStateAPI(StateAPI):

    Markets: dict = field(default_factory=dict, repr=False)

    def on(self, *, market: Any = MISSING, event: Any, action: Union[Callable[[Any], Union[list, None]], None] = None, to: Union[Self, Missing] = MISSING, reason: Union[str, None] = None) -> None:
        if market is not MISSING and event not in (UpdateID.BarOpened, UpdateID.BarClosed): raise ValueError(f"Strategy Wiring: Refused · {getattr(event, 'name', event)} belongs to the security · only a bar event names its market")
        source = MarketsAPI.select(self.Markets, market) if market is not MISSING else MISSING
        StateAPI.on(self, source=source, event=event, action=action, to=to, reason=reason)

@dataclass(slots=True)
class MarketMachineAPI(MachineAPI):

    Markets: dict = field(default_factory=dict, repr=False)
    Lane: Union[str, Missing] = field(default=MISSING, repr=False)

    def __post_init__(self) -> None:
        self._log_ = LoggingAPI(self.Lane, self.Name)

    def _state_(self, name: str, end: bool) -> MarketStateAPI:
        return MarketStateAPI(Name=name, End=end, events=self.Events, Markets=self.Markets)

__all__ = ["MarketStateAPI", "MarketMachineAPI"]