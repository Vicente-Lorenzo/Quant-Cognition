from Library.Strategy.Syntax import SweepAPI, SyntaxAPI
from Library.Utility.IO import read_yaml, write_yaml

def test_slots_render_with_the_house_separator():
    assert SyntaxAPI.format_slots([SweepAPI("SMA", "EMA"), SweepAPI(10, 20)]) == "{SMA, EMA} · {10, 20}"

def test_slots_round_trip_to_an_equivalent_space():
    assert SyntaxAPI.parse_slots(SyntaxAPI.format_slots([SweepAPI("SMA", "EMA"), SweepAPI(10, 20)])) == [SweepAPI("SMA", "EMA"), SweepAPI(10, 20)]
    assert SyntaxAPI.parse_slots(SyntaxAPI.format_slots(["ATR", 14])) == ["ATR", 14]

def test_braces_try_each_and_brackets_go_together():
    slots = SyntaxAPI.parse_slots("{[EURUSD, GBPUSD], [AUDUSD]} · [H1, D1] · Auto")
    assert isinstance(slots[0], SweepAPI) and slots[0] == [["EURUSD", "GBPUSD"], ["AUDUSD"]]
    assert type(slots[1]) is list and slots[1] == ["H1", "D1"] and slots[2] == "Auto"

def test_a_semicolon_is_accepted_because_the_separator_is_not_on_a_keyboard():
    assert SyntaxAPI.parse_slots("{SMA, EMA} ; {10, 20}") == SyntaxAPI.parse_slots("{SMA, EMA} · {10, 20}")

def test_a_plain_slot_stays_a_scalar():
    assert SyntaxAPI.parse_slots("SMA · Auto") == ["SMA", "Auto"]

def test_a_range_inside_a_sweep_survives_as_text():
    assert SyntaxAPI.parse_slots("{10..50:10, 100}") == [SweepAPI("10..50:10", 100)]

def test_an_empty_slot_text_is_no_slots():
    assert SyntaxAPI.parse_slots("   ") == []

def test_numbers_decode_and_text_survives():
    assert SyntaxAPI.parse_slots("ATR · 14 · 0.5 · Signal") == ["ATR", 14, 0.5, "Signal"]

def test_a_value_keeps_its_lists_and_its_empty_slots():
    assert SyntaxAPI.parse_value("Signal, , [EURUSD, GBPUSD]") == ["Signal", None, ["EURUSD", "GBPUSD"]]
    assert SyntaxAPI.format_value(["Signal", None, ["EURUSD", "GBPUSD"]]) == "Signal, , [EURUSD, GBPUSD]"

def test_numbered_recognizes_a_staged_body():
    assert SyntaxAPI.numbered({"1": {}, "2-3": {}}) is True
    assert SyntaxAPI.numbered({"Baseline": []}) is False
    assert SyntaxAPI.numbered({}) is False
    assert SyntaxAPI.numbered(None) is False

def test_a_parameter_file_round_trips_sweeps_lists_and_stages(tmp_path):
    data = {"Trend": {"TechnicalManagement": {"Baseline": [SweepAPI("SMA", "EMA"), SweepAPI(10, "20..40:10")], "ATR": ["ATR", 14]},
                      "MarketManagement": {"Majors": [SweepAPI(["EURUSD", "GBPUSD"], ["AUDUSD"]), "H1"], "Basket": [["EURUSD", "GBPUSD"], "H1"]},
                      "RiskManagement": {1: {"StopLossScale": [SweepAPI(1.0, 1.5)]}, 2: {"StopLossScale": ["Result=1"]}},
                      "FundamentalManagement": None}}
    path = tmp_path / "Optimization.yml"
    write_yaml(path, data, safe=False, sets=SweepAPI)
    text = path.read_text(encoding="utf-8")
    assert "- {SMA, EMA}" in text and "- {[EURUSD, GBPUSD], [AUDUSD]}" in text
    back = read_yaml(path, safe=False, sets=SweepAPI)
    assert back == data
    assert isinstance(back["Trend"]["TechnicalManagement"]["Baseline"][0], SweepAPI)
    assert type(back["Trend"]["MarketManagement"]["Basket"][0]) is list

def test_a_block_mapping_with_empty_values_stays_a_mapping(tmp_path):
    path = tmp_path / "Realtime.yml"
    path.write_text("Trend:\n  FundamentalManagement:\n    Calendar:\n    News:\n", encoding="utf-8")
    assert read_yaml(path, safe=False, sets=SweepAPI) == {"Trend": {"FundamentalManagement": {"Calendar": None, "News": None}}}