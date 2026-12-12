import sys
import time
import shlex
import types
import random
import socket
import subprocess
from urllib.error import URLError
from urllib.request import ProxyHandler

import psutil
import pytest

from Library.Utility.Path import traceback_root
import Library.Utility.Runtime as runtime
from Library.Utility.Runtime import find_frame_package, find_host_port, find_notebook, find_packages, find_revision, find_root_package, is_linux, is_mac, is_windows, join_arguments, release, split_arguments, tether

def reference(arguments):
    tokens = shlex.split(arguments, posix=False) if arguments else []
    return [token[1:-1] if len(token) > 1 and token[0] == token[-1] and token[0] in "\"'" else token for token in tokens]

def outcome(function, arguments):
    try: return function(arguments)
    except ValueError: return ValueError

def test_split_arguments_unquotes_and_keeps_windows_paths():
    assert split_arguments('--run "C:\\Users\\Admin\\Runs\\a b" --plot') == ["--run", "C:\\Users\\Admin\\Runs\\a b", "--plot"]
    assert split_arguments("") == [] and split_arguments(None) == []

def test_split_arguments_refuses_an_unclosed_quote():
    with pytest.raises(ValueError):
        split_arguments('--ticker "EURUSD')

def test_split_arguments_round_trips_join_arguments():
    parts = ["--strategy", "Trend", "--run", "C:\\Temp\\Runs\\a b", "--label", ""]
    assert split_arguments(join_arguments(parts)) == parts

def test_split_arguments_agrees_with_non_posix_shlex():
    generator = random.Random(7)
    alphabet = ["a", "b", " ", " ", "\"", "'", "\t", "-", "=", "\n", "\r", "\\", "#", "\x0b", "\u00e9", "\u00a0"]
    for _ in range(20000):
        text = "".join(generator.choice(alphabet) for _ in range(generator.randint(0, 14)))
        assert outcome(split_arguments, text) == outcome(reference, text), ascii(text)

