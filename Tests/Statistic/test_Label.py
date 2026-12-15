"""Tests of the metric labels: unique, unit-free, abbreviated with a period, bracketed symbols only, one unit per metric and the report layout."""
import re

from Library.Statistic import Label
from Library.Statistic.Label import COUNT_METRICS, DAY_METRICS, MONEY_METRICS, PERCENT_METRICS, POINT_METRICS

def _labels_() -> dict:
    """Collects every text constant exported by the label module.

    Returns:
        The constants by name.
    """
    return {name: getattr(Label, name) for name in Label.__all__ if isinstance(getattr(Label, name), str)}

def test_every_label_is_unique():
    """Every label is unique."""
    labels = list(_labels_().values())
    assert len(labels) == len(set(labels))

def test_no_label_carries_its_unit():
    """No label carries its unit."""
    assert not [label for label in _labels_().values() if "(%)" in label or "(Days)" in label]

def test_every_abbreviation_ends_with_a_period():
    """Every abbreviation ends with a period."""
    assert not [label for label in _labels_().values() if re.search(r"\b(Max|Avg|Min|Abs|Rel)\b(?!\.)", label)]

def test_brackets_hold_only_symbols():
    """Brackets hold only symbols."""
    assert not [label for label in _labels_().values() if (bracket := re.search(r"\[([^\]]*)\]", label)) and bracket.group(1).isascii()]

def test_each_metric_has_one_unit():
    """Each metric has one unit."""
    sets = (MONEY_METRICS, POINT_METRICS, COUNT_METRICS, PERCENT_METRICS, DAY_METRICS)
    assert all(not (first & second) for index, first in enumerate(sets) for second in sets[index + 1:])

def test_the_report_splits_its_groups_and_keeps_the_default_print():
    """The report splits its groups and keeps the default print."""
    from Library.Book.Statistic import Metrics, MetricGroups, metric_breaks
    from Library.Database.Dataframe import DataframeAPI, pl
    breaks = metric_breaks(Metrics)
    assert len(breaks) == len(MetricGroups) - 1 and breaks[0] == len(MetricGroups[0]) - 1
    frame = pl.DataFrame({"Statistical Metrics": ["a", "b", "c"], "Value": [1.0, 2.0, 3.0]})
    rendered = DataframeAPI.render(frame, [0, 2]).split("\n")
    assert rendered[0] == "shape: (3, 2)" and any("---" in line for line in rendered) and sum(line.startswith("├") for line in rendered) == 1
    assert DataframeAPI.render(frame) == str(frame)