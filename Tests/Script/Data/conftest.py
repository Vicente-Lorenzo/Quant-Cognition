"""Fixtures of the Data script tests."""
import pytest

from Library.Database.Query import QueryAPI
from Library.Market.Download import DownloadAPI
from Library.Market.Gap import GapAPI
from Library.Market.Tape import TapeAPI
from Library.Market.Tick import TickAPI

@pytest.fixture
def tape(db, universe):
    """Yields the Tests database with an empty tick tape, download record and gap record for the test security, and clears them again afterwards.

    Skips when TimescaleDB is not available in the Tests database.
    """
    try: TapeAPI.create(db)
    except Exception as error: pytest.skip(f"TimescaleDB unavailable in the Tests database · {error}")
    DownloadAPI(db=db, migrate=True, autoload=False)
    GapAPI(db=db, migrate=True, autoload=False)
    security = universe["security"].UID
    def clear() -> None:
        """Deletes the test security's ticks, downloads and gaps."""
        db.executeone(QueryAPI('DELETE FROM "Market"."Tick" WHERE "UID" BETWEEN :low: AND :high:'), low=security << TickAPI.bits(), high=((security + 1) << TickAPI.bits()) - 1)
        for record in (DownloadAPI, GapAPI): db.remove(schema=record.Schema, table=record.Table, condition='"Security" = :security:', parameters={"security": security})
    clear()
    yield db, security
    clear()