"""Tests for the weights of the mandates: what each opens is scaled by its own, the portfolio alone moves it within its bounds, and nothing held is touched."""
import pytest

from Library.Protocol.Action import MessageActionAPI, OpenBuyPositionActionAPI, ResumeActionAPI, SuspendActionAPI, WeighActionAPI
from Library.Book.Position import PositionType
from Library.Protocol.Update import UpdateID
from Library.Strategy.Catalog import CatalogAPI
from Library.Strategy.Portfolio import ExposureAPI
from Library.Strategy.Portfolio.Tilt import TiltAPI
from Library.Strategy.Rule.Script import ScriptStrategyAPI
from Library.System.Backtesting import BacktestingAPI
from Library.Universe.Contract import CommissionType, SpreadType, SwapType
from Library.Universe.Timeframe import TimeframeAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING
from Tests.System.test_Portfolio import PassingAPI, _dealt_, quant

NOTES = []

class NotingStrategyAPI(ScriptStrategyAPI):
    """A script that notes the volume of every order let through and the reason of every one refused, and may weigh a mandate itself: `<bar> Weigh <mandate> <weight>`."""

    def _act_(self, update, words: list) -> list:
        """Weigh a mandate, or take the script's own step.

        Args:
            update: What it answers.
            words: The step's words.
        """
        return [WeighActionAPI(Mandate=words[1], Weight=float(words[2]))] if words[0] == "Weigh" else super()._act_(update, words)

    def signal_management(self):
        """Build the script's machine and note the answers."""
        machine = super().signal_management()
        running = machine._states_["Running"]
        running.on(event=UpdateID.Approved, action=lambda update: NOTES.append(getattr(update.Action, "Volume", None)))
        running.on(event=UpdateID.Denied, action=lambda update: NOTES.append(update.Reason))
        return machine

class SteeringAPI(PassingAPI):
    """A portfolio that follows its setting `Plan`: on the closed bar of that number it weighs `<bar> <mandate> <weight>`, or takes `<bar> <mandate> <Buy volume | Suspend reason | Resume>`."""

    @staticmethod
    def _step_(mandate: str, verb: str, *rest: str):
        """Build the action of a step.

        Args:
            mandate: The mandate.
            verb: What to do, or its weight.
            *rest: What the verb needs.
        """
        match verb:
            case "Buy": return OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=float(rest[0]), StopLoss=None, TakeProfit=None, Mandate=mandate)
            case "Suspend": return SuspendActionAPI(Mandate=mandate, Reason=" ".join(rest))
            case "Resume": return ResumeActionAPI(Mandate=mandate)
        return WeighActionAPI(Mandate=mandate, Weight=float(verb))

    def _steer_(self, update) -> list:
        """Take the steps of a bar.

        Args:
            update: The closed bar.
        """
        self._bars_ = getattr(self, "_bars_", 0) + 1
        return [self._step_(*words[1:]) for words in (str(step).split() for step in self.PortfolioManagement["Plan"]) if int(words[0]) == self._bars_]

    def memory(self) -> dict:
        """Return the number of bars seen, which a restart must find."""
        return {**super().memory(), "Bars": getattr(self, "_bars_", 0)}

    def recall(self, memory: dict) -> None:
        """Take back what `memory` returned.

        Args:
            memory: What was saved.
        """
        super().recall(memory)
        self._bars_ = memory["Bars"]

    def portfolio_management(self):
        """Build the reviewing machine and wire the bars."""
        machine = super().portfolio_management()
        machine._states_["Watching"].on(event=UpdateID.BarClosed, action=self._steer_)
        return machine

class HalvingAPI(PassingAPI):
    """A portfolio that halves every weight once, as soon as the account stands a setting `Loss` in percent below its highest equity."""

    def _follow_(self, update) -> list:
        """Follow the account and halve the weights.

        Args:
            update: The closed bar.
        """
        equity, view = update.Portfolio.Book.Equity, update.Portfolio
        self._peak_, halved = max(getattr(self, "_peak_", equity), equity), getattr(self, "_halved_", False)
        self._halved_ = halved or equity <= self._peak_ * (1.0 - self._setting_("Loss", 1.0) / 100.0)
        return [WeighActionAPI(Mandate=name, Weight=each.Weight / 2.0) for name, each in view.Mandates.items()] if self._halved_ and not halved else []

    def portfolio_management(self):
        """Build the reviewing machine and wire the bars."""
        machine = super().portfolio_management()
        machine._states_["Watching"].on(event=UpdateID.BarClosed, action=self._follow_)
        return machine

