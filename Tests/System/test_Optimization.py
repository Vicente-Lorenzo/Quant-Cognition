"""Tests for the optimization search space, selection and election: grid construction, candidate distance and neighborhoods, the best and plateau selectors, applying candidates, the worker pool and its reuse across rounds."""
from concurrent.futures import ProcessPoolExecutor

from Library.Utility.Parameter import Parameter
from Library.System.Selection import ElectionMode, SelectionMode, select
from Library.System import Optimization
from Library.System.Optimization import OptimizationAPI
from Library.System.Space import CandidateAPI, SpaceAPI
from Library.Strategy.Syntax import SweepAPI
from Library.Utility.Memory import ParcelAPI

SPACE = {"MoneyManagement": {"RiskPercentage": [[0.5, 1.0]]},
         "TechnicalManagement": {"Baseline": [["SMA", "EMA"], [10, 20]]}}

def test_expand_parameter_products_every_slot():
    """A parameter's slots expand to their product."""
    assert SpaceAPI.expand_parameter([["SMA", "EMA"], [10, 20]]) == [["SMA", 10], ["SMA", 20], ["EMA", 10], ["EMA", 20]]

def test_expand_parameter_keeps_a_single_slot_flat():
    """A single-slot parameter expands to one-element rows."""
    assert SpaceAPI.expand_parameter([[0.5, 1.0]]) == [[0.5], [1.0]]

def test_build_grid_is_the_product_of_every_parameter():
    """The grid is the product of every parameter's expansion, indexed consecutively."""
    grid = SpaceAPI.build_grid(SPACE)
    assert len(grid) == 8
    assert [candidate.index for candidate in grid] == list(range(8))

def test_build_grid_without_a_space_is_empty():
    """An empty space builds an empty grid."""
    assert SpaceAPI.build_grid({}) == []

def test_every_candidate_carries_every_axis():
    """Every candidate holds an override for every section and parameter of the space."""
    for candidate in SpaceAPI.build_grid(SPACE):
        assert set(candidate.overrides) == {"MoneyManagement", "TechnicalManagement"}
        assert len(candidate.overrides["TechnicalManagement"]["Baseline"]) == 2

def test_distance_counts_slots_not_parameters():
    """Candidate distance counts the differing slots, not the differing parameters."""
    grid = SpaceAPI.build_grid(SPACE)
    baseline = grid[0]
    assert baseline.distance(grid[1]) == 1
    assert baseline.distance(grid[3]) == 2
    assert baseline.distance(baseline) == 0

def test_neighbours_differ_in_exactly_one_slot():
    """Neighbors are the candidates that differ in exactly one slot."""
    grid = SpaceAPI.build_grid(SPACE)
    assert [other.index for other in grid if 0 < grid[0].distance(other) <= 1] == [1, 2, 4]

def test_argmax_takes_the_peak_even_when_isolated():
    """The best selector takes the highest score even when its neighbors score low."""
    grid = SpaceAPI.build_grid(SPACE)
    scores = {0: 1.0, 1: 9.0, 2: 1.0, 3: 1.0, 4: 4.0, 5: 4.2, 6: 4.1, 7: 3.9}
    chosen, score = select([(c, scores[c.index]) for c in grid], SelectionMode.Best, adjacency=SpaceAPI.neighborhoods)
    assert chosen.index == 1 and score == 9.0

def test_plateau_prefers_a_stable_region_over_a_lone_spike():
    """The plateau selector prefers a region of neighbors with high scores over an isolated spike."""
    grid = SpaceAPI.build_grid(SPACE)
    scores = {0: 1.0, 1: 9.0, 2: 1.0, 3: 1.0, 4: 4.0, 5: 4.2, 6: 4.1, 7: 3.9}
    chosen, _ = select([(c, scores[c.index]) for c in grid], SelectionMode.Plateau, adjacency=SpaceAPI.neighborhoods)
    assert chosen.index == 5

def test_selection_accepts_the_mode_by_name():
    """A selection mode can be given by its name."""
    grid = SpaceAPI.build_grid(SPACE)
    scored = [(c, float(c.index)) for c in grid]
    assert select(scored, "Best", adjacency=SpaceAPI.neighborhoods)[0].index == 7

