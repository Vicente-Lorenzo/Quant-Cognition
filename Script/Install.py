"""Entry point: installs the framework on a database.

It provisions every schema through the `Script/Setup` scripts, registers the declared workflows, tasks, dependencies and alerts with the Scheduler, enlists the standalone manual tasks and, with `--boot`, schedules the launcher at logon.
"""
import sys
import subprocess
from argparse import ArgumentParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Library.Auth.Auth import AuthAPI
from Library.Auth.Role import RoleAPI
from Library.Notification import Severity
from Library.Scheduler.Manager import ManagerAPI
from Library.Scheduler.Workflow import Kind
from Library.Scheduler.Task import TaskType
from Library.Scheduler.Tray import TrayAPI
from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI
from Library.Utility.Path import traceback_root
from Library.Utility.Runtime import windowless
from Script.Setup.Enum import write_all
from Script.Setup.Auth import setup_auth, seed_admin, ADMIN
from Script.Setup.Credential import setup_credential
from Script.Setup.Scheduler import setup_scheduler
from Script.Setup.Universe import populate_universe
from Script.Setup.Market import populate_market
from Script.Setup.Book import populate_book
from Script.Setup.Indicator import setup_indicator
from Script.Setup.Notification import setup_notification
from Script.Setup.Recovery import setup_recovery

