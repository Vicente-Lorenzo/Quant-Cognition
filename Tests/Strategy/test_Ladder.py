"""Tests of `LadderAPI`: resolving, merging, promoting and pinning strategy parameters across the scope ladder and the run kinds."""
import pytest

from Library.Strategy.Hybrid import DDPGStrategyAPI
from Library.Strategy.Ladder import LadderAPI
from Library.Strategy.Rule.Trend import TrendStrategyAPI

RUNGS = ("Spotware(cTrader)", "Forex(Major)", "EURUSD", "Daily")

@pytest.fixture
def ladder(tmp_path):
    """A `LadderAPI` rooted in a temporary directory."""
    return LadderAPI(root=tmp_path)

def test_key_strips_the_class_suffix():
    """A strategy key is its class name without the `StrategyAPI` suffix."""
    assert TrendStrategyAPI.key() == "Trend"
    assert DDPGStrategyAPI.key() == "DDPG"

def test_backtesting_inherits_the_realtime_defaults():
    """The backtesting defaults equal the realtime defaults."""
    assert TrendStrategyAPI.defaults("Backtesting") == TrendStrategyAPI.defaults("Realtime")

def test_defaults_are_copied_not_shared():
    """Mutating returned defaults does not change the defaults of the next call."""
    first = TrendStrategyAPI.defaults("Backtesting")
    first["MoneyManagement"]["RiskPercentage"] = ["mutated"]
    assert TrendStrategyAPI.defaults("Backtesting")["MoneyManagement"]["RiskPercentage"] != ["mutated"]

def test_scopes_walk_from_global_to_most_specific():
    """Scopes run from the global one to the most specific one, one rung at a time."""
    assert LadderAPI.scopes("a", "b") == ((), ("a",), ("a", "b"))

def test_merge_is_key_by_key():
    """Merging overrides the base key by key within each section."""
    base = {"Money": {"Risk": [1.0], "Factor": [2.0]}, "Signal": None}
    assert LadderAPI.merge(base, {"Money": {"Risk": [9.0]}}) == {"Money": {"Risk": [9.0], "Factor": [2.0]}, "Signal": None}

def test_merge_never_mutates_the_base():
    """Merging leaves the base mapping unchanged."""
    base = {"Money": {"Risk": [1.0]}}
    LadderAPI.merge(base, {"Money": {"Risk": [9.0]}})
    assert base == {"Money": {"Risk": [1.0]}}

def test_an_explicit_none_overrides_rather_than_inherits():
    """An override section set to `None` replaces the base section instead of inheriting from it."""
    assert LadderAPI.merge({"Risk": {"Stop": [1.5]}}, {"Risk": None}) == {"Risk": None}

def test_a_missing_override_resolves_to_defaults(ladder):
    """Without any override the strategy's defaults resolve, with the defaults origin as the only trail entry."""
    sections, trail = ladder.resolve(TrendStrategyAPI, "Backtesting", *RUNGS)
    assert sections == TrendStrategyAPI.defaults("Backtesting")
    assert trail == [LadderAPI._ORIGIN_]

def test_an_unconfigured_security_does_not_fail(ladder):
    """Resolving a security that has no configuration returns the defaults."""
    sections, trail = ladder.resolve(TrendStrategyAPI, "Realtime", "Broker", "Category", "NOSUCH", "Minute")
    assert sections and trail == [LadderAPI._ORIGIN_]

def test_a_partial_override_keeps_every_other_value(ladder):
    """A partial override changes only the values it names and the trail gains one entry."""
    ladder.promote(TrendStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [2.5]}}, *RUNGS)
    sections, trail = ladder.resolve(TrendStrategyAPI, "Backtesting", *RUNGS)
    defaults = TrendStrategyAPI.defaults("Backtesting")
    assert sections["MoneyManagement"]["RiskPercentage"] == [2.5]
    assert sections["MoneyManagement"]["DrawdownFactor"] == defaults["MoneyManagement"]["DrawdownFactor"]
    assert sections["RiskManagement"] == defaults["RiskManagement"]
    assert len(trail) == 2

