"""Tests for the optimization search space (`SpaceAPI`): staged and flat spaces, `Result=` inheritance, `Auto` and inline ranges with coarse-to-fine refinement, indicator catalog contracts and the staged optimization loop."""
import types

import pytest

from Library.Indicator.Indicator import IndicatorAPI
from Library.System.Optimization import OptimizationAPI
from Library.System.Space import SpaceAPI
from Library.Strategy.Syntax import SweepAPI

class Block:
    """Stand-in for a parameters block: each named section exposes its data, and any other attribute is `None`."""

    def __init__(self, **sections) -> None:
        """Create the block from its sections.

        Args:
            **sections: Section name and the data that section holds.
        """
        for name, data in sections.items(): setattr(self, name, types.SimpleNamespace(data=data))

    def __getattr__(self, name):
        """Answer `None` for any section the block does not hold.

        Args:
            name: Section name.

        Returns:
            `None`.
        """
        return None

STAGED = Block(TechnicalManagement={"1": {"Baseline": [SweepAPI("WMA", "HMA", "DEMA")], "Volatility": ["ATR", 14]},
                                    "2": {"Filter1": [SweepAPI("Overlap", "Momentum")]},
                                    "3": {"Baseline": ["Result=1"], "Filter2": [SweepAPI("Overlap")]}},
              MoneyManagement={"1-3": {"RiskPercentage": [2.0]}})
FLAT = Block(TechnicalManagement={"Baseline": [SweepAPI("SMA", "EMA"), SweepAPI(10, 20)]})

def test_a_flat_space_is_not_staged():
    """A space without numbered keys is not staged and unpacks to a single plan."""
    assert SpaceAPI.staged(FLAT) is False
    assert len(SpaceAPI.unpack_plan(FLAT)) == 1

def test_a_numbered_space_is_staged():
    """A space with numbered keys is staged and unpacks to one plan per stage."""
    assert SpaceAPI.staged(STAGED) is True
    assert len(SpaceAPI.unpack_plan(STAGED)) == 3

def test_a_span_applies_to_every_stage_it_covers():
    """A numbered span such as `1-3` applies its parameters to every stage it covers."""
    plan = SpaceAPI.unpack_stages(STAGED)
    assert all("MoneyManagement" in stage for stage in plan)
    assert [sorted(stage["TechnicalManagement"]) for stage in plan] == [["Baseline", "Volatility"], ["Filter1"], ["Baseline", "Filter2"]]

def test_a_reversed_span_is_rejected():
    """A span whose start exceeds its end raises `ValueError`."""
    with pytest.raises(ValueError):
        SpaceAPI.unpack_stages(Block(MoneyManagement={"4-2": {"RiskPercentage": [1.0]}}))

def test_a_gap_in_the_numbering_is_rejected():
    """Stage numbers that skip a stage raise `ValueError`."""
    with pytest.raises(ValueError):
        SpaceAPI.unpack_stages(Block(MoneyManagement={"1": {"RiskPercentage": [1.0]}, "3": {"RiskPercentage": [2.0]}}))

def test_a_section_mixing_stages_with_parameters_is_rejected():
    """A section that mixes numbered stages with plain parameters raises `ValueError`."""
    with pytest.raises(ValueError):
        SpaceAPI.unpack_stages(Block(TechnicalManagement={"1": {"Baseline": [SweepAPI("SMA")]}, "Filter1": [SweepAPI("TT")]}))

def test_a_flat_section_is_constant_across_every_stage():
    """A section without stages is repeated unchanged in every stage of the space."""
    mixed = Block(TechnicalManagement={"1": {"Baseline": [SweepAPI("SMA")]}, "2": {"Filter1": [SweepAPI("TT")]}},
                  MoneyManagement={"RiskPercentage": [SweepAPI(0.5, 1.0)]})
    assert SpaceAPI.staged(mixed) is True
    plan = SpaceAPI.unpack_stages(mixed)
    assert [sorted(stage) for stage in plan] == [["MoneyManagement", "TechnicalManagement"]] * 2
    assert all(stage["MoneyManagement"] == {"RiskPercentage": [[0.5, 1.0]]} for stage in plan)

