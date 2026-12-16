"""Tests for `FieldAPI`, the form field declaration: controls, names, defaults, reading, writing, payloads, requirements and the command line."""
from Library.App.V2.Component.Field import ControlType, FieldAPI
from Library.App.V2.Component.Component import SelectAPI

_SPEC_ = (
    FieldAPI(name="uid", label="UID", identity=True),
    FieldAPI(name="name", required=True),
    FieldAPI(name="kind", control="select", default="Scheduled", options=[{"label": "Scheduled", "value": "Scheduled"}]),
    FieldAPI(name="maxretry", label="Max Retry", column="MaxRetry", control="number", default=0),
    FieldAPI(name="waits", control="switch", default=True),
    FieldAPI(name="relative", control="switch", stored=False, rendered=False, default=False),
)

def test_control_accepts_a_lowercase_value():
    """Proves the control can be given as a lowercase string."""
    assert FieldAPI(name="x", control="select").control is ControlType.Select

def test_control_defaults_to_text():
    """Proves the control defaults to text."""
    assert FieldAPI(name="x").control is ControlType.Text

def test_attribute_and_identifier_derive_from_the_name():
    """Proves the attribute and the id come from the name."""
    entry = FieldAPI(name="maxretry")
    assert entry.attribute == "F_MAXRETRY"
    assert entry.id.name == "F_MAXRETRY"

def test_label_defaults_to_a_titled_name():
    """Proves the label is the name in title case."""
    assert FieldAPI(name="retry_delay").label == "Retry Delay"

def test_column_defaults_to_the_label_without_spaces():
    """Proves the column is the label without spaces."""
    assert FieldAPI(name="requires_approval").column == "RequiresApproval"

def test_explicit_column_wins():
    """Proves a given column overrides the derived one."""
    assert FieldAPI(name="workflow", column="WID").column == "WID"

def test_switch_is_reported():
    """Proves a switch control is reported as switched."""
    assert FieldAPI(name="waits", control="switch").switched is True
    assert FieldAPI(name="name").switched is False

def test_index_maps_names_to_entries():
    """Proves the index maps each name to its field."""
    assert FieldAPI.index(_SPEC_)["kind"].column == "Kind"

def test_default_may_be_a_callable_resolved_against_the_page():
    """Proves a callable default is resolved against the page."""
    entry = FieldAPI(name="owner", default=lambda page: page.owner)
    assert entry.initial(type("Page", (), {"owner": "me"})) == "me"

def test_options_may_be_a_callable_resolved_against_the_page_and_the_row():
    """Proves options can be a callable of the page and the row, and a fixed list is returned as is."""
    entry = FieldAPI(name="after", control="select", options=lambda page, row: [{"label": uid, "value": uid} for uid in page.uids if uid != (row or {}).get("UID")])
    page = type("Page", (), {"uids": ["A", "B"]})
    assert entry.dynamic and not _SPEC_[2].dynamic
    assert entry.choose(page) == [{"label": "A", "value": "A"}, {"label": "B", "value": "B"}]
    assert entry.choose(page, {"UID": "A"}) == [{"label": "B", "value": "B"}]
    assert _SPEC_[2].choose(page) == _SPEC_[2].options

def test_read_falls_back_to_the_default():
    """Proves reading a missing column gives the default."""
    assert _SPEC_[3].read({}) == 0
    assert _SPEC_[3].read({"MaxRetry": 5}) == 5

def test_read_of_a_switch_defaulting_true_treats_absence_as_true():
    """Proves a missing switch reads as its default, True."""
    assert _SPEC_[4].read({}) is True
    assert _SPEC_[4].read({"Waits": False}) is False

def test_read_of_a_switch_defaulting_false_treats_absence_as_false():
    """Proves a missing switch reads as its default, False."""
    assert _SPEC_[5].read({}) is False

def test_read_honors_a_decoder():
    """Proves reading applies the decoder."""
    entry = FieldAPI(name="workflow", column="WID", decode=lambda row: row.get("WID") or "")
    assert entry.read({"WID": None}) == ""

def test_write_blanks_empty_text_to_none():
    """Proves empty text is written as None."""
    assert _SPEC_[1].write("") is None
    assert _SPEC_[1].write("Alpha") == "Alpha"

def test_write_zeroes_an_empty_number():
    """Proves an empty number is written as 0."""
    assert _SPEC_[3].write(None) == 0

def test_write_coerces_a_switch_to_bool():
    """Proves a switch is written as a boolean."""
    assert _SPEC_[4].write(1) is True

def test_write_honors_an_encoder():
    """Proves writing applies the encoder."""
    assert FieldAPI(name="x", encode=lambda value: value.upper()).write("a") == "A"

def test_payload_skips_the_identity_and_unstored_entries():
    """Proves the payload leaves out the identity and the fields that are not stored."""
    payload = FieldAPI.payload(_SPEC_, ("uid-1", "Alpha", "Manual", 2, True, True))
    assert payload == {"Name": "Alpha", "Kind": "Manual", "MaxRetry": 2, "Waits": True}

def test_missing_reports_nothing_when_satisfied():
    """Proves no field is missing when the required ones are filled."""
    assert FieldAPI.missing(_SPEC_, ("uid-1", "Alpha", "Manual", 0, True, False)) == []

def test_missing_names_one_absent_field():
    """Proves an empty required field is named."""
    assert FieldAPI.missing(_SPEC_, ("uid-1", "", "Manual", 0, True, False)) == ["Name"]

def test_missing_lists_several_absent_fields():
    """Proves several empty required fields are all named."""
    spec = (FieldAPI(name="a", required=True), FieldAPI(name="b", required=True), FieldAPI(name="c", required=True))
    assert FieldAPI.missing(spec, ("", "", "")) == ["A", "B", "C"]

def test_choices_pair_each_value_with_itself():
    """Proves each choice uses the value as its label."""
    assert FieldAPI.choices(["A", "B"]) == [{"label": "A", "value": "A"}, {"label": "B", "value": "B"}]

def test_command_quotes_a_value_with_spaces():
    """Proves the command quotes a value with spaces and writes a switch as a bare flag."""
    spec = (FieldAPI(name="ticker"), FieldAPI(name="description"), FieldAPI(name="plot", control="switch"))
    assert FieldAPI.command(spec, ("EURUSD", "two words", True), "Backtesting") == 'Backtesting --ticker EURUSD --description "two words" --plot'

def test_parse_reads_a_command_back():
    """Proves a command parses back into its fields."""
    spec = (FieldAPI(name="ticker"), FieldAPI(name="description"), FieldAPI(name="plot", control="switch"))
    command = FieldAPI.command(spec, ("EURUSD", "two words", True), "Backtesting")
    assert FieldAPI.parse(spec, command) == {"Ticker": "EURUSD", "Description": "two words", "Plot": "Yes"}
def test_an_empty_valued_option_names_the_selects_placeholder():
    """Proves a select whose empty option has a label shows it as the placeholder."""
    none = [{"label": "(none)", "value": ""}, {"label": "Web", "value": "Web"}]
    assert SelectAPI(options=none, value="").build()[0].placeholder == "(none)"
    assert SelectAPI(options=none, value=None, placeholder="Predecessor").build()[0].placeholder == "Predecessor"
    assert not hasattr(SelectAPI(options=[{"label": "Web", "value": "Web"}]).build()[0], "placeholder")
    assert FieldAPI(name="after", control="select", default="", options=none).build(type("Page", (), {"F_AFTER": {"type": "select"}})())[0].placeholder == "(none)"