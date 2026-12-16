"""Credential vault: stores credentials in the database with owner and role based access, inheritance from a parent credential, expiry tracking and rotation."""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Union

from Library.Auth.Access import AccessLevel, AccessAPI
from Library.Auth.Role import RoleAPI
from Library.Auth.User import UserAPI
from Library.Credential.Credential import Validity, CredentialAPI
from Library.Credential.Type import LayoutAPI
from Library.Credential.Secret import SecretAPI
from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI
from Library.Utility.Datetime import INSTANT, utc_now
from Library.Utility.Typing import MISSING, Missing

class VaultAPI:
    """Access layer over the credential table; every read and write is checked against the acting user's role and the credential's view and edit roles."""

    def __init__(self, *, database: str = "Quant", margin: int = 7 * 86400, refreshers: Union[dict[str, Callable], Missing] = MISSING, testers: Union[dict[str, Callable], Missing] = MISSING) -> None:
        """Bind the vault to a database.

        Args:
            database: Database holding the credential table.
            margin: Seconds before expiry from which a credential counts as expiring.
            refreshers: Per service callables that return new secrets for a credential (used by rotate).
            testers: Per service callables that check a connection with resolved values (used by test).
        """
        self._database_ = database
        self._margin_ = margin
        self._refreshers_ = dict(refreshers) if refreshers else {}
        self._testers_ = dict(testers) if testers else {}
        self._log_ = LoggingAPI(database)

    def scope(self):
        """Return the database scope that keeps one connection open for the calls made inside it."""
        return PostgresDatabaseAPI.scope(database=self._database_)

    def validity(self, expires: Union[datetime, None], now: Union[datetime, Missing] = MISSING) -> Validity:
        """Classify an expiry as Permanent (None), Expired (reached), Expiring (within the margin) or Valid.

        Args:
            expires: Expiry instant, or None for a credential that never expires.
            now: Reference instant; the current UTC time when omitted.
        """
        if expires is None: return Validity.Permanent
        now = now or utc_now()
        if expires <= now: return Validity.Expired
        return Validity.Expiring if expires <= now + timedelta(seconds=self._margin_) else Validity.Valid

    @staticmethod
    def _clean_(fields: dict) -> dict:
        """Drop the fields that are None unless the column is nullable, so an omitted value never overwrites a stored one."""
        return {key: value for key, value in fields.items() if value is not None or key in CredentialAPI.Nullable}

    def _user_(self, by) -> Union[UserAPI, None]:
        """Return the user for a UID or a UserAPI, or None when there is none or it is unknown."""
        if isinstance(by, UserAPI): return by
        if not by: return None
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(UID=str(by))
            row = db.first(schema=UserAPI.Schema, table=UserAPI.Table, condition=condition, parameters=parameters)
        return None if row is None else UserAPI.parse(row)

    def principal(self, by) -> tuple:
        """Resolve the acting user into a pair (UID, role); an unknown or missing user gives (None, Public)."""
        user = self._user_(by)
        return (user.UID if user is not None else None), RoleAPI.coerce(user.Role if user is not None else None)

    def administrator(self) -> Union[str, None]:
        """Return the UID of the first Administrator by UID order, or None when there is none."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(Role=RoleAPI.Administrator.name)
            row = db.first(schema=UserAPI.Schema, table=UserAPI.Table, condition=condition, order='"UID" ASC', parameters=parameters)
        return None if row is None else row.get("UID")

    @staticmethod
    def _stamp_(by, uid: Union[str, None]) -> str:
        """Return the name recorded as the actor: the user UID, else the caller's string, else Anonymous."""
        return uid or (by if isinstance(by, str) and by else "Anonymous")

    def _select_(self, **columns) -> list[dict]:
        """Return the credential rows matching the given columns, ordered by service and name."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(**columns)
            return db.records(schema=CredentialAPI.Schema, table=CredentialAPI.Table, condition=condition, order='"Service" ASC, "Name" ASC', parameters=parameters)

    def _one_(self, uid: str) -> Union[dict, None]:
        """Return the credential row with the given UID, or None."""
        if not uid: return None
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(UID=uid)
            return db.first(schema=CredentialAPI.Schema, table=CredentialAPI.Table, condition=condition, parameters=parameters)

    def _save_(self, credential: CredentialAPI, by: str) -> None:
        """Insert or update a credential row, attributed to the given user."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            credential._db_ = db
            credential.save(by=by)
        credential._db_ = None

    def _erase_(self, uid: str, row: dict, fields: dict) -> None:
        """Set to NULL the columns that the update clears (value None while the stored row has a value)."""
        cleared = [name for name, value in fields.items() if value is None and row.get(name) is not None]
        if not cleared: return
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(UID=uid)
            db.update(schema=CredentialAPI.Schema, table=CredentialAPI.Table, data={name: None for name in cleared}, condition=condition, parameters=parameters)

    @staticmethod
    def _thresholds_(view, edit, role: RoleAPI, previous: tuple = (None, None)) -> tuple:
        """Validate the view and edit roles against the role of the user setting them.

        Returns:
            The pair of role names, each None when unset.
        """
        view, edit = AccessAPI.validate(view, edit, names=("ViewRole", "EditRole"), setter=role, previous=previous)
        return (view.name if view is not None else None), (edit.name if edit is not None else None)

    @staticmethod
    def _expiry_(value) -> Union[datetime, None]:
        """Convert an expiry input into a naive UTC datetime.

        Args:
            value: None or an empty string (no expiry), a datetime, or text in the INSTANT format or ISO 8601.

        Raises:
            ValueError: If the text is not a date.
        """
        if value is None or value == "": return None
        if isinstance(value, datetime): return value
        text = str(value).strip()
        try: return datetime.strptime(text, INSTANT)
        except ValueError: pass
        try: parsed = datetime.fromisoformat(text)
        except ValueError: raise ValueError(f"Credential Expiry: Failed · {text} is not a date · Expected YYYY-MM-DD HH:MM:SS") from None
        return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo is not None else parsed

    @staticmethod
    def _allows_(row: Union[dict, None], principal: tuple, *, edit: bool = False) -> bool:
        """Return whether the principal may view (or edit) a row; a missing row is never allowed."""
        if row is None: return False
        user, role = principal
        return AccessAPI.allows(row.get("EditRole") if edit else row.get("ViewRole"), role=role, user=user, owner=row.get("Owner"))

    def _checked_(self, credential: CredentialAPI, principal: tuple, previous: Union[dict, None] = None) -> None:
        """Validate a credential before it is saved.

        Args:
            credential: The credential about to be saved.
            principal: The acting (UID, role) pair.
            previous: The stored row when updating; the parent is validated only if it changed.

        Raises:
            ValueError: If service or name is missing, the pair already exists, or the parent is itself, missing, already an heir, or a parent of others.
            PermissionError: If the principal may not view the parent.
        """
        if not credential.Service or not credential.Name: raise ValueError("Credential Store: Failed · Service and Name are required")
        if any(row["UID"] != credential.UID for row in self._select_(Service=credential.Service, Name=credential.Name)): raise ValueError(f"Credential Store: Failed · {credential.Service} · {credential.Name} already exists")
        if not credential.Parent or (previous is not None and previous.get("Parent") == credential.Parent): return
        if credential.Parent == credential.UID: raise ValueError("Credential Parent: Failed · A credential cannot be its own parent")
        parent = self._one_(credential.Parent)
        if parent is None: raise ValueError(f"Credential Parent: Failed · {credential.Parent} does not exist")
        if parent.get("Parent"): raise ValueError("Credential Parent: Failed · A parent cannot itself inherit from another credential")
        if self._select_(Parent=credential.UID): raise ValueError("Credential Parent: Failed · A credential others inherit from cannot inherit itself")
        if not self._allows_(parent, principal): raise PermissionError("Credential Parent: Failed · You may not view the parent credential")

    @staticmethod
    def _secrets_(row: dict) -> dict:
        """Return the secret fields of a row as a plain mapping."""
        return CredentialAPI.spread(row.get("Secret"), LayoutAPI.secret(row.get("Kind")))

    @classmethod
    def _merged_(cls, row: dict, secret: str) -> Union[str, None]:
        """Merge incoming secret fields into the stored ones.

        Returns:
            The packed result; a plain (non mapping) secret is returned as it is, and None when no field is left.
        """
        incoming = CredentialAPI.unpack(secret)
        if not isinstance(incoming, dict): return secret
        merged = {name: value for name, value in {**cls._secrets_(row), **incoming}.items() if value is not None}
        return CredentialAPI.pack(merged) if merged else None

    @classmethod
    def _masked_(cls, row: dict) -> dict:
        """Return the row with its secret fields replaced by the mask."""
        secrets = cls._secrets_(row)
        return {**row, "Secret": CredentialAPI.pack(SecretAPI.mask(secrets)) if secrets else None}

    @classmethod
    def _presented_(cls, row: dict, principal: tuple) -> dict:
        """Return the masked row with an Access column: Edit when the principal may edit it, else View."""
        return {**cls._masked_(row), "Access": (AccessLevel.Edit if cls._allows_(row, principal, edit=True) else AccessLevel.View).name}

    def credentials(self, *, by=MISSING, service: Union[str, Missing] = MISSING) -> list[dict]:
        """List the masked credentials the user may view, optionally of one service."""
        principal = self.principal(by)
        return [self._presented_(row, principal) for row in self._select_(Service=service) if self._allows_(row, principal)]

    def credential(self, uid: str, *, by=MISSING) -> Union[dict, None]:
        """Return one masked credential, or None when it is missing or the user may not view it."""
        row, principal = self._one_(uid), self.principal(by)
        return self._presented_(row, principal) if self._allows_(row, principal) else None

    def store(self, *, by=MISSING, **fields) -> CredentialAPI:
        """Create a credential owned by the acting user, or by another user when the role allows it.

        Returns:
            The saved credential.

        Raises:
            PermissionError: If the acting user is unknown.
            ValueError: If the owner is not a user, the UID exists, or validation fails.
        """
        principal = self.principal(by)
        user, role = principal
        if user is None: raise PermissionError("Credential Store: Failed · Only a signed-in user may store a credential")
        fields = {**CredentialAPI.Defaults, "Owner": user, **self._clean_(fields)}
        AccessAPI.claim(fields["Owner"], role=role, user=user)
        if fields["Owner"] != user and self._user_(fields["Owner"]) is None: raise ValueError(f"Credential Store: Failed · {fields['Owner']} is not a user")
        fields["ViewRole"], fields["EditRole"] = self._thresholds_(fields.get("ViewRole"), fields.get("EditRole"), role)
        fields["ExpiresAt"] = self._expiry_(fields.get("ExpiresAt"))
        credential = CredentialAPI(UID=fields.pop("UID", None) or uuid.uuid4().hex, **fields)
        if self._one_(credential.UID) is not None: raise ValueError(f"Credential Store: Failed · {credential.UID} already exists")
        self._checked_(credential, principal)
        self._save_(credential, by=user)
        self._log_.info(lambda: f"Credential Store: Saved ({credential.UID}) · {credential.Service} · {credential.Name}")
        return credential

    def update(self, uid: str, *, by=MISSING, **fields) -> Union[CredentialAPI, None]:
        """Change fields of a credential the user may edit.

        Returns:
            The saved credential, or None when it is missing or the user may not edit it.

        Raises:
            ValueError: If UID is given, a new owner is not a user, or validation fails.
            PermissionError: If a new owner is set by someone who is neither the owner nor an Administrator.
        """
        if "UID" in fields: raise ValueError("Credential Update: Failed · UID is immutable")
        row, principal = self._one_(uid), self.principal(by)
        if not self._allows_(row, principal, edit=True): return None
        user, role = principal
        fields = self._clean_(fields)
        if fields.get("Owner", row.get("Owner")) != row.get("Owner"):
            if role is not RoleAPI.Administrator and user != row.get("Owner"): raise PermissionError("Credential Transfer: Failed · Only the owner or an Administrator may transfer a credential")
            if self._user_(fields["Owner"]) is None: raise ValueError(f"Credential Transfer: Failed · {fields['Owner']} is not a user")
        if "ViewRole" in fields or "EditRole" in fields:
            fields["ViewRole"], fields["EditRole"] = self._thresholds_(fields.get("ViewRole", row.get("ViewRole")), fields.get("EditRole", row.get("EditRole")), role, (row.get("ViewRole"), row.get("EditRole")))
        if "ExpiresAt" in fields: fields["ExpiresAt"] = self._expiry_(fields["ExpiresAt"])
        if "Secret" in fields: fields["Secret"] = self._merged_(row, fields["Secret"])
        credential = CredentialAPI.parse({**row, **fields})
        self._checked_(credential, principal, row)
        self._save_(credential, by=self._stamp_(by, user))
        self._erase_(uid, row, fields)
        self._log_.info(lambda: f"Credential Update: Saved ({uid}) · {credential.Service} · {credential.Name}")
        return credential

    def delete(self, uid: str, *, by=MISSING) -> bool:
        """Remove a credential the user may edit.

        Returns:
            True when removed, False when it is missing or not editable.

        Raises:
            ValueError: If other credentials inherit from it.
        """
        if not self._allows_(self._one_(uid), self.principal(by), edit=True): return False
        children = self._select_(Parent=uid)
        if children: raise ValueError(f"Credential Delete: Failed · {len(children)} credential(s) inherit from it")
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(UID=uid)
            db.remove(schema=CredentialAPI.Schema, table=CredentialAPI.Table, condition=condition, parameters=parameters)
        self._log_.info(lambda: f"Credential Delete: Removed ({uid})")
        return True

    def transfer(self, uid: str, owner: str, *, by=MISSING) -> bool:
        """Give a credential to another owner; return whether the update was applied."""
        return self.update(uid, by=by, Owner=owner) is not None

    def reveal(self, uid: str, *, by=MISSING) -> Union[dict, None]:
        """Return the real secret fields of a credential the user may edit, or None otherwise."""
        row, principal = self._one_(uid), self.principal(by)
        if not self._allows_(row, principal, edit=True): return None
        self._log_.debug(lambda: f"Credential Reveal: Read ({uid}) · By {self._stamp_(by, principal[0])}")
        return self._secrets_(row)

    def _located_(self, uid: Union[str, Missing], service: Union[str, Missing], name: Union[str, Missing]) -> Union[dict, None]:
        """Find a credential by UID, or by service and name.

        Returns:
            The row, or None when not found.

        Raises:
            ValueError: If neither a UID nor both service and name are given.
        """
        if uid: return self._one_(uid)
        if not service or not name: raise ValueError("Credential Resolve: Failed · Name the credential by UID or by Service and Name")
        rows = self._select_(Service=service, Name=name)
        return rows[0] if rows else None

    def _used_(self, uid: str, by, user: Union[str, None]) -> None:
        """Record the use time and the user of a credential."""
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            condition, parameters = db.where(UID=uid)
            db.update(schema=CredentialAPI.Schema, table=CredentialAPI.Table, data={"UsedAt": utc_now(), "UsedBy": self._stamp_(by, user)}, condition=condition, parameters=parameters)

    @staticmethod
    def _values_(row: dict, parent: Union[dict, None]) -> dict:
        """Return all fields of a row, completed with those of its parent."""
        return CredentialAPI.parse(row).values(CredentialAPI.parse(parent) if parent is not None else None)

    def _resolved_(self, row: Union[dict, None], principal: tuple, by) -> Union[dict, None]:
        """Return the values of a row and mark it as used, or None when the principal may not view it or its parent."""
        if not self._allows_(row, principal): return None
        parent = self._one_(row.get("Parent"))
        if parent is not None and not self._allows_(parent, principal): return None
        self._used_(row["UID"], by, principal[0])
        return self._values_(row, parent)

    def resolve(self, *, uid: Union[str, Missing] = MISSING, service: Union[str, Missing] = MISSING, name: Union[str, Missing] = MISSING, by=MISSING) -> Union[dict, None]:
        """Return the usable values (own and inherited) of a credential named by UID or by service and name, or None when missing or not viewable."""
        return self._resolved_(self._located_(uid, service, name), self.principal(by), by)

    def due(self, *, margin: Union[int, Missing] = MISSING) -> list[dict]:
        """Return the credential rows that expire within the margin (default: the vault margin), soonest first, regardless of user."""
        horizon = utc_now() + timedelta(seconds=self._margin_ if margin is MISSING else margin)
        with PostgresDatabaseAPI.attach(database=self._database_) as db:
            return db.records(schema=CredentialAPI.Schema, table=CredentialAPI.Table, condition='"ExpiresAt" IS NOT NULL AND "ExpiresAt" <= :horizon:', order='"ExpiresAt" ASC', parameters={"horizon": horizon})

    def _refreshed_(self, row: dict, secrets: dict, expires, by) -> CredentialAPI:
        """Save new secrets, and optionally a new expiry, on a credential row."""
        fields = {"Secret": CredentialAPI.pack({**self._secrets_(row), **SecretAPI.unwrap(secrets)})}
        if expires is not MISSING: fields["ExpiresAt"] = self._expiry_(expires)
        credential = CredentialAPI.parse({**row, **fields})
        self._save_(credential, by=self._stamp_(by, None))
        self._erase_(row["UID"], row, fields)
        self._log_.info(lambda: f"Credential Refresh: Rotated ({credential.UID}) · {credential.Service} · {credential.Name}")
        return credential

    def refresh(self, uid: str, secrets: dict, *, expires=MISSING, by=MISSING) -> Union[CredentialAPI, None]:
        """Replace secret fields (and optionally the expiry) of a credential without a permission check.

        Returns:
            The saved credential, or None when it does not exist.
        """
        row = self._one_(uid)
        return None if row is None else self._refreshed_(row, secrets, expires, by)

    def rotate(self, uid: str) -> bool:
        """Renew a credential with the refresher registered for its service.

        Returns:
            True when rotated, False when the credential is missing or its service has no refresher.
        """
        row = self._one_(uid)
        refresher = self._refreshers_.get(row.get("Service")) if row is not None else None
        if refresher is None: return False
        secrets, expires = refresher(self._values_(row, self._one_(row.get("Parent"))))
        self._refreshed_(row, secrets, expires, "Framework")
        return True

    def test(self, uid: str, *, by=MISSING) -> str:
        """Check a credential with the tester registered for its service and return the tester's result.

        Raises:
            PermissionError: If the user may not use the credential or its parent.
            LookupError: If the service has no tester.
        """
        row, principal = self._one_(uid), self.principal(by)
        if not self._allows_(row, principal): raise PermissionError("Credential Test: Failed · You may not use this credential")
        tester = self._testers_.get(row["Service"])
        if tester is None: raise LookupError(f"Credential Test: Failed · No connection check for {row['Service']}")
        values = self._resolved_(row, principal, by)
        if values is None: raise PermissionError("Credential Test: Failed · You may not use the parent credential")
        return tester(values)

    def internal(self, *, service: str, name: str) -> Union[dict, None]:
        """Return the values of a framework credential without a permission check, marking it used by Framework; None when missing."""
        rows = self._select_(Service=service, Name=name)
        if not rows: return None
        self._used_(rows[0]["UID"], "Framework", None)
        return CredentialAPI.parse(rows[0]).values()

    def ensure(self, *, service: str, name: str, secret, by=MISSING, **fields) -> CredentialAPI:
        """Return the credential of a service and name, creating it with the given secret when absent."""
        rows = self._select_(Service=service, Name=name)
        if rows: return CredentialAPI.parse(rows[0])
        return self.store(by=by, Service=service, Name=name, Secret=CredentialAPI.pack(secret), **fields)