# Every declared workflow and task is owned by the administrator and edited only by Administrators
OWNER = ADMIN
GUARD = RoleAPI.Administrator.name
ORCHESTRATOR = "Quant Scheduler"
LAUNCHER = str(traceback_root() / "Script" / "Scheduler.py")
# The declared workflows, tasks and dependency edges: `register` makes the Scheduler match this list exactly
WORKFLOWS = [
    {
        "uid": "Setup", "name": "Framework Setup", "schedule": None, "kind": Kind.Manual, "tolerates": False,
        "description": "Zero-to-hero provisioning of all Quant database schemas and tables — launched manually",
        "tasks": [
            {"uid": "Setup.Enum", "name": "Enum Setup", "path": "Script/Setup/Enum.py", "kind": Kind.Scheduled, "description": "Generates the C# Connector enum source from the Python enumerations"},
            {"uid": "Setup.Auth", "name": "Auth Setup", "path": "Script/Setup/Auth.py", "kind": Kind.Scheduled, "description": "Creates the Auth schema (Team · Office · User) and seeds the administrator account"},
            {"uid": "Setup.Credential", "name": "Credential Setup", "path": "Script/Setup/Credential.py", "kind": Kind.Scheduled, "description": "Creates the Credential schema holding every external API secret with its View and Edit thresholds"},
            {"uid": "Setup.Logging", "name": "Logging Setup", "path": "Script/Setup/Logging.py", "kind": Kind.Scheduled, "description": "Creates the Logging schema (Log) holding one durable row per captured log"},
            {"uid": "Setup.Scheduler", "name": "Scheduler Setup", "path": "Script/Setup/Scheduler.py", "kind": Kind.Scheduled, "description": "Creates the Scheduler schema (Workflow · Task · Dependency · Cycle · Run · Alert) and the trigger that turns a run's status into the notifications its alerts ask for"},
            {"uid": "Setup.Universe", "name": "Universe Setup", "path": "Script/Setup/Universe.py", "kind": Kind.Scheduled, "description": "Creates the Universe schema (categories · providers · tickers · securities · dated contracts) and seeds the timeframes · the catalog comes from the Universe service"},
            {"uid": "Setup.Market", "name": "Market Setup", "path": "Script/Setup/Market.py", "kind": Kind.Scheduled, "description": "Creates the Market schema (the Tick hypertable and the Download record)"},
            {"uid": "Setup.Book", "name": "Book Setup", "path": "Script/Setup/Book.py", "kind": Kind.Scheduled, "description": "Creates the Book schema (Account · Order · Position · Trade · Cashflow), the mirror of the tracked broker accounts"},
            {"uid": "Setup.Indicator", "name": "Indicator Setup", "path": "Script/Setup/Indicator.py", "kind": Kind.Scheduled, "description": "Creates the Indicator schema (Calendar · CalendarHistory)"},
            {"uid": "Setup.Notification", "name": "Notification Setup", "path": "Script/Setup/Notification.py", "kind": Kind.Scheduled, "description": "Creates the Notification schema (Recipient · Message · Delivery)"},
            {"uid": "Setup.Recovery", "name": "Recovery Setup", "path": "Script/Setup/Recovery.py", "kind": Kind.Scheduled, "description": "Creates the Recovery schema (Snapshot) holding the state each live deployment saves after every change"}
        ],
        "edges": [
            ("Setup.Auth", "Setup.Credential"),
            ("Setup.Credential", "Setup.Logging"),
            ("Setup.Logging", "Setup.Notification"),
            ("Setup.Notification", "Setup.Scheduler"),
            ("Setup.Scheduler", "Setup.Universe"),
            ("Setup.Universe", "Setup.Book"),
            ("Setup.Universe", "Setup.Market"),
            ("Setup.Book", "Setup.Indicator"),
            ("Setup.Market", "Setup.Indicator"),
            ("Setup.Indicator", "Setup.Recovery"),
            ("Setup.Recovery", "Setup.Enum")
        ]
    },
    {
        "uid": "Machine", "name": "Machine Maintenance", "schedule": "0 4 * * *", "kind": Kind.Scheduled, "tolerates": True,
        "description": "Daily upkeep of this machine",
        "tasks": [
            {"uid": "Machine.Log", "name": "Log Cleanup", "path": "Script/Machine/Log.py", "kind": Kind.Scheduled, "description": "Deletes expired log, run and export files from the framework's temporary and cache folders"},
            {"uid": "Machine.Disk", "name": "Disk Cleanup", "path": "Script/Machine/Disk.py", "kind": Kind.Scheduled, "description": "Empties the conda, pip and npm download caches and deletes the browser profiles left in the temporary folder"},
            {"uid": "Machine.Startup", "name": "Startup Check", "path": "Script/Machine/Startup.py", "kind": Kind.Scheduled, "description": "Reports to Operations every program added to what starts with the machine · removes nothing"},
            {"uid": "Machine.Health", "name": "Health Check", "path": "Script/Machine/Health.py", "kind": Kind.Scheduled, "description": "Checks disk space, memory, the database, every service and the last backup, and reports any problem to Operations"}
        ],
        "edges": [
            ("Machine.Log", "Machine.Disk"),
            ("Machine.Disk", "Machine.Health")
        ]
    },
    {
        "uid": "Database", "name": "Database Maintenance", "schedule": "0 4 * * *", "after": "Machine", "kind": Kind.Scheduled, "tolerates": True,
        "description": "Daily upkeep of the Quant database, after the machine's",
        "tasks": [
            {"uid": "Database.Record", "name": "Record Cleanup", "path": "Script/Database/Record.py", "kind": Kind.Scheduled, "description": "Deletes expired log rows, and finished temporary runs and sent notifications over 90 days old · never a kept run"},
            {"uid": "Database.Backup", "name": "Database Backup", "path": "Script/Database/Backup.py", "kind": Kind.Scheduled, "description": "Dumps the database without its ticks, encrypts it with the database password into OneDrive and keeps the newest 14"},
            {"uid": "Database.Optimize", "name": "Table Optimization", "path": "Script/Database/Optimize.py", "kind": Kind.Scheduled, "description": "Vacuums and analyzes every table but the hypertables, which TimescaleDB maintains"}
        ],
        "edges": [
            ("Database.Record", "Database.Backup"),
            ("Database.Record", "Database.Optimize")
        ]
    },
    {
        "uid": "Python", "name": "Python Maintenance", "schedule": "0 4 * * *", "after": "Database", "kind": Kind.Scheduled, "tolerates": True,
        "description": "Daily upkeep of the Python environment, after the database's",
        "tasks": [
            {"uid": "Python.Upgrade", "name": "Python Upgrade", "path": "Script/Python/Upgrade.py", "kind": Kind.Scheduled, "description": "Builds Quant.next from Quant.yml when anything newer exists and validates it with the suite · the launcher applies it at the next logon"},
            {"uid": "Python.Cache", "name": "Cache Cleanup", "path": "Script/Python/Cache.py", "kind": Kind.Scheduled, "description": "Deletes stale Python bytecode, tooling caches and C# build artifacts across the repository"}
        ],
        "edges": [
            ("Python.Upgrade", "Python.Cache")
        ]
    },
    {
        "uid": "Data", "name": "Data Services", "schedule": "0 6 * * *", "kind": Kind.Scheduled, "tolerates": True,
        "description": "Everything data — refreshes the credentials the data services use, then downloads market, fundamental and alternative data",
        "tasks": [
            {"uid": "Data.Credential", "name": "Credential Refresh", "path": "Script/Data/Credential.py", "kind": Kind.Scheduled, "description": "Refreshes every stored credential whose expiry falls inside the margin so no service meets an expired token"},
            {"uid": "Data.Universe", "name": "Universe Service", "path": "Script/Data/Universe.py", "kind": Kind.Service, "description": "Mirrors every current symbol of the broker with its dated term sheet into the Universe schema, daily and on every symbol change"},
            {"uid": "Data.Market", "name": "Market Service", "path": "Script/Data/Market.py", "kind": Kind.Service, "description": "Saves every tick of the tracked securities as it streams, and downloads the past and whatever the stream missed in a second process that never delays the first"},
            {"uid": "Data.Book", "name": "Book Service", "path": "Script/Data/Book.py", "kind": Kind.Service, "description": "Mirrors every tracked broker account (orders · positions · trades · cash flows) and derives each position's balances and excursions from the tick tape"},
            {"uid": "Data.Calendar", "name": "Economic Calendar", "path": "Script/Data/Calendar.py", "kind": Kind.Service, "description": "Keeps the Forex Factory economic calendar: one process reads the current week every quarter of an hour and records every change, another downloads the weeks that are missing and the actual values once they are out"}
        ],
        "edges": [
            ("Data.Credential", "Data.Universe"),
            ("Data.Universe", "Data.Market"),
            ("Data.Market", "Data.Book"),
            ("Data.Credential", "Data.Calendar")
        ]
    },
    {
        "uid": "App", "name": "App Services", "schedule": "0 4 * * *", "kind": Kind.Scheduled, "tolerates": True,
        "description": "The web application — checks its frontend library, then runs the application server and the Cloudflare tunnel that publishes it",
        "tasks": [
            {"uid": "App.Version", "name": "Version Check", "path": "Script/App/Version.py", "kind": Kind.Scheduled, "description": "Reports when a vendored frontend library has a newer release upstream — never upgrades automatically"},
            {"uid": "App.Server", "name": "Application Server", "path": "Script/App/Server.py", "kind": Kind.Service, "description": "Serves the Quant Cognition Dash application under waitress with its own system-tray controls"},
            {"uid": "App.Tunnel", "name": "Cloudflare Tunnel", "path": "Script/App/Tunnel.py", "kind": Kind.Service, "description": "Runs the named Cloudflare tunnel exposing the loopback application server to the public edge"}
        ],
        "edges": [
            ("App.Version", "App.Server"),
            ("App.Server", "App.Tunnel")
        ]
    },
    {
        "uid": "Notification", "name": "Notification Services", "schedule": None, "kind": Kind.Service, "tolerates": True,
        "description": "Sends the notifications every module and every Scheduler alert writes",
        "tasks": [
            {"uid": "Notification.Service", "name": "Notification Service", "path": "Script/Notification/Service.py", "kind": Kind.Service, "description": "Sends every queued notification by e-mail and Telegram the moment it is written, retries once the internet is back, and pings the outside watchdog"}
        ],
        "edges": []
    },
    {
        "uid": "Trading", "name": "Trading Services", "schedule": "0 7 * * *", "kind": Kind.Scheduled, "tolerates": True,
        "description": "Live trading — one service task per deployment, each running Script/Trading/Deployment.py with the deployment's settings as its arguments, and the daily run of their mandates on trial",
        "tasks": [
            {"uid": "Trading.Trial", "name": "Trial Replay", "path": "Script/Trading/Trial.py", "kind": Kind.Scheduled, "description": "Runs every mandate on trial of the deployments offline, from its first day to now, and tells Operations what it would have made"}
        ],
        "edges": []
    }
]

