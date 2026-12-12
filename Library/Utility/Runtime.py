"""Runtime probes and process helpers: platform and shell detection, the notebook entry file, environment lookups, free ports, caller frames and child processes.

A pure-function module; the only state is the `lru_cache` of answers that cannot change within a process.
"""
import os
import re
import sys
import shutil
import subprocess
from pathlib import Path
from typing import Union
from functools import lru_cache

from Library.Utility.Typing import MISSING, Missing

_ARGUMENT_ = re.compile(r"\"[^\"]*\"?|'[^']*'?|[^ \t\r\n]+")

def find_user():
    import getpass
    try:
        return getpass.getuser()
    except (OSError, KeyError, ImportError):
        return find_env_var("USER", case_sensitive=False) or find_env_var("USERNAME", case_sensitive=False)

def is_windows():
    return sys.platform.startswith("win")

def is_linux():
    return sys.platform.startswith("linux")

def is_mac():
    return sys.platform.startswith("darwin")

@lru_cache(maxsize=1)
def find_ipython():
    from IPython import get_ipython
    ipython = get_ipython()
    return ipython

@lru_cache(maxsize=1)
def find_shell():
    try:
        ipython = find_ipython()
        return type(ipython).__name__ if ipython else None
    except (ImportError, AttributeError):
        return None

def is_python():
    return find_shell() is None

def is_ipython():
    return find_shell() is not None

def is_notebook():
    return find_shell() == "ZMQInteractiveShell"

def is_terminal():
    return find_shell() == "TerminalInteractiveShell"

def is_console():
    return find_shell() == "PyDevTerminalInteractiveShell"

def _server_notebook_() -> Union[str, None]:
    """Asks the running Jupyter servers which notebook owns this kernel.

    The kernel id is the connection file's stem without its `kernel-` prefix; each server's `api/sessions` maps
    kernels to notebook paths, relative to the server's root.

    Returns:
        The notebook's path, or `None` outside a kernel, when no reachable server knows the kernel, or on any failure.
    """
    try:
        import json
        from ipykernel import get_connection_file
        from urllib.request import ProxyHandler, Request, build_opener
        kernel = Path(get_connection_file()).stem.removeprefix("kernel-")
        # Older servers ship as the classic notebook package
        try: from jupyter_server.serverapp import list_running_servers
        except ImportError: from notebook.notebookapp import list_running_servers
        # An empty proxy map keeps the server token from ever reaching a proxy
        opener = build_opener(ProxyHandler({}))
        for server in list_running_servers():
            request = Request(f"{server['url']}api/sessions", headers={"Authorization": f"token {server.get('token', '')}"})
            # A stale server file names a server that is gone: skip it after one short attempt
            try:
                with opener.open(request, timeout=1) as response: sessions = json.load(response)
            except Exception: continue
            for session in sessions:
                if session["kernel"]["id"] != kernel: continue
                root = server.get("root_dir") or server["notebook_dir"]
                return str(Path(root) / (session.get("path") or session["notebook"]["path"]))
        return None
    except Exception:
        return None

@lru_cache(maxsize=1)
def find_notebook() -> Union[str, None]:
    """Resolves the notebook file this kernel runs, the first resolver that answers winning.

    The chain: the `__session__` that recent Jupyter front ends inject · VS Code's `__vsc_ipynb_file__` · the
    `JPY_SESSION_NAME` a recent server sets in the kernel environment (read to discover a fact, never to configure)
    · the running servers' session lists. Kernels from older servers and other front ends lack some of them, so
    no single resolver is required. The answer, `None` included, is cached: a kernel's notebook never changes.

    Returns:
        The notebook path as its resolver gave it, or `None` outside a notebook or when nothing answers.
    """
    if not is_notebook(): return None
    namespace = find_ipython().user_ns
    return namespace.get("__session__") or namespace.get("__vsc_ipynb_file__") or find_env_var("JPY_SESSION_NAME") or _server_notebook_()

def find_env_var(key: str, *, case_sensitive: bool = True) -> Union[str, None]:
    if key in os.environ:
        return os.environ[key]
    if case_sensitive:
        return None
    for variant in (key.lower(), key.upper(), key.capitalize(), key.title()):
        if variant in os.environ:
            return os.environ[variant]
    key = key.lower()
    for env_key, env_value in os.environ.items():
        if env_key.lower() == key:
            return env_value
    return None

