from typing import Any, Callable, Union
from typing_extensions import Self
from dataclasses import dataclass, field, InitVar

from Library.Database.Dataclass import DataclassAPI
from Library.Engine.Transition import TransitionAPI
from Library.Utility.Typing import MISSING, Missing

@dataclass(slots=True)
class StateAPI(DataclassAPI):

    Name: Union[str, None]
    End: bool

    events: InitVar[int]
    _transitions_: list = field(init=False, repr=False)
    _routes_: list = field(init=False, repr=False)

    def __post_init__(self, events: int) -> None:
        self._transitions_ = [None] * events
        self._routes_ = [None] * events

    def on(self, *, source: Any = MISSING, event: Any, action: Union[Callable[[Any], Union[list, None]], None] = None, to: Union[Self, Missing] = MISSING, reason: Union[str, None] = None) -> None:
        try: index = event.value
        except AttributeError: index = int(event)
        transition = TransitionAPI(To=self if to is MISSING else to, Action=action, Reason=reason)
        if source is MISSING:
            self._transitions_[index] = transition
            return
        routes = self._routes_[index] if self._routes_[index] is not None else {}
        for each in (source if isinstance(source, (list, tuple, set, frozenset)) else (source,)): routes[each] = transition
        self._routes_[index] = routes

__all__ = ["StateAPI"]