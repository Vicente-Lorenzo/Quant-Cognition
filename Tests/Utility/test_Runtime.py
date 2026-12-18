"""Tests for `Library.Utility.Runtime`: argument splitting, child-process lifetime, revision and package lookup, notebook naming, free ports and package names.

The `notebook` and `server` fixtures (see `conftest.py`) simulate a notebook kernel and the Jupyter servers it can query.
"""
import sys
import time
import shlex
import shutil
import types
import random
import socket
import subprocess
from urllib.error import URLError
from urllib.request import ProxyHandler

import pytest

# psutil is an optional extra: without it the module skips instead of failing collection
psutil = pytest.importorskip("psutil")

from Library.Utility.Path import traceback_root
import Library.Utility.Runtime as runtime
from Library.Utility.Runtime import await_exit, find_frame_package, find_host_port, find_notebook, find_packages, find_revision, find_root_package, is_linux, is_mac, is_windows, join_arguments, release, split_arguments, subordinate, tether

def reference(arguments):
    """Splits a command line with the standard library's non-POSIX `shlex` and strips the outer quotes: the behavior `split_arguments` must match."""
    tokens = shlex.split(arguments, posix=False) if arguments else []
    return [token[1:-1] if len(token) > 1 and token[0] == token[-1] and token[0] in "\"'" else token for token in tokens]

def outcome(function, arguments):
    """Returns the function's result, or `ValueError` itself when it raises one, so two functions can be compared on bad input too."""
    try: return function(arguments)
    except ValueError: return ValueError

def test_split_arguments_unquotes_and_keeps_windows_paths():
    """A quoted path with a space stays one argument without its quotes, and backslashes are kept as they are."""
    assert split_arguments('--run "C:\\Users\\Admin\\Runs\\a b" --plot') == ["--run", "C:\\Users\\Admin\\Runs\\a b", "--plot"]
    assert split_arguments("") == [] and split_arguments(None) == []

def test_split_arguments_refuses_an_unclosed_quote():
    """A quote that is never closed raises ValueError."""
    with pytest.raises(ValueError):
        split_arguments('--ticker "EURUSD')

def test_split_arguments_round_trips_join_arguments():
    """Splitting what `join_arguments` joined returns the same list, with spaces and empty arguments intact."""
    parts = ["--strategy", "Trend", "--run", "C:\\Temp\\Runs\\a b", "--label", ""]
    assert split_arguments(join_arguments(parts)) == parts

def test_join_arguments_round_trips_quotes_and_every_blank():
    """An argument holding a double quote, a single quote, a tab or a line break comes back whole from `split_arguments`."""
    parts = ['say "hi"', 'x"y', '"lead', "'lead", "it's", "a\tb", "a\nb", "a\rb", "plain", ""]
    assert split_arguments(join_arguments(parts)) == parts

def test_join_arguments_refuses_what_no_quoting_can_carry():
    """An argument needing quotes that holds both quote characters raises, instead of joining a line that splits differently."""
    with pytest.raises(ValueError):
        join_arguments(["it's \"both\""])

def test_split_arguments_agrees_with_non_posix_shlex():
    """On 20,000 random strings `split_arguments` gives the same result, or the same refusal, as the `shlex` reference."""
    # A fixed seed keeps the strings identical on every run; the alphabet is chosen to collide quotes, whitespace and escapes
    generator = random.Random(7)
    alphabet = ["a", "b", " ", " ", "\"", "'", "\t", "-", "=", "\n", "\r", "\\", "#", "\x0b", "\u00e9", "\u00a0"]
    for _ in range(20000):
        text = "".join(generator.choice(alphabet) for _ in range(generator.randint(0, 14)))
        assert outcome(split_arguments, text) == outcome(reference, text), ascii(text)

