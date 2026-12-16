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

# One command-line token: a double- or single-quoted run, whose closing quote may be missing, or a run without blanks
_ARGUMENT_ = re.compile(r"\"[^\"]*\"?|'[^']*'?|[^ \t\r\n]+")

def find_user():
    """Returns the login name of the current user, or `None` when neither `getpass` nor the environment names one."""
    import getpass
    # The exception getpass raises for a nameless user (a container without a passwd entry) depends on the platform and version
    try:
        return getpass.getuser()
    except (OSError, KeyError, ImportError):
        return find_env_var("USER", case_sensitive=False) or find_env_var("USERNAME", case_sensitive=False)

def is_windows():
    """Tells whether the platform is Windows."""
    return sys.platform.startswith("win")

def is_linux():
    """Tells whether the platform is Linux."""
    return sys.platform.startswith("linux")

def is_mac():
    """Tells whether the platform is macOS."""
    return sys.platform.startswith("darwin")

@lru_cache(maxsize=1)
def find_ipython():
    """Returns the running IPython shell, or `None` outside one; the first answer is cached.

    Raises:
        ImportError: IPython is not installed.
    """
    from IPython import get_ipython
    ipython = get_ipython()
    return ipython

@lru_cache(maxsize=1)
def find_shell():
    """Returns the class name of the running IPython shell, which tells the front ends apart, or `None` in plain Python; cached."""
    try:
        ipython = find_ipython()
        return type(ipython).__name__ if ipython else None
    except (ImportError, AttributeError):
        return None

def is_python():
    """Tells whether the process is plain Python, with no IPython shell."""
    return find_shell() is None

def is_ipython():
    """Tells whether the process runs in an IPython shell of any kind."""
    return find_shell() is not None

def is_notebook():
    """Tells whether the process is a Jupyter kernel: a notebook, or any other front end on one."""
    return find_shell() == "ZMQInteractiveShell"

def is_terminal():
    """Tells whether the process is IPython in a terminal."""
    return find_shell() == "TerminalInteractiveShell"

def is_console():
    """Tells whether the process is the IPython console of a PyDev-based editor (PyCharm)."""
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
    """Returns an environment variable's value.

    Args:
        key: The variable's name.
        case_sensitive: Whether only the exact name counts; otherwise the usual spellings are tried, then any case.

    Returns:
        The value, or `None` when the variable is not set.
    """
    if key in os.environ:
        return os.environ[key]
    if case_sensitive:
        return None
    # The usual spellings go first, so they win when names differing only in case are both set (possible on POSIX)
    for variant in (key.lower(), key.upper(), key.capitalize(), key.title()):
        if variant in os.environ:
            return os.environ[variant]
    key = key.lower()
    for env_key, env_value in os.environ.items():
        if env_key.lower() == key:
            return env_value
    return None

def match_env_vars(*, keyword: str, case_sensitive: bool = True) -> dict[str, str]:
    """Returns the environment variables that hold a keyword in their name or their value.

    Args:
        keyword: The text searched for.
        case_sensitive: Whether case must match.

    Returns:
        The matching variables, name to value.
    """
    fold = str if case_sensitive else str.lower
    return {name: value for name, value in os.environ.items() if fold(keyword) in fold(name) or fold(keyword) in fold(value)}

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
    """Names the module a frame runs in, without its package.

    Args:
        frame: The frame, or `None`.

    Returns:
        The module name's last part; the file's stem for `__main__`; `None` without a frame or a file (an interactive session).
    """
    if frame is None: return None
    module = frame.f_globals.get("__name__", "")
    if module and module != "__main__": return module.rsplit(".", 1)[-1]
    origin = frame.f_globals.get("__file__")
    return Path(origin).stem if origin else None

def find_frame_class(frame) -> Union[str, None]:
    """Names the class a frame's code belongs to, or its module outside a class.

    The class comes from the frame's `self` (the instance's own type, so a subclass names itself in an inherited
    method), then its `cls`, then the code's qualified name, which also covers a static method.

    Args:
        frame: The frame, or `None`.

    Returns:
        The class name, else what `find_frame_module` gives.
    """
    if frame is None: return None
    instance = frame.f_locals.get("self")
    if instance is not None: return type(instance).__name__
    owner = frame.f_locals.get("cls")
    if isinstance(owner, type): return owner.__name__
    # Python before 3.11 has no co_qualname, so a static method falls back to its module there
    qualname = getattr(frame.f_code, "co_qualname", "")
    if "." in qualname:
        prefix = qualname.rsplit(".", 1)[0]
        # `function.<locals>.inner` is a nested function, not a class member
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
    """Returns a frame of the calling stack.

    Args:
        depth: Frames above the function calling this one; 0 is that function's own frame.
        skip: A module-name prefix; frames of matching modules are passed over, so a package finds who called into it.

    Returns:
        The frame, or `None` when every remaining frame is skipped.

    Raises:
        ValueError: The stack is not that deep.
    """
    frame = sys._getframe(depth + 1)
    while frame is not None and skip and frame.f_globals.get("__name__", "").startswith(skip):
        frame = frame.f_back
    return frame

