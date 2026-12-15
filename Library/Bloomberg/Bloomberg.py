"""Main Bloomberg interface backed by the xbbg 1.4.1 engine with optional ZMQ remote calls."""
from Library.Database.Dataframe import DataframeAPI, pd, pl
from Library.Utility.Enumeration import EnumerationAPI
from Library.Utility.Remote import RemoteAPI
from Library.Utility.Service import ServiceAPI
from Library.Utility.Typing import MISSING, Missing
from Library.Bloomberg.Reference import ReferenceAPI
from Library.Bloomberg.Historical import HistoricalAPI
from Library.Bloomberg.Intraday import IntradayAPI
from Library.Bloomberg.Query import QueryAPI
from Library.Bloomberg.Streaming import StreamingAPI

class Call(EnumerationAPI):
    """
    The engine calls a server runs for remote clients: the six xbbg functions the sub-APIs use.

    Member names mirror xbbg verbatim, hence lowercase. Without the allow-list a client could name any
    callable xbbg.blp exposes and pass it its own arguments.
    """

    bdp = "bdp"
    bds = "bds"
    bdh = "bdh"
    bdib = "bdib"
    bdtick = "bdtick"
    bql = "bql"

class BloombergAPI(RemoteAPI, DataframeAPI):
    """
    Main Bloomberg interface.

    Groups the Reference, Historical, Intraday, Query and Streaming sub-APIs and dispatches their
    engine calls through a single mode-aware channel provided by RemoteAPI:
    - Local mode (default): calls the xbbg 1.4.1 Rust engine next to a logged-in Bloomberg Terminal.
    - Remote mode (host and port given): ships each call as a JSON envelope to a serve() peer over
      ZMQ REQ/REP and rebuilds the resulting frame from Arrow IPC bytes, so neither xbbg nor the
      Bloomberg runtime is needed on the client machine.
    serve(port, token, whitelist, blacklist, bind) turns a local interface into the server side, with
    optional shared-secret and client-address filtering, bound to loopback unless widened (inherited
    from RemoteAPI); it runs only the engine calls listed in Call. Main.py is its command-line launcher.
    xbbg opens the underlying Bloomberg session lazily, so local connection is a lightweight state
    flag rather than an explicit session handshake.
    """

    def __init__(self, *,
                 host: str | Missing = MISSING,
                 port: int | Missing = MISSING,
                 token: str | Missing = MISSING,
                 timeout: int | Missing = MISSING,
                 legacy: bool = False) -> None:
        """
        Initializes the Bloomberg interface and its sub-APIs.

        Args:
            host: Remote server host - if given (together with port), remote mode is assumed.
            port: Remote server port.
            token: Optional shared secret expected by the remote server.
            timeout: Optional remote receive timeout in seconds (waits forever when omitted) -
                server availability is verified with a short handshake ping at connect time either way,
                raising ConnectionError immediately when the server is down.
            legacy: If True, sub-APIs default to Pandas DataFrames instead of Polars.
        """
        super().__init__(host=host, port=port, token=token, timeout=timeout, legacy=legacy)
        self.reference = ReferenceAPI(self)
        self.historical = HistoricalAPI(self)
        self.intraday = IntradayAPI(self)
        self.query = QueryAPI(self)
        self.streaming = StreamingAPI(self)

    def _backend_(self, legacy: bool | Missing) -> str:
        """Resolves the effective legacy flag to the matching xbbg output backend name."""
        return "pandas" if self.legacy(legacy) else "polars"

    def _call_(self, name: str, *args, legacy: bool | Missing = MISSING, **kwargs) -> pd.DataFrame | pl.DataFrame:
        """
        Dispatches one engine call by name - straight into xbbg locally or through RemoteAPI's JSON
        envelope with an Arrow IPC reply when remote - so the wire protocol mirrors the xbbg layout.
        Remote replies always travel as Polars Arrow IPC; the legacy conversion happens client-side.

        Args:
            name: xbbg function name (bdp, bds, bdh, bdib, bdtick, bql).
            args: Positional arguments forwarded to the xbbg function.
            legacy: If True, returns a Pandas DataFrame; if False, Polars. Defaults to the API setting.
            kwargs: Keyword arguments forwarded to the xbbg function.

        Returns:
            The frame produced by the xbbg function in the requested backend.
        """
        # An omitted option is not sent at all, so xbbg applies its own default
        kwargs = {key: value for key, value in kwargs.items() if value is not MISSING}
        if not self.remote():
            # Imported only here: a remote client has neither xbbg nor the Bloomberg runtime
            from xbbg import blp
            return getattr(blp, name)(*args, backend=self._backend_(legacy), **kwargs)
        return self.deserialize(self._request_(name, *args, **kwargs), legacy=legacy)

    def _engine_(self, service: ServiceAPI, label: str, noun: str, name: str, *args, **kwargs) -> pd.DataFrame | pl.DataFrame:
        """
        Runs one engine call for a sub-API, timing it and logging the row count under the sub-API's own logger.

        Args:
            service: The sub-API making the call, which supplies the timer and the logger.
            label: The log message's category, operation and outcome.
            noun: What the rows are called in the log message.
            name: The xbbg function name.
            args: Positional arguments forwarded to the xbbg function.
            kwargs: Keyword arguments forwarded to _call_, `legacy` included.

        Returns:
            The frame in the requested backend.
        """
        timer, df = service._fetch_(callback=lambda: self._call_(name, *args, **kwargs))
        service._log_.info(lambda: f"{label} {len(df)} {noun} ({timer.result()})")
        return df

    def _dispatch_(self, name: str, args: list, kwargs: dict) -> bytes:
        """
        Serves one remote envelope by running the local engine call and encoding the frame as Arrow IPC.

        Raises:
            PermissionError: The name is not an allowed engine call (Call); the match is exact, so case
                variants, padded names and non-strings are refused. Local calls through _call_ stay unrestricted.
        """
        if name not in Call.names(): raise PermissionError(f"Call Not Allowed · {name}")
        return self.serialize(self._call_(name, *args, legacy=False, **kwargs))

    def _publish_(self, name: str, args: list, kwargs: dict):
        """Serves one remote stream by yielding each local live update encoded as Arrow IPC bytes."""
        for update in self._stream_(*args, legacy=False):
            yield self.serialize(update)

    def _stream_(self, securities: str | list[str], fields: str | list[str], legacy: bool | Missing = MISSING):
        """Opens the live xbbg stream generator (requires the local engine - the server side when remote)."""
        if self.remote(): raise RuntimeError("Streaming requires a local interface")
        from xbbg import blp
        return blp.stream(securities, fields, backend=self._backend_(legacy))