def match_env_vars(*, keyword: str, case_sensitive: bool = True) -> dict[str, str]:
    matches: dict[str, str] = {}
    keyword = keyword if case_sensitive else keyword.lower()
    for env_key, env_value in os.environ.items():
        if case_sensitive:
            key_match = keyword in env_key
        else:
            key_match = keyword in env_key.lower()
        if case_sensitive:
            value_match = keyword in env_value
        else:
            value_match = keyword in env_value.lower()
        if key_match and value_match:
            matches[env_key] = env_value
    return matches

def find_host_port(*, host: str = "localhost", port_min: int = 1024, port_max: int = 65535, timeout: float = 0.25) -> int:
    """Finds the first port in a range that a server can bind on `host` and nothing answers on.

    A port is free only if a probe socket binds `(host, port)` and a loopback connection to it then fails. A
    connect-only probe is blind on a wildcard host (Windows refuses to connect to `0.0.0.0` for every port, so the
    first port always looked free) and waits the OS connect timeout behind a dropping firewall. The answer can still
    be taken by another process before the caller binds it.

    Args:
        host: The address the caller will bind; `""`, `"0.0.0.0"` and `"::"` are probed through loopback.
        port_min: The first port tried.
        port_max: The last port tried.
        timeout: Seconds each connect probe waits.

    Returns:
        The free port.

    Raises:
        ValueError: The range is outside `[0, 65535]` or inverted.
        RuntimeError: Every port in the range is taken.
    """
    import socket
    if not (0 <= port_min <= 65535):
        raise ValueError("Invalid min port range: [0, 65535]")
    if not (0 <= port_max <= 65535):
        raise ValueError("Invalid max port range: [0, 65535]")
    if port_min > port_max:
        raise ValueError("Invalid port range: min port cannot be larger than max port")
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    target = {"": "127.0.0.1", "0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
    for port in range(port_min, port_max + 1):
        # Bind half: an exclusive bind (Windows) fails even against a listener on another address of the same port;
        # SO_REUSEADDR is never set, so a port still in use always fails here
        try:
            with socket.socket(family, socket.SOCK_STREAM) as probe:
                if exclusive is not None: probe.setsockopt(socket.SOL_SOCKET, exclusive, 1)
                probe.bind((host, port))
        except OSError:
            continue
        # Connect half: catches a listener the bind could share the port with (a specific address beside a wildcard)
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.settimeout(timeout)
            if probe.connect_ex((target, port)) != 0: return port
    raise RuntimeError(f"No free port found in range [{port_min}, {port_max}] on {host}")

def find_frame_module(frame) -> Union[str, None]:
    if frame is None: return None
    module = frame.f_globals.get("__name__", "")
    if module and module != "__main__": return module.rsplit(".", 1)[-1]
    origin = frame.f_globals.get("__file__")
    return Path(origin).stem if origin else None

def find_frame_class(frame) -> Union[str, None]:
    if frame is None: return None
    instance = frame.f_locals.get("self")
    if instance is not None: return type(instance).__name__
    owner = frame.f_locals.get("cls")
    if isinstance(owner, type): return owner.__name__
    qualname = getattr(frame.f_code, "co_qualname", "")
    if "." in qualname:
        prefix = qualname.rsplit(".", 1)[0]
        if not prefix.endswith("<locals>"): return prefix.rsplit(".", 1)[-1]
    return find_frame_module(frame)

def find_root_package() -> str:
    """Returns the root package's name, the package that holds `Utility`, derived from this module's own name.

    Never a literal, so a copy imported under another name (or nested, `Acme.Toolkit`) finds its own root.
    """
    return __name__.rsplit(".", 2)[0]

def find_frame_package(frame, *, package: Union[str, tuple, Missing] = MISSING) -> Union[str, None]:
    """Names the subsystem a frame runs in: the package right under a root, else a dotted module's top package.

    Args:
        frame: The frame, or `None`.
        package: The root package or packages, each possibly dotted; `MISSING` is the root package alone.

    Returns:
        The subsystem; for `__main__` or an undotted module, the folder of the frame's file; `None` without one.
    """
    if frame is None: return None
    roots = (find_root_package(),) if package is MISSING else ((package,) if isinstance(package, str) else package)
    name = frame.f_globals.get("__name__", "")
    for root in roots:
        # The first listed root the module sits under decides; a dotted root matches as a whole prefix
        if name.startswith(root + ".") and (inner := name[len(root) + 1:]): return inner.split(".", 1)[0]
    parts = [part for part in name.split(".") if part]
    if len(parts) >= 2: return parts[0]
    origin = frame.f_globals.get("__file__")
    if not origin: return None
    return Path(origin).resolve().parent.name or None

def find_caller_frame(*, depth: int = 0, skip: Union[str, None] = None):
    frame = sys._getframe(depth + 1)
    while frame is not None and skip and frame.f_globals.get("__name__", "").startswith(skip):
        frame = frame.f_back
    return frame

def find_caller_module(*, depth: int = 0, skip: Union[str, None] = None) -> Union[str, None]:
    return find_frame_module(find_caller_frame(depth=depth + 1, skip=skip))

def find_caller_class(*, depth: int = 0, skip: Union[str, None] = None) -> Union[str, None]:
    return find_frame_class(find_caller_frame(depth=depth + 1, skip=skip))

def find_caller_package(*, depth: int = 0, skip: Union[str, None] = None, package: Union[str, tuple, Missing] = MISSING) -> Union[str, None]:
    return find_frame_package(find_caller_frame(depth=depth + 1, skip=skip), package=package)

def find_host() -> str:
    import socket
    try: return socket.gethostname() or "Unknown"
    except OSError: return "Unknown"

def find_revision(root: Union[str, Path]) -> dict:
    try:
        commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, **windowless()).stdout.strip()
        changes = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True, timeout=60, **windowless()).stdout
    except (OSError, subprocess.SubprocessError): return {}
    return {"Commit": commit, "Modified": sorted(line[3:].strip() for line in changes.splitlines() if line.strip())} if commit else {}

