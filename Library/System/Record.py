"""The record of a run's decisions: each order and message once, who sent it and what the portfolio, the limits and the broker answered.

Main classes: `RecordAPI`, which a run that delivers keeps and exports as `Decisions.csv`; `DecisionAPI`, one row of it.
"""
from collections import Counter, defaultdict, deque
from dataclasses import astuple, dataclass
from datetime import datetime
from typing import Union

from Library.Protocol.Action import ActionAPI, ActionID
from Library.Database.Dataframe import pl

@dataclass(slots=True)
class DecisionAPI:
    """One order or message and what became of it.

    `Portfolio`, `Limits` and `Broker` hold `Approved` or `Refused`, `Partly` when an order that went in parts was answered both ways, and `None` where nobody was
    asked; `Broker` holds `Sent` until the broker answers. `Asked` is the volume the sender wanted and `Weighted` the one its weight left. `UID` is the position or
    order the broker answered with, which the other exports name.
    """

    Timestamp: datetime
    Sender: str
    Mandate: str
    Security: str
    Action: str
    Details: str
    Asked: Union[float, None]
    Weighted: Union[float, None]
    Portfolio: Union[str, None] = None
    Limits: Union[str, None] = None
    Broker: Union[str, None] = None
    UID: Union[int, None] = None
    Reason: Union[str, None] = None

