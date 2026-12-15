"""Setup.Auth: creates the Auth schema (Team, Office and User) and seeds the administrator account, storing its generated password in the vault."""
import sys
import secrets
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Auth.Auth import AuthAPI
from Library.Auth.Role import RoleAPI
from Library.Auth.Team import TeamAPI
from Library.Auth.Office import OfficeAPI
from Library.Auth.User import UserAPI
from Library.Credential import CredentialAPI, CredentialType, VaultAPI
from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI
from Script.Setup.Credential import setup_credential
from Script.Task import attempt, migrate

# The administrator's username and e-mail
ADMIN = "vicente.aser.lorenzo@gmail.com"

def setup_auth(db):
    """Creates the Auth schema and its tables.

    Args:
        db: The open database.
    """
    db.create(schema=AuthAPI.Schema)
    migrate(db, TeamAPI, OfficeAPI, UserAPI)

def seed_admin(auth, *, username=ADMIN, email=ADMIN, name="Vicente Lorenzo", password=None):
    """Creates the administrator when absent.

    Args:
        auth: The auth access.
        username: The administrator's username.
        email: The administrator's e-mail.
        name: The administrator's display name.
        password: The password; a random one when None.

    Returns:
        The password of the account just created, or None when it already existed.
    """
    if auth.find(username) is not None: return None
    secret = password or secrets.token_urlsafe(16)
    auth.create(username=username, email=email, name=name, password=secret, role=RoleAPI.Administrator, provider="Local")
    return secret

def store_admin(secret, *, database="Quant", username=ADMIN):
    """Stores the administrator's password in the vault, replacing a different one.

    Args:
        secret: The password.
        database: The database holding the vault.
        username: The administrator's username.

    Returns:
        A label of where it was stored.
    """
    with PostgresDatabaseAPI(database=database) as db:
        setup_credential(db)
    vault = VaultAPI(database=database)
    stored = vault.ensure(service="Framework", name="Administrator", secret=secret, by=username, Kind=CredentialType.Password.name, Identifier=CredentialAPI.pack(username), Owner=username)
    if stored.secrets()["Secret"].Value != secret: vault.update(stored.UID, by=username, Secret=CredentialAPI.pack(secret))
    return f"{CredentialAPI.Schema} Framework · Administrator"

def install_auth(database="Quant"):
    """Creates the schema and the administrator.

    Args:
        database: The database to set up.

    Returns:
        The outcome line: whether the administrator was created and where its password was stored.
    """
    with PostgresDatabaseAPI(database=database) as db:
        setup_auth(db)
    secret = seed_admin(AuthAPI(database=database))
    if secret is None: return "Schema + 3 Tables · Admin Present"
    return f"Schema + 3 Tables · Admin Created · Password In {store_admin(secret, database=database)}"

def main(database="Quant"):
    """Installs the Auth schema.

    Args:
        database: The database to set up.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return attempt(log, "Auth", lambda: install_auth(database))

if __name__ == "__main__":
    raise SystemExit(main())