def test_a_narrower_scope_beats_a_broader_one(ladder):
    """An override at a narrower scope wins over one at a broader scope, and both appear in the trail."""
    ladder.promote(TrendStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [9.9]}}, "Spotware(cTrader)")
    ladder.promote(TrendStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [2.5]}}, *RUNGS)
    sections, trail = ladder.resolve(TrendStrategyAPI, "Backtesting", *RUNGS)
    assert sections["MoneyManagement"]["RiskPercentage"] == [2.5]
    assert len(trail) == 3

def test_one_strategy_override_does_not_reach_another(ladder):
    """An override promoted for one strategy does not affect another strategy."""
    ladder.promote(TrendStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [2.5]}}, *RUNGS)
    sections, trail = ladder.resolve(DDPGStrategyAPI, "Backtesting", *RUNGS)
    assert sections == DDPGStrategyAPI.defaults("Backtesting")
    assert trail == [LadderAPI._ORIGIN_]

def test_provenance_reports_the_declared_origin(ladder):
    """The provenance of a resolved scope is the origin given when it was promoted."""
    ladder.promote(TrendStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [2.5]}}, *RUNGS, origin="Optimization run abc123")
    assert ladder.provenance(TrendStrategyAPI, "Backtesting", *RUNGS) == "Optimization run abc123"

def test_provenance_falls_back_to_defaults(ladder):
    """Without an override the provenance is the defaults origin."""
    assert ladder.provenance(TrendStrategyAPI, "Backtesting", *RUNGS) == LadderAPI._ORIGIN_

def test_promotion_leaves_other_strategies_in_the_same_file(ladder):
    """Promoting one strategy keeps the overrides of the other strategies in the same file."""
    ladder.promote(TrendStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [2.5]}}, *RUNGS)
    ladder.promote(DDPGStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [3.5]}}, *RUNGS)
    assert ladder.resolve(TrendStrategyAPI, "Backtesting", *RUNGS)[0]["MoneyManagement"]["RiskPercentage"] == [2.5]
    assert ladder.resolve(DDPGStrategyAPI, "Backtesting", *RUNGS)[0]["MoneyManagement"]["RiskPercentage"] == [3.5]

def test_a_corrupt_override_is_survived(ladder, tmp_path):
    """An unreadable override file is ignored and the defaults resolve."""
    path = ladder.override("Backtesting", *RUNGS)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ this is not: valid: yaml", encoding="utf-8")
    sections, trail = ladder.resolve(TrendStrategyAPI, "Backtesting", *RUNGS)
    assert sections == TrendStrategyAPI.defaults("Backtesting")
    assert trail == [LadderAPI._ORIGIN_]

def test_merge_blends_two_flat_bodies():
    """Two flat section bodies merge key by key."""
    blended = LadderAPI.merge({"Technical": {"Baseline": ["SMA"], "Filter1": ["TT"]}}, {"Technical": {"Baseline": ["EMA"]}})
    assert blended == {"Technical": {"Baseline": ["EMA"], "Filter1": ["TT"]}}

def test_merge_lets_a_staged_body_replace_a_flat_one():
    """A staged section body replaces a flat one instead of merging with it."""
    blended = LadderAPI.merge({"Technical": {"Baseline": ["SMA"], "Filter1": ["TT"]}},
                              {"Technical": {"1": {"Baseline": [["EMA", "WMA"]]}}})
    assert blended == {"Technical": {"1": {"Baseline": [["EMA", "WMA"]]}}}

def test_merge_still_blends_two_staged_bodies():
    """Two staged section bodies merge stage by stage."""
    blended = LadderAPI.merge({"Technical": {"1": {"Baseline": ["SMA"]}, "2": {"Filter1": ["TT"]}}},
                              {"Technical": {"1": {"Baseline": ["EMA"]}}})
    assert blended == {"Technical": {"1": {"Baseline": ["EMA"]}, "2": {"Filter1": ["TT"]}}}