@pytest.mark.parametrize("value, expected", [(["Result=1"], 1), (["Result = 12"], 12), ([["WMA"]], None),
                                             (["ATR", 14], None), (["Results=1"], None), ([], None)])
def test_inheritance_is_recognized_only_in_its_exact_form(value, expected):
    """Only the exact `Result=<stage>` value is read as inheritance.

    Args:
        value: Parameter value to inspect.
        expected: Stage number it inherits from, or `None`.
    """
    assert SpaceAPI.inherited(value) == expected

def test_inheritance_pins_an_earlier_winner():
    """A `Result=` value is replaced by the earlier stage's winner and becomes a fixed override in the grid."""
    winners = [{"TechnicalManagement": {"Baseline": ["HMA", 20]}}, {}]
    resolved = SpaceAPI.resolve_inheritance(SpaceAPI.unpack_stages(STAGED)[2], winners, 2)
    assert resolved["TechnicalManagement"]["Baseline"] == ["HMA", 20]
    assert SpaceAPI.build_grid(SpaceAPI.unpack_section(resolved))[0].overrides["TechnicalManagement"]["Baseline"] == ["HMA", 20]

def test_inheritance_from_a_later_stage_is_rejected():
    """Inheriting from a stage that has not run yet raises `ValueError`."""
    with pytest.raises(ValueError):
        SpaceAPI.resolve_inheritance({"TechnicalManagement": {"Baseline": ["Result=3"]}}, [{}], 1)

def test_inheritance_from_a_barren_stage_is_rejected():
    """Inheriting from a stage that produced no winner raises `ValueError`."""
    with pytest.raises(ValueError):
        SpaceAPI.resolve_inheritance({"TechnicalManagement": {"Baseline": ["Result=1"]}}, [{}], 1)

def test_staging_turns_a_product_into_a_sum():
    """Splitting the sweeps into stages turns the product of their sizes into a sum."""
    product = Block(TechnicalManagement={"Baseline": [SweepAPI("WMA", "HMA", "DEMA")], "Filter1": [SweepAPI("Overlap", "Momentum")],
                                         "Filter2": [SweepAPI("Overlap", "Momentum")]})
    summed = Block(TechnicalManagement={"1": {"Baseline": [SweepAPI("WMA", "HMA", "DEMA")]}, "2": {"Filter1": [SweepAPI("Overlap", "Momentum")]},
                                        "3": {"Filter2": [SweepAPI("Overlap", "Momentum")]}})
    assert SpaceAPI.measure_plan(SpaceAPI.unpack_plan(product)) == 12
    assert SpaceAPI.measure_plan(SpaceAPI.unpack_plan(summed)) == 7

def test_a_flat_space_expands_exactly_as_before():
    """A flat parameter expands to the full product of its slots in one round."""
    assert SpaceAPI.expand_parameter([["SMA", "EMA"], [10, 20]]) == [["SMA", 10], ["SMA", 20], ["EMA", 10], ["EMA", 20]]
    assert SpaceAPI.rounds_parameter([["SMA", "EMA"], [10, 20]]) == 1

def test_auto_takes_the_ladder_from_the_indicator():
    """An `Auto` slot takes its ladder of values from the indicator and spans three rounds."""
    assert SpaceAPI.rounds_parameter([["SMA"], ["Auto"]]) == 3
    assert SpaceAPI.expand_parameter([["SMA"], ["Auto"]])[:3] == [["SMA", 5], ["SMA", 10], ["SMA", 15]]

def test_a_later_round_refines_around_the_winner():
    """Each later round searches a finer grid around the previous winner."""
    assert SpaceAPI.expand_parameter([["SMA"], ["Auto"]], ["SMA", 20], 1) == [["SMA", value] for value in range(12, 29, 2)]
    assert SpaceAPI.expand_parameter([["SMA"], ["Auto"]], ["SMA", 20], 2) == [["SMA", value] for value in range(17, 24)]

def test_a_later_round_pins_the_categorical_slots():
    """A later round fixes the categorical slots to the winner's and refines only the numeric one."""
    assert SpaceAPI.expand_parameter([["SMA", "EMA"], ["Auto"]], ["EMA", 20], 2) == [["EMA", value] for value in range(17, 24)]

