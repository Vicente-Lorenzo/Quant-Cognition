"""The events the strategies and the portfolio raise for each other: the proposals under review and the messages."""
from typing import Any, Union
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
        Books: What each mandate holds, by its name, with the orders let through before carried out already (`OutlookAPI`); what those opened has no `UID` yet.
        Markets: The markets by the mandate's name.
        Securities: The securities by the mandate's name.
    """

    Event: UpdateID
    Proposals: list
    Books: dict
    Markets: dict
    Securities: dict

@dataclass(slots=True)
class MessageUpdateAPI(UpdateAPI):
    """Event that another strategy or the portfolio said something, in the instant it was said.

    Attributes:
        From: The mandate that said it, or `Portfolio`.
        To: Whom it named, or `None` for everyone; the portfolio also hears what is not for it.
        Subject: What it is about, which a trigger can select.
        Value: What goes with it.
    """

    From: str
    To: Union[str, None]
    Subject: str
    Value: Any = None

__all__ = [
    "MessageUpdateAPI",
    "ProposalAPI",
    "ProposalsUpdateAPI"
]