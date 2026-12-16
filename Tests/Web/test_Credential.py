"""Tests for the credential page: masked rows, roles, reveal, edit, save, test and the form templates."""
import dash
import pytest
from datetime import datetime

from Library.Auth import RoleAPI
from Library.Credential import CredentialAPI, CredentialType, SecretAPI

@pytest.fixture(scope="module")
def page(application):
    """Returns the credential page."""
    return application._pages_["/framework/credential/"]

def test_the_page_is_a_viewer_page(page):
    """Proves the page requires the Viewer role and sits at its route."""
    assert page.access is RoleAPI.Viewer
    assert page.endpoint == "/framework/credential/"

def test_the_grid_masks_every_secret(page):
    """Proves the grid shows the mask for the secret and the roles as labels."""
    row = page._row_({"UID": "x", "Service": "Spotware", "Name": "Demo", "Kind": CredentialType.OAuth2.name,
                      "Identifier": CredentialAPI.pack({"Identifier": "cid"}),
                      "Secret": CredentialAPI.pack({"Secret": SecretAPI.MASK}),
                      "Owner": "vicente", "ViewRole": RoleAPI.Viewer.name, "EditRole": RoleAPI.Editor.name})
    assert row["Identifier"] == "Identifier: cid"
    assert row["Secret"] == f"Secret: {SecretAPI.MASK}"
    assert row["View"] == "Viewer" and row["Edit"] == "Editor"

def test_a_null_threshold_reads_as_owner_only(page):
    """Proves an empty role threshold reads as Owner and an empty secret shows the mask."""
    row = page._row_({"UID": "x", "Service": "Framework", "Name": "Private", "Kind": CredentialType.Password.name,
                      "Identifier": None, "Secret": None, "Owner": "vicente", "ViewRole": None, "EditRole": None})
    assert row["View"] == "Owner" and row["Edit"] == "Owner"
    assert row["Secret"] == SecretAPI.MASK

def test_the_role_choices_offer_owner_only_and_never_public(page):
    """Proves the role choices start with Owner and never offer Public."""
    values = [choice["value"] for choice in page._ROLES_]
    assert values[0] == "" and RoleAPI.Public.name not in values
    assert values[1:] == [RoleAPI.Viewer.name, RoleAPI.Editor.name, RoleAPI.Moderator.name, RoleAPI.Administrator.name]

def test_a_refused_reveal_notifies_instead_of_silently_stopping(page, monkeypatch):
    """Proves a refused reveal notifies the user and leaves the panel alone."""
    messages = []
    monkeypatch.setattr(page._vault_, "reveal", lambda uid, by=None: None)
    monkeypatch.setattr(page, "_actor_", lambda: "viewer@test.com")
    monkeypatch.setattr(page.app.notify, "error", lambda message, **kwargs: messages.append(message))
    assert page._reveal_(1, {"selected": ["some-uid"]}) is dash.no_update
    assert messages == ["You may not reveal this credential"]

def test_a_reveal_renders_one_row_per_secret(page, monkeypatch):
    """Proves a reveal shows one toggle per secret key with its value."""
    monkeypatch.setattr(page._vault_, "reveal", lambda uid, by=None: {"Secret": "cs", "AccessToken": "at"})
    monkeypatch.setattr(page, "_actor_", lambda: "admin@test.com")
    rendered = page._reveal_(1, {"selected": ["some-uid"]})
    assert [child.children[0].children for child in rendered] == ["Secret", "AccessToken"]
    assert [child.children[1].children for child in rendered] == ["cs", "at"]

def test_hiding_restores_the_mask(page):
    """Proves Hide shows the mask again."""
    assert page._hide_(1).children == SecretAPI.MASK

def test_the_grid_carries_the_readers_access(page):
    """Proves the grid has an Access column that carries the reader's access."""
    assert "Access" in page._COLUMNS_
    assert page._row_({"UID": "x", "Service": "S", "Name": "N", "Kind": "Password", "Access": "View"})["Access"] == "View"

def test_editing_never_prefills_the_secret(page, monkeypatch):
    """Proves the edit dialog opens with an empty secret and the stored identifier and roles."""
    row = {"UID": "x", "Service": "Spotware", "Name": "Demo", "Kind": CredentialType.OAuth2.name, "Identifier": CredentialAPI.pack({"Identifier": "cid"}), "Secret": CredentialAPI.pack({"Secret": SecretAPI.MASK}), "Fields": None, "ExpiresAt": None, "Parent": None, "Owner": "owner@test.com", "ViewRole": RoleAPI.Viewer.name, "EditRole": None, "Access": "Edit"}
    monkeypatch.setattr(page._vault_, "credential", lambda uid, by=None: row)
    monkeypatch.setattr(page, "_actor_", lambda: "owner@test.com")
    opened = dict(zip(["open", "mode", "title", *[entry.name for entry in page._FIELDS_]], page._open_(1, {"selected": ["x"]})))
    assert opened["secret"] == "" and opened["identifier"] == CredentialAPI.pack({"Identifier": "cid"})
    assert opened["owner"] == "owner@test.com" and opened["view"] == "Viewer" and opened["edit"] == ""

def test_a_view_only_row_cannot_be_opened_for_edit(page, monkeypatch):
    """Proves a row the user may only view is refused for editing, with a notification."""
    messages = []
    monkeypatch.setattr(page._vault_, "credential", lambda uid, by=None: {"UID": "x", "Access": "View"})
    monkeypatch.setattr(page, "_actor_", lambda: "viewer@test.com")
    monkeypatch.setattr(page.app.notify, "error", lambda message, **kwargs: messages.append(message))
    assert page._open_(1, {"selected": ["x"]})[0] is dash.no_update
    assert messages == ["You may not edit this credential"]

