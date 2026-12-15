"""The email draft kept in the global email store: `EmailAPI`, which `Email.js` opens in the user's mail client."""
from dataclasses import dataclass, field

from Library.App.V1.Session.Storage import StorageAPI

@dataclass(kw_only=True)
class EmailAPI(StorageAPI):
    """An email draft: recipients, subject and message, each left out of the draft when None."""

    to: str | list = field(default=None, init=True, repr=True)
    cc: str | list = field(default=None, init=True, repr=True)
    bcc: str | list = field(default=None, init=True, repr=True)
    subject: str | list = field(default=None, init=True, repr=True)
    message: str | list = field(default=None, init=True, repr=True)