def test_an_inline_range_needs_no_indicator():
    """An inline range such as `10-30:10` or `0.5..2.0:0.5` expands without an indicator ladder."""
    assert SpaceAPI.expand_parameter([["ATR"], ["10-30:10"]]) == [["ATR", 10], ["ATR", 20], ["ATR", 30]]
    assert SpaceAPI.expand_parameter([[1.0], ["0.5..2.0:0.5"]])[0] == [1.0, 0.5]

def test_admits_prunes_an_impossible_cross():
    """Candidates that an indicator does not admit, a fast window not below the slow one, are pruned from the grid."""
    grid = SpaceAPI.expand_parameter([["SMAC"], ["Auto"], ["Auto"]])
    assert grid
    assert all(fast < slow for _, fast, slow in grid)

def test_coarse_to_fine_costs_less_than_an_exhaustive_sweep():
    """The coarse round plus its two refinements evaluate fewer candidates than sweeping every window from 5 to 100."""
    coarse = len(SpaceAPI.expand_parameter([["SMA"], ["Auto"]]))
    refined = len(SpaceAPI.expand_parameter([["SMA"], ["Auto"]], ["SMA", 20], 1)) + len(SpaceAPI.expand_parameter([["SMA"], ["Auto"]], ["SMA", 20], 2))
    assert coarse + refined < len(range(5, 101))

def test_every_indicator_file_is_addressable_by_its_own_name():
    """Every catalog entry resolves from its acronym to the module that defines it."""
    for acronym, module in IndicatorAPI.catalog().items():
        assert module.endswith("." + acronym)
        assert IndicatorAPI.resolve_technical(acronym).__module__ == module

def test_every_indicator_declares_its_slots():
    """Every indicator declares its parameter slots, ending with `mode`."""
    for acronym in IndicatorAPI.catalog():
        slots = IndicatorAPI.resolve_technical(acronym).Parameters
        assert slots
        assert slots[-1].name == "mode"

def test_every_indicator_builds_from_its_defaults():
    """Every indicator builds from its acronym alone."""
    for acronym in IndicatorAPI.catalog():
        assert getattr(IndicatorAPI.parse_technical({"X": [acronym]}), "X", None) is not None

def test_a_cross_inherits_admits_from_its_family():
    """Every moving-average cross admits only a fast window below its slow window."""
    for acronym in ("SMAC", "EMAC", "WMAC", "HMAC", "TRIMAC", "KAMAC", "DMAC", "TMAC"):
        indicator = IndicatorAPI.resolve_technical(acronym)
        assert indicator.admits({"fast_window": 5, "slow_window": 20})
        assert not indicator.admits({"fast_window": 20, "slow_window": 5})

def test_an_unconstrained_indicator_admits_everything():
    """An indicator without constraints admits every candidate."""
    assert IndicatorAPI.resolve_technical("SMA").admits({"window": 1})
    assert IndicatorAPI.resolve_technical("TT").admits({})

class _Engine_(OptimizationAPI):
    """Optimization engine with its evaluation stubbed: it scores a candidate by its `Baseline` and records every candidate it evaluates."""

    def __init__(self, space) -> None:
        """Set up the engine's state directly, without a database, data or workers.

        Args:
            space: Search space of the run.
        """
        import logging
        from datetime import datetime
        from Library.System.Selection import ElectionMode, SelectionMode
        from Library.Utility.Parameter import Parameter
        self._space_ = space
        self._baseline_ = Parameter({'TechnicalManagement': {'Baseline': ['SMA', 20], 'Filter1': ['TT'], 'Filter2': ['TT']}}, '.')
        self._selection_, self._election_ = SelectionMode.Best, ElectionMode.Frequency
        self._fitness_label_ = 'x'
        self._training_ = self._validation_ = self._testing_ = 0
        self._rolling_ = self._continuous_ = False
        self._purge_ = self._embargo_ = None
        self._workers_ = 1
        self._shared_ = None
        self._pool_ = None
        self._range_start_, self._range_stop_ = datetime(2020, 1, 1), datetime(2023, 1, 1)
        self._stages_, self._labels_, self._trials_ = [], {}, 0
        self._carried_, self._journal_, self._folded_ = {}, [], []
        self._winner_ = self._verdict_ = self._outcome_ = None
        self._deliverables_ = (False, False, False)
        self.seen = []
        self._log_ = logging.getLogger('silent')
        self._log_.disabled = True

    def _identity_(self) -> str:
        """Name the engine for logs.

        Returns:
            A fixed name.
        """
        return 'harness'

    def _evaluate_(self, candidate, start, stop):
        """Score a candidate by its `Baseline` without running a backtest.

        Args:
            candidate: Candidate to score.
            start: Start of the evaluated period.
            stop: End of the evaluated period.

        Returns:
            The fitness: 3 for WMA, 1 for HMA and 0 otherwise.
        """
        applied = {name: value for block in candidate.overrides.values() for name, value in block.items()}
        self.seen.append(applied)
        return {'WMA': 3.0, 'HMA': 1.0}.get(applied.get('Baseline', [None])[0], 0.0)

    def _deliver_(self, candidate, test) -> None:
        """Keep the winning candidate instead of delivering it.

        Args:
            candidate: Winning candidate.
            test: Held-out `(start, stop)` period, or `None`.
        """
        self._winner_ = candidate

