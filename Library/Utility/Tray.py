"""The system-tray application base: `TrayAPI`, an icon whose menu launches, restarts, shuts down and quits one service.

A subclass names the service, draws its icon and implements the `_start_`/`_stop_` hooks; `main` runs the tray, or the
service headless where no tray can be shown.
"""
import os
import sys
import subprocess
from pathlib import Path
from typing import Callable, Union

from Library.Utility.IO import mkdir
from Library.Utility.Runtime import tail_terminal
from Library.Utility.Typing import MISSING

class TrayAPI:
    """The base of a tray application around one long-running service.

    Subclasses set `_NAME_` and `_LOG_`, override `_draw_`, `_start_` and `_stop_`, and may override `_items_` (extra
    menu entries) and `_relaunch_` (how Restart starts the replacement process). Menu callbacks take the `icon` and
    `item` pystray passes; both are optional, so the same methods can be called directly.
    """

    # The icon's name and tooltip; a subclass seam
    _NAME_: str = "Tray"
    # The log file "Open in Terminal" follows; a subclass seam
    _LOG_: Union[Path, None] = None

    def __init__(self, log=MISSING) -> None:
        """Builds the icon and its menu without showing them; `run` does.

        Args:
            log: The logger; omitted, `main` binds its own.

        Raises:
            Exception: Whatever pystray raises where no tray is available (no display); `main` then runs headless.
        """
        # Imported here because the import itself fails on a host without a display
        import pystray
        self._log_ = log
        self._verbose_ = True
        self._running_ = False
        # The service's thread, for subclasses that run it on one
        self._thread_ = None
        # `checked` and `enabled` are callables, so every menu update reads the current state
        self._icon_ = pystray.Icon(self._NAME_, self._image_(), self._NAME_, menu=pystray.Menu(
            *self._items_(pystray.MenuItem),
            pystray.MenuItem("Verbose Logging", self._toggle_, checked=lambda item: self._verbose_),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Launch", self._launch_, enabled=lambda item: not self._running_),
            pystray.MenuItem("Restart", self._restart_, enabled=lambda item: self._running_),
            pystray.MenuItem("Shutdown", self._shutdown_, enabled=lambda item: self._running_),
            pystray.MenuItem("Quit", self._quit_)))

    def _items_(self, item: Callable) -> tuple:
        """Returns the menu entries above the shared ones; a subclass seam.

        Args:
            item: The `pystray.MenuItem` class, passed in so a subclass never imports pystray.

        Returns:
            The entries; the one marked `default` also answers a click on the icon.
        """
        return (item("Open in Terminal", self._terminal_, default=True),)

    def _draw_(self, draw) -> None:
        """Draws the icon on a transparent 64x64 canvas; a subclass seam, blank by default.

        Args:
            draw: The `PIL.ImageDraw` surface.
        """
        pass

    def _start_(self) -> None:
        """Starts the service without blocking; a subclass seam."""
        pass

    def _stop_(self) -> None:
        """Stops the service; a subclass seam."""
        pass

    def _relaunch_(self) -> None:
        """Starts the process that replaces this one on Restart; a subclass seam.

        By default the same program again: this interpreter with the original arguments (`-m` included), in the same
        working folder.
        """
        subprocess.Popen([sys.executable, *sys.orig_argv[1:]], cwd=os.getcwd())

    def _image_(self):
        """Returns the icon image, drawn by `_draw_`."""
        from PIL import Image, ImageDraw
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        self._draw_(ImageDraw.Draw(image))
        return image

    def _update_(self) -> None:
        """Refreshes the menu's checked and enabled states; a failure is ignored, since the service matters more than its menu."""
        try: self._icon_.update_menu()
        except Exception: pass

    def _terminal_(self, icon=MISSING, item=MISSING) -> None:
        """Opens a terminal that follows the log file."""
        tail_terminal(self._LOG_)

    def _toggle_(self, icon=MISSING, item=MISSING) -> None:
        """Switches the console sink between Debug and Info; the file sink keeps its level."""
        from Library.Logging import VerboseLevel
        self._verbose_ = not self._verbose_
        self._log_.console.set_level(VerboseLevel.Debug if self._verbose_ else VerboseLevel.Info)

    def _launch_(self, icon=MISSING, item=MISSING) -> None:
        """Starts the service and marks it running."""
        self._start_()
        self._running_ = True
        self._update_()

    def _shutdown_(self, icon=MISSING, item=MISSING) -> None:
        """Stops the service and keeps the tray open, ready to launch again."""
        self._stop_()
        self._running_ = False
        self._update_()

    def _restart_(self, icon=MISSING, item=MISSING) -> None:
        """Stops the service, starts the replacement process through `_relaunch_` and closes this tray.

        A new process, not a new service in this one, so a restart also loads changed code.
        """
        self._shutdown_()
        self._relaunch_()
        self._icon_.stop()

    def _quit_(self, icon, item) -> None:
        """Stops the service when it runs, then closes the tray, which ends `run`."""
        if self._running_: self._shutdown_()
        icon.stop()

    def run(self) -> None:
        """Launches the service and shows the tray; blocks until Quit or Restart."""
        self._launch_()
        self._icon_.run()

    @staticmethod
    def redirect(path: Path) -> None:
        """Sends standard output and error to a file, replacing it, for an interpreter without a console (`pythonw`).

        Args:
            path: The file; its folder is created.

        Raises:
            OSError: The folder or the file cannot be written.
        """
        mkdir(path.parent, safe=False)
        # Line buffered, so a terminal following the file sees each line at once; the byte-order mark tells Windows readers it is UTF-8
        handle = path.open("w", buffering=1, encoding="utf-8-sig")
        sys.stdout = handle
        sys.stderr = handle

    @classmethod
    def main(cls, log, headless: Callable, **kwargs) -> None:
        """Runs the tray with every log sink at Debug, or the headless fallback when the tray cannot start (no display).

        Args:
            log: The caller's logger, bound to the tray unless the subclass bound its own.
            headless: Called instead of the tray when building it fails.
            **kwargs: The subclass's constructor arguments (a database name, for one), forwarded as `cls(**kwargs)`.
        """
        from Library.Logging import VerboseLevel
        log.console.set_level(VerboseLevel.Debug)
        log.file.set_level(VerboseLevel.Debug)
        # Only construction is guarded: a failure once the tray runs is a real error and propagates
        try:
            tray = cls(**kwargs)
        except Exception as error:
            log.error(lambda error=error: f"Tray Start: Failed · Due to {error} · Running Headless")
            headless()
            return
        if tray._log_ is MISSING: tray._log_ = log
        tray.run()