class SpeakingAPI(PassingAPI):
    """A portfolio that speaks and weighs while it reviews: every order lowers its mandate's weight to a half, and everyone is told."""

    def _weigh_(self, update) -> list:
        """Let the proposals through, halve the weights and tell it.

        Args:
            update: The proposals.
        """
        return [*super()._weigh_(update), *(WeighActionAPI(Mandate=proposal.Mandate, Weight=0.5) for proposal in update.Proposals), MessageActionAPI(Subject="Halved")]

class FollowingAPI(ExposureAPI):
    """An `Exposure` that notes, as each day ends, what every mandate is worth and the weights it asks for."""

    def _follow_(self, update) -> list:
        """Follow the days as an `Exposure` does, and note them.

        Args:
            update: The closed bar.
        """
        worth, asked = {name: each.Book.Equity for name, each in update.Portfolio.Mandates.items()}, super()._follow_(update)
        NOTES.append((update.Bar.Timestamp.DateTime, worth, {action.Mandate: action.Weight for action in asked}))
        return asked

@pytest.fixture(autouse=True)
def steering(monkeypatch) -> None:
    """Make the portfolios of these tests known by name and empty the notes."""
    monkeypatch.setattr(CatalogAPI, "PORTFOLIOS", (PassingAPI, SteeringAPI, HalvingAPI, SpeakingAPI, FollowingAPI))
    NOTES.clear()

def _run_(quant: dict, mandates: dict, weights=MISSING, portfolio: dict = MISSING, mode: str = "Native", strategy: type = NotingStrategyAPI, **settings) -> BacktestingAPI:
    """Run scripts over the first week of 2023, on an account in dollars.

    Args:
        quant: The securities by ticker.
        mandates: The `(ticker, timeframe, steps)` of each mandate, by its name.
        weights: The weight each starts with; one when missing.
        portfolio: The settings of the portfolio, without one when missing.
        mode: The position mode.
        strategy: The strategy of every mandate.
        **settings: The account's `kind`, its `limits`, the `own` ones of each mandate, the `revival` and where to `export`.

    Returns:
        The finished engine.
    """
    pick = lambda values: values[0] if len(mandates) == 1 else values
    parameters = [Parameter({"SignalManagement": {"Script": list(steps)}, "PortfolioManagement": {"PositionMode": [mode]}}, "Mandate.yml") for *_, steps in mandates.values()]
    system = BacktestingAPI(strategy=strategy, security=pick([quant[ticker] for ticker, *_ in mandates.values()]), timeframe=pick([TimeframeAPI(UID=timeframe) for _, timeframe, _ in mandates.values()]), resolution=MISSING,
                            start="2023-01-02", stop="2023-01-06", names=list(mandates), account=("USD", 100_000.0, 30.0, None, settings.get("kind", "Hedged")), spread=(SpreadType.Accurate, MISSING), commission=(CommissionType.Accurate, MISSING),
                            swap=(SwapType.Accurate, MISSING, MISSING), report=False, export=settings.get("export", False), parameters=pick(parameters), weights=weights, limits=settings.get("limits"), mandate_limits=settings.get("own", MISSING), revival=settings.get("revival", 0), portfolio=MISSING if portfolio is MISSING else Parameter(portfolio, "Portfolio.yml"))
    with system: system.run()
    return system

def _volumes_(system: BacktestingAPI) -> list:
    """Return the volumes each mandate holds and has waiting, buys before sells."""
    return [[item.Volume for item in (*mandate.Book.BuyPositions, *mandate.Book.SellPositions, *mandate.Book.BuyOrders, *mandate.Book.SellOrders)] for mandate in system.mandates]

