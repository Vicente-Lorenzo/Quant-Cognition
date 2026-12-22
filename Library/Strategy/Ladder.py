"""The override ladder: resolves a strategy's parameters from its defaults and the sparse override files on disk.

An override file lives at one rung (global, Provider, Category, Ticker, Timeframe), so a narrower rung refines a broader one.

Main class: `LadderAPI`.
"""
from copy import deepcopy
from pathlib import Path
from typing import Union

from Library.Logging import LoggingAPI
from Library.Strategy.Strategy import StrategyAPI
from Library.Utility.IO import read_yaml, write_yaml
from Library.Strategy.Syntax import SweepAPI, SyntaxAPI
from Library.Utility.Parameter import Parameter
from Library.Utility.Path import inspect_persistent

class LadderAPI:
    """
    Resolves, pins and promotes the parameter sections of a strategy across the override ladder.

    `Folder` is the persistent folder holding the override files, `RUNGS` the ladder from broadest to narrowest scope,
    and `_ORIGIN_` the provenance label of an unmodified default.
    """

    Folder: str = "Overrides"
    RUNGS: tuple = ("Provider", "Category", "Ticker", "Timeframe")
    _ORIGIN_: str = "Defaults"

    def __init__(self, root: Union[str, Path, None] = None) -> None:
        """
        Opens the ladder on an override folder.

        Args:
            root: The folder holding the override files; the persistent `Folder` when omitted.
        """
        self._root_: Path = Path(root) if root else inspect_persistent(self.Folder)
        self._log_ = LoggingAPI("Parameter Management")

    @property
    def root(self) -> Path:
        """Returns the folder holding the override files."""
        return self._root_

    @staticmethod
    def merge(base: Union[dict, None], override: Union[dict, None]) -> dict:
        """
        Merges an override into a base, section by section, without mutating either.

        Two dictionaries merge recursively only when both are numbered or both are not; any other override value replaces the base value outright.

        Args:
            base: The parameters beneath; may be None.
            override: The parameters on top; may be None.

        Returns:
            A new dictionary with the override applied over a deep copy of the base.
        """
        merged = deepcopy(base) if base else {}
        for key, value in (override or {}).items():
            current = merged.get(key)
            blended = isinstance(value, dict) and isinstance(current, dict) and SyntaxAPI.numbered(value) == SyntaxAPI.numbered(current)
            merged[key] = LadderAPI.merge(current, value) if blended else deepcopy(value)
        return merged

    @classmethod
    def arrange(cls, merged: dict, template: Union[dict, None]) -> dict:
        """
        Orders a merged tree after a template, keeping the template's keys first and any extra keys last.

        Args:
            merged: The merged parameter tree.
            template: The tree whose key order wins; a non-dictionary leaves the merged value untouched.

        Returns:
            The merged tree with its keys reordered at every dictionary depth.
        """
        if not isinstance(merged, dict) or not isinstance(template, dict): return merged
        keys = [key for key in template if key in merged] + [key for key in merged if key not in template]
        return {key: cls.arrange(merged[key], template.get(key)) for key in keys}

    @staticmethod
    def scopes(*rungs: str) -> tuple:
        """
        Lists the scopes a rung path covers, from the global scope down to the full path.

        Args:
            *rungs: The rung values from broadest to narrowest, for example a provider then a category.

        Returns:
            One tuple per prefix of the rungs, starting with the empty tuple.
        """
        return tuple(tuple(rungs[:depth]) for depth in range(len(rungs) + 1))

    def _load_(self, path: Path) -> dict:
        """
        Reads an override file.

        Args:
            path: The YAML file to read.

        Returns:
            The file's content, or an empty dictionary when it does not exist or cannot be read (a failed read is logged).
        """
        if not path.is_file(): return {}
        try: return read_yaml(path, safe=False, sets=SweepAPI)
        except Exception as error:
            self._log_.warning(lambda path=path, error=error: f"Override Load: Failed · {path} · {error}")
            return {}

    def override(self, kind: str, *rungs: str) -> Path:
        """
        Returns the path of an override file.

        Args:
            kind: The run kind, which names the file.
            *rungs: The rung values naming the folder; none for the global scope.

        Returns:
            The `<kind>.yml` path under the rung folders.
        """
        return self._root_.joinpath(*rungs, f"{kind}.yml")

    def sparse(self, strategy: type[StrategyAPI], kind: str, *rungs: str) -> dict:
        """
        Reads the sparse override a strategy has at one scope.

        Args:
            strategy: The strategy class whose section is read.
            kind: The run kind.
            *rungs: The rung values of the scope.

        Returns:
            A copy of the strategy's section in that file, or an empty dictionary.
        """
        return deepcopy(self._load_(self.override(kind, *rungs)).get(strategy.key()) or {})

    def resolve(self, strategy: type[StrategyAPI], kind: str, *rungs: str) -> tuple[dict, list]:
        """
        Resolves a strategy's parameters by layering every matching override over its defaults.

        Scopes apply from the broadest to the narrowest, and within a scope the kinds of the lineage apply base first.

        Args:
            strategy: The strategy class to resolve.
            kind: The run kind.
            *rungs: The rung values selecting the scopes.

        Returns:
            The merged parameter sections and the trail of sources that contributed (the default origin first).
        """
        merged, trail = strategy.defaults(kind), [self._ORIGIN_]
        for scope in self.scopes(*rungs):
            for ancestor in strategy.lineage(kind):
                path = self.override(ancestor, *scope)
                section = self._load_(path).get(strategy.key())
                if section is None: continue
                merged = self.merge(merged, section)
                trail.append(str(path))
        return merged, trail

    def parameterize(self, strategy: type[StrategyAPI], kind: str, *rungs: str) -> tuple[Parameter, list]:
        """
        Resolves a strategy's parameters and wraps them as a `Parameter` tree tied to the scope's override file.

        Args:
            strategy: The strategy class to resolve.
            kind: The run kind.
            *rungs: The rung values selecting the scopes.

        Returns:
            The parameter tree and the trail of sources that contributed.
        """
        sections, trail = self.resolve(strategy, kind, *rungs)
        return Parameter(sections, self.override(kind, *rungs)), trail

    def pin(self, strategy: type[StrategyAPI], kind: str, source: Union[str, Path], target: Union[str, Path]) -> tuple[Parameter, list]:
        """
        Builds the parameters of a run from a pinned file laid over the strategy's defaults.

        Args:
            strategy: The strategy class whose defaults are the base.
            kind: The run kind.
            source: The pinned YAML file, with its sections at the top level.
            target: The file the returned tree saves to.

        Returns:
            The parameter tree (keys ordered after the pinned file) and the trail of sources.

        Raises:
            ValueError: The pinned file holds a section the strategy does not define, other than the hard limits of the run (`LimitManagement`).
        """
        source, pinned, defaults = Path(source), read_yaml(Path(source), safe=False, sets=SweepAPI) or {}, strategy.defaults(kind)
        unknown = [str(section) for section in pinned if section not in defaults and section != "LimitManagement"]
        if unknown: raise ValueError(f"Parameters Pin: Failed · Unknown sections {' · '.join(unknown)} in {source.name} · A pinned file keeps its sections at the top level")
        return Parameter(self.arrange(self.merge(defaults, pinned), pinned), Path(target)), [self._ORIGIN_, str(source)]

    def sources(self, strategy: type[StrategyAPI], kind: str, *rungs: str) -> dict:
        """
        Finds which scope and kind set each parameter, the narrowest scope winning.

        Args:
            strategy: The strategy class.
            kind: The run kind.
            *rungs: The rung values selecting the scopes.

        Returns:
            A map from `(section, name)` to `(scope, kind)`; a section that is not a dictionary maps under `(section, None)`.
        """
        found = {}
        for scope in self.scopes(*rungs):
            for ancestor in strategy.lineage(kind):
                sections = self._load_(self.override(ancestor, *scope)).get(strategy.key()) or {}
                for section, body in sections.items():
                    if not isinstance(body, dict):
                        found[(section, None)] = (scope, ancestor)
                        continue
                    for name in body: found[(section, name)] = (scope, ancestor)
        return found

    def promote(self, strategy: type[StrategyAPI], kind: str, sections: dict, *rungs: str, origin: Union[str, None] = None) -> Path:
        """
        Saves a strategy's sections as the override of one scope.

        Args:
            strategy: The strategy class the sections belong to.
            kind: The run kind, which names the file.
            sections: The parameter sections to store.
            *rungs: The rung values of the scope.
            origin: The provenance label to record; none is recorded when omitted.

        Returns:
            The path written.
        """
        path = self.override(kind, *rungs)
        document = self._load_(path)
        document[strategy.key()] = sections
        if origin: document.setdefault("Provenance", {})[strategy.key()] = origin
        write_yaml(path, document, safe=False, sets=SweepAPI)
        self._log_.info(lambda: f"Override Promote: Saved · {strategy.key()} · {kind} · {path}")
        return path

    def provenance(self, strategy: type[StrategyAPI], kind: str, *rungs: str) -> str:
        """
        Describes where a strategy's parameters at a scope come from.

        Args:
            strategy: The strategy class.
            kind: The run kind.
            *rungs: The rung values selecting the scopes.

        Returns:
            The recorded provenance of the narrowest override found, else a description of that override, else the default origin.
        """
        for scope in reversed(self.scopes(*rungs)):
            for ancestor in reversed(strategy.lineage(kind)):
                document = self._load_(self.override(ancestor, *scope))
                if strategy.key() not in document: continue
                origin = (document.get("Provenance") or {}).get(strategy.key())
                where = Path(*scope).as_posix() if scope else "Global"
                return origin or f"Override · {where}" + ("" if ancestor == kind else f" · via {ancestor}")
        return self._ORIGIN_

__all__ = ["LadderAPI"]