# Alerts created once when missing; a stored alert is never overwritten
ALERTS = [
    {"uid": "Data.Failure", "wid": "Data", "statuses": "Failure,Halted", "severity": Severity.Warning},
    {"uid": "Machine.Failure", "wid": "Machine", "statuses": "Failure,Halted", "severity": Severity.Warning},
    {"uid": "Database.Failure", "wid": "Database", "statuses": "Failure,Halted", "severity": Severity.Warning},
    {"uid": "Python.Failure", "wid": "Python", "statuses": "Failure,Halted", "severity": Severity.Warning},
    {"uid": "App.Failure", "wid": "App", "statuses": "Failure,Halted", "severity": Severity.Warning},
    {"uid": "Trading.Failure", "wid": "Trading", "statuses": "Failure", "severity": Severity.Warning},
    {"uid": "Trading.Halted", "wid": "Trading", "statuses": "Halted", "severity": Severity.Critical}
]

# Tasks removed from the declaration, deleted on the next install
RETIRED = ["Setup.Trading", "Trading.Notification"]

# Manual tasks outside any workflow, with the role allowed to run each
STANDALONE = [
    {"uid": "Research.Backtesting", "name": "Backtesting", "path": "Library/System/Main.py", "description": "Runs the Python trading engine over a historical period and writes its report export and plot", "run": RoleAPI.Editor.name},
    {"uid": "Research.Optimization", "name": "Optimization", "path": "Library/System/Main.py", "description": "Sweeps a parameter space over walk-forward folds and re-runs the elected candidate", "run": RoleAPI.Editor.name},
    {"uid": "Research.Learning", "name": "Learning", "path": "Library/System/Main.py", "description": "Trains a deep reinforcement learning agent and promotes its weights", "run": RoleAPI.Editor.name},
    {"uid": "Trading.Kill", "name": "Kill Switch", "path": "Script/Trading/Kill.py", "description": "Halts every deployment and closes every position and order they opened · --deployment names one", "run": RoleAPI.Administrator.name},
]