def find_packages(*names: str) -> dict:
    import platform
    from importlib.metadata import PackageNotFoundError, version
    found = {"Python": platform.python_version()}
    for name in names:
        try: found[name] = version(name)
        except PackageNotFoundError: found[name] = None
    return found

def split_arguments(arguments: Union[str, None]) -> list[str]:
    tokens = _ARGUMENT_.findall(arguments) if arguments else []
    if any(token[0] in "\"'" and (len(token) == 1 or token[-1] != token[0]) for token in tokens): raise ValueError("No closing quotation")
    return [token[1:-1] if len(token) > 1 and token[0] == token[-1] and token[0] in "\"'" else token for token in tokens]

def join_arguments(parts) -> str:
    return " ".join(f'"{part}"' if not part or " " in part else part for part in (str(part) for part in parts))

def windowless() -> dict:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if is_windows() else {}

def terminate(pid: Union[int, None]) -> None:
    import psutil
    if pid is None: return
    try: parent = psutil.Process(pid)
    except psutil.Error: return
    processes = parent.children(recursive=True) + [parent]
    for process in processes:
        try: process.terminate()
        except psutil.Error: pass
    for process in psutil.wait_procs(processes, timeout=5)[1]:
        try: process.kill()
        except psutil.Error: pass

def tether(process: subprocess.Popen) -> Union[int, None]:
    if not is_windows(): return None
    import ctypes
    from ctypes import wintypes
    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]
    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.OpenProcess.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job: return None
    limits = Extended()
    limits.Basic.LimitFlags = 0x2000
    handle = kernel32.OpenProcess(0x0101, False, process.pid)
    bound = bool(handle) and kernel32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(limits), ctypes.sizeof(limits)) and kernel32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(handle))
    if handle: kernel32.CloseHandle(wintypes.HANDLE(handle))
    if bound: return job
    kernel32.CloseHandle(wintypes.HANDLE(job))
    return None

def release(job: Union[int, None]) -> None:
    if job is None or not is_windows(): return
    import ctypes
    from ctypes import wintypes
    ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(wintypes.HANDLE(job))

def open_browser(url) -> None:
    if is_windows() and shutil.which("explorer"):
        subprocess.Popen(["explorer.exe", str(url)])
        return
    import webbrowser
    webbrowser.open(str(url))

def tail_terminal(file) -> None:
    tail = f"Get-Content -LiteralPath '{file}' -Wait -Tail 200 -Encoding UTF8"
    if shutil.which("wt"): subprocess.Popen(["wt", "powershell", "-NoExit", "-Command", tail])
    else: subprocess.Popen(["powershell", "-NoExit", "-Command", tail], creationflags=subprocess.CREATE_NEW_CONSOLE)