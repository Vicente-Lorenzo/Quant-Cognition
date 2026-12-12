import os
import sys
import time
import uuid
import subprocess

import pytest

from Library.Utility.Pipe import PipeAPI
from Library.Utility.Runtime import is_windows

pytestmark = pytest.mark.skipif(not is_windows(), reason="Named pipes need Windows")

READER = "import sys; sys.stdout.buffer.write(b'|'.join(open(sys.argv[1], 'rb').read() for _ in range(int(sys.argv[2]))))"
HOLDER = "import sys; handles = [open(sys.argv[1], 'rb') for _ in range(int(sys.argv[2]))]; sys.stdout.write(str(len(handles)))"

def _read_(pipe: PipeAPI, times: int = 1, admit: bool = True) -> bytes:
    process = subprocess.Popen([sys.executable, "-c", READER, pipe.Path, str(times)], stdout=subprocess.PIPE)
    pipe.admit(process.pid if admit else os.getpid())
    output, _ = process.communicate(timeout=30)
    return output

def test_the_admitted_process_reads_the_payload_each_time_it_opens_the_pipe():
    with PipeAPI(b"secret") as pipe:
        assert _read_(pipe, times=3) == b"secret|secret|secret"
        assert pipe.Served == 3 and pipe.Refused == 0

def test_any_other_process_reads_nothing():
    with PipeAPI(b"secret") as pipe:
        assert _read_(pipe, admit=False) == b""
        assert pipe.Served == 0 and pipe.Refused == 1

def test_a_pipe_name_cannot_be_taken_twice():
    name = uuid.uuid4().hex
    with PipeAPI(b"first", name=name):
        with pytest.raises(OSError): PipeAPI(b"second", name=name).start()

def test_the_pipe_is_gone_once_stopped_even_if_no_client_came():
    pipe = PipeAPI(b"secret", timeout=5).start()
    started = time.monotonic()
    pipe.stop()
    assert time.monotonic() - started < 5
    with pytest.raises(OSError): open(pipe.Path, "rb")

def test_a_client_that_opens_the_pipe_again_at_once_always_finds_an_instance():
    with PipeAPI(b"secret") as pipe:
        process = subprocess.Popen([sys.executable, "-c", HOLDER, pipe.Path, "3"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        output, error = process.communicate(timeout=30)
        assert process.returncode == 0 and output == b"3", error