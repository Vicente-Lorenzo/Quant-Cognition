"""The portfolio review event: the proposals a run made and the state they were made from."""
from typing import Union
from dataclasses import dataclass

from Library.Protocol.Action.Action import ActionAPI
from Library.Protocol.Update.Update import UpdateAPI, UpdateID

@dataclass(slots=True)
class ProposalAPI:
    """One proposed action of the portfolio review.

    Attributes:
        Mandate: The mandate that proposed it.
        Ticker: The ticker it concerns.
        Action: The proposed action.
        Signal: The strength of the signal behind it, or `None`.
    """

    Mandate: int
    Ticker: str
    Action: ActionAPI
    Signal: Union[float, None] = None

@dataclass(slots=True)
class ProposalsUpdateAPI(UpdateAPI):
    """Event that carries the proposals of a review.

    Attributes:
        Event: The event that raised the review.
        Proposals: The `ProposalAPI` list.
        Books: The books by mandate.
        Markets: The markets by mandate.
        Securities: The securities by mandate.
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