def test_sparse_returns_only_what_the_file_holds(tmp_path):
    """The sparse view holds only what the override file stores, and is empty before any promotion."""
    ladder = LadderAPI(root=tmp_path)
    assert ladder.sparse(TrendStrategyAPI, "Optimization") == {}
    ladder.promote(TrendStrategyAPI, "Optimization", {"MoneyManagement": {"RiskPercentage": [[1.0]]}})
    assert ladder.sparse(TrendStrategyAPI, "Optimization") == {"MoneyManagement": {"RiskPercentage": [[1.0]]}}

def test_sparse_hands_back_a_copy(tmp_path):
    """Mutating the sparse view does not change the stored override."""
    ladder = LadderAPI(root=tmp_path)
    ladder.promote(TrendStrategyAPI, "Optimization", {"MoneyManagement": {"RiskPercentage": [[1.0]]}})
    lifted = ladder.sparse(TrendStrategyAPI, "Optimization")
    lifted["MoneyManagement"]["RiskPercentage"] = [[9.9]]
    assert ladder.sparse(TrendStrategyAPI, "Optimization") == {"MoneyManagement": {"RiskPercentage": [[1.0]]}}

def test_backtesting_inherits_realtime_overrides(ladder):
    """A backtesting run resolves the realtime overrides."""
    ladder.promote(TrendStrategyAPI, "Realtime", {"MoneyManagement": {"RiskPercentage": [9.9]}}, *RUNGS)
    resolved, _ = ladder.resolve(TrendStrategyAPI, "Backtesting", *RUNGS)
    assert resolved["MoneyManagement"]["RiskPercentage"] == [9.9]

def test_a_backtesting_override_diverges_without_touching_realtime(ladder):
    """A backtesting override replaces the realtime value for backtesting only."""
    ladder.promote(TrendStrategyAPI, "Realtime", {"MoneyManagement": {"RiskPercentage": [9.9]}}, *RUNGS)
    ladder.promote(TrendStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [0.5]}}, *RUNGS)
    assert ladder.resolve(TrendStrategyAPI, "Backtesting", *RUNGS)[0]["MoneyManagement"]["RiskPercentage"] == [0.5]
    assert ladder.resolve(TrendStrategyAPI, "Realtime", *RUNGS)[0]["MoneyManagement"]["RiskPercentage"] == [9.9]

def test_realtime_never_inherits_backtesting(ladder):
    """A realtime run does not resolve backtesting overrides."""
    ladder.promote(TrendStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [0.5]}}, *RUNGS)
    resolved, _ = ladder.resolve(TrendStrategyAPI, "Realtime", *RUNGS)
    assert resolved["MoneyManagement"]["RiskPercentage"] != [0.5]

def test_a_more_specific_backtesting_override_beats_a_broader_realtime_one(ladder):
    """A backtesting override at a narrower scope wins over an inherited realtime override at a broader scope."""
    ladder.promote(TrendStrategyAPI, "Realtime", {"MoneyManagement": {"RiskPercentage": [9.9]}}, *RUNGS[:1])
    ladder.promote(TrendStrategyAPI, "Backtesting", {"MoneyManagement": {"RiskPercentage": [0.5]}}, *RUNGS)
    assert ladder.resolve(TrendStrategyAPI, "Backtesting", *RUNGS)[0]["MoneyManagement"]["RiskPercentage"] == [0.5]

def test_optimization_and_learning_stay_independent(ladder):
    """An optimization run does not resolve realtime overrides."""
    ladder.promote(TrendStrategyAPI, "Realtime", {"MoneyManagement": {"RiskPercentage": [9.9]}}, *RUNGS)
    resolved, _ = ladder.resolve(TrendStrategyAPI, "Optimization", *RUNGS)
    assert resolved["MoneyManagement"]["RiskPercentage"] != [9.9]

