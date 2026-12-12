import uuid
import ctypes
import threading
from ctypes import wintypes
from typing import Union
from typing_extensions import Self

from Library.Utility.Runtime import is_windows
from Library.Utility.Typing import MISSING, Missing

class PipeAPI:

    def __init__(self, payload: bytes, *, name: Union[str, Missing] = MISSING, timeout: float = 30.0, depth: int = 4) -> None:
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
        return self._path_

    @property
    def Served(self) -> int:
        return self._served_

    @property
    def Refused(self) -> int:
        return self._refused_

    @staticmethod
    def _kernel32_():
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
        handle = self._kernel_.CreateNamedPipeW(self._path_, 0x2 | (0x80000 if first else 0), 0x8, 255, 4096, 4096, 0, None)
        if handle in (None, wintypes.HANDLE(-1).value): raise OSError(f"Pipe Operation: Failed · Error {ctypes.get_last_error()} ({self._path_})")
        return handle

    def _answer_(self, handle, connected: bool) -> None:
        client = wintypes.ULONG()
        known = connected and self._known_.wait(self._timeout_) and self._kernel_.GetNamedPipeClientProcessId(handle, ctypes.byref(client))
        if known and not self._stopped_.is_set() and client.value == self._admitted_:
            written = wintypes.DWORD()
            self._kernel_.WriteFile(handle, self._payload_, len(self._payload_), ctypes.byref(written), None)
            self._kernel_.FlushFileBuffers(handle)
            with self._lock_: self._served_ += 1
        else:
            with self._lock_: self._refused_ += 1
        self._kernel_.CloseHandle(handle)

    def _spare_(self):
        try: return self._create_()
        except OSError: return None

    def _serve_(self, handle) -> None:
        while handle is not None:
            connected = bool(self._kernel_.ConnectNamedPipe(handle, None)) or ctypes.get_last_error() == 535
            if self._stopped_.is_set():
                self._kernel_.CloseHandle(handle)
                return
            self._answer_(handle, connected)
            handle = None if self._stopped_.is_set() else self._spare_()

    def _wake_(self) -> None:
        handle = self._kernel_.CreateFileW(self._path_, 0x80000000, 0, None, 3, 0, None)
        if handle not in (None, wintypes.HANDLE(-1).value): self._kernel_.CloseHandle(handle)

    def admit(self, pid: int) -> None:
        self._admitted_ = pid
        self._known_.set()

    def start(self) -> Self:
        if not is_windows(): raise OSError("Pipe Operation: Failed · Named pipes need Windows")
        self._kernel_ = self._kernel32_()
        handles = [self._create_(first=True), *(self._create_() for _ in range(self._depth_ - 1))]
        self._threads_ = [threading.Thread(target=self._serve_, args=(handle,), name="PipeAPI", daemon=True) for handle in handles]
        for thread in self._threads_: thread.start()
        return self

    def stop(self) -> None:
        if not self._threads_: return
        self._stopped_.set()
        self._known_.set()
        for _ in range(int(self._timeout_ / 0.05)):
            alive = [thread for thread in self._threads_ if thread.is_alive()]
            if not alive: break
            self._wake_()
            alive[0].join(0.05)
        self._threads_ = []

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_) -> None:
        self.stop()