def _gone_(pid: int, seconds: float = 10.0) -> bool:
    """Waits for a process to end.

    Args:
        pid: The process id.
        seconds: The longest wait.

    Returns:
        Whether the process ended in time; an ended process its parent has not collected yet (a zombie) counts as ended.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        # The process may end between being found and being asked, which is the answer waited for
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE: return True
        except psutil.NoSuchProcess: return True
        time.sleep(0.1)
    return False

@pytest.mark.skipif(not is_windows(), reason="Job objects are a Windows mechanism")
def test_a_tethered_child_dies_with_a_hard_killed_parent():
    """A tethered child ends with its parent even when the parent is killed and can run no cleanup of its own."""
    # The parent starts a child that sleeps for two minutes, tethers it and prints the child's id (-1 when tethering failed)
    code = "; ".join(["import subprocess, sys, time", "from Library.Utility.Runtime import tether",
                      "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])", "job = tether(child)",
                      "print(child.pid if job else -1, flush=True)", "time.sleep(120)"])
    parent = subprocess.Popen([sys.executable, "-c", code], cwd=str(traceback_root()), stdout=subprocess.PIPE, text=True)
    child = int(parent.stdout.readline())
    assert child > 0 and psutil.pid_exists(child)
    psutil.Process(parent.pid).kill()
    parent.wait(timeout=10)
    assert _gone_(child)

@pytest.mark.skipif(not is_windows(), reason="Job objects are a Windows mechanism")
def test_releasing_a_job_ends_what_is_left_in_it():
    """Releasing the job ends a child that is still running in it."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    job = tether(child)
    assert job is not None
    release(job)
    child.wait(timeout=10)
    assert child.returncode is not None

def test_terminate_ignores_a_process_that_ends_while_its_children_are_listed(monkeypatch):
    """A process that ends between being found and having its children listed is still ended quietly, never raised on."""
    class _VanishingAPI_:
        """A process stand-in that is gone by the time its children are asked for, as a racing exit leaves it."""

        def __init__(self, pid: int) -> None:
            """Keeps the id and records nothing terminated yet."""
            self.pid = pid
            self.ended = []

        def children(self, recursive: bool = False) -> list:
            """Raises as psutil does for a process that has just exited."""
            raise psutil.NoSuchProcess(self.pid)

        def terminate(self) -> None:
            """Records the request; the process is already gone."""
            self.ended.append(self.pid)
    found = []
    monkeypatch.setattr(psutil, "Process", lambda pid: found.append(_VanishingAPI_(pid)) or found[-1])
    monkeypatch.setattr(psutil, "wait_procs", lambda processes, timeout: (processes, []))
    runtime.terminate(4242)
    assert found[0].ended == [4242]

def test_the_wait_for_processes_ends_with_the_last_of_them_or_at_its_limit():
    """The wait returns as soon as every process has ended, and names the ones still running when its time is up."""
    short = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    long = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        assert set(await_exit([short.pid, long.pid], 0.1)) == {short.pid, long.pid}
        short.stdin.close()
        clock = time.monotonic()
        assert await_exit([short.pid], 60) == [] and time.monotonic() - clock < 30
    finally:
        long.kill()
        long.wait(timeout=10)
    assert await_exit([long.pid, short.pid], 60) == []

def test_a_subordinate_process_runs_below_the_normal_priority():
    """The priority of the named process drops, and one already gone is ignored."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        subordinate(child.pid)
        assert psutil.Process(child.pid).nice() == (psutil.BELOW_NORMAL_PRIORITY_CLASS if is_windows() else 10)
    finally:
        child.kill()
        child.wait(timeout=10)
    subordinate(child.pid)

def test_release_accepts_no_job():
    """Releasing None does nothing, so a caller need not check whether tethering succeeded."""
    release(None)

def test_a_revision_names_the_commit_and_whether_tracked_files_changed(tmp_path):
    """A repository reports its full commit hash and its list of modified files; a folder outside one reports nothing."""
    if shutil.which("git") is None or not (traceback_root() / ".git").exists(): pytest.skip("Needs git and a git repository")
    revision = find_revision(traceback_root())
    assert len(revision["Commit"]) == 40 and isinstance(revision["Modified"], list)
    assert find_revision(tmp_path) == {}

def test_packages_are_named_with_their_versions():
    """The Python version and each installed package's version are reported, and None for a package that is not installed."""
    packages = find_packages("numpy", "no-such-package")
    assert packages["Python"].count(".") == 2 and packages["numpy"] and packages["no-such-package"] is None

def test_single_platform():
    """Exactly one of the three platform checks is true."""
    assert [is_windows(), is_linux(), is_mac()].count(True) == 1

def test_a_notebook_without_any_resolver_is_unnamed(notebook):
    """A notebook that nothing can name resolves to None rather than an error."""
    assert find_notebook() is None

