"""Tests for `SystemAPI` helpers: exporting nested columns, recording the contract, position-mode admission and netting offsets."""
import json

from Library.Database.Dataframe import pl
from Library.System.System import SystemAPI

def test_stringify_encodes_list_columns_as_json():
    """List columns are encoded as JSON text that decodes back to the lists."""
    df = pl.DataFrame({"UID": [[2, 3], [5]]}, schema={"UID": pl.List(pl.Int64)})
    encoded = SystemAPI._stringify_(df)
    assert encoded.schema["UID"] == pl.String
    assert encoded["UID"].to_list() == ["[2, 3]", "[5]"]
    assert [json.loads(value) for value in encoded["UID"]] == [[2, 3], [5]]

def test_stringify_never_emits_a_series_repr():
    """Encoded list cells never contain a `Series` representation."""
    df = pl.DataFrame({"UID": [[2, 3]]}, schema={"UID": pl.List(pl.Int64)})
    assert "Series" not in SystemAPI._stringify_(df)["UID"][0]

def test_stringify_encodes_struct_columns_as_json():
    """Struct columns are encoded as JSON text that decodes back to the struct."""
    df = pl.DataFrame({"Detail": [{"Position": 1, "Direction": "Sell"}]})
    encoded = SystemAPI._stringify_(df)
    assert json.loads(encoded["Detail"][0]) == {"Position": 1, "Direction": "Sell"}

def test_stringify_leaves_flat_frames_untouched():
    """A frame without nested columns keeps its schema."""
    df = pl.DataFrame({"UID": [1, 2], "Volume": [1000.0, 2000.0]})
    assert SystemAPI._stringify_(df).schema == df.schema

def test_stringify_survives_a_csv_round_trip(tmp_path):
    """Encoded columns survive a CSV write and read."""
    df = pl.DataFrame({"UID": [[2, 3], [5]], "Position": [1, 2]}, schema={"UID": pl.List(pl.Int64), "Position": pl.Int64})
    path = tmp_path / "deals.csv"
    SystemAPI._stringify_(df).write_csv(str(path))
    restored = pl.read_csv(str(path))
    assert [json.loads(value) for value in restored["UID"]] == [[2, 3], [5]]

def test_a_run_records_its_contract_once_and_again_only_when_the_terms_change(tmp_path):
    """The contract is written once per run and rewritten only when its terms change."""
    from types import SimpleNamespace
    from Library.Logging import LoggingAPI
    from Library.Universe.Contract import ContractAPI
    from Library.Universe.Security import SecurityAPI
    from Library.Universe.Ticker import ContractType
    from Library.Utility.IO import read_yaml
    contract = SecurityAPI(Ticker="EURUSD", Provider="Spotware(cTrader)", Type=ContractType.Spot, Contract=ContractAPI(SwapLong=-2.445)).Contract
    system = SimpleNamespace(_security_=SimpleNamespace(Contract=contract), _run_=tmp_path, _contract_snapshot_=None, _log_=LoggingAPI(), _several_=False, INPUT=SystemAPI.INPUT, CONTRACT=SystemAPI.CONTRACT)
    path = tmp_path / SystemAPI.INPUT / SystemAPI.CONTRACT
    SystemAPI._record_contract_(system)
    assert read_yaml(path, safe=False)["SwapLong"] == -2.445
    path.write_text("untouched", encoding="utf-8")
    SystemAPI._record_contract_(system)
    assert path.read_text(encoding="utf-8") == "untouched"
    contract.SwapLong = -3.0
    SystemAPI._record_contract_(system)
    assert read_yaml(path, safe=False)["SwapLong"] == -3.0

def test_a_run_without_a_folder_records_nothing(tmp_path):
    """A run without a folder records no contract snapshot."""
    from types import SimpleNamespace
    from Library.Universe.Contract import ContractAPI
    system = SimpleNamespace(_security_=SimpleNamespace(Contract=ContractAPI()), _run_=None, _contract_snapshot_=None)
    SystemAPI._record_contract_(system)
    assert system._contract_snapshot_ is None

def _book_(*positions):
    """Build a book that holds the given positions.

    Args:
        *positions: `(UID, direction, volume, minute)` tuples.

    Returns:
        The book.
    """
    from datetime import datetime
    from Library.Book.Book import BookAPI
    from Library.Book.Position import PositionAPI
    book = BookAPI()
    for uid, direction, volume, minute in positions: book.open_position(None, PositionAPI(UID=uid, Direction=direction, Volume=volume, EntryTimestamp=datetime(2026, 10, 9, 12, minute)))
    return book

