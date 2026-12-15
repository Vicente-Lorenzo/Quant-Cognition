import sys
import threading
import subprocess
from pathlib import Path
from typing import Union

from Library.Logging import LoggingAPI
from Library.Logging.File import FileAPI
from Library.Utility.Path import traceback_root
from Library.Utility.Runtime import windowless
from Library.Utility.Tray import TrayAPI as BaseTrayAPI
from Library.Utility.Typing import MISSING, Missing
from Library.Scheduler.Scheduler import SchedulerAPI

class TrayAPI(BaseTrayAPI):

    _NAME_ = "Scheduler"
    _LOG_ = FileAPI.folder() / "Scheduler.log"

    def __init__(self, *, database: str, script: Union[Path, Missing] = MISSING) -> None:
        """
        Builds the tray for the scheduler of one database.

        Args:
            database: The database the scheduler started from this tray reads and writes.
            script: The boot script Restart runs on the base interpreter; without one, Restart ends the tray like Quit.
        """
        self._database_ = database
        self._script_ = script
        self._scheduler_ = None
        super().__init__(LoggingAPI())

    def _draw_(self, draw) -> None:
        draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(45, 51, 59, 255))
        draw.ellipse((14, 14, 50, 50), outline=(255, 255, 255, 255), width=5)
        draw.line((32, 32, 32, 21), fill=(255, 255, 255, 255), width=4)
        draw.line((32, 32, 40, 37), fill=(13, 110, 253, 255), width=4)

    def _start_(self) -> None:
        self._scheduler_ = SchedulerAPI(database=self._database_)
        self._thread_ = threading.Thread(target=self._scheduler_.start, name="Scheduler", daemon=True)
        self._thread_.start()

    def _stop_(self) -> None:
        self._scheduler_.stop()

    def _relaunch_(self) -> None:
        if self._script_ is MISSING: return
        subprocess.Popen(self.launcher(self._script_), cwd=str(traceback_root()), **windowless())

    @staticmethod
    def launcher(script: Path) -> list:
        interpreter = Path(sys.executable).resolve()
        base = next((folder for folder in interpreter.parents if (folder / "condabin").is_dir()), interpreter.parent)
        return [str(base / interpreter.name), str(script)]