def bootstrap(database="Quant"):
    """Creates only the schemas the Scheduler needs (Auth, Credential and Scheduler) and seeds the administrator.

    Args:
        database: The database to provision.
    """
    with PostgresDatabaseAPI(database=database) as db:
        setup_auth(db)
        setup_credential(db)
        setup_scheduler(db)
    seed_admin(AuthAPI(database=database))

def provision(database="Quant"):
    """Provisions every schema and seeds the administrator.

    Args:
        database: The database to provision.
    """
    write_all()
    with PostgresDatabaseAPI(database=database) as db:
        setup_auth(db)
        setup_credential(db)
        setup_notification(db)
        setup_scheduler(db)
        populate_universe(db)
        populate_market(db)
        populate_book(db)
        setup_indicator(db)
        setup_recovery(db)
    seed_admin(AuthAPI(database=database))

def register(manager):
    """
    Writes every declared workflow, task, dependency and missing alert.

    What someone switched off stays off: a declaration owns everything about a task except whether it is enabled.

    Args:
        manager: The manager of the database to write.
    """
    def enabled(row) -> bool:
        """Tells whether a stored row is enabled; a row not yet stored is."""
        return row is None or row["Enabled"] is not False
    for uid in RETIRED:
        if manager.task(uid) is not None: manager.delete_task(uid)
    for workflow in WORKFLOWS:
        manager.create_workflow(UID=workflow["uid"], Name=workflow["name"], Owner=OWNER, RunRole=GUARD, EditRole=GUARD, Kind=workflow["kind"], Description=workflow["description"], Schedule=workflow["schedule"], After=workflow.get("after"), Enabled=enabled(manager.workflow(workflow["uid"])), Waits=True)
        for task in workflow["tasks"]:
            service = task["kind"] is Kind.Service
            manager.create_task(UID=task["uid"], Name=task["name"], Owner=OWNER, RunRole=GUARD, EditRole=GUARD, WID=workflow["uid"], Type=TaskType.Python, Kind=task["kind"], Path=task["path"], Description=task["description"], Enabled=enabled(manager.task(task["uid"])), MaxRetry=0, RetryDelay=15 if service else 0, RequiresApproval=False, RequiresReview=False, Waits=True, Tolerates=workflow["tolerates"])
        wanted = {(predecessor, successor) for predecessor, successor in workflow["edges"]}
        for predecessor, successor in wanted:
            manager.link(workflow["uid"], predecessor, successor)
        # Edges no longer declared are removed
        for row in manager.dependencies(workflow["uid"]):
            edge = (row["Predecessor"], row["Successor"])
            if edge not in wanted: manager.unlink(workflow["uid"], *edge)
    for alert in ALERTS:
        if manager.alert(alert["uid"]) is None: manager.create_alert(UID=alert["uid"], WID=alert["wid"], Statuses=alert["statuses"], Audience="Operations", Severity=alert["severity"], Owner=OWNER)

