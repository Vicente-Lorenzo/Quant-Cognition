"""How the offline engines choose: `FitnessType` names a score, `select` picks a candidate inside a fold under a `SelectionMode`, and `elect` picks one across folds under an `ElectionMode`."""
from statistics import fmean, median
from typing import Any, Callable, Union

from Library.Statistic.Label import CALMARRATIOANN, NETRETURNANNPERC, SHARPERATIOANN, SORTINORATIOANN, STERLINGRATIOANN
from Library.Utility.Enumeration import EnumerationAPI

class FitnessType(EnumerationAPI):
    """The statistic a run is scored by: the label of a statistic, or the account's return."""

    AnnualizedReturn = NETRETURNANNPERC
    SharpeRatio = SHARPERATIOANN
    SortinoRatio = SORTINORATIOANN
    CalmarRatio = CALMARRATIOANN
    SterlingRatio = STERLINGRATIOANN
    AccountReturn = "Account Return"

class SelectionMode(EnumerationAPI):
    """How a candidate is picked inside a fold: the worst, the one on the highest plateau, the one nearest the mean or the median, or the best."""

    Worst = 1
    Plateau = 2
    Mean = 3
    Median = 4
    Best = 5

class ElectionMode(EnumerationAPI):
    """How one candidate is elected across folds: the first or last fold's, the most frequent, or the best, worst, mean or median of the folds' scores."""

    First = 1
    Worst = 2
    Frequency = 3
    Mean = 4
    Median = 5
    Best = 6
    Last = 7

def _ranked_(scored: list) -> list:
    """Drops the entries without a score.

    Args:
        scored: The `(item, score)` pairs.

    Returns:
        The pairs whose score is not `None`.
    """
    return [(item, score) for item, score in scored if score is not None]

def _nearest_(ranked: list, target: float) -> tuple:
    """Finds the entry whose score is closest to a target.

    Args:
        ranked: The `(item, score)` pairs, not empty.
        target: The score to approach.

    Returns:
        The closest pair; the first one on a tie.
    """
    return min(ranked, key=lambda entry: abs(entry[1] - target))

def select(scored: list, mode: Union[str, SelectionMode] = SelectionMode.Best,
           adjacency: Union[Callable, None] = None) -> Union[tuple, None]:
    """Picks one candidate among the scored ones of a fold.

    `Plateau` scores each candidate as the mean of its own score and its neighbors', so an isolated peak loses to a broad one;
    without an `adjacency` it falls back to `Best`.

    Args:
        scored: The `(item, score)` pairs; a `None` score is ignored.
        mode: The selection mode, or its name.
        adjacency: Maps the items to the indexes of each one's neighbors (`SpaceAPI.neighborhoods`); items carry their position in `index`.

    Returns:
        The chosen `(item, score)` pair, or `None` when nothing was scored.
    """
    ranked = _ranked_(scored)
    if not ranked: return None
    resolved = SelectionMode.parse(mode)
    if resolved is SelectionMode.Best: return max(ranked, key=lambda entry: entry[1])
    if resolved is SelectionMode.Worst: return min(ranked, key=lambda entry: entry[1])
    if resolved is SelectionMode.Mean: return _nearest_(ranked, fmean(score for _, score in ranked))
    if resolved is SelectionMode.Median: return _nearest_(ranked, median(score for _, score in ranked))
    if adjacency is None: return max(ranked, key=lambda entry: entry[1])
    # A plateau score averages a candidate with its neighbors, so a lone peak loses to a broad one
    company = adjacency([item for item, _ in ranked])
    lookup = {getattr(item, "index", index): score for index, (item, score) in enumerate(ranked)}
    best, summit = None, None
    for item, score in ranked:
        neighbors = [lookup[key] for key in company.get(getattr(item, "index", None), ()) if key in lookup]
        plateau = (score + sum(neighbors)) / (1 + len(neighbors))
        if summit is None or plateau > summit: best, summit = (item, score), plateau
    return best

def elect(records: list, mode: Union[str, ElectionMode] = ElectionMode.Frequency) -> Union[tuple, None]:
    """Elects one candidate across the folds.

    Args:
        records: One dictionary per fold with the fold's winner under `Key` and its `Score`; a fold without a `Key` does not vote.
        mode: The election mode, or its name.

    Returns:
        The elected key and a dictionary explaining the choice, or `None` when no fold voted. Under `Mean`, `Median`, `Worst` and `Best`, the last fold's key wins when no fold has a score.
    """
    entries = [record for record in records if record.get("Key") is not None]
    if not entries: return None
    resolved = ElectionMode.parse(mode)
    if resolved is ElectionMode.First: return entries[0]["Key"], {"Reason": "First fold"}
    if resolved is ElectionMode.Last: return entries[-1]["Key"], {"Reason": "Last fold"}
    tally: dict[Any, list] = {}
    order: dict[Any, int] = {}
    for position, record in enumerate(entries):
        tally.setdefault(record["Key"], []).append(record.get("Score"))
        order.setdefault(record["Key"], position)
    scored = {key: [score for score in values if score is not None] for key, values in tally.items()}
    if resolved is ElectionMode.Frequency:
        winner = max(tally, key=lambda key: (len(tally[key]), sum(scored[key]), -order[key]))
        return winner, {"Reason": "Most selected", "Votes": len(tally[winner]), "Folds": len(entries)}
    ranked = {key: values for key, values in scored.items() if values}
    if not ranked: return entries[-1]["Key"], {"Reason": "No fold produced a score"}
    if resolved is ElectionMode.Mean: statistic = {key: fmean(values) for key, values in ranked.items()}
    elif resolved is ElectionMode.Median: statistic = {key: median(values) for key, values in ranked.items()}
    elif resolved is ElectionMode.Worst: statistic = {key: min(values) for key, values in ranked.items()}
    else: statistic = {key: max(values) for key, values in ranked.items()}
    chooser = min if resolved is ElectionMode.Worst else max
    winner = chooser(statistic, key=lambda key: (statistic[key], -order[key]))
    return winner, {"Reason": resolved.name, "Statistic": statistic[winner], "Folds": len(entries)}

__all__ = ["ElectionMode", "FitnessType", "SelectionMode", "elect", "select"]