def test_selection_ignores_candidates_without_a_score():
    """Candidates without a score are never selected."""
    grid = SpaceAPI.build_grid(SPACE)
    scored = [(grid[0], None), (grid[1], 2.0), (grid[2], None)]
    assert select(scored, SelectionMode.Best, adjacency=SpaceAPI.neighborhoods)[0].index == 1

def test_selection_without_any_score_returns_nothing():
    """Selection returns `None` when no candidate has a score."""
    grid = SpaceAPI.build_grid(SPACE)
    assert select([(candidate, None) for candidate in grid], SelectionMode.Best, adjacency=SpaceAPI.neighborhoods) is None

def test_unpack_space_ignores_absent_and_empty_sections():
    """Absent sections, empty sections and `None` parameters are left out of the unpacked space."""
    class Block:
        """Stand-in for a parameters section that holds its data."""

        def __init__(self, data):
            """Hold the section's data.

            Args:
                data: Parameters of the section.
            """
            self.data = data
    class Holder:
        """Stand-in for a parameters object whose attributes are sections."""

        def __init__(self, **sections):
            """Set each section as an attribute.

            Args:
                **sections: Section name and block.
            """
            for name, block in sections.items(): setattr(self, name, block)
    holder = Holder(MoneyManagement=Block({"RiskPercentage": [SweepAPI(0.5, 1.0)], "Ignored": None}),
                    RiskManagement=Block({}))
    space = SpaceAPI.unpack_section(SpaceAPI.flatten_space(holder))
    assert space == {"MoneyManagement": {"RiskPercentage": [[0.5, 1.0]]}}

def test_unpack_space_wraps_a_bare_slot_into_options():
    """A slot that is not a list is wrapped into a list of options, with the sweep as a further slot."""
    class Block:
        """Stand-in for a parameters section that holds its data."""

        def __init__(self, data):
            """Hold the section's data.

            Args:
                data: Parameters of the section.
            """
            self.data = data
    class Holder:
        """Stand-in for a parameters object with one technical section."""

        def __init__(self, block):
            """Set the technical section.

            Args:
                block: Section to hold.
            """
            self.TechnicalManagement = block
    space = SpaceAPI.unpack_section(SpaceAPI.flatten_space(Holder(Block({"ATR": ["ATR", SweepAPI(14, 21)]}))))
    assert space["TechnicalManagement"]["ATR"] == [["ATR"], [14, 21]]

def test_label_is_stable_and_readable():
    """A candidate's label lists its parameters in a stable, readable form."""
    grid = SpaceAPI.build_grid(SPACE)
    assert grid[0].label() == "RiskPercentage=0.5 · Baseline=SMA/10"

def _base_():
    """Build base parameters with one money and one technical parameter.

    Returns:
        The parameters.
    """
    return Parameter({"MoneyManagement": {"RiskPercentage": [1.0], "DrawdownFactor": [1.0]},
                      "TechnicalManagement": {"Baseline": ["SMA", 20]}}, ".")

def test_apply_candidate_overrides_only_named_slots():
    """Applying a candidate overrides only the parameters it names."""
    applied = SpaceAPI.apply_candidate(_base_(), SpaceAPI.build_grid(SPACE)[0])
    assert applied.data["MoneyManagement"]["RiskPercentage"] == [0.5]
    assert applied.data["TechnicalManagement"]["Baseline"] == ["SMA", 10]
    assert applied.data["MoneyManagement"]["DrawdownFactor"] == [1.0]

def test_apply_candidate_never_mutates_the_base():
    """Applying a candidate leaves the base parameters unchanged."""
    base = _base_()
    SpaceAPI.apply_candidate(base, SpaceAPI.build_grid(SPACE)[3])
    assert base.data["MoneyManagement"]["RiskPercentage"] == [1.0]
    assert base.data["TechnicalManagement"]["Baseline"] == ["SMA", 20]

def test_apply_candidate_ignores_parameters_absent_from_the_base():
    """A candidate parameter the base does not hold is not added."""
    candidate = CandidateAPI(index=0, overrides={"MoneyManagement": {"Unknown": [1]}})
    assert "Unknown" not in SpaceAPI.apply_candidate(_base_(), candidate).data["MoneyManagement"]

def test_neighborhoods_match_pairwise_distance():
    """The neighborhoods hold exactly the candidates at distance one."""
    grid = SpaceAPI.build_grid(SPACE)
    adjacency = SpaceAPI.neighborhoods(grid)
    for candidate in grid:
        expected = {other.index for other in grid if 0 < candidate.distance(other) <= 1}
        assert adjacency[candidate.index] == expected

