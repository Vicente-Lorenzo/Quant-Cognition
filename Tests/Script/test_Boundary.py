"""Tests for `Script.Setup.Boundary`: restoring the last millisecond of a stored day, carrying it into the next day, and finding days written out of order."""
import pytest
from datetime import datetime, timedelta

from Library.Database.Dataframe import pl
from Library.Database.Query import QueryAPI
from Library.Market.Download import DownloadAPI, DownloadStatus
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI
from Library.Utility.Datetime import datetime_to_epoch
from Script.Setup import Boundary

DAY = datetime(2026, 3, 10)
LAST = DAY + timedelta(days=1) - timedelta(milliseconds=1)

FOLLOWING = DAY + timedelta(days=1)
SIDES = {"Ask": [(FOLLOWING + timedelta(hours=1), 1.1003)], "Bid": [(LAST, 1.1), (FOLLOWING + timedelta(hours=2), 1.1001)]}

class FeedAPI:
    """A broker feed double that serves the module's fixed ask and bid sides."""

    def ticks(self, symbol: int, start: datetime, stop: datetime, quote: str, legacy: bool = False) -> pl.DataFrame:
        """Returns the fixed ticks of one side that fall inside the window.

        Args:
            symbol: Ignored.
            start: The window's start, inclusive.
            stop: The window's end, exclusive.
            quote: `Ask` or `Bid`.
            legacy: Ignored.
        """
        return pl.DataFrame([{"Timestamp": stamp, quote: price} for stamp, price in SIDES[quote] if start <= stamp < stop], schema={"Timestamp": pl.Datetime("ms"), quote: pl.Float64})

class ClientAPI:
    """A broker client double exposing only the feed."""

    market = FeedAPI()

@pytest.fixture
def tape(db, universe):
    """Yields the Tests database with an empty tick tape and download record for the test security, and clears them again afterwards.

    Skips when TimescaleDB is not available in the Tests database.
    """
    try: TapeAPI.create(db)
    except Exception as error: pytest.skip(f"TimescaleDB unavailable in the Tests database · {error}")
    DownloadAPI(db=db, migrate=True, autoload=False)
    security = universe["security"].UID
    def clear() -> None:
        """Deletes the test security's ticks and download rows."""
        db.executeone(QueryAPI('DELETE FROM "Market"."Tick" WHERE "UID" BETWEEN :low: AND :high:'), low=security << TickAPI.bits(), high=((security + 1) << TickAPI.bits()) - 1)
        db.remove(schema=DownloadAPI.Schema, table=DownloadAPI.Table, condition='"Security" = :security:', parameters={"security": security})
    clear()
    yield db, security
    clear()

def _stored_(db, security: int, day: datetime, ask: int, bid: int) -> None:
    """Stores a day with one tick at 23:00, recorded as complete.

    Args:
        db: The open database.
        security: The security UID.
        day: The day.
        ask: The ask price in integer units.
        bid: The bid price in integer units.
    """
    frame = pl.DataFrame({"Stamp": [datetime_to_epoch(day + timedelta(hours=23))], "Ask": [ask], "Bid": [bid]}, schema={"Stamp": pl.Int64, "Ask": pl.Int64, "Bid": pl.Int64})
    TapeAPI.write(db, security, frame, day, day + timedelta(days=1), "Tester")
    DownloadAPI(Security=security, Timestamp=day, Ticks=1, Status=DownloadStatus.Complete, Through=day + timedelta(days=1), db=db).save(by="Tester")

def _sides_(db, security: int, day: datetime) -> list[tuple[int, int]]:
    """Reads a day's ticks back as ask and bid pairs.

    Args:
        db: The open database.
        security: The security UID.
        day: The day.

    Returns:
        The prices in integer units of 1e-5, in tape order.
    """
    tape = TapeAPI.read(db, security, day, day + timedelta(days=1))
    return [(round(float(ask) * 100_000), round(float(bid) * 100_000)) for ask, bid in zip(tape.Asks, tape.Bids)]

def test_the_last_millisecond_of_a_day_is_restored_once_with_the_other_side_carried(tape):
    """The missing last millisecond is downloaded and added with the bid carried, and a second repair finds nothing left to do."""
    db, security = tape
    _stored_(db, security, DAY, 110_010, 110_005)
    assert Boundary._days_(db, DAY + timedelta(days=2)) == [(security, 1, DAY)]
    assert Boundary._repair_(ClientAPI(), db, security, 1, DAY, DAY + timedelta(days=2)) == 1
    assert Boundary._repair_(ClientAPI(), db, security, 1, DAY, DAY + timedelta(days=2)) == 0
    assert _sides_(db, security, DAY) == [(110_010, 110_005), (110_010, 110_000)]

def test_a_restored_tick_is_carried_into_the_next_stored_day(tape):
    """The restored tick changes the first tick of the next stored day, which now starts from the carried state."""
    db, security = tape
    _stored_(db, security, DAY, 110_010, 110_005)
    _stored_(db, security, FOLLOWING, 110_040, 110_035)
    assert Boundary._repair_(ClientAPI(), db, security, 1, DAY, FOLLOWING + timedelta(days=1)) == 1
    assert _sides_(db, security, FOLLOWING) == [(110_030, 110_000), (110_030, 110_010)]

def test_a_day_written_before_its_predecessor_is_found(tape):
    """A day stored before the one that precedes it is reported as disordered, and none is when the horizon excludes it."""
    db, security = tape
    _stored_(db, security, FOLLOWING, 110_040, 110_035)
    _stored_(db, security, DAY, 110_010, 110_005)
    assert Boundary._disordered_(db, FOLLOWING + timedelta(days=1)) == [(security, 1, FOLLOWING)]
    assert Boundary._disordered_(db, FOLLOWING) == []