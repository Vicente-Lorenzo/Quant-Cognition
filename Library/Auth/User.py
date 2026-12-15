"""The `Auth.User` table: `UserAPI`."""
from datetime import datetime
from dataclasses import dataclass
from typing import Union, ClassVar

from Library.Auth.Role import RoleAPI
from Library.Auth.Team import TeamAPI
from Library.Auth.Office import OfficeAPI
from Library.Database.Dataframe import pl
from Library.Database.Datapoint import DatapointAPI
from Library.Database.Database import PrimaryKey, ForeignKey

@dataclass
class UserAPI(DatapointAPI):
    """
    A user account; its identifier is the username, which other tables reference as owner or auditor.

    Args:
        UID: The username.
        Office: The office's identifier.
        Team: The team's identifier.
        Provider: The provider that created it, such as `Local`.
        Active: Whether the user may sign in.
        Role: The user's role.
        Name: The display name.
        Forename: The first name.
        Middlename: The middle name.
        Surname: The last name.
        Email: The e-mail address.
        Telephone: The telephone number.
        Password: The Argon2id hash; empty for a user of a single sign-on provider.
        LastLogin: When the user last signed in, in UTC.
    """

    Schema: ClassVar[str] = "Auth"
    Table: ClassVar[str] = "User"
    Enums: ClassVar[dict] = {"Role": RoleAPI}

    UID: Union[str, None] = None
    Office: Union[str, None] = None
    Team: Union[str, None] = None
    Provider: Union[str, None] = None
    Active: Union[bool, None] = None
    Role: Union[str, RoleAPI, None] = None
    Name: Union[str, None] = None
    Forename: Union[str, None] = None
    Middlename: Union[str, None] = None
    Surname: Union[str, None] = None
    Email: Union[str, None] = None
    Telephone: Union[str, None] = None
    Password: Union[str, None] = None
    LastLogin: Union[datetime, None] = None

    @property
    def Structure(self) -> dict:
        """Returns the table's columns and types."""
        return {
            self.ID.UID: PrimaryKey(pl.String),
            self.ID.Office: ForeignKey(pl.String, reference=OfficeAPI.reference()),
            self.ID.Team: ForeignKey(pl.String, reference=TeamAPI.reference()),
            self.ID.Provider: pl.String(),
            self.ID.Active: pl.Boolean(),
            self.ID.Role: pl.String(),
            self.ID.Name: pl.String(),
            self.ID.Forename: pl.String(),
            self.ID.Middlename: pl.String(),
            self.ID.Surname: pl.String(),
            self.ID.Email: pl.String(),
            self.ID.Telephone: pl.String(),
            self.ID.Password: pl.String(),
            self.ID.LastLogin: pl.Datetime(),
            **super().Structure
        }

    def authority(self) -> RoleAPI:
        """Returns the user's role; `Public` when none is stored."""
        return RoleAPI.coerce(self.Role)