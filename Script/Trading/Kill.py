import sys
import time
from pathlib import Path
from argparse import ArgumentParser, Namespace
from typing import Union

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Logging import LoggingAPI, VerboseLevel
from Library.Notification import NotificationAPI, Severity
from Library.Recovery import BrokerAPI
from Library.Scheduler.Manager import ManagerAPI
from Library.Scheduler.Run import RunAPI
from Library.System.Deployment import DeploymentAPI
from Library.Utility.Command import CommandAPI
from Script.Trading.Deployment import DeploymentServiceAPI

class KillCommandAPI(CommandAPI):

    def __init__(self, *, wait: float = 60.0) -> None:
        super().__init__(name="Kill")
        self._wait_ = wait
        self._log_ = LoggingAPI()

    def arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--deployment", default=None, help="The deployment's task · every deployment when left out")
        parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
        parser.add_argument("--run", default=None)
        parser.add_argument("--user", default=None)

    def _deployments_(self, manager: ManagerAPI, uid: Union[str, None]) -> list[tuple[dict, Namespace]]:
        tasks = [manager.task(uid)] if uid else [task for task in manager.tasks(workflow="Trading") if task["Path"] == DeploymentServiceAPI.path()]
        if uid and tasks[0] is None: raise LookupError(f"Kill Switch: Failed · No task {uid}")
        found = []
        for task in tasks:
            try: found.append((task, DeploymentAPI.parse(task["Arguments"])))
            except (Exception, SystemExit) as error: self._log_.error(lambda task=task, error=error: f"Kill Switch: Skipped ({task['UID']}) · Unreadable Arguments · {error}")
        return found

    @staticmethod
    def _pid_(manager: ManagerAPI, uid: str) -> Union[int, None]:
        runs = manager.runs(task=uid, limit=1)
        return runs[0]["PID"] if runs and runs[0]["Status"] in RunAPI.Live else None

    @staticmethod
    def _flatten_(broker: BrokerAPI, task: dict, settings: Namespace) -> tuple[int, int]:
        with broker.client(settings.account) as client:
            positions = [row["PositionID"] for row in client.book.positions(legacy=False).to_dicts() if row["Label"] == task["UID"]]
            orders = [row["OrderID"] for row in client.book.orders(legacy=False).to_dicts() if row["Label"] == task["UID"]]
            if positions: client.execution.close_position(positions, legacy=False)
            if orders: client.execution.close_order(orders, legacy=False)
        return len(positions), len(orders)

    def _close_(self, broker: BrokerAPI, task: dict, settings: Namespace) -> Union[tuple[int, int], None]:
        """Closes one deployment's positions and orders; None when its broker failed, so the others are still closed."""
        try: return self._flatten_(broker, task, settings)
        except Exception as error:
            self._log_.error(lambda error=error: f"Kill Switch: Failed ({task['Name']}) · {error}")
            return None

    def _settle_(self, pids: list[int]) -> None:
        deadline = time.monotonic() + self._wait_
        while time.monotonic() < deadline and any(psutil.pid_exists(pid) for pid in pids): time.sleep(1.0)

    def run(self, args: Namespace) -> int:
        manager, broker, notification = ManagerAPI(database=args.database), BrokerAPI(database=args.database), NotificationAPI(database=args.database)
        deployments = self._deployments_(manager, args.deployment)
        pids = [pid for task, _ in deployments if (pid := self._pid_(manager, task["UID"])) is not None]
        for task, _ in deployments: manager.halt(task["UID"], "Killed", by=args.user)
        closed = {task["UID"]: self._close_(broker, task, settings) or (0, 0) for task, settings in deployments}
        self._settle_(pids)
        failed = 0
        for task, settings in deployments:
            remaining = self._close_(broker, task, settings)
            if remaining is None:
                failed += 1
                notification.notify("Operations", Severity.Critical, f"{task['Name']} · Kill Failed · Halted but its positions may still be open · close them at the broker", source=task["UID"])
                continue
            positions, orders = remaining[0] + closed[task["UID"]][0], remaining[1] + closed[task["UID"]][1]
            notification.notify("Operations", Severity.Critical, f"{task['Name']} · Killed · {positions} positions closed · {orders} orders cancelled", source=task["UID"])
            self._log_.warning(lambda task=task, positions=positions, orders=orders: f"Kill Switch: Killed ({task['Name']}) · {positions} Positions Closed · {orders} Orders Cancelled")
        return 1 if failed else 0

if __name__ == "__main__":
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log: raise SystemExit(KillCommandAPI().main())