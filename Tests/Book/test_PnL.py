"""Tests of the profit and loss record."""
from Library.Book.PnL import PnLAPI
from Library.Market.Price import Direction

def test_pnl_initialization():
    """A profit and loss reports its return and percentage against its reference."""
    pnl = PnLAPI(PnL=150.0, Reference=1000.0)
    assert pnl.PnL == 150.0
    assert pnl.Reference == 1000.0
    assert pnl.Return == 0.15
    assert pnl.Percentage == 15.0

def test_pnl_direction():
    """The direction of a profit and loss is buy when positive, sell when negative and neutral at zero."""
    assert PnLAPI(PnL=10.0).Direction == Direction.Buy
    assert PnLAPI(PnL=-10.0).Direction == Direction.Sell
    assert PnLAPI(PnL=0.0).Direction == Direction.Neutral