def test_neighborhoods_exclude_the_candidate_itself():
    """A candidate is never its own neighbor."""
    grid = SpaceAPI.build_grid(SPACE)
    adjacency = SpaceAPI.neighborhoods(grid)
    assert all(index not in members for index, members in adjacency.items())

def test_plateau_stays_linear_on_a_large_grid():
    """The plateau selector handles a 1024-candidate grid in under a second."""
    import time
    space = {"TechnicalManagement": {"Baseline": [["SMA", "EMA"], list(range(5, 37))], "ATR": [["ATR"], [7, 10, 14, 21]]},
             "MoneyManagement": {"RiskPercentage": [[0.5, 1.0, 1.5, 2.0]]}}
    grid = SpaceAPI.build_grid(space)
    assert len(grid) == 1024
    scored = [(candidate, float(candidate.index % 7)) for candidate in grid]
    start = time.perf_counter()
    assert select(scored, SelectionMode.Plateau, adjacency=SpaceAPI.neighborhoods) is not None
    assert time.perf_counter() - start < 1.0

def _elector_(stages: list, labeled: dict, election: ElectionMode = ElectionMode.Frequency) -> OptimizationAPI:
    """Build an optimization engine with only the state election reads.

    Args:
        stages: Recorded stage results.
        labeled: Candidates by parameter label.
        election: Election mode.

    Returns:
        The engine.
    """
    engine = object.__new__(OptimizationAPI)
    engine._stages_ = stages
    engine._labels_ = labeled
    engine._election_ = election
    return engine

def _labeled_(*labels) -> dict:
    """Build the candidates by label.

    Args:
        *labels: Candidate labels, numbered from 1.

    Returns:
        The candidates by label.
    """
    return {label: CandidateAPI(index=index, overrides={"MoneyManagement": {"RiskPercentage": [label]}})
            for index, label in enumerate(labels, start=1)}

def test_election_takes_the_most_selected_candidate():
    """Election takes the candidate selected by the most stages and reports its votes."""
    labeled = _labeled_("RiskPercentage=1", "RiskPercentage=2")
    stages = [{"Parameters": "RiskPercentage=1", "Training": 0.1, "Validation": None},
              {"Parameters": "RiskPercentage=2", "Training": 0.9, "Validation": None},
              {"Parameters": "RiskPercentage=2", "Training": 0.2, "Validation": None}]
    candidate, evidence = _elector_(stages, labeled)._elect_()
    assert candidate.index == 2
    assert evidence["Votes"] == 2

def test_election_breaks_a_tie_on_accumulated_fitness():
    """A tie in votes is broken by the accumulated fitness."""
    labeled = _labeled_("RiskPercentage=1", "RiskPercentage=2")
    stages = [{"Parameters": "RiskPercentage=1", "Training": 0.1, "Validation": 0.2},
              {"Parameters": "RiskPercentage=2", "Training": 0.1, "Validation": 0.9}]
    candidate, evidence = _elector_(stages, labeled)._elect_()
    assert candidate.index == 2
    assert evidence["Votes"] == 1

def test_election_prefers_validation_over_training():
    """Validation fitness outweighs training fitness in election."""
    labeled = _labeled_("RiskPercentage=1", "RiskPercentage=2")
    stages = [{"Parameters": "RiskPercentage=1", "Training": 9.0, "Validation": 0.1},
              {"Parameters": "RiskPercentage=2", "Training": 0.0, "Validation": 0.5}]
    assert _elector_(stages, labeled)._elect_()[0].index == 2

def test_election_without_any_stage_returns_nothing():
    """Election returns `None` when there are no stages."""
    assert _elector_([], {})._elect_() is None

def test_ordering_groups_candidates_sharing_technical_parameters():
    """Candidates are ordered so that those sharing technical parameters sit together, without losing any."""
    grid = SpaceAPI.build_grid(SPACE)
    ordered = OptimizationAPI._ordered_(grid)
    assert sorted(c.index for c in ordered) == sorted(c.index for c in grid)
    keys = [repr(sorted(c.overrides["TechnicalManagement"].items())) for c in ordered]
    assert keys == sorted(keys)
    assert len(set(keys)) == 4

