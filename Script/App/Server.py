"""Entry point: runs the web app headless under a waitress server, with the system tray icon as its control surface."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from waitress import create_server

from Library.Logging import LoggingAPI
from Library.Utility.Progress import Phase, ProgressAPI
from Library.Web.App import WebAppAPI
from Library.Web.Service.Tray import TrayAPI

def headless() -> None:
    """Serves the web app on a waitress server until the process is stopped.

    Runs as the tray's worker: reports the `Running` phase once the server is built and blocks in `server.run()`.
    """
    app = WebAppAPI.build()
    server = create_server(app.app.server, host=app._host_, port=app._port_, threads=8, ident=TrayAPI._NAME_)
    ProgressAPI.phase(Phase.Running)
    server.run()

def main() -> None:
    """Redirects the output to the tray's log file and hands `headless` to the tray, which owns the process lifecycle."""
    TrayAPI.redirect(TrayAPI._LOG_)
    TrayAPI.main(LoggingAPI(), headless)

if __name__ == "__main__":
    main()