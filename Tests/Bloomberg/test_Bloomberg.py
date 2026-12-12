import sys
import types
import threading
import subprocess
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

try:
    import xbbg
except ImportError:
    xbbg = types.ModuleType("xbbg")
    xbbg.blp = MagicMock()
    sys.modules["xbbg"] = xbbg

from Library.Database.Dataframe import pd, pl
from Library.Logging import VerboseLevel
from Library.Utility.Path import traceback_root
from Library.Utility.Typing import MISSING
from Library.Bloomberg import BloombergAPI, ReferenceAPI, HistoricalAPI, IntradayAPI, QueryAPI, StreamingAPI
from Library.Bloomberg import Main
from Library.Bloomberg.Bloomberg import Call

def test_wiring():
    bbg = BloombergAPI()
    assert isinstance(bbg.reference, ReferenceAPI)
    assert isinstance(bbg.historical, HistoricalAPI)
    assert isinstance(bbg.intraday, IntradayAPI)
    assert isinstance(bbg.query, QueryAPI)
    assert isinstance(bbg.streaming, StreamingAPI)
    assert not bbg.remote()

def test_reference_fetch_single_args_and_polars_backend():
    engine = MagicMock()
    engine.bdp.return_value = pl.DataFrame({"ticker": ["AAPL US Equity"], "field": ["PX_LAST"], "value": [100.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        df = BloombergAPI(legacy=False).reference.fetch("AAPL US Equity", "PX_LAST")
    args, kwargs = engine.bdp.call_args
    assert args == ("AAPL US Equity", "PX_LAST")
    assert kwargs["backend"] == "polars"
    assert len(df) == 1

def test_reference_fetch_list_args_and_legacy_pandas_backend():
    engine = MagicMock()
    engine.bdp.return_value = pl.DataFrame({"ticker": ["A", "B"], "field": ["PX_LAST", "PX_LAST"], "value": [1.0, 2.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI(legacy=True).reference.fetch(["A", "B"], ["PX_LAST", "NAME"])
    args, kwargs = engine.bdp.call_args
    assert args == (["A", "B"], ["PX_LAST", "NAME"])
    assert kwargs["backend"] == "pandas"

def test_reference_bulk_calls_bds():
    engine = MagicMock()
    engine.bds.return_value = pl.DataFrame({"ticker": ["SPX Index"], "field": ["INDX_MEMBERS"], "member": ["AAPL"]})
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI().reference.bulk("SPX Index", "INDX_MEMBERS")
    args, kwargs = engine.bds.call_args
    assert args == ("SPX Index", "INDX_MEMBERS")

def test_historical_fetch_calls_bdh():
    engine = MagicMock()
    engine.bdh.return_value = pl.DataFrame({"ticker": ["SPX Index"], "date": ["2024-01-02"], "field": ["PX_LAST"], "value": [1.1]})
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI().historical.fetch("SPX Index", "PX_LAST", start="2024-01-01", stop="2024-01-31")
    args, kwargs = engine.bdh.call_args
    assert args == ("SPX Index", "PX_LAST", "2024-01-01", "2024-01-31")
    assert kwargs["Per"] == "D"

def test_historical_fetch_defaults_stop_to_today_and_maps_timeframe():
    engine = MagicMock()
    engine.bdh.return_value = pl.DataFrame({"ticker": ["SPX Index"], "date": ["2024-01-05"], "field": ["PX_LAST"], "value": [1.1]})
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI().historical.fetch("SPX Index", "PX_LAST", start="2024-01-01", timeframe="WEEKLY")
    args, kwargs = engine.bdh.call_args
    assert args == ("SPX Index", "PX_LAST", "2024-01-01", "today")
    assert kwargs["Per"] == "W"

def test_intraday_bars_calls_bdib():
    engine = MagicMock()
    engine.bdib.return_value = pl.DataFrame({"time": ["2024-01-15T10:00"], "close": [1.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI().intraday.bars("TSLA US Equity", dt="2024-01-15", interval=5)
    args, kwargs = engine.bdib.call_args
    assert kwargs["dt"] == "2024-01-15" and kwargs["interval"] == 5

def test_intraday_ticks_calls_bdtick_over_range():
    engine = MagicMock()
    engine.bdtick.return_value = pl.DataFrame({"time": ["2024-01-15T10:00:00"], "value": [1.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI().intraday.ticks("TSLA US Equity", "2024-01-15 09:30", "2024-01-15 16:00")
    args, kwargs = engine.bdtick.call_args
    assert args == ("TSLA US Equity", "2024-01-15 09:30", "2024-01-15 16:00")
    assert kwargs["event_types"] == ["TRADE"]

def test_intraday_ticks_wraps_string_event_types_in_list():
    engine = MagicMock()
    engine.bdtick.return_value = pl.DataFrame({"time": ["2024-01-15T10:00:00"], "value": [1.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI().intraday.ticks("TSLA US Equity", "2024-01-15 09:30", "2024-01-15 16:00", event_types="BID")
        BloombergAPI().intraday.ticks("TSLA US Equity", "2024-01-15 09:30", "2024-01-15 16:00", event_types=["BID", "ASK"])
    first, second = engine.bdtick.call_args_list
    assert first.kwargs["event_types"] == ["BID"]
    assert second.kwargs["event_types"] == ["BID", "ASK"]

def test_streaming_subscribe_backend_and_limit():
    engine = MagicMock()
    engine.stream.return_value = iter([pl.DataFrame({"value": [1.0]}), pl.DataFrame({"value": [2.0]}), pl.DataFrame({"value": [3.0]})])
    received = []
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI().streaming.subscribe("AAPL US Equity", "LAST_PRICE", callback=received.append, limit=2)
    args, kwargs = engine.stream.call_args
    assert args == ("AAPL US Equity", "LAST_PRICE")
    assert kwargs["backend"] == "polars"
    assert len(received) == 2

def test_query_execute_calls_bql():
    engine = MagicMock()
    engine.bql.return_value = pl.DataFrame({"ID": ["AAPL US Equity"], "px_last": [100.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI().query.execute("get(px_last) for(['AAPL US Equity'])")
    args, kwargs = engine.bql.call_args
    assert args == ("get(px_last) for(['AAPL US Equity'])",)

def _serve_(engine, port, token):
    server = BloombergAPI()
    with patch.object(xbbg, "blp", engine, create=True):
        threading.Thread(target=lambda: server.serve(port=port, token=token), daemon=True).start()
    return server

def test_remote_roundtrip_over_loopback():
    engine = MagicMock()
    engine.bdp.return_value = pl.DataFrame({"ticker": ["AAPL US Equity"], "field": ["PX_LAST"], "value": [100.0]})
    engine.bdh.return_value = pl.DataFrame({"ticker": ["SPX Index"], "date": ["2024-01-02"], "field": ["PX_LAST"], "value": [1.1]})
    with patch.object(xbbg, "blp", engine, create=True):
        _serve_(engine, port=55565, token="secret")
        client = BloombergAPI(host="127.0.0.1", port=55565, token="secret", timeout=10)
        try:
            df = client.reference.fetch("AAPL US Equity", "PX_LAST")
            legacy = client.reference.fetch("AAPL US Equity", "PX_LAST", legacy=True)
            client.historical.fetch("SPX Index", "PX_LAST", start=date(2024, 1, 1), stop=date(2024, 1, 31))
        finally:
            client.disconnect()
    assert isinstance(df, pl.DataFrame) and df["value"][0] == 100.0
    assert isinstance(legacy, pd.DataFrame) and len(legacy) == 1
    assert engine.bdp.call_args.kwargs["backend"] == "polars"
    args, kwargs = engine.bdh.call_args
    assert args == ("SPX Index", "PX_LAST", "2024-01-01", "2024-01-31")
    assert kwargs["Per"] == "D"

def test_remote_rejects_invalid_token_and_relays_errors():
    engine = MagicMock()
    engine.bdp.return_value = pl.DataFrame({"ticker": ["AAPL US Equity"], "field": ["PX_LAST"], "value": [100.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        _serve_(engine, port=55566, token="secret")
        client = BloombergAPI(host="127.0.0.1", port=55566, token="wrong", timeout=10)
        try:
            with pytest.raises(RuntimeError, match="Invalid Token"):
                client.reference.fetch("AAPL US Equity", "PX_LAST")
        finally:
            client.disconnect()
    assert not engine.bdp.called

def test_remote_whitelist_allows_and_blacklist_rejects():
    engine = MagicMock()
    engine.bdp.return_value = pl.DataFrame({"ticker": ["AAPL US Equity"], "field": ["PX_LAST"], "value": [100.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        threading.Thread(target=lambda: BloombergAPI().serve(port=55568, whitelist=["127.0.0.1"]), daemon=True).start()
        threading.Thread(target=lambda: BloombergAPI().serve(port=55569, blacklist=["127.0.0.1"]), daemon=True).start()
        threading.Thread(target=lambda: BloombergAPI().serve(port=55570, whitelist=["10.0.0.9"]), daemon=True).start()
        allowed = BloombergAPI(host="127.0.0.1", port=55568, timeout=10)
        blacklisted = BloombergAPI(host="127.0.0.1", port=55569, timeout=10)
        unlisted = BloombergAPI(host="127.0.0.1", port=55570, timeout=10)
        try:
            df = allowed.reference.fetch("AAPL US Equity", "PX_LAST")
            with pytest.raises(RuntimeError, match="Blacklisted"):
                blacklisted.reference.fetch("AAPL US Equity", "PX_LAST")
            with pytest.raises(RuntimeError, match="Whitelisted"):
                unlisted.reference.fetch("AAPL US Equity", "PX_LAST")
        finally:
            allowed.disconnect()
            blacklisted.disconnect()
            unlisted.disconnect()
    assert isinstance(df, pl.DataFrame) and len(df) == 1

def test_remote_streaming_roundtrip_over_pub_sub():
    engine = MagicMock()
    engine.stream.return_value = iter([pl.DataFrame({"value": [1.0]}), pl.DataFrame({"value": [2.0]}), pl.DataFrame({"value": [3.0]})])
    received = []
    with patch.object(xbbg, "blp", engine, create=True):
        _serve_(engine, port=55571, token="secret")
        client = BloombergAPI(host="127.0.0.1", port=55571, token="secret", timeout=10)
        try:
            client.streaming.subscribe("AAPL US Equity", "LAST_PRICE", callback=received.append, limit=2)
        finally:
            client.disconnect()
    args, kwargs = engine.stream.call_args
    assert args == (["AAPL US Equity"], ["LAST_PRICE"]) or args == ("AAPL US Equity", "LAST_PRICE")
    assert kwargs["backend"] == "polars"
    assert len(received) == 2
    assert all(isinstance(update, pl.DataFrame) for update in received)

def test_remote_endless_streaming_stops_on_unsubscribe():
    engine = MagicMock()
    engine.stream.return_value = iter([pl.DataFrame({"value": [float(i)]}) for i in range(100)])
    received = []
    with patch.object(xbbg, "blp", engine, create=True):
        _serve_(engine, port=55572, token="secret")
        client = BloombergAPI(host="127.0.0.1", port=55572, token="secret", timeout=10)
        try:
            client.streaming.subscribe("AAPL US Equity", "LAST_PRICE", callback=received.append, limit=3)
        finally:
            client.disconnect()
    assert len(received) == 3

def test_remote_connect_raises_when_server_is_down():
    with patch.object(BloombergAPI, "_PING_", 1):
        client = BloombergAPI(host="127.0.0.1", port=55599)
        try:
            with pytest.raises(ConnectionError, match="Server Unreachable"):
                client.reference.fetch("AAPL US Equity", "PX_LAST")
        finally:
            client.disconnect()

def test_engine_call_lists_the_sub_api_functions():
    assert Call.names() == ["bdp", "bds", "bdh", "bdib", "bdtick", "bql"]

@pytest.mark.parametrize("name", Call.names())
def test_dispatch_serves_every_engine_call(name):
    engine = MagicMock()
    getattr(engine, name).return_value = pl.DataFrame({"value": [1.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        payload = BloombergAPI()._dispatch_(name, ["A"], {})
    args, kwargs = getattr(engine, name).call_args
    assert args == ("A",) and kwargs["backend"] == "polars"
    assert BloombergAPI().deserialize(payload)["value"][0] == 1.0

@pytest.mark.parametrize("name", ["connect", "stream", "ping", "__class__", "BDP", "bdp ", "bd", ["bdp"]])
def test_dispatch_refuses_names_outside_the_allow_list(name):
    engine = MagicMock()
    with patch.object(xbbg, "blp", engine, create=True):
        with pytest.raises(PermissionError, match="Call Not Allowed"):
            BloombergAPI()._dispatch_(name, [], {})
    assert not engine.method_calls

def test_local_calls_stay_unrestricted():
    engine = MagicMock()
    with patch.object(xbbg, "blp", engine, create=True):
        BloombergAPI()._call_("connect")
    assert engine.connect.called

def test_remote_refuses_calls_outside_the_allow_list():
    engine = MagicMock()
    engine.bdp.return_value = pl.DataFrame({"ticker": ["AAPL US Equity"], "field": ["PX_LAST"], "value": [100.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        _serve_(engine, port=55573, token="secret")
        client = BloombergAPI(host="127.0.0.1", port=55573, token="secret", timeout=10)
        try:
            with pytest.raises(RuntimeError, match="Call Not Allowed · connect"):
                client.connect()._request_("connect")
            assert len(client.reference.fetch("AAPL US Equity", "PX_LAST")) == 1
        finally:
            client.disconnect()
    assert not engine.connect.called

def _launch_(arguments: list):
    with patch.object(BloombergAPI, "serve", autospec=True) as serve, patch.object(Main, "LoggingAPI") as logging:
        code = Main.BloombergCommandAPI().main(arguments)
    return code, serve, logging.return_value

def test_launcher_forwards_every_flag_to_serve():
    code, serve, log = _launch_(["--port", "5555", "--token", "secret", "--bind", "0.0.0.0", "--whitelist", "10.0.0.7", "10.0.0.8",
                                 "--blacklist", "10.0.0.9", "--console", "Warning", "--file", "Info"])
    assert code == 0
    serve.assert_called_once()
    assert serve.call_args.kwargs == {"port": 5555, "token": "secret", "whitelist": ["10.0.0.7", "10.0.0.8"], "blacklist": ["10.0.0.9"], "bind": "0.0.0.0"}
    log.console.set_level.assert_called_once_with(VerboseLevel.Warning)
    log.file.set_level.assert_called_once_with(VerboseLevel.Info)
    assert log.__enter__.called and log.__exit__.called

def test_launcher_binds_to_loopback_without_filters_by_default():
    code, serve, log = _launch_(["--port", "5555", "--token", "secret"])
    assert code == 0
    kwargs = serve.call_args.kwargs
    assert kwargs["whitelist"] is MISSING and kwargs["blacklist"] is MISSING and kwargs["bind"] == "127.0.0.1"
    log.console.set_level.assert_called_once_with(VerboseLevel.Info)
    log.file.set_level.assert_called_once_with(VerboseLevel.Debug)

@pytest.mark.parametrize("arguments", [["--token", "secret"], ["--port", "abc", "--token", "secret"], ["--port", "5555", "--token", "secret", "--whitelist"],
                                       ["--port", "5555", "--token", "secret", "--console", "Loud"]])
def test_launcher_rejects_invalid_arguments(arguments):
    with pytest.raises(SystemExit) as raised:
        _launch_(arguments)
    assert raised.value.code == 2

@pytest.mark.parametrize("token", [[], ["--token", ""]])
def test_launcher_refuses_to_serve_without_a_token(capsys, token):
    code, serve, log = _launch_(["--port", "5555", *token, "--whitelist", "127.0.0.1"])
    assert code == 1
    assert not serve.called and not log.__enter__.called
    assert "Rejected · Unprotected Server · Pass --token" in capsys.readouterr().out

def test_launcher_runs_as_a_module():
    result = subprocess.run([sys.executable, "-m", "Library.Bloomberg.Main", "--port", "5555"], cwd=str(traceback_root()), capture_output=True,
                            text=True, encoding="utf-8", timeout=120)
    assert result.returncode == 1
    assert "Rejected · Unprotected Server · Pass --token" in result.stdout

def test_launcher_serves_engine_calls_and_refuses_others_over_loopback():
    engine = MagicMock()
    engine.bdp.return_value = pl.DataFrame({"ticker": ["AAPL US Equity"], "field": ["PX_LAST"], "value": [100.0]})
    with patch.object(xbbg, "blp", engine, create=True):
        threading.Thread(target=lambda: Main.BloombergCommandAPI().main(["--port", "55574", "--token", "secret"]), daemon=True).start()
        client = BloombergAPI(host="127.0.0.1", port=55574, token="secret", timeout=10)
        try:
            with pytest.raises(RuntimeError, match="Call Not Allowed · connect"):
                client.connect()._request_("connect")
            assert len(client.reference.fetch("AAPL US Equity", "PX_LAST")) == 1
        finally:
            client.disconnect()
    assert not engine.connect.called