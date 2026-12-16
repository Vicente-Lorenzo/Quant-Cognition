"""A payload handed to exactly one process through a Windows named pipe: `PipeAPI`.

The bytes never touch the disk: a set of server threads keeps pipe instances open, and only the client whose process
id was admitted receives the payload; every other client is closed unanswered and counted as refused. Windows only;
the kernel calls go through `ctypes`, so nothing beyond the standard library is needed.
"""
import uuid
import ctypes
import threading
from typing import Union
from typing_extensions import Self

from Library.Utility.Runtime import is_windows
from Library.Utility.Typing import MISSING, Missing

class PipeAPI:
    """A named pipe that serves one payload to the admitted process id only.

    `start` opens `depth` pipe instances, each served by a daemon thread; `admit` names the process allowed to read,
    which is usually known only after it was launched with the pipe's path. A client that connects before `admit`
    waits up to `timeout` seconds for it. Remote clients are rejected by the pipe itself. Usable as a context manager.
    """

    def __init__(self, payload: bytes, *, name: Union[str, Missing] = MISSING, timeout: float = 30.0, depth: int = 4) -> None:
        """
        Args:
            payload: The bytes every admitted connection receives.
            name: The pipe name under `\\\\.\\pipe\\`; a random one when omitted, so the path cannot be guessed.
            timeout: Seconds a connection waits for `admit`, and roughly the most `stop` waits for the threads.
            depth: The pipe instances, and serving threads, kept open at once.
        """
        self._payload_ = payload
        self._path_ = rf"\\.\pipe\{name or uuid.uuid4().hex}"
        self._timeout_ = timeout
        self._depth_ = depth
        self._admitted_: Union[int, None] = None
        self._known_ = threading.Event()
        self._stopped_ = threading.Event()
        self._lock_ = threading.Lock()
        self._threads_: list[threading.Thread] = []
        self._served_ = 0
        self._refused_ = 0
        self._kernel_ = None

    @property
    def Path(self) -> str:
        """Returns the pipe's path, `\\\\.\\pipe\\<name>`, for the client to open."""
        return self._path_

    @property
    def Served(self) -> int:
        """Returns how many connections received the payload."""
        return self._served_

    @property
    def Refused(self) -> int:
        """Returns how many connections were closed unanswered: not admitted, not identified in time, or after stop."""
        return self._refused_

    @staticmethod
    def _kernel32_():
        """Loads kernel32 with the argument and return types of the pipe calls declared.

        Declared types keep 64-bit handles from being truncated to a C int.
        """
        # Imported here, never at module level: older interpreters raise on importing ctypes.wintypes off Windows
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateNamedPipeW.restype = wintypes.HANDLE
        kernel.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        kernel.GetNamedPipeClientProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
        kernel.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        kernel.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        return kernel

    def _create_(self, first: bool = False):
        """Creates one outbound pipe instance.

        Flags: `PIPE_ACCESS_OUTBOUND` (0x2), `FILE_FLAG_FIRST_PIPE_INSTANCE` (0x80000) on the first so creation fails if
        another process already owns the name, `PIPE_REJECT_REMOTE_CLIENTS` (0x8), unlimited instances (255) and
        4 KB buffers.

        Args:
            first: Whether this is the first instance of the name.

        Returns:
            The pipe handle.

        Raises:
            OSError: The instance could not be created.
        """
        # Imported here, never at module level: older interpreters raise on importing ctypes.wintypes off Windows
        from ctypes import wintypes
        handle = self._kernel_.CreateNamedPipeW(self._path_, 0x2 | (0x80000 if first else 0), 0x8, 255, 4096, 4096, 0, None)
        if handle in (None, wintypes.HANDLE(-1).value): raise OSError(f"Pipe Operation: Failed · Error {ctypes.get_last_error()} ({self._path_})")
        return handle

    def _answer_(self, handle, connected: bool) -> None:
        """Writes the payload to a connected client whose process id is the admitted one, refuses any other, and closes the handle.

        Args:
            handle: The pipe instance a client connected to.
            connected: Whether the connection succeeded.
        """
        # Imported here, never at module level: older interpreters raise on importing ctypes.wintypes off Windows
        from ctypes import wintypes
        client = wintypes.ULONG()
        # Short-circuits: the client is identified only once connected and once `admit` named a process (or stop woke the wait)
        known = connected and self._known_.wait(self._timeout_) and self._kernel_.GetNamedPipeClientProcessId(handle, ctypes.byref(client))
        if known and not self._stopped_.is_set() and client.value == self._admitted_:
            written = wintypes.DWORD()
            self._kernel_.WriteFile(handle, self._payload_, len(self._payload_), ctypes.byref(written), None)
            # Flushing blocks until the client has read the bytes, so closing next cannot discard them
            self._kernel_.FlushFileBuffers(handle)
            with self._lock_: self._served_ += 1
        else:
            with self._lock_: self._refused_ += 1
        self._kernel_.CloseHandle(handle)

    def _spare_(self):
        """Creates the next pipe instance for a serving thread, or returns None, ending that thread, when it fails."""
        try: return self._create_()
        except OSError: return None

    def _serve_(self, handle) -> None:
        """A serving thread: waits for a client on its instance, answers it, and replaces the instance until stopped.

        Args:
            handle: The first pipe instance this thread serves.
        """
        while handle is not None:
            # Error 535 (ERROR_PIPE_CONNECTED): the client connected between creation and this call, still a connection
            connected = bool(self._kernel_.ConnectNamedPipe(handle, None)) or ctypes.get_last_error() == 535
            if self._stopped_.is_set():
                self._kernel_.CloseHandle(handle)
                return
            self._answer_(handle, connected)
            handle = None if self._stopped_.is_set() else self._spare_()

    def _wake_(self) -> None:
        """Connects and disconnects a throwaway client (`GENERIC_READ`, `OPEN_EXISTING`) to release one thread blocked in `ConnectNamedPipe`."""
        # Imported here, never at module level: older interpreters raise on importing ctypes.wintypes off Windows
        from ctypes import wintypes
        handle = self._kernel_.CreateFileW(self._path_, 0x80000000, 0, None, 3, 0, None)
        if handle not in (None, wintypes.HANDLE(-1).value): self._kernel_.CloseHandle(handle)

    def admit(self, pid: int) -> None:
        """Names the one process id allowed to receive the payload and releases the connections waiting for it.

        Admit the process that opens the pipe, which is not always the one launched: a virtual environment's
        `python.exe` on Windows is a launcher that runs the base interpreter as its child, so the id `Popen` returns for
        it never reads; launch `sys._base_executable` instead, or admit the child.

        Args:
            pid: The process id of the client that opens the pipe.
        """
        self._admitted_ = pid
        self._known_.set()

    def start(self) -> Self:
        """Creates the pipe instances and starts one daemon thread per instance; a stopped pipe starts again.

        Returns:
            The pipe itself, for chaining and `with`.

        Raises:
            OSError: Not on Windows, or an instance could not be created (the name is taken, for one).
        """
        if not is_windows(): raise OSError("Pipe Operation: Failed · Named pipes need Windows")
        self._kernel_ = self._kernel32_()
        # A previous `stop` set both events; a process admitted before stays admitted
        self._stopped_.clear()
        if self._admitted_ is None: self._known_.clear()
        handles = [self._create_(first=True), *(self._create_() for _ in range(self._depth_ - 1))]
        self._threads_ = [threading.Thread(target=self._serve_, args=(handle,), name="PipeAPI", daemon=True) for handle in handles]
        for thread in self._threads_: thread.start()
        return self

    def stop(self) -> None:
        """Stops serving: refuses anything still waiting and wakes the blocked threads, for at most about `timeout` seconds."""
        if not self._threads_: return
        self._stopped_.set()
        # Releases connections waiting for `admit`, which then see the stop and refuse
        self._known_.set()
        # A thread blocked in ConnectNamedPipe only returns when a client connects, so each round connects one throwaway client
        for _ in range(int(self._timeout_ / 0.05)):
            alive = [thread for thread in self._threads_ if thread.is_alive()]
            if not alive: break
            self._wake_()
            alive[0].join(0.05)
        self._threads_ = []

    def __enter__(self) -> Self:
        """Starts the pipe; see `start`."""
        return self.start()

    def __exit__(self, *_) -> None:
        """Stops the pipe; see `stop`."""
        self.stop()