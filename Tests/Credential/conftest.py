"""Fixtures for the credential tests: a vault on the Tests database with the Auth and Credential schemas and one user per role."""
import pytest

from Library.Auth import AuthAPI, RoleAPI
from Library.Credential import VaultAPI
from Library.Database.Postgres.Postgres import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Script.Setup.Auth import setup_auth
from Script.Setup.Credential import setup_credential

@pytest.fixture(scope="module")
def vault():
    """Recreate the Credential schema in the Tests database, ensure the test users exist and yield a VaultAPI bound to it."""
    admin = PostgresDatabaseAPI(admin=True)
    try:
        admin.connect()
        if not admin.exists(database="Tests"): admin.create(database="Tests")
    finally:
        admin.disconnect()
    with PostgresDatabaseAPI(database="Tests") as db:
        db.executeone(QueryAPI('DROP SCHEMA IF EXISTS "Credential" CASCADE'))
        setup_auth(db)
        setup_credential(db)
    auth = AuthAPI(database="Tests")
    for username, role in (("admin@test.com", RoleAPI.Administrator), ("moderator@test.com", RoleAPI.Moderator), ("editor@test.com", RoleAPI.Editor), ("viewer@test.com", RoleAPI.Viewer), ("other@test.com", RoleAPI.Viewer)):
        if auth.find(username) is None: auth.create(username=username, email=username, name=username, password="secret", role=role)
    yield VaultAPI(database="Tests")