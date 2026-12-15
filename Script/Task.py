"""Shared wrappers of the `Script/Setup` and `Script/Data` entry points: run a unit of work between the `Running` and `Terminating` phases and log its outcome."""
from Library.Utility.Progress import Phase, ProgressAPI

def migrate(db, *datapoints) -> None:
    """Creates the table of each datapoint in the database.

    Args:
        db: The open database.
        *datapoints: The datapoint classes to migrate.
    """
    for datapoint in datapoints: datapoint(db=db, migrate=True, autoload=False)

def attempt(log, name: str, work, *, detail: str = "", operation: str = "Setup") -> int:
    """Runs a unit of work and logs `<name> <operation>: Completed` or `Failed`, framed by the `Running` and `Terminating` phases.

    Args:
        log: The logger of the entry point.
        name: The label leading the message.
        work: A callable without arguments; a returned string becomes the outcome detail.
        detail: The outcome detail when the work returns no string.
        operation: The operation named in the message.

    Returns:
        The exit code: 0 when the work completed, 1 when it raised (the exception is logged).
    """
    ProgressAPI.phase(Phase.Running)
    try:
        outcome = work()
        log.info(lambda: f"{name} {operation}: Completed · {outcome if isinstance(outcome, str) else detail}")
        return 0
    except Exception as error:
        log.exception(lambda error=error: f"{name} {operation}: Failed · Due to {error}")
        return 1
    finally:
        ProgressAPI.phase(Phase.Terminating)

def provision(log, name: str, work, *, database: str = "Quant", detail: str = "") -> int:
    """Runs a unit of work against an open database through `attempt`.

    Args:
        log: The logger of the entry point.
        name: The label leading the message.
        work: A callable receiving the open database.
        database: The database to connect to.
        detail: The outcome detail when the work returns no string.

    Returns:
        The exit code of `attempt`.
    """
    def connected():
        """Opens the database, imported here so the module stays light, and runs the work on it.

        Returns:
            What the work returned.
        """
        from Library.Database import PostgresDatabaseAPI
        with PostgresDatabaseAPI(database=database) as db: return work(db)
    return attempt(log, name, connected, detail=detail)