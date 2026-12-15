"""Run artifacts: `ArtifactAPI` lists the files and folders a run produced and serves them to the browser from a route.

An artifact UID is `<Kind>:<run>/<path>`, where the path is relative to the run's folder, and a request can never leave that folder.
"""
import os
import re
import flask
import functools
from dataclasses import dataclass
from pathlib import Path
from typing_extensions import Self

from Library.Scheduler.Executor import ExecutorAPI
from Library.System.System import SystemAPI
from Library.Utility.Datetime import STAMP, string_to_datetime
from Library.Utility.Profiler import PROFILE

@dataclass(kw_only=True)
class ArtifactAPI:
    """
    Lists a run's produced files and serves them over one Flask route.

    Attributes:
        route: The URL prefix of the download route.
    """

    route: str = "/_artifact"

    _STAMP_ = re.compile(r"^(\d{4}-\d{2}-\d{2}[ _]\d{2}-\d{2}-\d{2})\s*(.*)$")

    @classmethod
    def _parse_(cls, name: str) -> tuple:
        """
        Splits an artifact name of the form `<YYYY-MM-DD HH-MM-SS> <label>` (a space or an underscore before the time) into its stamp and label.

        Args:
            name: The file stem or folder name.

        Returns:
            The stamp and the label; no stamp and the whole name when it carries none, and the whole name as the label when nothing follows the stamp.
        """
        match = cls._STAMP_.match(name)
        if not match: return None, name
        stamp = string_to_datetime(match.group(1).replace("_", " "), STAMP)
        return stamp, match.group(2).strip() or name

    @staticmethod
    def _kind_(path: Path, folder: bool) -> str:
        """
        Classifies an artifact for the grid.

        Args:
            path: The file or folder.
            folder: Whether the path is a folder.

        Returns:
            `Export` for a folder, `Result` for the run's result file, `Plot` for an HTML file, `Profile` for a profiler dump and `File` otherwise.
        """
        if folder: return "Export"
        if path.name == SystemAPI.RESULT: return "Result"
        if path.suffix == ".html": return "Plot"
        return "Profile" if path.suffix in (".prof", PROFILE) else "File"

    @staticmethod
    def _folder_(run: str) -> Path | None:
        """
        Resolves a run's folder, whichever tier (kept or temporary) holds it.

        Args:
            run: The run UID.

        Returns:
            The folder, or None when the UID is empty or the folder does not exist.
        """
        if not run: return None
        folder = ExecutorAPI.settle(run)
        return folder if folder.is_dir() else None

    def produced(self, run: str) -> list[dict]:
        """
        Lists what a run produced: the entries of its output folder when it has one, otherwise of the run folder itself; log files are left out.

        Args:
            run: The run UID.

        Returns:
            One row per entry, sorted by name, with `UID`, `Kind`, `Name`, `Stamp` (parsed from the name, or None) and `Path`.
        """
        folder = self._folder_(run)
        if folder is None: return []
        output = folder / SystemAPI.OUTPUT
        source, prefix = (output, f"{SystemAPI.OUTPUT}/") if output.is_dir() else (folder, "")
        rows = []
        for entry in sorted(os.scandir(source), key=lambda entry: os.path.normcase(entry.name)):
            path, directory = Path(entry.path), entry.is_dir()
            if not directory and path.suffix == ".log": continue
            kind = self._kind_(path, directory)
            stamp, label = self._parse_(path.name if directory else path.stem)
            rows.append({"UID": f"{kind}:{run}/{prefix}{entry.name}", "Kind": kind, "Name": label, "Stamp": stamp, "Path": path})
        return rows

    @staticmethod
    def _contained_(root: Path, candidate: Path) -> Path | None:
        """
        Resolves a path and accepts it only when it lies inside a root.

        Args:
            root: The resolved folder the path must stay in.
            candidate: The path to check.

        Returns:
            The resolved path, or None when it escapes the root (`..`, a link) or does not exist.
        """
        try: resolved = candidate.resolve()
        except OSError: return None
        if resolved != root and root not in resolved.parents: return None
        return resolved if resolved.exists() else None

    def locate(self, uid: str) -> Path | None:
        """
        Maps an artifact UID back to its file, refusing anything outside the run's folder.

        Args:
            uid: An artifact UID, `<Kind>:<run>/<path>`.

        Returns:
            The resolved path, or None when the UID is malformed, the run is unknown or the path escapes the run folder.
        """
        if not uid or ":" not in str(uid): return None
        kind, name = str(uid).split(":", 1)
        if "/" not in name: return None
        run, leaf = name.split("/", 1)
        folder = self._folder_(run)
        if folder is None: return None
        try: root = folder.resolve()
        except OSError: return None
        return self._contained_(root, root / leaf)

    def href(self, uid: str) -> str:
        """Returns the URL that serves an artifact UID."""
        return f"{self.route}/{uid}"

    def install(self, server) -> None:
        """
        Adds the download route to a Flask server.

        Args:
            server: The Flask server of the app.
        """
        def _view_(uid: str):
            """
            Serves one artifact.

            Args:
                uid: The artifact UID taken from the URL.

            Returns:
                The file, as HTML when it is an HTML file.

            Raises:
                NotFound: When the UID does not resolve to a file (HTTP 404).
            """
            path = self.locate(uid)
            if path is None or not path.is_file(): flask.abort(404)
            return flask.send_file(path, mimetype="text/html" if path.suffix == ".html" else None)
        server.add_url_rule(f"{self.route}/<path:uid>", endpoint=f"artifact_{id(self)}", view_func=_view_)

    @classmethod
    @functools.cache
    def shared(cls) -> Self:
        """Returns the process-wide instance, built once."""
        return cls()