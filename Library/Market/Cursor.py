"""`CursorAPI`: a table known in full of which only the rows revealed so far can be read.

An offline run knows every bar before it starts. The cursor hands its market the columns up to the current bar and nothing after it,
through the few frame methods the market and its series use, so a strategy reads the same as one that receives bar by bar.
"""
from __future__ import annotations

from collections.abc import Callable

from Library.Database.Dataframe import pl
from Library.Utility.Typing import MISSING, Missing

class CursorAPI:
    """The revealed rows of a table whose columns are built when first read.

    A revealed column is a view of the whole one, so a read costs the same on the first bar and on the last.
    """

    def __init__(self, build: Callable[[str], pl.Series], columns: list[str], size: int, count: int, lead: CursorAPI | Missing = MISSING) -> None:
        """Puts the cursor over a table.

        Args:
            build: Gives a whole column by its name; called once a column, when it is first read.
            columns: The names of the columns, in order.
            size: The rows of the table.
            count: The rows revealed at first; with a lead, how many more it reveals than its lead.
            lead: The cursor it moves with; `MISSING` for one that moves on its own.
        """
        self._build_ = build
        self._built_: dict = dict.fromkeys(columns)
        self._size_ = size
        self._count_ = count
        self._lead_ = lead

    @property
    def columns(self) -> list[str]:
        """The names of the columns."""
        return list(self._built_)

    @property
    def height(self) -> int:
        """The rows revealed so far."""
        return self._count_ if self._lead_ is MISSING else self._lead_.height + self._count_

    def is_empty(self) -> bool:
        """Tells whether no row is revealed yet."""
        return not self.height

    def rewound(self, count: int) -> CursorAPI:
        """Gives a cursor of its own over the same table, revealed only up to a row; a column either builds serves both.

        Args:
            count: The rows it reveals at first.

        Raises:
            IndexError: If this one has not revealed that many, since the rows after it are unknown.
        """
        if count > self.height: raise IndexError(f"Cursor Rewind: Refused · {count} Rows Asked · {self.height} Revealed")
        cursor = CursorAPI(self._build_, [], self._size_, count)
        cursor._built_ = self._built_
        return cursor

    def beside(self, frame: pl.DataFrame) -> CursorAPI:
        """Gives a cursor over another table that ends with this one and is revealed with it.

        Args:
            frame: The other table, whose last row belongs to this one's last row.
        """
        return CursorAPI(frame.get_column, frame.columns, frame.height, frame.height - self._size_, self)

    def advance(self, count: int = 1) -> None:
        """Reveals the next rows.

        Args:
            count: How many.

        Raises:
            IndexError: If the table has fewer left.
        """
        if self._count_ + count > self._size_: raise IndexError(f"Cursor Advance: Refused · No Row After {self._size_}")
        self._count_ += count

    def get_column(self, name: str) -> pl.Series:
        """Gives the revealed part of a column.

        Args:
            name: The column.

        Raises:
            ColumnNotFoundError: If the table has no such column.
        """
        if name not in self._built_: raise pl.exceptions.ColumnNotFoundError(name)
        if self._built_[name] is None: self._built_[name] = self._build_(name).rechunk()
        return self._built_[name].head(self.height)

    def select(self, names: list[str]) -> pl.DataFrame:
        """Gives the revealed part of some columns as a frame.

        Args:
            names: The columns.
        """
        return pl.DataFrame([self.get_column(name) for name in names])