def test_the_session_wins_over_every_other_resolver(notebook, monkeypatch):
    """The `__session__` variable is used first, before the editor's variable and the environment."""
    monkeypatch.setenv("JPY_SESSION_NAME", "Env.ipynb")
    notebook.update({"__session__": "Session.ipynb", "__vsc_ipynb_file__": "Code.ipynb"})
    assert find_notebook() == "Session.ipynb"

def test_the_editor_file_wins_over_the_environment(notebook, monkeypatch):
    """The variable VS Code sets is used before the environment."""
    monkeypatch.setenv("JPY_SESSION_NAME", "Env.ipynb")
    notebook["__vsc_ipynb_file__"] = "Code.ipynb"
    assert find_notebook() == "Code.ipynb"

def test_the_environment_alone_answers(notebook, monkeypatch):
    """With no kernel variable set, `JPY_SESSION_NAME` names the notebook."""
    monkeypatch.setenv("JPY_SESSION_NAME", "Env.ipynb")
    assert find_notebook() == "Env.ipynb"

def test_nothing_is_resolved_outside_a_notebook(notebook, monkeypatch):
    """Outside a notebook the answer is None, even with a session variable present."""
    monkeypatch.setattr(runtime, "is_notebook", lambda: False)
    notebook["__session__"] = "Session.ipynb"
    assert find_notebook() is None

def _session_(kernel: str, path: str) -> dict:
    """Builds one entry of a Jupyter server's session list: a notebook path and the id of the kernel running it."""
    return {"kernel": {"id": kernel}, "path": path}

def test_the_server_session_owning_the_kernel_names_the_notebook(server, tmp_path):
    """The session with this kernel's id (`k1` in the fixture) gives the path, joined to the server's root folder."""
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = [_session_("other", "Other.ipynb"), _session_("k1", "Reports/Daily Report.ipynb")]
    assert find_notebook() == str(tmp_path / "Reports" / "Daily Report.ipynb")

def test_a_server_without_the_kernel_names_nothing(server, tmp_path):
    """A server running only other kernels names nothing, rather than guessing one of their notebooks."""
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = [_session_("other", "Other.ipynb")]
    assert find_notebook() is None

def test_an_unreachable_server_names_nothing_after_one_request(server, tmp_path):
    """A server that refuses the connection is asked once and never retried."""
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = URLError("Refused")
    assert find_notebook() is None
    assert len(server.requests) == 1