def test_saving_parses_values_and_leaves_an_empty_secret_alone(page, monkeypatch):
    """Proves a save trims and parses the form, and an empty secret is sent as None so the stored one stays."""
    calls = []
    monkeypatch.setattr(page._vault_, "update", lambda uid, by=None, **fields: calls.append(fields) or fields)
    monkeypatch.setattr(page, "_actor_", lambda: "owner@test.com")
    monkeypatch.setattr(page.app.notify, "success", lambda message, **kwargs: None)
    values = (" Spotware ", "Demo", "OAuth2", '{"Identifier": "cid"}', "", '{"Host": "demo.ctraderapi.com"}', "2026-12-31 00:00:00", "", "owner@test.com", "Viewer", "Editor")
    assert page._save_(1, {"mode": "update", "uid": "x"}, *values)[0] is False
    saved = calls[0]
    assert saved["Service"] == "Spotware" and saved["Secret"] is None
    assert CredentialAPI.unpack(saved["Identifier"]) == {"Identifier": "cid"} and CredentialAPI.unpack(saved["Fields"]) == {"Host": "demo.ctraderapi.com"}
    assert saved["ExpiresAt"] == "2026-12-31 00:00:00" and saved["ViewRole"] == "Viewer" and saved["EditRole"] == "Editor"

def test_a_numeric_looking_secret_stays_text(page):
    """Proves a secret that looks like a number is stored as text."""
    assert CredentialAPI.unpack(CredentialAPI.entry("12345", "Secret")) == "12345"
    assert CredentialAPI.unpack(CredentialAPI.entry("hunter2", "Secret")) == "hunter2"

def test_fields_must_be_a_json_object(page, monkeypatch):
    """Proves the accessory fields are refused unless they are a JSON object."""
    messages = []
    monkeypatch.setattr(page, "_actor_", lambda: "owner@test.com")
    monkeypatch.setattr(page.app.notify, "error", lambda message, **kwargs: messages.append(message))
    values = ("Spotware", "Demo", "Password", "", "", "not json", "", "", "", "", "")
    assert page._save_(1, {"mode": "create"}, *values) == (dash.no_update, dash.no_update)
    assert messages == ["Credential Fields: Failed · Expected a JSON object"]

def test_a_refused_store_is_reported(page, monkeypatch):
    """Proves a refused store is notified, not raised."""
    messages = []
    def refuse(by=None, **fields):
        """Raises the permission error a refused store raises."""
        raise PermissionError("Access Owner: Failed · Only an Administrator may assign x as owner")
    monkeypatch.setattr(page._vault_, "store", refuse)
    monkeypatch.setattr(page, "_actor_", lambda: "editor@test.com")
    monkeypatch.setattr(page.app.notify, "error", lambda message, **kwargs: messages.append(message))
    values = ("Spotware", "Demo", "Password", "", "x", "", "", "", "x", "", "")
    assert page._save_(1, {"mode": "create"}, *values) == (dash.no_update, dash.no_update)
    assert messages and messages[0].startswith("Access Owner: Failed")

def test_expiry_renders_in_the_display_format(page):
    """Proves an expiry is shown as `YYYY-MM-DD HH:MM:SS`."""
    assert page._row_({"UID": "x", "ExpiresAt": datetime(2026, 12, 31, 8, 30)})["Expires"] == "2026-12-31 08:30:00"

def test_a_new_selection_conceals_a_revealed_secret(page):
    """Proves changing the selection hides a revealed secret."""
    assert page._conceal_({"selected": ["y"]}).children == SecretAPI.MASK

def test_validity_is_an_icon_and_a_label(page):
    """Proves the validity is an LED with its name and its column renders as Markdown."""
    badge = page._validity_(None)
    assert "led-none" in badge and "Permanent" in badge
    assert "Validity" in page._markdown_columns_()

def test_the_kind_drives_the_key_templates(page):
    """Proves the credential kind sets the identifier and secret templates."""
    identifier, secret = page._template_(CredentialType.OAuth2.name)
    assert CredentialAPI.unpack(identifier) == {"Identifier": "", "Account": ""}
    assert CredentialAPI.unpack(secret) == {"Secret": "", "AccessToken": "", "RefreshToken": ""}

def test_the_test_button_reports_both_outcomes(page, monkeypatch):
    """Proves Test notifies a success with a reload, and a failure with no update."""
    notes = []
    monkeypatch.setattr(page, "_actor_", lambda: "viewer@test.com")
    monkeypatch.setattr(page.app.notify, "success", lambda message, **kwargs: notes.append(("success", message)))
    monkeypatch.setattr(page.app.notify, "error", lambda message, **kwargs: notes.append(("error", message)))
    monkeypatch.setattr(page._vault_, "test", lambda uid, by=None: "Application authenticated")
    assert page._test_(1, {"selected": ["x"]}) is not dash.no_update
    def refuse(uid, by=None):
        """Raises the error a failed connection test raises."""
        raise RuntimeError("CH_CLIENT_AUTH_FAILURE · Wrong secret")
    monkeypatch.setattr(page._vault_, "test", refuse)
    assert page._test_(1, {"selected": ["x"]}) is dash.no_update
    assert notes == [("success", "Application authenticated"), ("error", "CH_CLIENT_AUTH_FAILURE · Wrong secret")]

def test_every_empty_select_shows_its_label_instead_of_a_blank(page):
    """Proves each select whose value is empty shows the label of its empty option as placeholder."""
    shown = {entry.name: entry.build(page)[0].placeholder for entry in page._FIELDS_ if entry.control.value == "select" and entry.initial(page) == ""}
    assert shown == {"parent": "(none)", "view": "Owner", "edit": "Owner"}