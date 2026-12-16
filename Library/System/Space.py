"""The space algebra of an optimization: `CandidateAPI` is one point of the space and `SpaceAPI` turns the sections of an `Optimization.yml` into stages, grids of candidates and the neighborhoods the plateau selection reads."""
from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import product
from typing import Any, Union

from Library.Indicator.Indicator import IndicatorAPI
from Library.Strategy.Range import RangeAPI
from Library.Strategy.Syntax import SweepAPI, SyntaxAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class CandidateAPI:
    """One point of the parameter space: the values it overrides, by section and parameter name.

    `overrides` maps a section to a dictionary from a parameter name (`Market.name` for a nested one) to its list of slot values;
    `index` is the candidate's position in its grid.
    """

    index: int
    overrides: dict = field(default_factory=dict)

    def label(self) -> str:
        """Describes the candidate on one line.

        Returns:
            The overrides as `name=slot/slot` joined by ` · `, sorted by section and name.
        """
        parts = [f"{name}={'/'.join(str(slot) for slot in slots)}"
                 for section in sorted(self.overrides) for name, slots in sorted(self.overrides[section].items())]
        return " · ".join(parts)

    def distance(self, other: CandidateAPI) -> int:
        """Counts how many slots two candidates set differently.

        Args:
            other: The candidate to compare with.

        Returns:
            The number of slots whose values differ, a slot present in only one counting as a difference.
        """
        mine, theirs = self.flatten(), other.flatten()
        return sum(1 for key in set(mine) | set(theirs) if mine.get(key) != theirs.get(key))

    def settings(self) -> dict:
        """Maps each overridden parameter to its slot values as text.

        Returns:
            A dictionary from parameter name to the slots joined by `/`, sorted by section and name.
        """
        return {name: "/".join(str(slot) for slot in slots)
                for section in sorted(self.overrides) for name, slots in sorted(self.overrides[section].items())}

    def flatten(self) -> dict:
        """Lists the overrides slot by slot.

        Returns:
            A dictionary from `(section, name, slot position)` to the slot's value.
        """
        return {(section, name, position): slot
                for section, block in self.overrides.items()
                for name, slots in block.items()
                for position, slot in enumerate(slots)}

    def pinned(self) -> dict:
        """Lists the overrides parameter by parameter.

        Returns:
            A dictionary from `(section, name)` to a copy of the slot values, the form a later round narrows around.
        """
        return {(section, name): list(slots) for section, block in self.overrides.items() for name, slots in block.items()}

