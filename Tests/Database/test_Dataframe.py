"""Tests of `DataframeAPI.frame`."""
from datetime import datetime

from Library.Database.Dataframe import DataframeAPI, pl

def test_a_column_empty_in_its_first_hundred_rows_keeps_its_later_values():
    """A column's type comes from every row, not from the first hundred Polars reads by default."""
    rows = [{"UID": index, "Expiration": None} for index in range(150)] + [{"UID": 150, "Expiration": datetime(2026, 9, 27, 21, 52, 48, 638000)}]
    frame = DataframeAPI().frame(rows, legacy=False)
    assert frame.schema["Expiration"] == pl.Datetime("us") and frame["Expiration"][-1] == datetime(2026, 9, 27, 21, 52, 48, 638000)

def test_flatten_keeps_falsy_values():
    """`flatten` drops only None and an empty record: 0, an empty string and False are values like any other."""
    assert DataframeAPI.flatten([0, "", False, None, 1]) == [0, "", False, 1]
    assert DataframeAPI.flatten(0) == [0] and DataframeAPI.flatten("") == [""]
    assert DataframeAPI.flatten(None) == [] and DataframeAPI.flatten({}) == []