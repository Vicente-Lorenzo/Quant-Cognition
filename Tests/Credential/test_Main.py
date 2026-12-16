"""Tests of the credential command line: prompting, masking, access, update, transfer, delete and due."""
import pytest

from Library.Credential import CredentialAPI, Main

DATABASE = "Tests"

ADMIN = "admin@test.com"
EDITOR = "editor@test.com"
VIEWER = "viewer@test.com"

@pytest.fixture
def clean(vault):
    """Delete every credential after the test, children before parents."""
    yield
    for row in sorted(vault._select_(), key=lambda row: row.get("Parent") is None): vault.delete(row["UID"], by=ADMIN)

def cli(capsys, user: str, *arguments) -> tuple:
    """Run the credential command as a user and return the exit code and the printed output."""
    code = Main.CredentialCommandAPI().main(["--database", DATABASE, "--user", user, *arguments])
    return code, capsys.readouterr().out

def typed(monkeypatch, **values):
    """Answer the secret prompts with the given values, keyed by the first word of the prompt; other prompts get an empty answer."""
    monkeypatch.setattr(Main.getpass, "getpass", lambda prompt: values.get(prompt.split(" ")[0], ""))

def test_a_secret_is_prompted_never_passed(vault, clean, capsys, monkeypatch):
    """A secret cannot be given as an argument and is read from the prompts, stored under the acting user."""
    with pytest.raises(SystemExit):
        Main.CredentialCommandAPI().main(["--database", DATABASE, "store", "--service", "Spotware", "--name", "Demo", "--secret", "hunter2"])
    typed(monkeypatch, Secret="cs", AccessToken="at")
    code, output = cli(capsys, EDITOR, "store", "--service", "Spotware", "--name", "Demo", "--kind", "OAuth2", "--identifier", '{"Identifier": "cid"}', "--secret", "--view-role", "Viewer", "--edit-role", "Editor")
    assert code == 0 and "stored" in output
    row = vault._select_(Service="Spotware", Name="Demo")[0]
    assert row["Owner"] == EDITOR and CredentialAPI.unpack(row["Secret"]) == {"Secret": "cs", "AccessToken": "at"}

def test_listing_masks_and_carries_access(vault, clean, capsys, monkeypatch):
    """The list and show output masks secrets and shows the reader's access level."""
    typed(monkeypatch, Secret="hunter2")
    cli(capsys, EDITOR, "store", "--service", "Framework", "--name", "Shared", "--secret", "--view-role", "Viewer", "--edit-role", "Editor")
    code, output = cli(capsys, VIEWER, "list")
    assert code == 0 and "Shared" in output and "hunter2" not in output and "***" in output and "View" in output
    code, output = cli(capsys, VIEWER, "show", "--service", "Framework", "--name", "Shared")
    assert code == 0 and "Access: View" in output and "hunter2" not in output

def test_reveal_needs_edit(vault, clean, capsys, monkeypatch):
    """A reader without edit access is rejected on reveal and the owner sees the secret."""
    typed(monkeypatch, Secret="hunter2")
    cli(capsys, EDITOR, "store", "--service", "Framework", "--name", "Shared", "--secret", "--view-role", "Viewer", "--edit-role", "Editor")
    code, output = cli(capsys, VIEWER, "reveal", "--service", "Framework", "--name", "Shared")
    assert code == 1 and "Rejected ·" in output and "hunter2" not in output
    code, output = cli(capsys, EDITOR, "reveal", "--service", "Framework", "--name", "Shared")
    assert code == 0 and "Secret: hunter2" in output

def test_update_merges_the_prompted_keys_and_renames(vault, clean, capsys, monkeypatch):
    """An update merges the prompted secret keys into the stored ones, renames the credential and sets its expiry."""
    typed(monkeypatch, Secret="cs", AccessToken="at", RefreshToken="rt")
    cli(capsys, ADMIN, "store", "--service", "Spotware", "--name", "Demo", "--kind", "OAuth2", "--secret")
    typed(monkeypatch, AccessToken="new")
    code, output = cli(capsys, ADMIN, "update", "--service", "Spotware", "--name", "Demo", "--secret", "--rename", "Live", "--expires", "2026-12-31 00:00:00")
    assert code == 0 and "updated" in output
    row = vault._select_(Service="Spotware", Name="Live")[0]
    assert CredentialAPI.unpack(row["Secret"]) == {"Secret": "cs", "AccessToken": "new", "RefreshToken": "rt"}
    assert row["ExpiresAt"].year == 2026

def test_transfer_and_delete(vault, clean, capsys, monkeypatch):
    """Only an editor may transfer a credential, and the new owner may then delete it."""
    typed(monkeypatch, Secret="x")
    cli(capsys, EDITOR, "store", "--service", "Framework", "--name", "Mine", "--secret")
    code, output = cli(capsys, VIEWER, "transfer", "--service", "Framework", "--name", "Mine", "--to", VIEWER)
    assert code == 1 and "Rejected ·" in output
    code, output = cli(capsys, EDITOR, "transfer", "--service", "Framework", "--name", "Mine", "--to", VIEWER)
    assert code == 0 and vault._select_(Name="Mine")[0]["Owner"] == VIEWER
    code, output = cli(capsys, VIEWER, "delete", "--service", "Framework", "--name", "Mine")
    assert code == 0 and vault._select_(Name="Mine") == []

def test_due_lists_only_what_the_reader_may_see(vault, clean, capsys, monkeypatch):
    """The due list contains only expiring credentials the reader may view."""
    typed(monkeypatch, Secret="x")
    cli(capsys, ADMIN, "store", "--service", "Framework", "--name", "Private", "--secret", "--expires", "2000-01-01 00:00:00")
    cli(capsys, ADMIN, "store", "--service", "Framework", "--name", "Open", "--secret", "--expires", "2000-01-01 00:00:00", "--view-role", "Viewer", "--edit-role", "Viewer")
    code, output = cli(capsys, VIEWER, "due")
    assert code == 0 and "Open" in output and "Private" not in output and "x " not in output.split("\n", 1)[1]

def test_a_missing_target_is_rejected(vault, clean, capsys):
    """An unknown credential or a missing target is reported with exit code 1."""
    code, output = cli(capsys, ADMIN, "show", "--service", "Framework", "--name", "Nothing")
    assert code == 1 and "not found" in output
    code, output = cli(capsys, ADMIN, "show")
    assert code == 1 and "--uid" in output

def test_no_user_acts_as_the_administrator(vault, clean, capsys, monkeypatch):
    """Without --user the command acts as the first Administrator."""
    typed(monkeypatch, Secret="x")
    code = Main.CredentialCommandAPI().main(["--database", DATABASE, "store", "--service", "Framework", "--name", "Defaulted", "--secret"])
    capsys.readouterr()
    administrator = vault.administrator()
    assert code == 0 and administrator is not None and vault._select_(Name="Defaulted")[0]["Owner"] == administrator