def test_stages_without_result_do_not_propagate():
    """Without `Result=`, each stage searches only its own parameters."""
    space = Block(TechnicalManagement={'1': {'Baseline': [SweepAPI('WMA', 'HMA')]},
                                       '2': {'Filter1': [SweepAPI('TT', 'TF')]},
                                       '3': {'Filter2': [SweepAPI('TT', 'TF')]}})
    engine = _Engine_(space)
    engine.run()
    assert all(set(applied) == {'Baseline'} for applied in engine.seen[:2])
    assert all(set(applied) == {'Filter1'} for applied in engine.seen[2:4])
    assert all(set(applied) == {'Filter2'} for applied in engine.seen[4:6])

def test_a_repeated_stage_searches_independently_again():
    """A parameter swept in two stages is searched independently in each."""
    space = Block(TechnicalManagement={'1': {'Baseline': [SweepAPI('WMA', 'HMA')]},
                                       '2': {'Filter1': [SweepAPI('TT', 'TF')]},
                                       '3': {'Baseline': [SweepAPI('WMA', 'HMA')]}})
    engine = _Engine_(space)
    engine.run()
    assert all(set(applied) == {'Baseline'} for applied in engine.seen[4:6])

def test_only_result_pulls_an_earlier_winner_into_a_later_stage():
    """`Result=` pulls an earlier stage's winner into a later stage, where it stays fixed."""
    space = Block(TechnicalManagement={'1': {'Baseline': [SweepAPI('WMA', 'HMA')]},
                                       '2': {'Baseline': ['Result=1'], 'Filter1': [SweepAPI('TT', 'TF')]}})
    engine = _Engine_(space)
    engine.run()
    assert all(set(applied) == {'Baseline', 'Filter1'} for applied in engine.seen[2:])
    assert all(applied['Baseline'] == ['WMA'] for applied in engine.seen[2:])

def test_the_fold_winner_is_the_union_of_every_stage_decision():
    """A fold's winning parameters are the union of every stage's decision."""
    space = Block(TechnicalManagement={'1': {'Baseline': [SweepAPI('WMA', 'HMA')]},
                                       '2': {'Filter1': [SweepAPI('TT', 'TF')]}})
    engine = _Engine_(space)
    engine.run()
    overrides = engine.stages[0]['Parameters']
    assert 'Baseline=WMA' in overrides and 'Filter1=' in overrides

def test_a_range_in_the_leading_slot_expands():
    """A range in the leading slot expands to its values."""
    options = SpaceAPI.unpack_section({'MoneyManagement': {'RiskPercentage': ['0.5..3.0:0.5']}})['MoneyManagement']['RiskPercentage']
    assert [value[0] for value in SpaceAPI.expand_parameter(options)] == [0.5, 1.0, 1.5, 2.0, 2.5, 3.0]

def test_a_range_in_the_leading_slot_refines():
    """A range in the leading slot spans three rounds and refines around the winner."""
    options = SpaceAPI.unpack_section({'MoneyManagement': {'RiskPercentage': ['0.5..3.0:0.5']}})['MoneyManagement']['RiskPercentage']
    assert SpaceAPI.rounds_parameter(options) == 3
    assert [value[0] for value in SpaceAPI.expand_parameter(options, [1.5], 1)] == [1.0, 1.25, 1.5, 1.75, 2.0]

