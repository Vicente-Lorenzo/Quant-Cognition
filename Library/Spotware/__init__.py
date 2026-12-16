"""The cTrader Open API client: a session over TLS with sub-APIs for the universe, market data, streaming, the book and execution.

`SpotwareAPI` is the entry point; `UniverseAPI`, `MarketAPI`, `StreamingAPI`, `BookAPI` and `ExecutionAPI` are its sub-APIs, each returning columnar frames.
`ClientAPI` and `ProtocolAPI` carry the messages, `TokenAPI` the OAuth tokens and `Messages` the protocol schemas.
"""
from Library.Spotware.Universe import UniverseAPI
from Library.Spotware.Market import MarketAPI
from Library.Spotware.Streaming import StreamingAPI
from Library.Spotware.Book import BookAPI
from Library.Spotware.Execution import ExecutionAPI
from Library.Spotware.Spotware import SpotwareAPI

__all__ = [
    "UniverseAPI",
    "MarketAPI",
    "StreamingAPI",
    "BookAPI",
    "ExecutionAPI",
    "SpotwareAPI"
]