def _splitting_(system):
    """Give a stand-in system what it needs to split a net open.

    Args:
        system: The stand-in.

    Returns:
        The stand-in.
    """
    from types import MethodType
    system._trading_ = SystemAPI._trading_
    system._outlook_, system._parts_ = MethodType(SystemAPI._outlook_, system), MethodType(SystemAPI._parts_, system)
    return system

def _policy_(account_type, mode, book):
    """Build a stand-in system for the offset policy, with a book, an account type and a position mode.

    Args:
        account_type: Type of the account.
        mode: Position mode of every action.
        book: Book that every action resolves to.

    Returns:
        The stand-in system.
    """
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from Library.Book.Account import AccountAPI
    system = SimpleNamespace(_decisions_=None, _underway_=[], account=AccountAPI(AccountType=account_type), _mandate_at_=lambda action: SimpleNamespace(Index=0, Book=book, Security=None, Reads={}), _parameters_of_=lambda action: None, _position_mode_=lambda parameters=None: mode, _log_=MagicMock())
    return _splitting_(system)

def test_a_position_mode_accepts_only_the_accounts_it_can_trade_on():
    """Each position mode accepts only the account types it can trade on and maps to the account type it needs."""
    from Library.Book.Account import AccountType
    from Library.Book.Position import PositionMode
    assert [mode.name for mode in PositionMode if mode.accepts(AccountType.Netted)] == ["Netting", "Native"]
    assert [mode.name for mode in PositionMode if mode.accepts(AccountType.Hedged)] == ["Hedging", "Hybrid", "Native"]
    assert [mode.account().name for mode in PositionMode] == ["Hedged", "Netted", "Hedged", "Hedged"]

def test_a_strategy_is_refused_on_an_account_its_position_mode_cannot_trade_on():
    """Admission raises `ValueError` when the account type does not suit the position mode."""
    import pytest
    from types import SimpleNamespace
    from Library.Book.Account import AccountType
    from Library.Book.Position import PositionMode
    system = SimpleNamespace(_several_=False, _parameters_=None, _position_mode_=lambda parameters=None: PositionMode.Hybrid)
    with pytest.raises(ValueError, match="Position Mode Hybrid: Refused · Needs a Hedged account · Got Netted"): SystemAPI._admit_(system, AccountType.Netted)
    SystemAPI._admit_(system, AccountType.Hedged)

def test_each_security_is_offset_and_admitted_under_its_own_position_mode():
    """With several securities, each is offset under its own position mode, and admission refuses a netted account for the hybrid one."""
    import pytest
    from types import MethodType, SimpleNamespace
    from unittest.mock import MagicMock
    from Library.Book.Account import AccountAPI, AccountType
    from Library.Book.Position import PositionType
    from Library.Market.Price import Direction
    from Library.Protocol.Action import OpenSellPositionActionAPI
    from Library.System.Mandate import MandateAPI
    from Library.Utility.Parameter import Parameter
    mandate = lambda index, ticker, mode, book: MandateAPI(Index=index, Name=ticker, Ticker=ticker, Security=None, Parameters=Parameter({"PortfolioManagement": {"PositionMode": [mode]}}, "."), Strategy=None, Markets={}, Timeframes={}, Indicators={}, Book=book)
    mandates = [mandate(0, "EURUSD", "Native", _book_((1, Direction.Buy, 10000.0, 0))), mandate(1, "GBPUSD", "Hybrid", _book_((2, Direction.Buy, 10000.0, 0)))]
    system = SimpleNamespace(_decisions_=None, _underway_=[], account=AccountAPI(AccountType=AccountType.Hedged), mandates=mandates, _several_=True, _mandate_parameters_=[each.Parameters for each in mandates], _log_=MagicMock())
    system._mandate_at_ = MethodType(SystemAPI._mandate_at_, system)
    system._parameters_of_ = MethodType(SystemAPI._parameters_of_, system)
    system._position_mode_ = MethodType(SystemAPI._position_mode_, system)
    _splitting_(system)
    sell = lambda ticker: OpenSellPositionActionAPI(PositionType=PositionType.Normal, Volume=10000.0, StopLoss=None, TakeProfit=None, Net=True, Security=ticker)
    assert [(type(action).__name__, action.PositionID, action.Security) for action in SystemAPI._offset_(system, [sell("GBPUSD"), sell("EURUSD")])] == [("CloseBuyPositionActionAPI", 2, "GBPUSD")]
    system._log_.error.assert_called_once()
    SystemAPI._admit_(system, AccountType.Hedged)
    with pytest.raises(ValueError, match="Position Mode Hybrid: Refused · Needs a Hedged account · Got Netted"): SystemAPI._admit_(system, AccountType.Netted)