@pytest.mark.parametrize("portfolio", [MISSING, {"Portfolio": ["Passing"]}], ids=["alone", "overseen"])
def test_a_weight_scales_what_a_mandate_opens(quant, portfolio):
    """Every way of opening is scaled and brought down to the volume step, another mandate is left alone, and a change of what is held goes as it was asked."""
    steps = ("3 Buy 10000", "4 SellLimit 9000 900", "5 Sell 25000", "7 Increase P1 8000")
    system = _run_(quant, {"First": ("EURUSD", "H1", steps), "Second": ("USDJPY", "H1", steps)}, [0.5, 1.0], portfolio)
    assert _volumes_(system) == [[8_000.0, 12_000.0, 4_000.0], [10_000.0, 25_000.0, 9_000.0]]

def test_a_weight_of_one_changes_nothing(quant):
    """A run whose weights are one trades as a run without weights."""
    mandates = {"First": ("EURUSD", "H1", ("3 Buy 10000 Stop 20 Target 20", "9 Sell 7000 Stop 15 Target 30")), "Second": ("USDJPY", "M30", ("5 Sell 11000 Stop 20 Target 20",))}
    assert _dealt_(_run_(quant, mandates, [1.0, 1.0])) == _dealt_(_run_(quant, mandates)) != [[], []]

@pytest.mark.parametrize("weight, volume, told", [(0.7, 10000, 7_000.0), (0.29, 100000, 29_000.0), (0.1, 10000, 1_000.0), (3.0, 10000, 30_000.0), (0.09, 10000, "Weight 0.09 leaves 900 below 1000"), (0.0, 10000, "Weight 0 leaves 0 below 1000")])
def test_a_weighted_volume_is_a_whole_number_of_steps_or_refused(quant, weight, volume, told):
    """A weight written in decimals loses no step to rounding, and what falls below the smallest volume is refused by that reason."""
    _run_(quant, {"First": ("EURUSD", "H1", (f"3 Buy {volume}",))}, weight)
    assert NOTES == [told]

def test_what_an_order_closes_is_not_weighed(quant):
    """On a netted account an order against the position first closes it, and only what is left to open is scaled."""
    system = _run_(quant, {"First": ("EURUSD", "H1", ("3 Buy 10000", "5 Sell 3000", "7 Sell 12000"))}, 0.5, kind="Netted")
    assert NOTES == [5_000.0, 3_000.0, 7_000.0] and _volumes_(system) == [[5_000.0]]

def test_the_portfolio_moves_a_weight_within_its_bounds(quant):
    """The next order feels a new weight and what is held does not, a weight outside the bounds is brought to them, and the portfolio's own orders go as it gave them."""
    portfolio = {"Portfolio": ["Steering"], "MinWeight": [0.2], "MaxWeight": [2.0], "Plan": ["4 First 0.5", "6 First 0.01", "8 First 9", "9 First Buy 3000"]}
    system = _run_(quant, {"First": ("EURUSD", "H1", ("2 Buy 10000", "5 Buy 10000", "7 Buy 10000", "9 Buy 10000"))}, portfolio=portfolio)
    assert sorted(_volumes_(system)[0]) == [2_000.0, 3_000.0, 5_000.0, 10_000.0, 20_000.0] and system._view_.Mandates["First"].Weight == 2.0

def test_an_order_of_the_same_instant_feels_the_new_weight(quant):
    """A weight the portfolio moves on a bar counts for what the mandate orders on that bar."""
    assert _volumes_(_run_(quant, {"First": ("EURUSD", "H1", ("4 Buy 10000",))}, portfolio={"Portfolio": ["Steering"], "Plan": ["4 First 0.5"]})) == [[5_000.0]]

def test_a_weight_and_a_message_given_with_a_review_are_carried_out(quant):
    """What the portfolio says and weighs while it reviews stays in the run: the first order goes whole and the next one halved."""
    assert _volumes_(_run_(quant, {"First": ("EURUSD", "H1", ("3 Buy 10000", "5 Buy 10000"))}, portfolio={"Portfolio": ["Speaking"]})) == [[10_000.0, 5_000.0]]

