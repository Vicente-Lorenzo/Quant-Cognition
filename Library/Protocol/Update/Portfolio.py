"""The portfolio review event: the proposals a run made and the state they were made from."""
from typing import Union
from dataclasses import dataclass

from Library.Protocol.Action.Action import ActionAPI
from Library.Protocol.Update.Update import UpdateAPI, UpdateID

@dataclass(slots=True)
class ProposalAPI:
    """One proposed action of the portfolio review.

    Attributes:
        Mandate: The name of the mandate that proposed it.
        Action: The proposed action.
        Signal: The strength of the signal behind it, or `None`.
        Reason: Why the portfolio refuses it, which its mandate is told; `None` until then.
    """

    Mandate: str
    Action: ActionAPI
    Signal: Union[float, None] = None
    Reason: Union[str, None] = None

@dataclass(slots=True)
class ProposalsUpdateAPI(UpdateAPI):
    """Event that carries the proposals of a review.

    Attributes:
        Event: The event that raised the review.
        Proposals: The `ProposalAPI` list, in the run's order of mandates.
        Books: The books by the mandate's name.
        Markets: The markets by the mandate's name.
        Securities: The securities by the mandate's name.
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