def test_a_plan_takes_the_oldest_positions_first():
    """A volume closes the oldest positions first, and what they do not hold is left over."""
    from Library.Market.Price import Direction
    book = _book_((3, Direction.Buy, 5000.0, 2), (1, Direction.Buy, 10000.0, 0), (7, Direction.Sell, 4000.0, 1))
    plan, left = book.plan(book.BuyPositions, 12000.0)
    assert ([(position.UID, volume) for position, volume in plan], left) == ([(1, 10000.0), (3, 2000.0)], 0.0)
    plan, left = book.plan(book.BuyPositions, 20000.0)
    assert ([(position.UID, volume) for position, volume in plan], left) == ([(1, 10000.0), (3, 5000.0)], 5000.0)

def test_a_hybrid_net_open_closes_the_oldest_opposite_positions_and_opens_the_remainder():
    """Under the hybrid mode a net open closes or reduces the oldest opposite positions and opens only the remainder."""
    from dataclasses import replace
    from Library.Book.Account import AccountType
    from Library.Book.Position import PositionMode, PositionType
    from Library.Market.Price import Direction
    from Library.Protocol.Action import OpenSellPositionActionAPI
    system = _policy_(AccountType.Hedged, PositionMode.Hybrid, _book_((1, Direction.Buy, 10000.0, 0), (3, Direction.Buy, 5000.0, 2)))
    sell = OpenSellPositionActionAPI(PositionType=PositionType.Normal, Volume=20000.0, StopLoss=1.8, TakeProfit=None, Net=True)
    steps = lambda actions: [(type(action).__name__, getattr(action, "PositionID", None), getattr(action, "Volume", None)) for action in actions]
    assert steps(SystemAPI._offset_(system, [sell])) == [("CloseBuyPositionActionAPI", 1, None), ("CloseBuyPositionActionAPI", 3, None), ("OpenSellPositionActionAPI", None, 5000.0)]
    assert SystemAPI._offset_(system, [sell])[-1] == replace(sell, Volume=5000.0, Net=False)
    assert steps(SystemAPI._offset_(system, [replace(sell, Volume=12000.0)])) == [("CloseBuyPositionActionAPI", 1, None), ("DecreaseBuyPositionVolumeActionAPI", 3, 3000.0)]
    assert steps(SystemAPI._offset_(system, [replace(sell, Volume=12000.0), replace(sell, Volume=4000.0)])) == [("CloseBuyPositionActionAPI", 1, None), ("DecreaseBuyPositionVolumeActionAPI", 3, 3000.0), ("CloseBuyPositionActionAPI", 3, None), ("OpenSellPositionActionAPI", None, 1000.0)]
    assert steps(SystemAPI._offset_(system, [replace(sell, Volume=1000.0, Net=False)])) == [("OpenSellPositionActionAPI", None, 1000.0)]

def test_a_net_open_is_left_to_a_netted_account_and_refused_outside_the_hybrid_mode():
    """A net open passes through on a netted account, is refused under hedging, and loses its net flag under hybrid when nothing offsets."""
    from Library.Book.Account import AccountType
    from Library.Book.Position import PositionMode, PositionType
    from Library.Market.Price import Direction
    from Library.Protocol.Action import OpenBuyPositionActionAPI, OpenSellPositionActionAPI
    book = _book_((1, Direction.Buy, 10000.0, 0))
    sell = OpenSellPositionActionAPI(PositionType=PositionType.Normal, Volume=5000.0, StopLoss=None, TakeProfit=None, Net=True)
    assert SystemAPI._offset_(_policy_(AccountType.Netted, PositionMode.Netting, book), [sell]) == [sell]
    hedging = _policy_(AccountType.Hedged, PositionMode.Hedging, book)
    assert SystemAPI._offset_(hedging, [sell]) == [] and hedging._log_.error.called
    buy = OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=5000.0, StopLoss=None, TakeProfit=None, Net=True)
    assert SystemAPI._offset_(_policy_(AccountType.Hedged, PositionMode.Hybrid, book), [buy]) == [OpenBuyPositionActionAPI(PositionType=PositionType.Normal, Volume=5000.0, StopLoss=None, TakeProfit=None)]