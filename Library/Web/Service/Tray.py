"""The Quant Cognition system tray: `TrayAPI`, which serves the web app with waitress from the tray and offers browser, terminal and debug-mode entries."""
import threading
from typing import Callable

import psutil
from waitress import create_server

from Library.Logging import LoggingAPI
from Library.Logging.File import FileAPI
from Library.Utility.Typing import MISSING
from Library.Utility.Progress import Phase, ProgressAPI
from Library.Utility.Runtime import open_browser
from Library.Utility.Tray import TrayAPI as BaseTrayAPI
from Library.Web.App import WebAppAPI

class TrayAPI(BaseTrayAPI):
    """
    The tray that serves the web app: Launch, Shutdown, Restart and Quit come from the base, with Open in Browser, Open in Terminal and Debug Mode added.

    Its output goes to `Web.log`; the server runs in a daemon thread.
    """

    _URL_ = "https://quantcognition.com"
    _NAME_ = "Quant Cognition"
    _LOG_ = FileAPI.folder() / "Web.log"

    def __init__(self) -> None:
        """Builds the tray around a fresh logger, in production mode."""
        self._debug_ = False
        self._server_ = None
        super().__init__(LoggingAPI())

    def _items_(self, item: Callable) -> tuple:
        """
        Returns the menu entries above the shared ones.

        Args:
            item: The menu entry factory.

        Returns:
            Open in Browser (the default), Open in Terminal and the Debug Mode toggle.
        """
        return (
            item("Open in Browser", self._browser_, default=True),
            item("Open in Terminal", self._terminal_),
            item("Debug Mode", self._mode_, checked=lambda entry: self._debug_)
        )

    def _draw_(self, draw) -> None:
        """
        Draws the icon: a blue rounded square with a white rising line.

        Args:
            draw: The Pillow drawing context of the 64x64 canvas.
        """
        draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(13, 110, 253, 255))
        draw.line((15, 45, 27, 29, 37, 37, 50, 17), fill=(255, 255, 255, 255), width=5, joint="curve")

    def _browser_(self, icon=MISSING, item=MISSING) -> None:
        """
        Opens the public site, never localhost.

        Args:
            icon: The tray icon, unused.
            item: The menu entry, unused.
        """
        open_browser(self._URL_)

    def _mode_(self, icon=MISSING, item=MISSING) -> None:
        """
        Toggles Debug Mode and applies it by relaunching the server when it runs.

        Args:
            icon: The tray icon, unused.
            item: The menu entry, unused.
        """
        self._debug_ = not self._debug_
        if self._running_:
            self._shutdown_()
            self._launch_()
        self._update_()

    def _relaunch_(self) -> None:
        """
        Starts the replacement process on Restart, unless a Scheduler run owns this one.

        The Scheduler starts a stopped service again by itself, and a second server would fight it over the port.
        """
        try: owned = any("Library.Scheduler.Runner" in parent.cmdline() for parent in psutil.Process().parents())
        except psutil.Error: owned = False
        if not owned: super()._relaunch_()

    def _start_(self) -> None:
        """Builds the app and serves it with waitress (8 threads) in a daemon thread, with Dash's dev tools on in Debug Mode."""
        app = WebAppAPI.build()
        if self._debug_: app.app.enable_dev_tools(debug=True)
        self._server_ = create_server(app.app.server, host=app._host_, port=app._port_, threads=8, ident=self._NAME_)
        self._thread_ = threading.Thread(target=self._server_.run, name="Server", daemon=True)
        self._thread_.start()
        ProgressAPI.phase(Phase.Running)
        self._log_.info(lambda app=app: f"Server Launch: Running ({app._host_}:{app._port_}) · {'Debug' if self._debug_ else 'Production'} Mode")

    def _stop_(self) -> None:
        """Closes the server; a failure to close is ignored, since the process is going away or relaunching."""
        ProgressAPI.phase(Phase.Terminating)
        try: self._server_.close()
        except Exception: pass
        self._log_.info(lambda: "Server Shutdown: Halted")