"""The transport between Python and the C# Connector: two shared-memory mailboxes, four named events and a heartbeat.

`TransportAPI` attaches to the objects the Connector created, sends an action and waits for it to be consumed,
receives an update and acknowledges it, and detects a dead peer by a process watchdog and by silence. It runs on Windows only
(named events through `kernel32`) and imports on every platform.
"""
import mmap
import time
import struct
import ctypes
import functools
import threading
from typing import Union

class PeerExit(SystemExit):
    """Raised in place of a normal exit when the other process is gone."""

    pass

class TransportAPI:
    """One session's channel to the Connector, named by its instance id.

    Two 4096-byte mailboxes carry a length-prefixed message each way (`update` from the Connector, `action` to it); four events
    hand them over (`ur` update ready, `uc` update consumed, `ar` action ready, `ac` action consumed); a third buffer holds each side's
    last heartbeat as a tick count.
    """

    @staticmethod
    @functools.cache
    def _kernel_():
        """
        Binds the Windows kernel calls the transport uses, once per process.

        Bound on first use rather than at import, so the package imports on every platform; the transport itself
        runs on Windows named events and fails off Windows.
        """
        import ctypes.wintypes as wt
        kernel = ctypes.windll.kernel32
        kernel.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
        kernel.CreateEventW.restype = wt.HANDLE
        kernel.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
        kernel.OpenEventW.restype = wt.HANDLE
        kernel.SetEvent.argtypes = [wt.HANDLE]
        kernel.SetEvent.restype = wt.BOOL
        kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        kernel.WaitForSingleObject.restype = wt.DWORD
        kernel.CloseHandle.argtypes = [wt.HANDLE]
        kernel.CloseHandle.restype = wt.BOOL
        kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel.OpenProcess.restype = wt.HANDLE
        kernel.GetTickCount64.argtypes = []
        kernel.GetTickCount64.restype = ctypes.c_uint64
        return kernel

    _INFINITE_ = 0xFFFFFFFF
    _SYNCHRONIZE_ = 0x00100000
    _EVENT_ACCESS_ = 0x00100000 | 0x0002
    _WAIT_TIMEOUT_ = 0x00000102
    _BUF_SIZE_ = 4096
    _POLL_MS_ = 500
    _LENGTH_ = struct.Struct('<I')
    _BEAT_ = struct.Struct('<q')

    def __init__(self, iid: str, create: bool = False, timeout: float = 0.0) -> None:
        """Attaches to the session's shared memory and opens or creates its events.

        Args:
            iid: The instance id that names every object (`cAlgo_<iid>_...`).
            create: Whether to create the events rather than open the ones the other side created.
            timeout: The seconds of peer silence after which a wait raises `PeerExit`; 0 disables it.
        """
        self._iid_: str = iid
        self._timeout_: float = timeout
        self._closed_: bool = False
        self._peer_dead_: threading.Event = threading.Event()
        prefix = f"cAlgo_{iid}"
        self._update_buf_ = mmap.mmap(-1, self._BUF_SIZE_, f"{prefix}_update")
        self._action_buf_ = mmap.mmap(-1, self._BUF_SIZE_, f"{prefix}_action")
        self._beat_buf_ = mmap.mmap(-1, 2 * self._BEAT_.size, f"{prefix}_beat")
        if create:
            self._ur_ = self._kernel_().CreateEventW(None, False, False, f"{prefix}_ur")
            self._uc_ = self._kernel_().CreateEventW(None, False, False, f"{prefix}_uc")
            self._ar_ = self._kernel_().CreateEventW(None, False, False, f"{prefix}_ar")
            self._ac_ = self._kernel_().CreateEventW(None, False, False, f"{prefix}_ac")
        else:
            self._ur_ = self._kernel_().OpenEventW(self._EVENT_ACCESS_, False, f"{prefix}_ur")
            self._uc_ = self._kernel_().OpenEventW(self._EVENT_ACCESS_, False, f"{prefix}_uc")
            self._ar_ = self._kernel_().OpenEventW(self._EVENT_ACCESS_, False, f"{prefix}_ar")
            self._ac_ = self._kernel_().OpenEventW(self._EVENT_ACCESS_, False, f"{prefix}_ac")

    @staticmethod
    def _write_(buf: mmap.mmap, data: bytes) -> None:
        """Writes a length-prefixed message at the start of a mailbox.

        Args:
            buf: The mailbox.
            data: The message.

        Raises:
            ValueError: If the message does not fit the mailbox.
        """
        if len(data) + 4 > TransportAPI._BUF_SIZE_:
            raise ValueError(f"Message too large: {len(data)} bytes exceeds buffer capacity of {TransportAPI._BUF_SIZE_ - 4}")
        buf.seek(0)
        buf.write(TransportAPI._LENGTH_.pack(len(data)))
        buf.write(data)

    @staticmethod
    def _read_(buf: mmap.mmap) -> bytes:
        """Reads the length-prefixed message at the start of a mailbox.

        Args:
            buf: The mailbox.

        Returns:
            The message.
        """
        buf.seek(0)
        size = TransportAPI._LENGTH_.unpack(buf.read(4))[0]
        return buf.read(size)

    def bound(self) -> bool:
        """Tells whether all four events exist."""
        return all((self._ur_, self._uc_, self._ar_, self._ac_))

    def beat(self) -> None:
        """Writes this side's heartbeat: the current tick count in its slot of the beat buffer."""
        self._BEAT_.pack_into(self._beat_buf_, self._BEAT_.size, self._kernel_().GetTickCount64())

    def silence(self) -> float:
        """Measures how long the peer's heartbeat has been still.

        Returns:
            The seconds since the peer's last beat, 0 before it has beaten.
        """
        peer = self._BEAT_.unpack_from(self._beat_buf_, 0)[0]
        return (self._kernel_().GetTickCount64() - peer) / 1000.0 if peer > 0 else 0.0

    def _wait_(self, handle, timeout: Union[float, None] = None) -> None:
        """Waits for an event, beating while it waits.

        The wait runs in slices of `_POLL_MS_` so that closing, a dead peer, the deadline and silence are noticed.

        Args:
            handle: The event.
            timeout: The seconds to wait, or `None` without limit.

        Raises:
            SystemExit: If the transport is closed or the wait fails.
            PeerExit: If the peer's process exited or it has been silent past the transport's timeout.
            TimeoutError: If the deadline passes first.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if self._closed_:
                raise SystemExit("Transport closed")
            if self._peer_dead_.is_set():
                raise PeerExit("Peer process exited")
            self.beat()
            result = self._kernel_().WaitForSingleObject(handle, self._POLL_MS_)
            if result == 0:
                return
            if result == self._WAIT_TIMEOUT_:
                if deadline is not None and time.monotonic() >= deadline: raise TimeoutError(f"Transport Wait: Failed · No peer message within {timeout:g}s")
                if self._timeout_ > 0 and (silent := self.silence()) > self._timeout_: raise PeerExit(f"Peer silent for {silent:.0f}s")
                continue
            raise SystemExit(f"WaitForSingleObject failed: {result}")

    def send(self, data: bytes) -> None:
        """Sends an action and waits until the peer has consumed it.

        Args:
            data: The message.

        Raises:
            SystemExit: If the transport is closed.
            PeerExit: If the peer is gone while waiting.
            ValueError: If the message does not fit the mailbox.
        """
        if self._closed_:
            raise SystemExit("Transport closed")
        self._write_(self._action_buf_, data)
        self._kernel_().SetEvent(self._ar_)
        self._wait_(self._ac_)

    def receive(self, timeout: Union[float, None] = None) -> bytes:
        """Waits for an update, reads it and acknowledges it.

        Args:
            timeout: The seconds to wait, or `None` without limit.

        Returns:
            The message.

        Raises:
            SystemExit: If the transport is closed.
            PeerExit: If the peer is gone while waiting.
            TimeoutError: If no update arrives in time.
        """
        if self._closed_:
            raise SystemExit("Transport closed")
        self._wait_(self._ur_, timeout)
        data = self._read_(self._update_buf_)
        self._kernel_().SetEvent(self._uc_)
        return data

    def watchdog(self, peer_pid: int) -> None:
        """Starts a daemon thread that marks the peer dead when its process exits.

        Args:
            peer_pid: The peer's process id; nothing starts when the process cannot be opened.
        """
        handle = self._kernel_().OpenProcess(self._SYNCHRONIZE_, False, peer_pid)
        if not handle:
            return
        def _watch_():
            """Blocks until the peer process exits, then flags it dead."""
            self._kernel_().WaitForSingleObject(handle, self._INFINITE_)
            self._kernel_().CloseHandle(handle)
            self._peer_dead_.set()
        t = threading.Thread(target=_watch_, name="Watchdog", daemon=True)
        t.start()

    @classmethod
    def stop(cls, iid: str) -> bool:
        """Signals the session's stop event.

        Args:
            iid: The instance id.

        Returns:
            Whether the event existed and was set.
        """
        handle = cls._kernel_().OpenEventW(cls._EVENT_ACCESS_, False, f"cAlgo_{iid}_stop")
        if not handle: return False
        try: return bool(cls._kernel_().SetEvent(handle))
        finally: cls._kernel_().CloseHandle(handle)

    def close(self) -> None:
        """Closes the events and the shared memory; closing twice does nothing."""
        if self._closed_:
            return
        self._closed_ = True
        for h in (self._ur_, self._uc_, self._ar_, self._ac_):
            if h:
                self._kernel_().CloseHandle(h)
        for buf in (self._update_buf_, self._action_buf_, self._beat_buf_):
            if buf:
                buf.close()

__all__ = ["TransportAPI", "PeerExit"]