def test_ordering_keeps_the_candidates_of_one_market_together():
    """Candidates on the same bars run one after the other, since each change of bars loads them again, and inside them those sharing technical parameters sit together."""
    grid = SpaceAPI.build_grid(SpaceAPI.unpack_section({"MarketManagement": {"Signal": [SweepAPI("M30", "R10")]}, "TechnicalManagement": {"Baseline": ["SMA", SweepAPI(10, 20)]}, "MoneyManagement": {"RiskPercentage": [SweepAPI(0.5, 1.0)]}}))
    ordered = [(candidate.overrides["MarketManagement"]["Signal"][0], candidate.overrides["TechnicalManagement"]["Baseline"][1]) for candidate in OptimizationAPI._ordered_(grid)]
    assert ordered == [("M30", 10), ("M30", 10), ("M30", 20), ("M30", 20), ("R10", 10), ("R10", 10), ("R10", 20), ("R10", 20)]

def test_score_runs_in_a_spawned_worker_before_the_worker_is_prepared():
    """The scoring function runs in a spawned worker and returns no score before the worker is prepared."""
    with ProcessPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(OptimizationAPI._score_, [(1, {}), (2, {})])) == [(1, None), (2, None)]

class _Pool_:
    """Stub process pool that records its creation, its chunk sizes and its release."""

    def __init__(self, created: list, released: list, max_workers: int, initializer, initargs: tuple) -> None:
        """Create the pool and register it.

        Args:
            created: List that receives the pool.
            released: List that receives the pool when it is shut down.
            max_workers: Worker count requested.
            initializer: Worker initializer.
            initargs: Worker initializer arguments.
        """
        self._released_ = released
        self.chunks = []
        created.append(self)

    def map(self, function, work: list, chunksize: int) -> list:
        """Score every candidate as 1.0 and record the chunk size.

        Args:
            function: Scoring function.
            work: `(index, payload)` pairs.
            chunksize: Chunk size requested.

        Returns:
            `(index, 1.0)` pairs.
        """
        self.chunks.append(chunksize)
        return [(index, 1.0) for index, _ in work]

    def shutdown(self, wait: bool, cancel_futures: bool) -> None:
        """Record the release of the pool.

        Args:
            wait: Whether to wait for the workers.
            cancel_futures: Whether to cancel pending work.
        """
        self._released_.append(self)

def test_the_rounds_of_a_fold_share_one_pool_until_a_round_needs_a_wider_history(monkeypatch):
    """The rounds of a fold share one pool, chunked by the worker count, until a round needs a wider history, which replaces the pool.

    Args:
        monkeypatch: Pytest fixture that replaces the process pool.
    """
    created, released, windows = [], [], {}
    monkeypatch.setattr(Optimization, "ProcessPoolExecutor", lambda **kwargs: _Pool_(created, released, **kwargs))
    engine = object.__new__(OptimizationAPI)
    engine._workers_, engine._pool_, engine._shared_ = 16, None, object()
    engine._disconnect_ = lambda: None
    engine._payload_ = lambda start, stop, history, spans: {"History": history, "Spans": spans}
    engine._histories_ = lambda share, starts, window: {starts[0]: window}
    engine._shared_bars_ = lambda share, scopes: {scope: "Bars" for scope in scopes}
    engine._reach_ = lambda candidate: windows[candidate.index]
    def grid(*reaches: int) -> list:
        """Build candidates whose history reach is given.

        Args:
            *reaches: Reach of each candidate.

        Returns:
            The candidates.
        """
        windows.update({index: reach for index, reach in enumerate(reaches)})
        return [CandidateAPI(index=index, overrides={}) for index in range(len(reaches))]
    assert len(engine._parallel_(grid(*[20] * 640), 1, 2, None)) == 640
    engine._parallel_(grid(10, 20, 15, 5, 20, 20, 20), 1, 2, None)
    assert len(created) == 1 and not released and created[0].chunks == [8, 1]
    assert ParcelAPI.attach(engine._pool_[1].handle()) == {"History": {1: 20}, "Spans": {(1, 2): "Bars"}}
    engine._parallel_(grid(30, 10), 1, 2, None)
    engine._parallel_(grid(30, 10), 3, 4, None)
    assert len(created) == 3 and released == created[:2]
    engine._release_()
    assert released == created and engine._pool_ is None