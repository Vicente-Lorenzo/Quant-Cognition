"""
Database.Optimize: vacuums and analyzes every table of the database but the hypertables.

`VACUUM (ANALYZE)` reclaims the space of deleted rows for reuse and refreshes the planner's statistics without locking
writers out, so it runs beside the live services. The hypertables are left to TimescaleDB, whose chunks autovacuum and
its compression policy already maintain.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Database import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Logging import LoggingAPI
from Script.Task import attempt

class OptimizeAPI:
    """The nightly vacuum and analysis of one database."""

    def __init__(self, *, database: str = "Quant") -> None:
        """
        Prepares the optimization of one database.

        Args:
            database: The database to optimize.
        """
        self._database_ = database

    @staticmethod
    def tables(db: PostgresDatabaseAPI) -> list[tuple[str, str]]:
        """
        Lists the tables to optimize: every user table outside the system and TimescaleDB schemas, hypertables excluded.

        Args:
            db: An open handle on the database.

        Returns:
            `(schema, table)` pairs, sorted.
        """
        hypertables = 'AND (schemaname, tablename) NOT IN (SELECT hypertable_schema, hypertable_name FROM timescaledb_information.hypertables)'
        timescale = db.executeone(QueryAPI("SELECT COUNT(*) FROM pg_extension WHERE extname = 'timescaledb'")).fetchone(legacy=False).item() > 0
        query = f"SELECT schemaname, tablename FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema') AND schemaname NOT LIKE '%timescaledb%' {hypertables if timescale else ''} ORDER BY 1, 2"
        return [tuple(row) for row in db.executeone(QueryAPI(query)).fetchall(legacy=False).rows()]

    def run(self) -> tuple[int, float]:
        """
        Vacuums and analyzes each table in turn, one statement each, so a long one holds nothing else back.

        Returns:
            The number of tables done and the seconds it took.
        """
        start = time.monotonic()
        with PostgresDatabaseAPI(database=self._database_) as db:
            tables = self.tables(db)
            for schema, table in tables:
                # Identifiers come from the catalog itself, quoted, so nothing outside it reaches the statement
                db.executeone(QueryAPI(f'VACUUM (ANALYZE) "{schema}"."{table}"'))
        return len(tables), time.monotonic() - start

def main(database: str = "Quant") -> int:
    """Runs the optimization and returns the task's exit code."""
    def work():
        """Vacuums the tables.

        Returns:
            The table count and the seconds taken.
        """
        tables, seconds = OptimizeAPI(database=database).run()
        return f"{tables} Tables · {seconds:.1f}s"
    with LoggingAPI() as log: return attempt(log, "Optimize", work, operation="Vacuum")

if __name__ == "__main__":
    raise SystemExit(main())