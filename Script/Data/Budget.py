"""Measures what the Market service costs and how long a tick takes to reach the database."""
import sys
import time
import argparse
from pathlib import Path
from statistics import median, quantiles

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import psutil

from Library.Database import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Market.Tick import TickAPI
from Library.Universe.Security import SecurityAPI, SecurityStatus
from Library.Utility.Datetime import datetime_to_epoch, utc_now
from Library.Utility.Progress import Phase, ProgressAPI

class BudgetAPI:
    """Samples the Market processes and the newest tick rows to measure CPU, memory, connections and tick delay."""

    def __init__(self, *, database: str = "Quant", seconds: float = 300.0, every: float = 1.0) -> None:
        """
        Args:
            database: The database to read ticks from.
            seconds: How long to measure.
            every: Seconds between two samples.
        """
        self._database_ = database
        self._seconds_ = seconds
        self._every_ = every

    @staticmethod
    def _workers_() -> dict:
        """Returns the two processes of the Market service by the side they run."""
        found = {}
        for process in psutil.process_iter(["pid", "cmdline"]):
            arguments = process.info["cmdline"] or []
            if any(argument.replace("\\", "/").endswith("Script/Data/Market.py") for argument in arguments) and "--feed" in arguments:
                found[arguments[arguments.index("--feed") + 1]] = process
        return found

    @staticmethod
    def _connections_(process: psutil.Process) -> int:
        """Counts a process's TCP connections to the database port.

        Args:
            process: The process to inspect.

        Returns:
            The number of connections to port 5432; 0 when the process is gone or inaccessible.
        """
        try: return sum(1 for connection in process.net_connections(kind="tcp") if connection.raddr and connection.raddr.port == 5432)
        except psutil.Error: return 0

    @staticmethod
    def _percentile_(values: list, share: float) -> float:
        """Returns a percentile of the values.

        Args:
            values: The samples.
            share: The percentile as a fraction, for example 0.90.

        Returns:
            The inclusive percentile; the only value for a single sample and 0.0 for none.
        """
        if len(values) < 2: return values[0] if values else 0.0
        return quantiles(values, n=100, method="inclusive")[int(share * 100) - 1]

    @staticmethod
    def _visible_(db: PostgresDatabaseAPI, security: int, now: int, seen: set) -> list[float]:
        """Reads the tick rows of one security that were not seen before.

        Ticks are keyed by a UID whose low bits are the broker's millisecond stamp, so a key range selects the last two minutes.

        Args:
            db: The open database.
            security: The security's UID.
            now: The current epoch in milliseconds.
            seen: The tick UIDs already counted; extended with the new ones.

        Returns:
            The delay in seconds between each new tick's stamp and now.
        """
        shift = TickAPI.bits()
        low, high, mask = (security << shift) | (now - 120_000), (security << shift) | (now + 5_000), (1 << shift) - 1
        frame = db.executeone(QueryAPI('SELECT "UID" FROM "Market"."Tick" WHERE "UID" >= :low: AND "UID" <= :high:'), low=low, high=high).fetchall(legacy=False)
        fresh = [uid for uid in (frame["UID"].to_list() if frame.height else []) if uid not in seen]
        seen.update(fresh)
        return [(now - (uid & mask)) / 1000.0 for uid in fresh]

    def _delay_(self, name: str, delays: list) -> dict:
        """Returns the delays of one security's ticks, from the broker's stamp to the first moment the row was seen."""
        return {
            "Security": name,
            "Ticks": len(delays),
            "Median (s)": round(median(delays), 2) if delays else None,
            "P90 (s)": round(self._percentile_(delays, 0.90), 2) if delays else None,
            "Max (s)": round(max(delays), 2) if delays else None
        }

    @staticmethod
    def _cost_(name: str, measured: list) -> dict:
        """Returns what one process took while it was measured; the CPU is a share of one core."""
        return {
            "Process": name,
            "CPU (%)": round(sum(cpu for cpu, _, _ in measured) / len(measured), 2) if measured else None,
            "Memory (MiB)": round(max(memory for _, memory, _ in measured), 1) if measured else None,
            "Connections": max(connections for _, _, connections in measured) if measured else None
        }

    def measure(self, log: LoggingAPI) -> list[dict]:
        """Watches the rows and the processes for the configured time; returns a row per security, one for all and one per process."""
        workers, samples = self._workers_(), {}
        # The first cpu_percent call only primes the counter; later calls return the share since the previous one
        for process in workers.values():
            try: process.cpu_percent(None)
            except psutil.Error: pass
        with PostgresDatabaseAPI(database=self._database_) as db:
            tracked = {row["UID"]: f"{row['Provider']} {row['Ticker']}" for row in db.records(schema=SecurityAPI.Schema, table=SecurityAPI.Table, columns=["UID", "Provider", "Ticker"], condition='"Tracked" = TRUE AND "Status" <> :archived:', parameters={"archived": SecurityStatus.Archived.name})}
            seen, delays = {security: set() for security in tracked}, {security: [] for security in tracked}
            now, clock = datetime_to_epoch(utc_now()), time.monotonic()
            for security in tracked: self._visible_(db, security, now, seen[security])
            log.info(lambda: f"Budget Measurement: Started · {len(workers)} Processes · {len(tracked)} Tracked · {self._seconds_:.0f}s")
            while time.monotonic() - clock < self._seconds_:
                time.sleep(self._every_)
                now = datetime_to_epoch(utc_now())
                for security in tracked: delays[security] += self._visible_(db, security, now, seen[security])
                for side, process in workers.items():
                    try: samples.setdefault(side, []).append((process.cpu_percent(None), process.memory_info().rss / 2 ** 20, self._connections_(process)))
                    except psutil.Error: pass
        rows = [self._delay_(name, delays[security]) for security, name in sorted(tracked.items(), key=lambda item: item[1])]
        rows.append(self._delay_("All", [delay for security in tracked for delay in delays[security]]))
        return rows + [self._cost_(side, measured) for side, measured in sorted(samples.items())]

def main() -> int:
    """Measures the Market service for `--seconds` and prints one line per row.

    Returns:
        The exit code, 0 on success.
    """
    parser = argparse.ArgumentParser(prog="Budget", description="Measures each Market process's CPU, memory, database connections and the delay from a tick to its row, by when each tick is first visible")
    parser.add_argument("--database", default="Quant", choices=["Quant", "Tests"])
    parser.add_argument("--seconds", type=float, default=300.0)
    args = parser.parse_args()
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Info)
    log.file.set_level(VerboseLevel.Info)
    with log:
        ProgressAPI.phase(Phase.Running)
        try:
            for row in BudgetAPI(database=args.database, seconds=args.seconds).measure(log): print(" · ".join(f"{key} {value}" for key, value in row.items()))
            return 0
        finally: ProgressAPI.phase(Phase.Terminating)

if __name__ == "__main__":
    raise SystemExit(main())