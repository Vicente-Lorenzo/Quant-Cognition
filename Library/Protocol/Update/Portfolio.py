"""The portfolio review event: the proposals a run made and the state they were made from."""
from typing import Union
from dataclasses import dataclass

from Library.Protocol.Action.Action import ActionAPI
from Library.Protocol.Update.Update import UpdateAPI, UpdateID

@dataclass(slots=True)
class ProposalAPI:
    """One proposed action of the portfolio review.

    Attributes:
        Lane: The lane that proposed it.
        Ticker: The ticker it concerns.
        Action: The proposed action.
        Signal: The strength of the signal behind it, or `None`.
    """

    Lane: int
    Ticker: str
    Action: ActionAPI
    Signal: Union[float, None] = None

@dataclass(slots=True)
class ProposalsUpdateAPI(UpdateAPI):
    """Event that carries the proposals of a review.

    Attributes:
        Event: The event that raised the review.
        Proposals: The `ProposalAPI` list.
        Books: The books by lane.
        Markets: The markets by lane.
        Securities: The securities by lane.
    """

    Event: UpdateID
    Proposals: list
    Books: dict
    Markets: dict
    Securities: dict

__all__ = [
    "ProposalAPI",
    "ProposalsUpdateAPI"
]