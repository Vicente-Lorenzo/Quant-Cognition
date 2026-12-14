"""Command-line base: `CommandAPI`, the parse-run-report skeleton every module CLI subclasses.

A subclass declares its arguments in `arguments` and does its work in `run`; `main` sets up the streams, reports the
run phases and turns an expected refusal into a one-line message and exit code 1. `detail` and `table` print results.
"""
import sys
from argparse import ArgumentParser, Namespace
from typing import Union

from Library.Utility.Progress import Phase, ProgressAPI
from Library.Utility.Typing import MISSING, Missing

class CommandAPI:
    """The base of a module CLI: parses arguments, runs, and maps refusals to exit code 1.

    Subclasses override `arguments` (optional) and `run` (required).
    """

    def __init__(self, *, name: str, refusals: tuple[type[Exception], ...] = (ValueError, PermissionError, LookupError)) -> None:
        """Names the command and the exceptions it reports as refusals rather than crashes.

        Args:
            name: The program name shown in usage and help.
            refusals: Exceptions that mean the request was rejected; `main` prints them and returns 1, any other propagates.
        """
        self._name_ = name
        self._refusals_ = refusals

    @staticmethod
    def detail(row: Union[dict, None]) -> None:
        """Prints one record as `key: value` lines, skipping empty fields, or `(not found)` for `None`."""
        if row is None:
            print("(not found)")
            return
        for key, value in row.items():
            if value is not None: print(f"{key}: {value}")

    @staticmethod
    def table(rows: list[dict], columns: Union[list, Missing] = MISSING) -> None:
        """Prints records as a left-aligned text table under a header, or `(none)` when there are no rows.

        Args:
            rows: The records.
            columns: The columns shown, in order; the first row's keys by default. `None` cells print empty.
        """
        if not rows:
            print("(none)")
            return
        columns = list(rows[0]) if columns is MISSING else columns
        # Cells are rendered once, so the widths and the printed text agree
        cells = [{column: "" if row.get(column) is None else str(row.get(column)) for column in columns} for row in rows]
        widths = {column: max(len(column), *(len(cell[column]) for cell in cells)) for column in columns}
        print("  ".join(column.ljust(widths[column]) for column in columns))
        for cell in cells: print("  ".join(cell[column].ljust(widths[column]) for column in columns))

    def arguments(self, parser: ArgumentParser) -> None:
        """Declares the command's arguments on the parser; a command without arguments keeps this default."""
        return None

    def parse(self, argv: Union[list, None] = None) -> Namespace:
        """Builds the parser, lets `arguments` fill it and parses.

        Args:
            argv: The arguments; `None` reads `sys.argv`, as `argparse` does.

        Returns:
            The parsed arguments.
        """
        parser = ArgumentParser(prog=self._name_)
        self.arguments(parser)
        return parser.parse_args(argv)

    def run(self, args: Namespace) -> int:
        """Does the command's work; every subclass implements it.

        Args:
            args: The parsed arguments.

        Returns:
            The exit code; `None` counts as 0.

        Raises:
            NotImplementedError: The subclass did not implement it.
        """
        raise NotImplementedError

    def main(self, argv: Union[list, None] = None) -> int:
        """Runs the command end to end: streams, parse, run, refusal handling and phase reports.

        Args:
            argv: The arguments; `None` reads `sys.argv`.

        Returns:
            The exit code: `run`'s result (0 when it returns nothing), or 1 for a refusal.
        """
        # The log separators (`·`, `→`) crash a cp1252 console; replacing unencodable characters keeps output alive
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8", errors="replace")
        args = self.parse(argv)
        ProgressAPI.phase(Phase.Running)
        # A refusal is an expected outcome, reported in one line; Terminating is reported whatever happens
        try: return self.run(args) or 0
        except self._refusals_ as error:
            print(f"Rejected · {error}")
            return 1
        finally:
            ProgressAPI.phase(Phase.Terminating)