def find_caller_module(*, depth: int = 0, skip: Union[str, None] = None) -> Union[str, None]:
    """Names the calling module; `find_frame_module` of `find_caller_frame`, with the same arguments."""
    # One level deeper, so this wrapper's own frame does not count; the two functions below do the same
    return find_frame_module(find_caller_frame(depth=depth + 1, skip=skip))

def find_caller_class(*, depth: int = 0, skip: Union[str, None] = None) -> Union[str, None]:
    """Names the calling class; `find_frame_class` of `find_caller_frame`, with the same arguments."""
    return find_frame_class(find_caller_frame(depth=depth + 1, skip=skip))

def find_caller_package(*, depth: int = 0, skip: Union[str, None] = None, package: Union[str, tuple, Missing] = MISSING) -> Union[str, None]:
    """Names the calling subsystem; `find_frame_package` of `find_caller_frame`, with the same arguments."""
    return find_frame_package(find_caller_frame(depth=depth + 1, skip=skip), package=package)

def find_host() -> str:
    """Returns this machine's host name, or `Unknown` when the system gives none."""
    import socket
    try: return socket.gethostname() or "Unknown"
    except OSError: return "Unknown"

def find_revision(root: Union[str, Path]) -> dict:
    """Describes the git revision a folder is checked out at.

    Args:
        root: A folder inside the repository.

    Returns:
        `Commit` (the full hash) and `Modified` (the sorted tracked files that differ from it, untracked ones left
        out); empty when git is missing or times out, or the folder is in no repository.
    """
    try:
        commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, **windowless()).stdout.strip()
        changes = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True, timeout=60, **windowless()).stdout
    except (OSError, subprocess.SubprocessError): return {}
    # A porcelain line is two status letters, a space and the path
    return {"Commit": commit, "Modified": sorted(line[3:].strip() for line in changes.splitlines() if line.strip())} if commit else {}

def find_packages(*names: str) -> dict:
    """Returns the Python version under `Python` and each named distribution's installed version, `None` when it is not installed."""
    import platform
    from importlib.metadata import PackageNotFoundError, version
    found = {"Python": platform.python_version()}
    for name in names:
        try: found[name] = version(name)
        except PackageNotFoundError: found[name] = None
    return found

def split_arguments(arguments: Union[str, None]) -> list[str]:
    """Splits a command line into arguments, as non-POSIX `shlex` does, then drops the quotes around each one.

    A backslash is an ordinary character, so Windows paths survive. Only a quote that starts a token groups text:
    `"a b"` is one argument, `x"a b"` is two.

    Args:
        arguments: The command line; `None` or empty text gives no arguments.

    Returns:
        The arguments; `""` gives an empty one.

    Raises:
        ValueError: A quote is never closed.
    """
    tokens = _ARGUMENT_.findall(arguments) if arguments else []
    # The pattern accepts a missing closing quote, so that case is found and refused here
    if any(token[0] in "\"'" and (len(token) == 1 or token[-1] != token[0]) for token in tokens): raise ValueError("No closing quotation")
    return [token[1:-1] if len(token) > 1 and token[0] == token[-1] and token[0] in "\"'" else token for token in tokens]

def join_arguments(parts) -> str:
    """Joins arguments into one command line; the inverse of `split_arguments`.

    An argument that is empty, holds a blank (space, tab or line break) or starts with a quote is quoted: in double
    quotes, or in single quotes when it holds a double quote. Nothing is escaped, since `split_arguments` has no escapes.

    Args:
        parts: The arguments, rendered with `str`.

    Raises:
        ValueError: An argument that must be quoted holds both quote characters, which no quoting can carry.
    """
    joined = []
    for part in (str(part) for part in parts):
        if part and not any(blank in part for blank in " \t\r\n") and part[0] not in "\"'": joined.append(part)
        elif '"' not in part: joined.append(f'"{part}"')
        elif "'" not in part: joined.append(f"'{part}'")
        else: raise ValueError(f"Argument Join: Failed · Both Quotes in One Argument ({part})")
    return " ".join(joined)

