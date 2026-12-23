"""Events that answer an order before it is filled, and the one that reports a failure of the Connector."""
from dataclasses import dataclass
from typing import Union

from Library.Protocol.Update.Update import UpdateAPI
from Library.Protocol.Action.Action import ActionAPI, ActionID

@dataclass(slots=True)
class ApprovedUpdateAPI(UpdateAPI):
    """Event that the portfolio and the hard limits let an order through; it leaves in the same instant, and what the broker makes of it is told by an event of its own.

    Attributes:
        Action: The order.
    """

    Action: ActionAPI

@dataclass(slots=True)
class DeniedUpdateAPI(UpdateAPI):
    """Event that the portfolio, a hard limit or the broker refused an action.

    Attributes:
        ActionID: The refused action.
        Reason: Why.
        Action: The order itself, or `None` when the broker refused it, which names only its kind.
    """

    ActionID: ActionID
    Reason: str
    Action: Union[ActionAPI, None] = None

@dataclass(slots=True)
class ExceptionUpdateAPI(UpdateAPI):
    """Event that the Connector raised an exception.

    Attributes:
        Reason: The exception's text.
    """

    Reason: str

__all__ = [
    "ApprovedUpdateAPI",
    "DeniedUpdateAPI",
    "ExceptionUpdateAPI"
]