def enlist(manager):
    """Creates the standalone manual tasks of `STANDALONE`, which belong to no workflow.

    Args:
        manager: The manager of the database to write.
    """
    for task in STANDALONE:
        manager.create_task(
            UID=task["uid"],
            Name=task["name"],
            Owner=OWNER,
            RunRole=task["run"],
            EditRole=GUARD,
            WID=None,
            Type=TaskType.Python,
            Kind=Kind.Manual,
            Path=task["path"],
            Description=task["description"],
            Enabled=True,
            MaxRetry=0,
            RetryDelay=0,
            RequiresApproval=False,
            RequiresReview=False,
            Waits=True,
            Tolerates=True
        )

def schedule_orchestrator():
    """Registers the launcher as a Windows task that runs at logon with the highest privileges.

    Raises:
        subprocess.CalledProcessError: When `schtasks` fails.
    """
    interpreter = Path(TrayAPI.launcher(LAUNCHER)[0]).with_name("pythonw.exe")
    command = f'"{interpreter}" "{LAUNCHER}"'
    subprocess.run(["schtasks", "/Create", "/TN", ORCHESTRATOR, "/TR", command, "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"], check=True, **windowless())

def main(database="Quant", boot=False, registration=False):
    """Installs the framework.

    Args:
        database: The database to install on.
        boot: True to also schedule the launcher at logon; a failure there is a warning.
        registration: True to skip the provisioning and only register the tasks.

    Returns:
        The exit code: 0 on success, 1 when the provisioning or the registration failed.
    """
    with LoggingAPI() as log:
        try:
            if not registration: provision(database)
            manager = ManagerAPI(database=database)
            with manager.scope():
                register(manager)
                enlist(manager)
        except Exception as error:
            log.exception(lambda error=error: f"Install Setup: Failed · Due to {error}")
            return 1
        if boot:
            try:
                schedule_orchestrator()
                log.info(lambda: f"Install Setup: Scheduled ({ORCHESTRATOR}) · {LAUNCHER}")
            except Exception as error:
                log.warning(lambda error=error: f"Install Setup: Boot Task Skipped · Due to {error} · Register {ORCHESTRATOR} manually")
        log.info(lambda: f"Install Setup: Completed · {database} Database · {len(WORKFLOWS)} Workflows · {sum(len(workflow['tasks']) for workflow in WORKFLOWS)} Tasks")
        return 0

def _cli_():
    """Parses the command line and runs `main`.

    Returns:
        The exit code.
    """
    parser = ArgumentParser(prog="Install")
    parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
    parser.add_argument("--boot", action="store_true")
    parser.add_argument("--register", action="store_true")
    args = parser.parse_args()
    return main(args.database, args.boot, args.register)

if __name__ == "__main__":
    raise SystemExit(_cli_())