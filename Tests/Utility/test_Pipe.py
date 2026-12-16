"""Tests for `PipeAPI`: a payload served through a Windows named pipe to the one admitted process and to no other.

Every client is a real child process, since the pipe tells its clients apart by process id.
"""
import os
import sys
import time
import uuid
import subprocess

import pytest

from Library.Utility.Pipe import PipeAPI
from Library.Utility.Runtime import is_windows

pytestmark = pytest.mark.skipif(not is_windows(), reason="Named pipes need Windows")

# Child scripts, called with the pipe path and a count: READER opens, reads and closes the pipe that many times in a row and
# prints the payloads joined by `|`; HOLDER opens that many handles, keeps them all open and prints how many it got
READER = "import sys; sys.stdout.buffer.write(b'|'.join(open(sys.argv[1], 'rb').read() for _ in range(int(sys.argv[2]))))"
HOLDER = "import sys; handles = [open(sys.argv[1], 'rb') for _ in range(int(sys.argv[2]))]; sys.stdout.write(str(len(handles)))"

def _read_(pipe: PipeAPI, times: int = 1, admit: bool = True) -> bytes:
    """Reads the pipe from a child process.

    Args:
        pipe: The started pipe.
        times: How many times the child opens and reads it.
        admit: Whether the child is the admitted process; False admits this test process instead, so the child is a stranger.

    Returns:
        What the child printed: the payloads it read, joined by `|`.
    """
    # The base interpreter, never a virtual environment's launcher: on Windows that launcher runs the interpreter as its own
    # child, so its id would be admitted while the child opens the pipe; READER needs only the standard library
    executable = getattr(sys, "_base_executable", sys.executable)
    process = subprocess.Popen([executable, "-c", READER, pipe.Path, str(times)], stdout=subprocess.PIPE)
    pipe.admit(process.pid if admit else os.getpid())
    output, _ = process.communicate(timeout=30)
    return output

def test_the_admitted_process_reads_the_payload_each_time_it_opens_the_pipe():
    """The admitted process gets the whole payload on every open, and each one is counted as served."""
    with PipeAPI(b"secret") as pipe:
        assert _read_(pipe, times=3) == b"secret|secret|secret"
        assert pipe.Served == 3 and pipe.Refused == 0

def test_any_other_process_reads_nothing():
    """A process that was not admitted reads zero bytes and is counted as refused."""
    with PipeAPI(b"secret") as pipe:
        assert _read_(pipe, admit=False) == b""
        assert pipe.Served == 0 and pipe.Refused == 1

def test_a_pipe_name_cannot_be_taken_twice():
    """Starting a second pipe under a name in use fails, so nobody can join an existing pipe and answer its clients."""
    name = uuid.uuid4().hex
    with PipeAPI(b"first", name=name):
        with pytest.raises(OSError): PipeAPI(b"second", name=name).start()

def test_the_pipe_is_gone_once_stopped_even_if_no_client_came():
    """Stopping a pipe nobody opened returns before its timeout and removes the pipe."""
    pipe = PipeAPI(b"secret", timeout=5).start()
    started = time.monotonic()
    pipe.stop()
    # The serving threads are blocked waiting for a client, so a stop that failed to wake them would use the whole timeout
    assert time.monotonic() - started < 5
    with pytest.raises(OSError): open(pipe.Path, "rb")

def test_a_client_that_opens_the_pipe_again_at_once_always_finds_an_instance():
    """Three handles held open at once all connect, because several pipe instances wait for clients at any time."""
    with PipeAPI(b"secret") as pipe:
        process = subprocess.Popen([sys.executable, "-c", HOLDER, pipe.Path, "3"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        output, error = process.communicate(timeout=30)
        assert process.returncode == 0 and output == b"3", error

def test_a_pipe_started_again_after_a_stop_serves_again():
    """Stopping a pipe and starting it again serves the admitted process as before."""
    pipe = PipeAPI(b"secret", timeout=5)
    pipe.start()
    pipe.stop()
    with pipe:
        assert _read_(pipe) == b"secret"
        assert pipe.Served == 1