def windowless() -> dict:
    """Returns the `subprocess` keyword arguments that keep a console child from opening a window; empty off Windows."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if is_windows() else {}

def terminate(pid: Union[int, None]) -> None:
    """Ends a process and all its descendants: asks first, then kills what is still alive after five seconds.

    Args:
        pid: The process id; `None` or a process already gone is ignored.
    """
    import psutil
    if pid is None: return
    try: parent = psutil.Process(pid)
    except psutil.Error: return
    # Listed before anything ends: once the parent is gone its descendants can no longer be found; a parent that ends
    # while they are listed leaves only itself to end
    try: children = parent.children(recursive=True)
    except psutil.Error: children = []
    processes = children + [parent]
    for process in processes:
        try: process.terminate()
        except psutil.Error: pass
    for process in psutil.wait_procs(processes, timeout=5)[1]:
        try: process.kill()
        except psutil.Error: pass

def await_exit(pids: list[int], timeout: float) -> list[int]:
    """Waits until every given process has ended, returning the moment the last one does.

    Args:
        pids: The process ids; one already gone is ignored.
        timeout: The longest wait in seconds.

    Returns:
        The ids still running when the time is up.
    """
    import psutil
    processes = []
    for pid in pids:
        try: processes.append(psutil.Process(pid))
        except psutil.Error: pass
    return [process.pid for process in psutil.wait_procs(processes, timeout=max(timeout, 0))[1]]

def subordinate(pid: Union[int, None] = None) -> None:
    """Lowers a process's priority, so it and the processes it starts later never slow the rest of the machine down.

    Args:
        pid: The process id; this process when not given.
    """
    import psutil
    try: psutil.Process(pid).nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if is_windows() else 10)
    except (psutil.Error, OSError): pass

def tether(process: subprocess.Popen) -> Union[int, None]:
    """Ties a child process to this one, so the child dies even when this process is killed outright.

    The child joins a Windows job object set to kill its members when its last handle closes. This process holds the
    only handle, and the system closes it however the process ends. Processes the child starts afterwards join too.

    Args:
        process: The child, just started.

    Returns:
        The job handle to pass to `release`; `None` off Windows or when the child could not be tied.
    """
    if not is_windows(): return None
    import ctypes
    from ctypes import wintypes
    class Basic(ctypes.Structure):
        """The Win32 `JOBOBJECT_BASIC_LIMIT_INFORMATION` structure."""
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]
    class Extended(ctypes.Structure):
        """The Win32 `JOBOBJECT_EXTENDED_LIMIT_INFORMATION` structure; `IoInfo` stands for its six I/O counters."""
        _fields_ = [("Basic", Basic), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Declared, because ctypes would otherwise truncate a 64-bit handle to a C int
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.OpenProcess.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job: return None
    limits = Extended()
    # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    limits.Basic.LimitFlags = 0x2000
    # PROCESS_SET_QUOTA | PROCESS_TERMINATE, the rights joining a job requires
    handle = kernel32.OpenProcess(0x0101, False, process.pid)
    # Information class 9 is JobObjectExtendedLimitInformation; the limit is set before the child joins
    bound = bool(handle) and kernel32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(limits), ctypes.sizeof(limits)) and kernel32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(handle))
    if handle: kernel32.CloseHandle(wintypes.HANDLE(handle))
    if bound: return job
    kernel32.CloseHandle(wintypes.HANDLE(job))
    return None

def release(job: Union[int, None]) -> None:
    """Closes a job handle from `tether`, which ends every process still in the job.

    Args:
        job: The handle; `None` is ignored, so the result of a failed `tether` can be passed as is.
    """
    if job is None or not is_windows(): return
    import ctypes
    from ctypes import wintypes
    ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(wintypes.HANDLE(job))

def open_browser(url) -> None:
    """Opens an address in the default browser without waiting: through Explorer on Windows, else through `webbrowser`."""
    if is_windows() and shutil.which("explorer"):
        subprocess.Popen(["explorer.exe", str(url)])
        return
    import webbrowser
    webbrowser.open(str(url))

def tail_terminal(file) -> None:
    """Opens a terminal window that shows a file's last 200 lines and follows it; Windows only.

    Windows Terminal is used where installed, else PowerShell in a console of its own.

    Args:
        file: The file to follow.
    """
    tail = f"Get-Content -LiteralPath '{file}' -Wait -Tail 200 -Encoding UTF8"
    if shutil.which("wt"): subprocess.Popen(["wt", "powershell", "-NoExit", "-Command", tail])
    else: subprocess.Popen(["powershell", "-NoExit", "-Command", tail], creationflags=subprocess.CREATE_NEW_CONSOLE)