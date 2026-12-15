"""Events that report a failure of the Connector."""
from dataclasses import dataclass

from Library.Protocol.Update.Update import UpdateAPI
from Library.Protocol.Action.Action import ActionID

@dataclass(slots=True)
class DeniedUpdateAPI(UpdateAPI):
    """Event that the Connector refused an action.

    Attributes:
        ActionID: The refused action.
        Reason: The Connector's reason.
    """

    ActionID: ActionID
    Reason: str

@dataclass(slots=True)
class ExceptionUpdateAPI(UpdateAPI):
    """Event that the Connector raised an exception.

    Attributes:
        Reason: The exception's text.
    """

    Reason: str

__all__ = [
    "DeniedUpdateAPI",
    "ExceptionUpdateAPI"
]