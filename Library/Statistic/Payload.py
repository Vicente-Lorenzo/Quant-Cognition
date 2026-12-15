"""Readers over a stored plot payload, the dictionary of sheets and panes a run saves, and the helpers that shape a search journal.

A payload holds `sheets` (a name, `columns` and `rows`) and `panes` (an id and `series` with a key and `data`). A journal is a list of records, one per trial, with the fixed fields listed in `searched`.
"""
from typing import Union

from Library.Statistic.Label import ACCOUNT_LABEL
from Library.Utility.Typing import MISSING

STRIDE = 86400

def find(payload: dict, name: str) -> Union[dict, None]:
    """Finds a sheet of a payload by name.

    Args:
        payload: The stored payload.
        name: The sheet name, with or without the account prefix.

    Returns:
        The sheet, or None when neither the name nor the name under the account label exists.
    """
    sheets = payload.get("sheets") or []
    return next((entry for entry in sheets if entry.get("name") == name), None) or next((entry for entry in sheets if entry.get("name") == f"{ACCOUNT_LABEL}/{name}"), None)

def tabulate(payload: dict, name: str, column: str = MISSING) -> dict:
    """Reads a sheet as a mapping from each row's first cell to one of its columns.

    Args:
        payload: The stored payload.
        name: The sheet name.
        column: The column to read; the last column when missing or unknown.

    Returns:
        The mapping, empty when the sheet does not exist.
    """
    sheet = find(payload, name)
    if sheet is None: return {}
    names = [entry.get("name") for entry in sheet.get("columns") or []]
    index = names.index(column) if column in names else len(names) - 1
    return {row[0]: row[index] for row in sheet.get("rows") or [] if row and len(row) > index}

def transpose(payload: dict, name: str, skip: str = "Strategy") -> dict:
    """Reads the first data row of a sheet as a mapping from column name to value.

    Args:
        payload: The stored payload.
        name: The sheet name.
        skip: The first-cell value of a row to ignore, such as a header row.

    Returns:
        The mapping, empty when the sheet or a row does not exist.
    """
    sheet = find(payload, name)
    if sheet is None: return {}
    names = [entry.get("name") for entry in sheet.get("columns") or []]
    row = next((entry for entry in sheet.get("rows") or [] if entry and entry[0] != skip), None)
    if row is None: return {}
    return {label: value for label, value in zip(names[1:], row[1:])}

def trace(payload: dict, pane: str, key: str) -> list:
    """Reads the data of one series of one pane.

    Args:
        payload: The stored payload.
        pane: The pane id.
        key: The series key.

    Returns:
        The series points, empty when the pane or the series does not exist.
    """
    frame = next((entry for entry in payload.get("panes") or [] if entry.get("id") == pane), None)
    if frame is None: return []
    series = next((entry for entry in frame.get("series") or [] if entry.get("key") == key), None)
    return (series or {}).get("data") or []

def diurnal(points: list) -> list:
    """Reduces points to one per day, the last of each.

    Args:
        points: Dictionaries with a `time` in seconds and a `value`; points with no value are skipped.

    Returns:
        The daily points in day order, each stamped at the start of its day.
    """
    buckets = {}
    for point in points:
        if point.get("value") is None: continue
        buckets[int(point["time"]) // STRIDE] = point["value"]
    return [{"time": day * STRIDE, "value": value} for day, value in sorted(buckets.items())]

def stitch(folds: list) -> tuple[list, list]:
    """Chains the out-of-sample equity curves of walk-forward folds into one curve.

    Each fold is rescaled to start where the previous one ended, the first at 100, so the joined curve compounds the folds.

    Args:
        folds: Fold records with `Equity` pairs and the fields echoed into the marks; folds with no equity or a zero opening are skipped.

    Returns:
        The joined curve and one mark per fold with its parameters, dates, scores, opening level and return in percent.
    """
    curve, marks, level = [], [], 100.0
    for record in folds:
        equity = record.get("Equity") or []
        if not equity: continue
        opening = equity[0][1]
        if not opening: continue
        marks.append({"Fold": record.get("Fold"), "Parameters": record.get("Parameters"),
                      "Start": str(record.get("Start"))[:10], "Stop": str(record.get("Stop"))[:10],
                      "Training": record.get("Training"), "Validation": record.get("Validation"),
                      "Opening": round(level, 4),
                      "Return (%)": round((equity[-1][1] / opening - 1.0) * 100.0, 4)})
        curve.extend((stamp, level * value / opening) for stamp, value in equity)
        level = level * equity[-1][1] / opening
    return curve, marks

def tick(index: int) -> int:
    """Maps an ordinal position to a chart timestamp, one day apart.

    Returns:
        The position times `STRIDE`.
    """
    return index * STRIDE

def ordinal(values: list) -> list:
    """Turns a list of values into chart points on an ordinal axis.

    Args:
        values: The values, in order; None is kept as a gap.

    Returns:
        Points whose time is the one-based position as a tick.
    """
    return [{"time": tick(index), "value": None if value is None else float(value)} for index, value in enumerate(values, start=1)]

def grouped(journal: list, *keys: str) -> dict:
    """Groups journal records by the values of some fields.

    Args:
        journal: The records.
        *keys: The fields to group by.

    Returns:
        A mapping from the tuple of those values to the records, in first-seen order.
    """
    buckets = {}
    for record in journal:
        buckets.setdefault(tuple(record.get(key) for key in keys), []).append(record)
    return buckets

def searched(journal: list) -> list:
    """Lists the parameters a journal searched, that is, every field that is not one of the fixed bookkeeping fields.

    Returns:
        The names in first-seen order.
    """
    reserved = {"Fold", "Stage", "Round", "Candidate", "Fitness", "Seed", "Episode", "Train", "Validation", "Return", "Eligible"}
    names = []
    for record in journal:
        for name in record:
            if name not in reserved and name not in names: names.append(name)
    return names

def scored(journal: list) -> list:
    """Keeps the journal records that have a fitness.

    Returns:
        The scored records.
    """
    return [record for record in journal if record.get("Fitness") is not None]

def winners(journal: list, *keys: str) -> list:
    """Finds the best trial of each group of a journal.

    Args:
        journal: The records.
        *keys: The fields to group by.

    Returns:
        One mark per group with its coordinates, trial count, best fitness, candidate and searched parameters, sorted by the coordinates with missing ones last.
    """
    trials = scored(journal)
    names = searched(trials)
    marks = []
    for coordinates, records in grouped(trials, *keys).items():
        best = max(records, key=lambda record: record["Fitness"])
        marks.append({**dict(zip(keys, coordinates)), "Trials": len(records), "Fitness": round(best["Fitness"], 6),
                      "Candidate": best.get("Candidate"), **{name: best.get(name) for name in names}})
    return sorted(marks, key=lambda mark: tuple((mark.get(key) is None, mark.get(key)) for key in keys))

__all__ = ["STRIDE", "find", "tabulate", "transpose", "trace", "diurnal", "stitch", "tick", "ordinal", "grouped", "searched", "scored", "winners"]