@pytest.mark.parametrize("steps, plan, refusal", [(("3 Weigh First 2",), (), "Weigh First: Refused · Only the portfolio steers a mandate"), ((), ("3 Third 2",), "Action Routing: Refused · Third is not one of the run's mandates"), ((), ("3 First -1",), "Weight First: Refused · -1 is not a number of zero or more"),
                                                  ((), ("3 First nan",), "Weight First: Refused · nan is not a number of zero or more")])
def test_a_weight_that_cannot_be_is_refused_by_name(quant, steps, plan, refusal):
    """A mandate cannot weigh, a name must be one of the run's, and a weight must be a number."""
    with pytest.raises(ValueError, match=refusal): _run_(quant, {"First": ("EURUSD", "H1", steps), "Second": ("USDJPY", "H1", ())}, portfolio={"Portfolio": ["Steering"], "Plan": list(plan)})

@pytest.mark.parametrize("bounds, refusal", [({"MaxWeight": [2.0]}, "Weight First: Refused · 3 is not between 0 and 2"), ({"MinWeight": [4.0]}, "Weight First: Refused · 3 is not between 4 and inf"),
                                             ({"MinWeight": [4.0], "MaxWeight": [2.0]}, "Portfolio MinWeight: Refused · 4 is not between 0 and the MaxWeight of 2")])
def test_a_first_weight_outside_the_bounds_is_refused(quant, bounds, refusal):
    """The file gives both the weight and the bounds, so a weight outside them is a mistake and not something to correct in silence."""
    with pytest.raises(ValueError, match=refusal): _run_(quant, {"First": ("EURUSD", "H1", ())}, 3.0, {"Portfolio": ["Passing"], **bounds})

def test_a_portfolio_halves_everyone_in_drawdown(quant):
    """Once the account has lost its percent every mandate opens half as much, and what it held stays whole."""
    steps = ("2 Buy 900000", *(f"{bar} Buy 10000" for bar in range(3, 90)))
    system = _run_(quant, {"First": ("EURUSD", "H1", steps), "Second": ("USDJPY", "H1", tuple(f"{bar} Sell 10000" for bar in range(3, 90)))}, portfolio={"Portfolio": ["Halving"], "Loss": [1.0]})
    first, second = _volumes_(system)
    assert first[0] == 900_000.0 and {10_000.0, 5_000.0} == set(first[1:]) == set(second)
    assert first[1:] == sorted(first[1:], reverse=True) and second == sorted(second, reverse=True)

def test_the_weights_follow_what_each_mandate_made_for_its_risk(quant):
    """An `Exposure` with a `Tilt` moves the weights at the end of the days of a period, by the equities its mandates had then, and the next orders feel it; without one it hears no bar."""
    mandates = {"Up": ("EURUSD", "H1", ["2 Buy 100000", "80 Buy 10000"]), "Down": ("EURUSD", "H1", ["2 Sell 100000", "80 Buy 10000"]), "Idle": ("USDJPY", "H1", ["80 Buy 10000"])}
    settings = {"Portfolio": ["Following"], "Tilt": [0.5], "Lookback": [2], "Period": [1], "MinWeight": [0.2], "MaxWeight": [2.0]}
    system = _run_(quant, mandates, portfolio=settings, strategy=ScriptStrategyAPI)
    apart, weights = TiltAPI(0.5, 2, 1, (0.2, 2.0)), dict.fromkeys(mandates, 1.0)
    for day, worth, asked in NOTES:
        assert apart.hear(day, worth, weights) == asked
        weights.update(asked)
    moved = [asked for _, _, asked in NOTES if asked]
    assert len(moved) >= 2 and {mandate.Name: mandate.Weight for mandate in system.mandates} == weights
    assert abs(sum(weights.values()) - 3.0) < 1e-3 and weights["Up"] != weights["Down"]
    assert any(position.Volume not in (10000.0, 100000.0) for mandate in system.mandates for position in (*mandate.Book.BuyPositions, *mandate.Book.SellPositions))
    NOTES.clear()
    _run_(quant, mandates, portfolio={"Portfolio": ["Following"]}, strategy=ScriptStrategyAPI)
    assert not NOTES