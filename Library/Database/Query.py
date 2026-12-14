"""SQL text with placeholders: `QueryAPI`, compiled to one driver's parameter style and bound to values.

Three placeholders, so a statement is written once for every dialect: `::name::` is replaced in the text itself, for
identifiers and SQL fragments; `:name:` and `:?:` become driver parameters, by name and by position.
"""
from __future__ import annotations

import re
from typing import Union, Callable

from Library.Utility.File import FileAPI

class QueryAPI(FileAPI):
    """
    A SQL statement, given as text or read from a file.

    `::name::` is pasted into the SQL as it is, so only trusted identifiers and fragments go through it, never user input:
    values belong in `:name:` or `:?:`. A chained Postgres cast, `a::text::varchar`, reads as an `::name::` placeholder;
    write it as `CAST(... AS ...)`.
    """

    # The marks around each kind of placeholder
    Interpolation: str = "::"
    Named: str = ":"
    Positional: str = ":?:"

    _INTERPOLATION_PARAMETER_TOKEN_ = re.compile(r"::([A-Za-z_]\w*)::")
    _NAMED_PARAMETER_TOKEN_ = re.compile(r":([A-Za-z_]\w*):")
    _POSITIONAL_PARAMETER_TOKEN_ = re.compile(r":\?:")
    # Both parameter kinds in one pattern, so they are numbered in the order they appear
    _PARAMETER_TOKEN_ = re.compile(rf"{_POSITIONAL_PARAMETER_TOKEN_.pattern}|{_NAMED_PARAMETER_TOKEN_.pattern}")

    @classmethod
    def named(cls, name: str) -> str:
        """
        Renders the named placeholder for a parameter.

        Args:
            name: The parameter name.

        Returns:
            The placeholder, as in :name:.
        """
        return f"{cls.Named}{name}{cls.Named}"

    def compile(self, token: Callable[[int], str], **kwargs) -> tuple[str, list[Union[int, str]]]:
        """
        Compiles the SQL query by replacing placeholders with appropriate tokens.

        Args:
            token: A callable that returns a parameter token based on index, counted from 1.
            **kwargs: Values of the `::name::` placeholders; others are ignored.

        Returns:
            The compiled query string, and its configuration: for each token in order, a parameter name or the index of a
            positional argument, as `bind` takes it.

        Raises:
            KeyError: If a `::name::` placeholder has no value.
        """
        query = str(self)
        interpolation = set(self._INTERPOLATION_PARAMETER_TOKEN_.findall(query))
        if interpolation:
            missing = interpolation.difference(kwargs.keys())
            if missing:
                k = next(iter(missing))
                raise KeyError(f"Missing interpolation parameter '{k}' for ::{k}:: placeholder")
            # Substitute the tokens alone: a str.format pass would also read the SQL's own braces (an array literal '{a,b}').
            query = self._INTERPOLATION_PARAMETER_TOKEN_.sub(lambda match: str(kwargs[match.group(1)]), query)
        # One pass over the text: each placeholder gives a token in the SQL and an entry in the configuration
        configuration: list[Union[int, str]] = []
        parameters_index: int = 0
        positional_index: int = 0
        query_parts: list[str] = []
        query_cursor: int = 0
        for match in self._PARAMETER_TOKEN_.finditer(query):
            query_parts.append(query[query_cursor:match.start()])
            parameters_index += 1
            query_parts.append(token(parameters_index))
            name = match.group(1)
            if name is not None:
                configuration.append(name)
            else:
                configuration.append(positional_index)
                positional_index += 1
            query_cursor = match.end()
        query_parts.append(query[query_cursor:])
        query = "".join(query_parts)
        return query, configuration

    @staticmethod
    def bind(configuration: list[Union[int, str]], *args, **kwargs) -> tuple:
        """
        Binds positional and named arguments to the query configuration.

        Args:
            configuration: A list of parameter specifications from compile.
            *args: Positional arguments to bind.
            **kwargs: Named arguments to bind; unused ones are ignored.

        Returns:
            A tuple of parameters ready for database execution.

        Raises:
            ValueError: If there are fewer positional arguments than placeholders.
            KeyError: If a named placeholder has no argument.
        """
        args = args or ()
        kwargs = kwargs or {}
        parameters = []
        for spec in configuration:
            match spec:
                case int() as i:
                    if i >= len(args):
                        raise ValueError("Not enough positional parameters for :?: placeholders")
                    parameters.append(args[i])
                case str() as k:
                    if k not in kwargs:
                        raise KeyError(f"Missing named parameter '{k}' for :{k}: placeholder")
                    parameters.append(kwargs[k])
        return tuple(parameters)

    def __add__(self, other: Union[str, QueryAPI]) -> QueryAPI:
        """
        Joins two statements into one query, with exactly one semicolon between them.

        Args:
            other: The statement to append.

        Returns:
            A new query.
        """
        left = str(self).rstrip().rstrip(";").rstrip()
        right = str(other).lstrip().lstrip(";").lstrip()
        return QueryAPI(f"{left}; {right}")

    def __iadd__(self, other: Union[str, QueryAPI]) -> QueryAPI:
        """Appends a statement; see `__add__`."""
        return self.__add__(other)

    def __call__(self, token: Callable[[int], str], *args, **kwargs) -> tuple[str, list[Union[int, str]], tuple | None]:
        """
        Compiles and binds the query in one step.

        Args:
            token: A callable that returns a parameter token based on index, counted from 1.
            *args: Positional arguments to bind.
            **kwargs: Named arguments to bind, and values of the `::name::` placeholders.

        Returns:
            The compiled query string, its configuration, and its parameters, None when it takes none.
        """
        query, configuration = self.compile(token, **kwargs)
        parameters = self.bind(configuration, *args, **kwargs) if configuration else None
        return query, configuration, parameters