class SpaceAPI:
    """The algebra of an optimization space, all of it class and static methods.

    A section's parameter is a list of slots and a slot is a list of alternatives, so a parameter expands to the product of its
    slots. A slot may be a range (`10-50:5`) or `Auto`, which stands for the ladder a range or an indicator declares: a
    sequence of rounds, the first sweeping the whole span and each later one a finer window around the previous winner. Sections
    may be split into numbered stages, whose parameters may inherit a value an earlier stage elected (`Result=1`).
    """

    AUTOMATIC = "Auto"
    SECTIONS = ("MarketManagement", "MoneyManagement", "RiskManagement", "SignalManagement", "TechnicalManagement", "FundamentalManagement", "SentimentalManagement", "PortfolioManagement")

    _STAGE_ = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d+)\s*)?$")
    _INHERIT_ = re.compile(r"^\s*Result\s*=\s*(\d+)\s*$")

    @staticmethod
    def apply_candidate(base: Parameter, candidate: CandidateAPI) -> Parameter:
        """Builds the parameters a candidate describes.

        Args:
            base: The parameters to start from; not modified.
            candidate: The overrides to apply; one naming a section or parameter the base lacks is skipped.

        Returns:
            A copy of the base with the candidate's slot values in place of the existing ones.
        """
        data = deepcopy(base.data)
        for section, block in candidate.overrides.items():
            target = data.get(section)
            if not isinstance(target, dict): continue
            for name, slots in block.items():
                market, _, inner = name.rpartition(".")
                holder = target.get(market) if market else target
                if isinstance(holder, dict) and inner in holder: holder[inner] = list(slots)
        return Parameter(data, base.path)

    @classmethod
    def flatten_space(cls, block: Any) -> dict:
        """Reads the data of every optimization section of a block.

        Args:
            block: The parsed `Optimization` parameters.

        Returns:
            A dictionary from each name in `SECTIONS` to its data, `None` for a section the block lacks.
        """
        return {section: getattr(getattr(block, section, None), "data", None) for section in cls.SECTIONS}

    @classmethod
    def unpack_plan(cls, block: Any) -> list[dict]:
        """Turns a block into the plan of its stages.

        Args:
            block: The parsed `Optimization` parameters.

        Returns:
            The stages of a numbered block, a single stage when the block has any parameters, or an empty list.
        """
        flat = cls.flatten_space(block)
        if any(SyntaxAPI.numbered(data) for data in flat.values()): return cls.unpack_stages(block)
        return [flat] if any(isinstance(data, dict) and data for data in flat.values()) else []

    @classmethod
    def staged(cls, block: Any) -> bool:
        """Tells whether a block splits its sections into numbered stages.

        Args:
            block: The parsed `Optimization` parameters.
        """
        return any(SyntaxAPI.numbered(data) for data in cls.flatten_space(block).values())

    @classmethod
    def unpack_stages(cls, block: Any) -> list[dict]:
        """Splits a numbered block into its stages.

        A section without numbers is constant: it belongs to every stage. A numbered key is a stage (`2`) or a span of stages (`1-4`).

        Args:
            block: The parsed `Optimization` parameters.

        Returns:
            One dictionary of sections per stage, in stage order; empty when no section is numbered.

        Raises:
            ValueError: If a section mixes stage numbers with parameter names, a key or span is malformed, a span ends before it starts or the stages do not run from 1 without gaps.
        """
        stages: dict[int, dict] = {}
        constant: dict = {}
        for section, data in cls.flatten_space(block).items():
            if not isinstance(data, dict) or not data: continue
            if not SyntaxAPI.numbered(data):
                # A section is either all stages or all parameters
                if any(cls._STAGE_.match(str(key)) for key in data):
                    raise ValueError(f"Section {section}: Failed · Mixes stage numbers with parameter names")
                constant[section] = data
                continue
            for key, parameters in data.items():
                match = cls._STAGE_.match(str(key))
                if match is None: raise ValueError(f"Stage key {key!r} in {section}: Failed · Expected a number or a span such as 1-4")
                first = int(match.group(1))
                last = int(match.group(2)) if match.group(2) else first
                if last < first: raise ValueError(f"Stage span {key!r} in {section}: Failed · Ends before it starts")
                for stage in range(first, last + 1):
                    stages.setdefault(stage, {})[section] = parameters
        if not stages: return []
        ordered = sorted(stages)
        if ordered != list(range(1, len(ordered) + 1)):
            raise ValueError(f"Stage numbering {ordered}: Failed · Expected a run starting at 1 with no gaps")
        return [{**constant, **stages[stage]} for stage in ordered]

    @classmethod
    def inherited(cls, value) -> Union[int, None]:
        """Reads the stage a value inherits its winner from.

        Args:
            value: A parameter's value in a stage.

        Returns:
            The stage number of a value written `Result=N`, or `None` for any other value.
        """
        if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], str): return None
        match = cls._INHERIT_.match(value[0])
        return int(match.group(1)) if match else None

    @classmethod
    def resolve_inheritance(cls, stage: dict, winners: list, position: int) -> dict:
        """Replaces the inherited values of a stage with the values earlier stages elected.

        Args:
            stage: The stage's sections; may be empty.
            winners: The elected values of the stages before it, by section and name, in stage order.
            position: The stage's position, from 0.

        Returns:
            A copy of the stage where each `Result=N` is the winner of stage N.

        Raises:
            ValueError: If a value inherits from its own or a later stage, or the stage it names elected nothing for it.
        """
        resolved = {}
        for section, parameters in (stage or {}).items():
            if not isinstance(parameters, dict):
                resolved[section] = parameters
                continue
            settled = {}
            for name, value in parameters.items():
                reference = cls.inherited(value)
                if reference is None:
                    settled[name] = value
                    continue
                if reference >= position + 1:
                    raise ValueError(f"Result={reference} in {section}.{name}: Failed · Stage {position + 1} cannot inherit from a later stage")
                won = (winners[reference - 1] or {}).get(section, {}).get(name)
                if won is None:
                    raise ValueError(f"Result={reference} in {section}.{name}: Failed · Stage {reference} elected no value for it")
                settled[name] = list(won) if isinstance(won, list) else [won]
            resolved[section] = settled
        return resolved

    @classmethod
    def unpack_section(cls, sections: dict) -> dict:
        """Turns the sections of a stage into the space to expand.

        Args:
            sections: The stage's sections.

        Returns:
            A dictionary from section to parameter name to its options, one list of alternatives per slot; nested parameters are named `Market.name`, and a parameter with an empty slot or no slots is left out.
        """
        space = {}
        for section in cls.SECTIONS:
            data = sections.get(section)
            if not isinstance(data, dict): continue
            nested = ((f"{name}.{inner}", value) for name, slots in data.items() if isinstance(slots, dict) for inner, value in slots.items())
            for name, slots in [*((name, slots) for name, slots in data.items() if not isinstance(slots, dict)), *nested]:
                if isinstance(slots, SweepAPI): slots = [slots]
                if not isinstance(slots, list) or not slots: continue
                options = [list(slot) if isinstance(slot, SweepAPI) else [slot] for slot in slots]
                if not all(options): continue
                space.setdefault(section, {})[name] = options
        return space

    @classmethod
    def marked(cls, option) -> Union[str, RangeAPI, None]:
        """Recognizes a slot that stands for a ladder.

        Args:
            option: A slot's alternative.

        Returns:
            `AUTOMATIC` for the text `Auto`, the range for a text such as `10-50:5`, otherwise `None`.
        """
        if not isinstance(option, str): return None
        if option.strip().casefold() == cls.AUTOMATIC.casefold(): return cls.AUTOMATIC
        return RangeAPI.parse(option)

    @classmethod
    def declared(cls, head, position: int, options: list) -> tuple:
        """Finds the ladder a slot declares.

        Args:
            head: The parameter's leading slot value, the indicator acronym for an indicator parameter.
            position: The slot's position, 0 being the leading one.
            options: The slot's alternatives.

        Returns:
            The range's ladder for a range, the indicator's declared ladder of that slot for `Auto`, and an empty tuple when the slot declares none.
        """
        if len(options) != 1: return ()
        marker = cls.marked(options[0])
        if marker is None: return ()
        if isinstance(marker, RangeAPI): return marker.ladder()
        if position < 1: return ()
        indicator = IndicatorAPI.resolve_technical(head)
        slots = indicator.Parameters if indicator is not None else ()
        return slots[position - 1].ladder if len(slots) >= position else ()

    @classmethod
    def automatic(cls, options: list) -> bool:
        """Tells whether a slot is the single alternative `Auto`.

        Args:
            options: The slot's alternatives.
        """
        return len(options) == 1 and cls.marked(options[0]) == cls.AUTOMATIC

    @staticmethod
    def admitted(head, values: list) -> bool:
        """Tells whether an indicator accepts a combination of parameters.

        Args:
            head: The indicator's acronym.
            values: The slot values, the acronym first; a missing slot takes the indicator's default.

        Returns:
            `True` when the acronym names no known indicator or the indicator admits the values.
        """
        indicator = IndicatorAPI.resolve_technical(head)
        if indicator is None: return True
        return indicator.admits({slot.name: values[position] if len(values) > position else slot.default
                                 for position, slot in enumerate(indicator.Parameters, start=1)})

    @classmethod
    def rounds_parameter(cls, options: list) -> int:
        """Counts the rounds a parameter takes to narrow down.

        Args:
            options: The parameter's slots.

        Returns:
            The depth of the deepest ladder among its slots, at least 1.
        """
        if not options: return 1
        depth = max(1, len(cls.declared(None, 0, options[0])))
        for head in options[0]:
            for position in range(1, len(options)):
                depth = max(depth, len(cls.declared(head, position, options[position])))
        return depth

    @classmethod
    def rounds_space(cls, space: dict) -> int:
        """Counts the rounds a whole space takes.

        Args:
            space: The space from `unpack_section`.

        Returns:
            The deepest parameter's rounds, at least 1.
        """
        return max((cls.rounds_parameter(options) for section in space for options in space[section].values()), default=1)

    @staticmethod
    def graduate(ladder: tuple, pinned, position: int) -> list:
        """Gives the values a slot takes in a round of its ladder.

        Args:
            ladder: The slot's rounds, each a `(low, high, step)`.
            pinned: The value to narrow around, `None` in the first round.
            position: The round's position, from 0.

        Returns:
            The whole first span in the first round; later, a window around the pinned value limited to the first span, or the pinned value alone once the ladder ends.
        """
        if pinned is None: return RangeAPI.sequence(*ladder[0])
        if position >= len(ladder): return [pinned]
        return RangeAPI.window(pinned, *ladder[position], floor=ladder[0][0], ceiling=ladder[0][1]) or [pinned]

    @classmethod
    def expand_parameter(cls, options: list, winner: list = MISSING, position: int = 0, label: str = MISSING) -> list:
        """Lists the values a parameter takes in a round.

        Each leading value that survives expands to the product of its slots, and the indicator may refuse a combination.

        Args:
            options: The parameter's slots, each a list of alternatives.
            winner: The values elected by the previous round; read from round 1 on.
            position: The round's position, from 0.
            label: The parameter's name for error messages.

        Returns:
            The combinations, each a list with one value per slot.

        Raises:
            ValueError: If a slot is `Auto` where no ladder is declared for it.
        """
        if not options: return []
        where = label or "Parameter"
        pinned = winner if position > 0 and winner else None
        leading = cls.declared(None, 0, options[0])
        if leading: heads = cls.graduate(leading, pinned[0] if pinned else None, position)
        else:
            if cls.automatic(options[0]):
                raise ValueError(f"Optimization Expansion: Failed · {where} leading slot is Auto but Auto only "
                                 f"resolves an indicator's declared ladder · name the indicator or give a list or range")
            heads = [pinned[0]] if pinned else list(options[0])
        values = []
        for head in heads:
            axes = []
            for index in range(1, len(options)):
                ladder = cls.declared(head, index, options[index])
                if not ladder:
                    if cls.automatic(options[index]):
                        raise ValueError(f"Optimization Expansion: Failed · {where} slot {index + 1} is Auto but "
                                         f"{head} declares no ladder for it · give a list or range instead")
                    axes.append([pinned[index]] if pinned else list(options[index]))
                else: axes.append(cls.graduate(ladder, pinned[index] if pinned else None, position))
            for combination in product(*axes):
                candidate = [head, *combination]
                if cls.admitted(head, candidate): values.append(candidate)
        return values

    @classmethod
    def build_grid(cls, space: dict, chosen: dict = MISSING, position: int = 0) -> list[CandidateAPI]:
        """Builds the candidates of a round: the product of every parameter's values.

        Args:
            space: The space from `unpack_section`.
            chosen: The previous round's pinned values by `(section, name)`; read from round 1 on.
            position: The round's position, from 0.

        Returns:
            The candidates, numbered from 0, or an empty list when the space has no parameter or one has no value.
        """
        axes = [(section, name, cls.expand_parameter(options, (chosen or {}).get((section, name)), position, f"{section}.{name}"))
                for section in sorted(space) for name, options in sorted(space[section].items())]
        if not axes or any(not values for _, _, values in axes): return []
        candidates = []
        for index, combination in enumerate(product(*[values for _, _, values in axes])):
            overrides = {}
            for (section, name, _), slots in zip(axes, combination):
                overrides.setdefault(section, {})[name] = slots
            candidates.append(CandidateAPI(index=index, overrides=overrides))
        return candidates

    @classmethod
    def measure_plan(cls, plan: list) -> int:
        """Counts the candidates a plan evaluates, without running it.

        Each round is narrowed around the middle candidate of the previous one, which gives the size of every later round
        without knowing the winners; an inherited value counts as a single one.

        Args:
            plan: The stages from `unpack_plan`.

        Returns:
            The total number of candidates over every round of every stage.
        """
        total = 0
        for stage in plan:
            pruned = {section: {name: ([0] if cls.inherited(value) is not None else value) for name, value in parameters.items()}
                      for section, parameters in stage.items() if isinstance(parameters, dict)}
            space = cls.unpack_section(pruned)
            chosen = None
            for position in range(cls.rounds_space(space)):
                grid = cls.build_grid(space, chosen, position)
                if not grid: break
                total += len(grid)
                # The winners are unknown without running, so the middle candidate stands in to size the next round
                chosen = grid[len(grid) // 2].pinned()
        return total

    @staticmethod
    def neighborhoods(candidates: list) -> dict:
        """Finds which candidates differ from each other in exactly one slot.

        Args:
            candidates: The candidates of a grid.

        Returns:
            A dictionary from each candidate's index to the indexes of its neighbors, the input of the plateau selection.
        """
        buckets, adjacency = {}, {candidate.index: set() for candidate in candidates}
        for candidate in candidates:
            items = tuple(sorted(candidate.flatten().items()))
            for position in range(len(items)):
                wildcard = items[:position] + ((items[position][0], None),) + items[position + 1:]
                buckets.setdefault(wildcard, []).append(candidate.index)
        for members in buckets.values():
            if len(members) < 2: continue
            shared = set(members)
            for index in members: adjacency[index] |= shared
        for index, members in adjacency.items(): members.discard(index)
        return adjacency

__all__ = ["CandidateAPI", "SpaceAPI"]