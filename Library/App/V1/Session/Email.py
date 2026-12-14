"""The email draft kept in the global email store: `EmailAPI`, which `Email.js` opens in the user's mail client."""
from typing import Union
from dataclasses import dataclass, field

from Library.App.V1.Session.Storage import StorageAPI

@dataclass(kw_only=True)
class EmailAPI(StorageAPI):
    """An email draft: recipients, subject and message, each left out of the draft when None."""

    to: Union[str, list] = field(default=None, init=True, repr=True)
    cc: Union[str, list] = field(default=None, init=True, repr=True)
    bcc: Union[str, list] = field(default=None, init=True, repr=True)
    subject: Union[str, list] = field(default=None, init=True, repr=True)
    message: Union[str, list] = field(default=None, init=True, repr=True)