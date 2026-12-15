"""Setup.Book: creates the Book schema (Account, Order, Position, Trade and Cashflow), the mirror of the tracked broker accounts."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Library.Book.Account import AccountAPI
from Library.Book.Order import OrderAPI
from Library.Book.Position import PositionAPI
from Library.Book.Cashflow import CashflowAPI
from Library.Book.Trade import TradeAPI
from Library.Logging import LoggingAPI
from Script.Task import migrate, provision

def populate_book(db):
    """Creates the Book tables.

    Args:
        db: The open database.
    """
    migrate(db, AccountAPI, OrderAPI, PositionAPI, TradeAPI, CashflowAPI)

def main(database="Quant"):
    """Creates the Book schema.

    Args:
        database: The database to set up.

    Returns:
        The exit code, 0 on success.
    """
    with LoggingAPI() as log:
        return provision(log, "Book", populate_book, database=database, detail="Schema + 5 Tables · Account · Order · Position · Trade · Cashflow")

if __name__ == "__main__":
    raise SystemExit(main())