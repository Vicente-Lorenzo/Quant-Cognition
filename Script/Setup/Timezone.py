"""Setup.Timezone: one-off migration that converts the timestamp columns stamped in local time to naive UTC; run once, since a second run would shift them again."""
import sys
from pathlib import Path
from argparse import ArgumentParser

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Utility.Datetime import utc_now
from Library.Utility.Path import inspect_persistent
from Library.Utility.IO import read_json, write_json
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Database import PostgresDatabaseAPI, QueryAPI

ZONE = "Europe/London"
MARKER = inspect_persistent("Migrations") / "timezone-utc.json"

# Every timestamp column stamped in local time before the framework moved to UTC
COLUMNS = {
    ("Auth", "Office"): ("UpdatedAt",),
    ("Auth", "Team"): ("UpdatedAt",),
    ("Auth", "User"): ("LastLogin", "UpdatedAt"),
    ("Indicator", "Calendar"): ("UpdatedAt",),
    ("Logging", "Log"): ("StartedAt", "StoppedAt", "UpdatedAt"),
    ("Portfolio", "Account"): ("Timestamp", "UpdatedAt"),
    ("Portfolio", "Order"): ("UpdatedAt",),
    ("Portfolio", "Position"): ("UpdatedAt",),
    ("Portfolio", "Session"): ("StartTimestamp", "StopTimestamp", "UpdatedAt"),
    ("Portfolio", "Trade"): ("UpdatedAt",),
    ("Scheduler", "Cycle"): ("StartedAt", "StoppedAt", "UpdatedAt"),
    ("Scheduler", "Dependency"): ("UpdatedAt",),
    ("Scheduler", "Run"): ("Heartbeat", "StartedAt", "StoppedAt", "UpdatedAt"),
    ("Scheduler", "Task"): ("UpdatedAt",),
    ("Scheduler", "Workflow"): ("UpdatedAt",),
    ("Universe", "Category"): ("UpdatedAt",),
    ("Universe", "Contract"): ("UpdatedAt",),
    ("Universe", "Provider"): ("UpdatedAt",),
    ("Universe", "Security"): ("UpdatedAt",),
    ("Universe", "Ticker"): ("UpdatedAt",),
    ("Universe", "Timeframe"): ("UpdatedAt",)
}

def _shifted_(db, schema: str, table: str, column: str, zone: str) -> dict:
    """Summarizes a column and what its values become once converted.

    Args:
        db: The open database.
        schema: The schema name.
        table: The table name.
        column: The column name.
        zone: The zone the values are stamped in.

    Returns:
        The row count, the oldest and newest values and the oldest converted value.
    """
    quoted = db._quoted_(column)
    sql = f'SELECT COUNT({quoted}) AS "Rows", MIN({quoted}) AS "Oldest", MAX({quoted}) AS "Newest", MIN(({quoted} AT TIME ZONE :zone:) AT TIME ZONE \'UTC\') AS "Shifted" FROM {db._target_(schema, table)}'
    return db.executeone(QueryAPI(sql), zone=zone).fetchall(legacy=False).row(0, named=True)

def _convert_(db, schema: str, table: str, column: str, zone: str) -> None:
    """Converts a column from the zone to UTC in place.

    Args:
        db: The open database.
        schema: The schema name.
        table: The table name.
        column: The column name.
        zone: The zone the values are stamped in.
    """
    quoted = db._quoted_(column)
    sql = f'UPDATE {db._target_(schema, table)} SET {quoted} = ({quoted} AT TIME ZONE :zone:) AT TIME ZONE \'UTC\' WHERE {quoted} IS NOT NULL'
    db.executeone(QueryAPI(sql), zone=zone)

def _apply_(database: str, zone: str, plan: list) -> None:
    """Converts every planned column in one transaction.

    Args:
        database: The database to migrate.
        zone: The zone the values are stamped in.
        plan: The `(schema, table, column, summary)` of each column.
    """
    with PostgresDatabaseAPI(database=database, autocommit=False) as db:
        for schema, table, column, _ in plan: _convert_(db, schema, table, column, zone)
        db.commit()

def _plan_(log, database: str, zone: str) -> list:
    """Lists the non-empty columns to convert; a column or table that cannot be read is logged and skipped.

    Args:
        log: The logger.
        database: The database to inspect.
        zone: The zone the values are stamped in.
    """
    plan = []
    with PostgresDatabaseAPI(database=database) as db:
        for (schema, table), columns in COLUMNS.items():
            for column in columns:
                try: summary = _shifted_(db, schema, table, column, zone)
                except Exception as error:
                    log.warning(lambda schema=schema, table=table, column=column, error=error: f"Timezone Inspect: Skipped ({schema}.{table}.{column}) · Due to {error}")
                    continue
                if summary["Rows"]: plan.append((schema, table, column, summary))
    return plan

def main(database: str = "Quant", zone: str = ZONE, apply: bool = False, force: bool = False) -> int:
    """Plans the conversion and, with `apply`, runs it.

    Args:
        database: The database to migrate.
        zone: The zone the values are stamped in.
        apply: False for a dry run that only logs the plan.
        force: True to run again after a recorded run.

    Returns:
        The exit code: 1 when refused or failed, else 0.
    """
    with LoggingAPI() as log:
        applied = read_json(MARKER).get("Applied")
        if apply and not force and applied:
            log.error(lambda: f"Timezone Migration: Refused · Already Applied {applied}")
            return 1
        plan = _plan_(log, database, zone)
        rows = sum(summary["Rows"] for _, _, _, summary in plan)
        for schema, table, column, summary in plan:
            log.info(lambda schema=schema, table=table, column=column, summary=summary: f"Timezone Column: {'Converting' if apply else 'Planned'} ({schema}.{table}.{column}) · {summary['Rows']} Rows · {summary['Oldest']} to {summary['Shifted']}")
        if not apply:
            log.info(lambda: f"Timezone Migration: Planned · {rows} Rows · {len(plan)} Columns · {zone} to UTC · Pass --apply to Write")
            return 0
        try: _apply_(database, zone, plan)
        except Exception as error:
            log.failure(lambda error=error: f"Timezone Migration: Failed · Due to {error} · Rolled Back")
            return 1
        write_json(MARKER, {"Applied": str(utc_now()), "Zone": zone, "Database": database, "Columns": len(plan), "Rows": rows})
        log.info(lambda: f"Timezone Migration: Completed · {rows} Rows · {len(plan)} Columns · {zone} to UTC")
        return 0

if __name__ == "__main__":
    parser = ArgumentParser(prog="Timezone", description="Converts locally stamped timestamp columns to naive UTC")
    parser.add_argument("--database", default="Quant")
    parser.add_argument("--zone", default=ZONE)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    arguments = parser.parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Debug)
    raise SystemExit(main(database=arguments.database, zone=arguments.zone, apply=arguments.apply, force=arguments.force))