def test_lineage_is_one_directional():
    """Backtesting inherits from realtime while realtime and optimization inherit from no other kind."""
    assert TrendStrategyAPI.lineage("Backtesting") == ("Realtime", "Backtesting")
    assert TrendStrategyAPI.lineage("Realtime") == ("Realtime",)
    assert TrendStrategyAPI.lineage("Optimization") == ("Optimization",)

def test_provenance_names_the_kind_it_came_through(ladder):
    """The provenance of an inherited override names the kind it came through."""
    ladder.promote(TrendStrategyAPI, "Realtime", {"MoneyManagement": {"RiskPercentage": [9.9]}}, *RUNGS)
    assert "via Realtime" in ladder.provenance(TrendStrategyAPI, "Backtesting", *RUNGS)

def test_a_pinned_file_overrides_the_defaults_key_by_key(ladder, tmp_path):
    """Pinning a file overrides the defaults key by key, writes the result to the target and appends the source to the trail."""
    source = tmp_path / "Pinned.yml"
    source.write_text("MoneyManagement:\n  RiskPercentage: [2.5]\n", encoding="utf-8")
    parameters, trail = ladder.pin(TrendStrategyAPI, "Backtesting", source, tmp_path / "Run" / "Parameters.yml")
    defaults = TrendStrategyAPI.defaults("Backtesting")
    assert parameters.data["MoneyManagement"]["RiskPercentage"] == [2.5]
    assert parameters.data["RiskManagement"] == defaults["RiskManagement"]
    assert trail == [LadderAPI._ORIGIN_, str(source)]

def test_a_pinned_parameter_never_writes_back_to_its_source(ladder, tmp_path):
    """Changing the pinned parameters leaves the source file untouched."""
    source = tmp_path / "Pinned.yml"
    source.write_text("MoneyManagement:\n  RiskPercentage: [2.5]\n", encoding="utf-8")
    target = tmp_path / "Run" / "Parameters.yml"
    target.parent.mkdir()
    parameters, _ = ladder.pin(TrendStrategyAPI, "Backtesting", source, target)
    parameters.MoneyManagement.RiskPercentage = [9.0]
    assert "2.5" in source.read_text(encoding="utf-8") and target.is_file()

def test_a_pinned_file_that_does_not_exist_fails_loudly(ladder, tmp_path):
    """Pinning a missing file raises."""
    with pytest.raises(Exception):
        ladder.pin(TrendStrategyAPI, "Backtesting", tmp_path / "Absent.yml", tmp_path / "Parameters.yml")

def test_a_pinned_file_refuses_a_section_the_strategy_does_not_have(ladder, tmp_path):
    """Pinning a file with an unknown section raises a `ValueError` naming it."""
    source = tmp_path / "Override.yml"
    source.write_text("Trend:\n  MoneyManagement:\n    RiskPercentage: [2.5]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown sections Trend"):
        ladder.pin(TrendStrategyAPI, "Backtesting", source, tmp_path / "Parameters.yml")

def test_a_pinned_file_keeps_its_own_key_order(ladder, tmp_path):
    """Pinned parameters keep the key order of the file."""
    source = tmp_path / "Pinned.yml"
    source.write_text("TechnicalManagement:\n  Zeta: [1]\n  Alpha: [2]\nMoneyManagement:\n  RiskPercentage: [2.5]\n", encoding="utf-8")
    parameters, _ = ladder.pin(TrendStrategyAPI, "Backtesting", source, tmp_path / "Parameters.yml")
    assert list(parameters.data)[:2] == ["TechnicalManagement", "MoneyManagement"]
    assert list(parameters.data["TechnicalManagement"])[:2] == ["Zeta", "Alpha"]

def test_arrange_follows_the_template_then_appends_the_rest():
    """Arranging orders keys like the template, recursively, and appends the keys the template lacks."""
    arranged = LadderAPI.arrange({"a": 1, "b": {"x": 1, "y": 2}, "c": 3}, {"c": 0, "b": {"y": 0}})
    assert list(arranged) == ["c", "b", "a"]
    assert list(arranged["b"]) == ["y", "x"]