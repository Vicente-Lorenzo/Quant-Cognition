"""The configured `np`, `pd` and `pl`, and `DataframeAPI`, the conversions between caller data and frames.

Import `np`, `pd` and `pl` from here, never directly: importing this module sets their display options once for the
process, so a frame prints in full wherever it is logged.
"""
import io
from typing import Union, Any, Sequence

import numpy as np
np.set_printoptions(threshold=1000, linewidth=1000)
import pandas as pd
# A frame prints every row and column, uncut, so a logged table is whole
pd.options.display.max_rows = None
pd.options.display.max_columns = None
pd.options.display.width = 0
pd.options.display.max_colwidth = None
import polars as pl
pl.Config.set_tbl_cols(-1)
pl.Config.set_tbl_rows(-1)
pl.Config.set_tbl_width_chars(1000)
pl.Config.set_fmt_str_lengths(1000)
pl.Config.set_fmt_table_cell_list_len(-1)

from Library.Utility.Typing import MISSING, Missing
from Library.Database.Dataclass import DataclassAPI

class DataframeAPI:
    """
    Conversions between rows, records and Polars frames, with Pandas on request; the base of `DatabaseAPI`.

    Frames are Polars unless `legacy` asks for Pandas, per instance or per call.
    """

    @staticmethod
    def render(frame: pl.DataFrame, breaks: Sequence[int] = ()) -> str:
        """
        Renders a frame as text, with a separator line after chosen rows.

        Args:
            frame: The frame.
            breaks: The zero-based rows to draw a separator under; none after the last row, where the border is.

        Returns:
            The text, in Polars' default table style.
        """
        lines, rows = str(frame).split("\n"), set(breaks)
        if not rows: return "\n".join(lines)
        # The rule under the header; the separator is the same line in dashes, so its columns line up
        head = next(index for index, line in enumerate(lines) if line.startswith("╞"))
        separator = lines[head].translate(str.maketrans("╞═╪╡", "├╌┼┤"))
        body = [part for row, line in enumerate(lines[head + 1:-1]) for part in ((line, separator) if row in rows and row < frame.height - 1 else (line,))]
        return "\n".join([*lines[:head + 1], *body, lines[-1]])

    def __init__(self, *, legacy: bool = False, **kwargs) -> None:
        """
        Args:
            legacy: If True, returns Pandas DataFrames instead of Polars unless a call says otherwise.
            **kwargs: Forwarded to the next class in the MRO.
        """
        super().__init__(**kwargs)
        self._legacy_: bool = legacy

    @staticmethod
    def flatten(data: Any) -> list:
        """
        Reduces any accepted input to one flat list of rows or values.

        Args:
            data: A frame, a series, a record, a single value, or a collection of them nested to any depth.

        Returns:
            A frame's rows and a record as dictionaries, a series as its values, and a collection of rows (tuples, lists or
            sets) as it is. Any other collection is flattened recursively, which drops None and an empty record; a 0, an
            empty string and False are kept as values.
        """
        if isinstance(data, pd.DataFrame):
            return data.to_dict(orient="records")  # type: ignore
        if isinstance(data, pd.Series):
            return data.to_list()  # type: ignore
        if isinstance(data, pl.DataFrame):
            return data.to_dicts()  # type: ignore
        if isinstance(data, pl.Series):
            return data.to_list()  # type: ignore
        if isinstance(data, DataclassAPI):
            return [data.dict()]
        if not isinstance(data, (tuple, list, set)):
            return [] if data is None or (isinstance(data, dict) and not data) else [data]
        if all(isinstance(item, (list, tuple, set)) for item in data):
            return list(data)
        flat = []
        for item in data:
            flat.extend(DataframeAPI.flatten(item))
        return flat

    @staticmethod
    def parse(data: Any) -> tuple[Union[list[str], None], list[Any], bool]:
        """
        Splits caller data into columns and rows for an insert, update or upsert.

        Args:
            data: A frame, a record, a dictionary, a positional row, or a list of any of the last three.

        Returns:
            The column names, None for positional rows; the rows; and whether the input was a batch rather than one row.
            A batch takes its columns from its first row.
        """
        if isinstance(data, pl.DataFrame):
            if data.is_empty(): return [], [], True  # type: ignore
            return list(data.columns), data.to_dicts(), True  # type: ignore
        if isinstance(data, pd.DataFrame):
            if data.empty: return [], [], True  # type: ignore
            return list(data.columns), data.to_dict(orient="records"), True  # type: ignore
        if isinstance(data, DataclassAPI):
            data_dict = data.dict()
            return list(data_dict.keys()), [data_dict], False
        if isinstance(data, dict):
            return list(data.keys()), [data], False
        if isinstance(data, (list, tuple)):
            if not data: return [], [], True
            if isinstance(data[0], dict):
                return list(data[0].keys()), list(data), True
            if isinstance(data[0], DataclassAPI):
                dicts = [d.dict() for d in data]
                return list(dicts[0].keys()), dicts, True
            if isinstance(data[0], (list, tuple)):
                return None, list(data), True
            return None, [data], False
        return None, [[data]], False

    def legacy(self, legacy: Union[bool, Missing] = MISSING) -> bool:
        """Returns whether to produce Pandas: the call's choice, or the instance's when the call made none."""
        return self._legacy_ if legacy is MISSING else legacy

    def frame(self, data: Any, schema: Union[dict, Missing] = MISSING, legacy: Union[bool, Missing] = MISSING) -> Any:
        """
        Builds a frame from any input `flatten` accepts.

        Args:
            data: The rows.
            schema: Column name to polars type, None for a type to infer; every type is inferred when omitted.
            legacy: If True, returns a Pandas DataFrame; the instance's setting when omitted.

        Returns:
            The frame, its types exactly as declared or inferred: never narrowed, since a 32-bit float loses digits.
        """
        data = self.flatten(data)
        # Types are inferred from every row: a column empty in its first hundred would otherwise reject its later values
        df = pl.DataFrame(data=data, schema=None if schema is MISSING else schema, orient="row", strict=False, infer_schema_length=None)
        return df.to_pandas() if self.legacy(legacy) else df

    @staticmethod
    def serialize(df: pl.DataFrame) -> bytes:
        """Returns a Polars frame as Arrow IPC bytes, which keep its column types; `deserialize` reads them back."""
        buffer = io.BytesIO()
        df.write_ipc(buffer)
        return buffer.getvalue()

    def deserialize(self, data: bytes, legacy: Union[bool, Missing] = MISSING) -> Any:
        """
        Reads a frame back from `serialize`.

        Args:
            data: The Arrow IPC bytes.
            legacy: If True, returns a Pandas DataFrame; the instance's setting when omitted.

        Returns:
            The frame.
        """
        df = pl.read_ipc(io.BytesIO(data))
        return df.to_pandas() if self.legacy(legacy) else df