def _gone_(pid: int, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE: return True
        time.sleep(0.1)
    return False

@pytest.mark.skipif(not is_windows(), reason="Job objects are a Windows mechanism")
def test_a_tethered_child_dies_with_a_hard_killed_parent():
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
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    job = tether(child)
    assert job is not None
    release(job)
    child.wait(timeout=10)
    assert child.returncode is not None

def test_release_accepts_no_job():
    release(None)

def test_a_revision_names_the_commit_and_whether_tracked_files_changed(tmp_path):
    revision = find_revision(traceback_root())
    assert len(revision["Commit"]) == 40 and isinstance(revision["Modified"], list)
    assert find_revision(tmp_path) == {}

def test_packages_are_named_with_their_versions():
    packages = find_packages("numpy", "no-such-package")
    assert packages["Python"].count(".") == 2 and packages["numpy"] and packages["no-such-package"] is None

def test_single_platform():
    assert [is_windows(), is_linux(), is_mac()].count(True) == 1

def test_a_notebook_without_any_resolver_is_unnamed(notebook):
    assert find_notebook() is None

def test_the_session_wins_over_every_other_resolver(notebook, monkeypatch):
    monkeypatch.setenv("JPY_SESSION_NAME", "Env.ipynb")
    notebook.update({"__session__": "Session.ipynb", "__vsc_ipynb_file__": "Code.ipynb"})
    assert find_notebook() == "Session.ipynb"

def test_the_editor_file_wins_over_the_environment(notebook, monkeypatch):
    monkeypatch.setenv("JPY_SESSION_NAME", "Env.ipynb")
    notebook["__vsc_ipynb_file__"] = "Code.ipynb"
    assert find_notebook() == "Code.ipynb"

def test_the_environment_alone_answers(notebook, monkeypatch):
    monkeypatch.setenv("JPY_SESSION_NAME", "Env.ipynb")
    assert find_notebook() == "Env.ipynb"

def test_nothing_is_resolved_outside_a_notebook(notebook, monkeypatch):
    monkeypatch.setattr(runtime, "is_notebook", lambda: False)
    notebook["__session__"] = "Session.ipynb"
    assert find_notebook() is None

def _session_(kernel: str, path: str) -> dict:
    return {"kernel": {"id": kernel}, "path": path}

def test_the_server_session_owning_the_kernel_names_the_notebook(server, tmp_path):
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = [_session_("other", "Other.ipynb"), _session_("k1", "Reports/Daily Report.ipynb")]
    assert find_notebook() == str(tmp_path / "Reports" / "Daily Report.ipynb")

def test_a_server_without_the_kernel_names_nothing(server, tmp_path):
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = [_session_("other", "Other.ipynb")]
    assert find_notebook() is None

def test_an_unreachable_server_names_nothing_after_one_request(server, tmp_path):
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = URLError("Refused")
    assert find_notebook() is None
    assert len(server.requests) == 1

def test_an_unreachable_server_is_skipped_for_the_next(server, tmp_path):
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.servers.append({"url": "http://localhost:8889/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = URLError("Refused")
    server.answers["http://localhost:8889/api/sessions"] = [_session_("k1", "Live.ipynb")]
    assert find_notebook() == str(tmp_path / "Live.ipynb")

def test_the_session_request_is_authorized_bypasses_proxies_and_times_out(server, tmp_path):
    server.servers.append({"url": "http://hub:8888/user/me/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://hub:8888/user/me/api/sessions"] = [_session_("k1", "Live.ipynb")]
    find_notebook()
    request = server.requests[0]
    assert request.full_url == "http://hub:8888/user/me/api/sessions"
    assert request.get_header("Authorization") == "token Secret"
    assert server.timeouts == [1]
    assert len(server.handlers) == 1 and isinstance(server.handlers[0], ProxyHandler) and server.handlers[0].proxies == {}

def test_no_server_is_queried_outside_a_kernel(server, monkeypatch):
    def outside():
        raise RuntimeError("Not a kernel")
    monkeypatch.setattr(sys.modules["ipykernel"], "get_connection_file", outside)
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": "/"})
    assert find_notebook() is None
    assert server.requests == []

def test_an_older_notebook_server_answers_without_jupyter_server(server, monkeypatch, tmp_path):
    legacy = types.ModuleType("notebook.notebookapp")
    legacy.list_running_servers = lambda: iter([{"url": "http://localhost:8890/", "token": "Secret", "notebook_dir": str(tmp_path)}])
    monkeypatch.setitem(sys.modules, "jupyter_server.serverapp", None)
    monkeypatch.setitem(sys.modules, "notebook.notebookapp", legacy)
    server.answers["http://localhost:8890/api/sessions"] = [{"kernel": {"id": "k1"}, "notebook": {"path": "Old.ipynb"}}]
    assert find_notebook() == str(tmp_path / "Old.ipynb")

def test_the_session_wins_without_any_request(server, notebook, tmp_path):
    server.servers.append({"url": "http://localhost:8888/", "token": "Secret", "root_dir": str(tmp_path)})
    server.answers["http://localhost:8888/api/sessions"] = [_session_("k1", "Live.ipynb")]
    notebook["__session__"] = "Session.ipynb"
    assert find_notebook() == "Session.ipynb"
    assert server.requests == []

def _loopback_(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(0.5)
        return client.connect_ex((host, port)) == 0

@pytest.mark.parametrize("listen, probe", [("127.0.0.1", "127.0.0.1"), ("0.0.0.0", "0.0.0.0"), ("127.0.0.1", "0.0.0.0"), ("0.0.0.0", "127.0.0.1")])
def test_a_port_in_use_is_skipped(listen, probe):
    port = find_host_port(host=listen, port_min=20000, timeout=0.5)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((listen, port))
        listener.listen()
        if listen == "0.0.0.0" and probe == "127.0.0.1" and not _loopback_("127.0.0.1", port): pytest.skip("Loopback connections are refused here")
        assert find_host_port(host=probe, port_min=port, timeout=0.5) != port

def test_a_free_port_is_returned_as_an_integer():
    port = find_host_port(host="127.0.0.1", port_min=20000, timeout=0.5)
    assert type(port) is int
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", port))

def test_an_invalid_port_range_is_refused():
    with pytest.raises(ValueError):
        find_host_port(port_min=-1, timeout=0.5)
    with pytest.raises(ValueError):
        find_host_port(port_max=70000, timeout=0.5)
    with pytest.raises(ValueError):
        find_host_port(port_min=20001, port_max=20000, timeout=0.5)

def test_the_root_package_is_derived_from_the_module():
    assert find_root_package() == runtime.__name__.rsplit(".", 2)[0] == "Library"

@pytest.mark.parametrize("module, package, expected", [
    ("Library.Database.Microsoft.Microsoft", runtime.MISSING, "Database"),
    ("Analytics.Report.Daily", runtime.MISSING, "Analytics"),
    ("Acme.Toolkit.App.V1.Page", "Acme.Toolkit", "App"),
    ("Script.Setup.Market", ("Library", "Script"), "Setup"),
    ("Library.System.Realtime", ("Library", "Script"), "System")])
def test_an_explicit_root_may_be_dotted_or_several(module, package, expected):
    frame = types.SimpleNamespace(f_globals={"__name__": module})
    assert find_frame_package(frame, package=package) == expected