class RecordAPI:
    """The decisions of a run, in the order they were asked for.

    An action keeps its row while it goes from stage to stage, whatever replaces it on the way: its weighed copy, or the parts a `Net` order leaves as.
    """

    def __init__(self, netted: bool = False) -> None:
        """Starts empty.

        Args:
            netted: Whether the account is netted, where a market order may be answered with the position it met.
        """
        self.Decisions: list[DecisionAPI] = []
        self._netted_: bool = netted
        self._rows_: dict = {}
        self._sent_: dict = defaultdict(deque)

    @staticmethod
    def _asked_(told: str, netted: bool) -> tuple[str, ...]:
        """Names the actions an update can be the answer to, the likeliest first.

        Args:
            told: The update.
            netted: Whether the account is netted.

        Returns:
            The names; none for what nobody asked for, such as a stop that was hit.
        """
        verbs = {"Opened": "Open", "Modified": "Modify", "Closed": "Close", "Increased": "Increase", "Decreased": "Decrease"}
        word = next((word for word in verbs if told.startswith(word)), None)
        if word is None: return ()
        rest = told.removeprefix(word)
        if "Order" in rest or word in ("Opened", "Modified"): return (verbs[word] + rest,)
        side, other = ("Buy", "Sell") if rest.startswith("Buy") else ("Sell", "Buy")
        names = [verbs[word] + rest, f"Modify{side}PositionVolume"]
        if word == "Closed": names.append(f"Decrease{side}PositionVolume")
        if netted: names.append(f"Open{side if word == 'Increased' else other}Position")
        return tuple(names)

    @staticmethod
    def _details_(action: ActionAPI) -> str:
        """Describes what an action asks for, beside its volume.

        Args:
            action: The action.
        """
        shown = action.record()
        for name in ("ActionID", "Security", "Mandate", "Own", "Reference", "Reason"): shown.pop(name, None)
        if action.ActionID is not ActionID.Message: shown.pop("Volume", None)
        # A change to nothing takes a level away, which has to show; elsewhere nothing and off were simply not asked for
        changes = action.ActionID.name.startswith("Modify")
        return " · ".join(f"{name} {value}" for name, value in shown.items() if changes or not (value is None or value is False))

    @staticmethod
    def _answer_(decision: DecisionAPI, stage: str, answer: str, reason: Union[str, None] = None) -> None:
        """Writes the answer of a stage, together with those the other parts of the order got there.

        Args:
            decision: The row.
            stage: `Portfolio`, `Limits` or `Broker`.
            answer: The answer.
            reason: Why.
        """
        before = getattr(decision, stage)
        setattr(decision, stage, answer if before in (None, "Sent", answer) else before if answer == "Sent" else "Partly")
        if reason and reason not in (decision.Reason or ""): decision.Reason = f"{decision.Reason} · {reason}" if decision.Reason else reason

    def note(self, action: ActionAPI, moment: datetime, sender: str, mandate: str, security: str, reason: Union[str, None] = None) -> None:
        """Puts an action on record, unless it already is.

        Args:
            action: The action.
            moment: The instant.
            sender: Who asks for it.
            mandate: The mandate it is about.
            security: The product of that mandate.
            reason: Why, when the sender says.
        """
        if id(action) in self._rows_: return
        volume = getattr(action, "Volume", None)
        decision = DecisionAPI(Timestamp=moment, Sender=sender, Mandate=mandate, Security=security, Action=action.ActionID.name, Details=self._details_(action), Asked=volume, Weighted=volume, Reason=reason or None)
        self.Decisions.append(decision)
        # The action is kept beside its row, so that no other can take its identity while it is under way
        if action.ActionID not in (ActionID.Message, ActionID.Weigh, ActionID.Suspend, ActionID.Resume): self._rows_[id(action)] = action, decision

    def follow(self, action: ActionAPI, parts: list[ActionAPI]) -> None:
        """Has what replaces an action answer for it from here on.

        Args:
            action: The action.
            parts: What goes on in its place, which may be the action itself.
        """
        if id(action) not in self._rows_: return
        _, decision = self._rows_.pop(id(action))
        for part in parts: self._rows_[id(part)] = part, decision

    def weigh(self, action: ActionAPI, volume: float) -> None:
        """Notes the volume the weight of the mandate leaves.

        Args:
            action: The action.
            volume: The volume.
        """
        if id(action) in self._rows_: self._rows_[id(action)][1].Weighted = volume

    def approve(self, action: ActionAPI, stage: str) -> None:
        """Notes that a stage let an action through.

        Args:
            action: The action.
            stage: `Portfolio` or `Limits`.
        """
        if id(action) in self._rows_: self._answer_(self._rows_[id(action)][1], stage, "Approved")

    def refuse(self, action: ActionAPI, stage: str, reason: str) -> None:
        """Notes that a stage refused an action, which ends there.

        Args:
            action: The action.
            stage: `Portfolio` or `Limits`.
            reason: Why.
        """
        if id(action) in self._rows_: self._answer_(self._rows_.pop(id(action))[1], stage, "Refused", reason)

    def send(self, action: ActionAPI, mandate: int, first: bool = False) -> None:
        """Notes that an action left for the broker, whose answer is awaited.

        Args:
            action: The action.
            mandate: The position of its mandate in the run.
            first: Whether its answer comes before those of the orders that left earlier.
        """
        if id(action) not in self._rows_: return
        _, decision = self._rows_.pop(id(action))
        self._answer_(decision, "Broker", "Sent")
        waiting = self._sent_[mandate, action.ActionID.name]
        (waiting.appendleft if first else waiting.append)((getattr(action, "PositionID", getattr(action, "OrderID", None)), decision))

    def expect(self, mandate: int, side: str) -> None:
        """Notes that a waiting order filled, so that the position told next is its own and answers no market order.

        Args:
            mandate: The position of the mandate in the run.
            side: The side of the order: `Buy` or `Sell`.
        """
        self._sent_[mandate, f"Open{side}Position"].appendleft((None, None))

    def answer(self, told: str, mandate: int, uid: int) -> None:
        """Notes what the broker carried out, on the first order of the mandate it answers.

        Args:
            told: The update.
            mandate: The position of the mandate in the run.
            uid: The position or order the update is about.
        """
        for asked in self._asked_(told, self._netted_):
            waiting = self._sent_.get((mandate, asked), ())
            for place, (target, decision) in enumerate(waiting):
                if target not in (None, uid): continue
                del waiting[place]
                if decision is None: return
                decision.UID = uid
                return self._answer_(decision, "Broker", "Approved")

    def deny(self, asked: str, mandate: int, reason: str) -> None:
        """Notes what the broker refused, on the first such order of the mandate.

        Args:
            asked: The action refused.
            mandate: The position of the mandate in the run.
            reason: Why.
        """
        waiting = self._sent_.get((mandate, asked), ())
        for place, (_, decision) in enumerate(waiting):
            if decision is None: continue
            del waiting[place]
            return self._answer_(decision, "Broker", "Refused", reason)

    def refused(self) -> dict:
        """Counts the orders of each sender that were refused, wholly or in part, at any stage."""
        return dict(Counter(decision.Sender for decision in self.Decisions if any(answer in ("Refused", "Partly") for answer in (decision.Portfolio, decision.Limits, decision.Broker))))

    def table(self) -> pl.DataFrame:
        """Returns the decisions as a table, one row each."""
        texts = {name: pl.Utf8 for name in ("Sender", "Mandate", "Security", "Action", "Details")}
        schema = {"Timestamp": pl.Datetime("us"), **texts, "Asked": pl.Float64, "Weighted": pl.Float64, "Portfolio": pl.Utf8, "Limits": pl.Utf8, "Broker": pl.Utf8, "UID": pl.Int64, "Reason": pl.Utf8}
        return pl.DataFrame([astuple(decision) for decision in self.Decisions], schema=schema, orient="row")

__all__ = ["DecisionAPI", "RecordAPI"]