def test_a_sweep_in_the_leading_slot_is_untouched():
    """An explicit sweep in the leading slot stays one round and keeps its values."""
    options = SpaceAPI.unpack_section({'MoneyManagement': {'RiskPercentage': [SweepAPI(0.5, 1.0, 1.5)]}})['MoneyManagement']['RiskPercentage']
    assert SpaceAPI.rounds_parameter(options) == 1
    assert [value[0] for value in SpaceAPI.expand_parameter(options)] == [0.5, 1.0, 1.5]

def test_auto_without_a_ladder_is_refused_not_taken_literally():
    """`Auto` in a leading slot without a ladder raises `ValueError` instead of being read as text."""
    options = SpaceAPI.unpack_section({'MoneyManagement': {'RiskPercentage': ['Auto']}})['MoneyManagement']['RiskPercentage']
    with pytest.raises(ValueError, match="leading slot is Auto"):
        SpaceAPI.expand_parameter(options)

def test_auto_on_a_head_that_declares_no_ladder_is_refused():
    """`Auto` after a head that declares no ladder raises `ValueError`."""
    with pytest.raises(ValueError, match="declares no ladder"):
        SpaceAPI.expand_parameter([["RiskPercentage"], ["Auto"]])

def test_the_refusal_names_the_offending_parameter():
    """The refusal names the section and parameter at fault."""
    with pytest.raises(ValueError, match=r"MoneyManagement\.RiskPercentage"):
        SpaceAPI.build_grid({"MoneyManagement": {"RiskPercentage": [["Auto"]]}})

def test_auto_still_expands_wherever_a_ladder_exists():
    """`Auto` expands to the indicator's ladder, once per categorical choice."""
    assert len(SpaceAPI.expand_parameter([["SMA"], ["Auto"]])) == 20
    assert len(SpaceAPI.expand_parameter([["SMA", "EMA"], ["Auto"]])) == 40

def test_a_list_in_a_slot_is_one_value_and_a_sweep_beside_it_still_expands():
    """A list inside a slot is one value, while a sweep beside it still expands."""
    options = SpaceAPI.unpack_section({'MarketManagement': {}, 'MoneyManagement': {'Basket': [["EURUSD", "GBPUSD"], SweepAPI("H1", "H4")]}})['MoneyManagement']['Basket']
    assert options == [[["EURUSD", "GBPUSD"]], ["H1", "H4"]]
    assert SpaceAPI.expand_parameter(options) == [[["EURUSD", "GBPUSD"], "H1"], [["EURUSD", "GBPUSD"], "H4"]]

def test_a_bare_sweep_is_one_slot():
    """A sweep given without a list is one slot."""
    assert SpaceAPI.unpack_section({'MoneyManagement': {'RiskPercentage': SweepAPI(0.5, 1.0)}})['MoneyManagement']['RiskPercentage'] == [[0.5, 1.0]]

def test_an_indicator_nested_under_its_market_is_swept_and_applied_by_its_dotted_name():
    """An indicator nested under its market is swept and applied by its dotted `Market.Indicator` name."""
    from Library.Utility.Parameter import Parameter
    space = SpaceAPI.unpack_section({"TechnicalManagement": {"Signal": {"ATR": ["ATR", 14], "Baseline": ["SMA", SweepAPI(10, 20)]}, "Daily": {"Trend": [SweepAPI("SMA", "EMA"), 20]}}})
    assert list(space["TechnicalManagement"]) == ["Signal.ATR", "Signal.Baseline", "Daily.Trend"]
    grid = SpaceAPI.build_grid(space)
    assert len(grid) == 4 and grid[0].label().startswith("Daily.Trend=SMA/20")
    base = Parameter({"TechnicalManagement": {"Signal": {"ATR": ["ATR", 14], "Baseline": ["SMA", 20]}, "Daily": {"Trend": ["SMA", 20]}}}, "test.yml")
    applied = SpaceAPI.apply_candidate(base, grid[-1]).data["TechnicalManagement"]
    assert applied == {"Signal": {"ATR": ["ATR", 14], "Baseline": ["SMA", 20]}, "Daily": {"Trend": ["EMA", 20]}}