def test_an_unreachable_server_is_skipped_for_the_next(server, tmp_path):
    """An unreachable server does not stop the search: the next one listed still answers."""
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.servers.append({"url": "http://localhost:8889/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = URLError("Refused")
    server.answers["http://localhost:8889/api/sessions"] = [_session_("k1", "Live.ipynb")]
    assert find_notebook() == str(tmp_path / "Live.ipynb")

def test_the_session_request_is_authorized_bypasses_proxies_and_times_out(server, tmp_path):
    """The request keeps the server's base path, carries its token, waits one second at most and uses no proxy."""
    server.servers.append({"url": "http://hub:8888/user/me/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://hub:8888/user/me/api/sessions"] = [_session_("k1", "Live.ipynb")]
    find_notebook()
    request = server.requests[0]
    assert request.full_url == "http://hub:8888/user/me/api/sessions"
    assert request.get_header("Authorization") == "token Secret"
    assert server.timeouts == [1]
    # An empty proxy map overrides any system proxy, so the token is never sent through one
    assert len(server.handlers) == 1 and isinstance(server.handlers[0], ProxyHandler) and server.handlers[0].proxies == {}

def test_no_server_is_queried_outside_a_kernel(server, monkeypatch):
    """Without a kernel connection file there is no id to look for, so no server is contacted."""
    def outside():
        """Raises as `ipykernel` does when the process is not a kernel."""
        raise RuntimeError("Not a kernel")
    monkeypatch.setattr(sys.modules["ipykernel"], "get_connection_file", outside)
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": "/"})
    assert find_notebook() is None
    assert server.requests == []

def test_an_older_notebook_server_answers_without_jupyter_server(server, monkeypatch, tmp_path):
    """Where only the classic `notebook` package is installed, its server list and its older field names are understood."""
    # The classic server reports `notebook_dir` for `root_dir` and nests the path under `notebook`
    legacy = types.ModuleType("notebook.notebookapp")
    legacy.list_running_servers = lambda: iter([{"url": "http://localhost:8890/", "token": "Secret", "notebook_dir": str(tmp_path)}])
    # A None entry in `sys.modules` makes the import fail, as if the package were not installed
    monkeypatch.setitem(sys.modules, "jupyter_server.serverapp", None)
    monkeypatch.setitem(sys.modules, "notebook.notebookapp", legacy)
    server.answers["http://localhost:8890/api/sessions"] = [{"kernel": {"id": "k1"}, "notebook": {"path": "Old.ipynb"}}]
    assert find_notebook() == str(tmp_path / "Old.ipynb")

def test_the_session_wins_without_any_request(server, notebook, tmp_path):
    """When the kernel already names the notebook, no server is contacted."""
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = [_session_("k1", "Live.ipynb")]
    notebook["__session__"] = "Session.ipynb"
    assert find_notebook() == "Session.ipynb"
    assert server.requests == []

def _loopback_(host: str, port: int) -> bool:
    """Tells whether a connection to the port succeeds within half a second."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(0.5)
        return client.connect_ex((host, port)) == 0

@pytest.mark.parametrize("listen, probe", [("127.0.0.1", "127.0.0.1"), ("0.0.0.0", "0.0.0.0"), ("127.0.0.1", "0.0.0.0"), ("0.0.0.0", "127.0.0.1")])
def test_a_port_in_use_is_skipped(listen, probe):
    """A port with a listener is never returned, whether the listener and the caller use loopback or every interface."""
    port = find_host_port(host=listen, port_min=20000, timeout=0.5)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((listen, port))
        listener.listen()
        # This pair can depend on a loopback connection to notice the listener, which some sandboxes and firewalls refuse
        if listen == "0.0.0.0" and probe == "127.0.0.1" and not _loopback_("127.0.0.1", port): pytest.skip("Loopback connections are refused here")
        assert find_host_port(host=probe, port_min=port, timeout=0.5) != port

def test_a_free_port_is_returned_as_an_integer():
    """The port returned is a plain integer that a server can bind at once."""
    port = find_host_port(host="127.0.0.1", port_min=20000, timeout=0.5)
    assert type(port) is int
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", port))

def test_an_invalid_port_range_is_refused():
    """A negative start, an end above 65535 and a start above the end each raise ValueError."""
    with pytest.raises(ValueError):
        find_host_port(port_min=-1, timeout=0.5)
    with pytest.raises(ValueError):
        find_host_port(port_max=70000, timeout=0.5)
    with pytest.raises(ValueError):
        find_host_port(port_min=20001, port_max=20000, timeout=0.5)

def test_the_root_package_is_derived_from_the_module():
    """The root package name comes from the module's own import path, two levels above it."""
    assert find_root_package() == runtime.__name__.rsplit(".", 2)[0]

@pytest.mark.parametrize("module, package, expected", [
    (f"{find_root_package()}.Database.Microsoft.Microsoft", runtime.MISSING, "Database"),
    ("Analytics.Report.Daily", runtime.MISSING, "Analytics"),
    ("Acme.Toolkit.App.V1.Page", "Acme.Toolkit", "App"),
    ("Jobs.Setup.Market", ("Acme", "Jobs"), "Setup"),
    ("Acme.System.Realtime", ("Acme", "Jobs"), "System")])
def test_an_explicit_root_may_be_dotted_or_several(module, package, expected):
    """A module's subsystem is the package right under its root, for a default, dotted or listed root; outside every root it is the top package."""
    # A frame is simulated by the only thing the lookup reads here: its module name
    frame = types.SimpleNamespace(f_globals={"__name__": module})
    assert find_frame_package(frame, package=package) == expected

def test_match_env_vars_reads_the_name_or_the_value(monkeypatch):
    """A keyword found in the name alone or in the value alone matches; case counts only when asked to."""
    monkeypatch.setattr(runtime.os, "environ", {"PROBE_HOST": "local", "TARGET": "the probe", "OTHER": "none"})
    assert runtime.match_env_vars(keyword="PROBE") == {"PROBE_HOST": "local"}
    assert runtime.match_env_vars(keyword="probe", case_sensitive=False) == {"PROBE_HOST": "local", "TARGET": "the probe"}