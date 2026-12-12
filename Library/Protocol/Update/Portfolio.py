from typing import Union
from dataclasses import dataclass

from Library.Protocol.Action.Action import ActionAPI
from Library.Protocol.Update.Update import UpdateAPI, UpdateID

@dataclass(slots=True)
class ProposalAPI:

    Lane: int
    Ticker: str
    Action: ActionAPI
    Signal: Union[float, None] = None

@dataclass(slots=True)
class ProposalsUpdateAPI(UpdateAPI):

    Event: UpdateID
    Proposals: list
    Books: dict
    Markets: dict
    Securities: dict

__all__ = [
    "ProposalAPI",
    "ProposalsUpdateAPI"
]