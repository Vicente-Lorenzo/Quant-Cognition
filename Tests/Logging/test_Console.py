"""Tests for `ConsoleAPI`: the line format, level coloring, color detection, stream resolution and hostile streams."""
import io
import sys

import pytest

from Library.Logging import LoggerAPI, LoggingAPI, VerboseLevel

def test_format_is_plain_without_color():
    """With color off the line holds the plain level name and no escape sequence."""
    LoggingAPI.console.set_color(False)
    line = LoggingAPI.console._format_(VerboseLevel.Warning, "2026-07-30 12:00:00.000", "EURUSD - ", "Engine - ", "message")
    assert line == "2026-07-30 12:00:00.000 - EURUSD - Warning - Engine - message\n"
    assert "\033" not in line

def test_format_colors_only_the_level():
    """With color on exactly one part of the line is colored, the level name after the shared tags."""
    LoggingAPI.console.set_color(True)
    line = LoggingAPI.console._format_(VerboseLevel.Warning, "2026-07-30 12:00:00.000", "EURUSD - ", "Engine - ", "message")
    assert LoggingAPI.console._YELLOW_ in line
    assert line.count(LoggingAPI.console._RESET_) == 1
    assert "EURUSD" in line and "\033" not in line.split("EURUSD")[0]

@pytest.mark.parametrize("level,color", [
    (VerboseLevel.Debug, "_GREEN_"), (VerboseLevel.Info, "_BLUE_"), (VerboseLevel.Alert, "_ORANGE_"),
    (VerboseLevel.Warning, "_YELLOW_"), (VerboseLevel.Error, "_RED_"), (VerboseLevel.Exception, "_DARKRED_")])
def test_every_level_has_a_distinct_color(level, color):
    """Each level renders with its own palette color."""
    LoggingAPI.console.set_color(True)
    line = LoggingAPI.console._format_(level, "moment", "", "", "message")
    assert getattr(LoggingAPI.console, color) in line

def test_colors_are_distinct_across_levels():
    """No two levels share a color: each palette entry's escape sequence, its level name and reset removed, is unique."""
    palette = LoggingAPI.console._palette_
    # The name alone would make every entry unique, so only the color part before it is compared
    colors = {palette[level].split(level.name)[0] for level in palette}
    assert all(color.startswith("\033[") for color in colors)
    assert len(colors) == len(palette)

def test_color_is_disabled_when_not_a_tty(monkeypatch):
    """A redirected output, which is not a terminal, gets no color."""
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    LoggingAPI.console.set_color(None)
    assert LoggingAPI.console._supports_() is False

def test_color_detection_survives_a_stream_without_isatty(monkeypatch):
    """A stream lacking `isatty` is read as one that renders no color."""
    class Bare:
        """A minimal output stream that only writes."""

        def write(self, text):
            """Discards the text."""
            pass
    monkeypatch.setattr(sys, "stdout", Bare())
    assert LoggingAPI.console._supports_() is False

def test_color_detection_survives_a_none_stream(monkeypatch):
    """A process without standard output (`sys.stdout` is None) gets no color."""
    monkeypatch.setattr(sys, "stdout", None)
    assert LoggingAPI.console._supports_() is False

def test_forced_color_overrides_detection():
    """`set_color` with True or False decides color whatever the stream supports."""
    LoggingAPI.console.set_color(True)
    assert LoggingAPI.console.Color is True
    LoggingAPI.console.set_color(False)
    assert LoggingAPI.console.Color is False

def test_color_none_returns_to_detection():
    """`set_color(None)` drops the override and detects color from the stream again."""
    LoggingAPI.console.set_color(True)
    LoggingAPI.console.set_color(None)
    assert LoggingAPI.console.Color == LoggingAPI.console._supports_()

def test_lock_blocks_color_changes():
    """A locked console ignores `set_color`."""
    LoggingAPI.console.set_color(False)
    LoggingAPI.console.lock()
    LoggingAPI.console.set_color(True)
    assert LoggingAPI.console.Color is False
    LoggingAPI.console.unlock()

def test_output_reaches_stdout(monkeypatch):
    """An accepted record is written to standard output."""
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stream)
    LoggingAPI.console.set_color(False)
    LoggingAPI.console.set_level(VerboseLevel.Debug)
    LoggingAPI("Screen").info(lambda: "Console Output: Delivered")
    assert "Console Output: Delivered" in stream.getvalue()

def test_output_is_resolved_lazily(monkeypatch):
    """Each record goes to whatever `sys.stdout` is at that moment, not to the one seen first."""
    LoggingAPI.console.set_color(False)
    LoggingAPI.console.set_level(VerboseLevel.Debug)
    log = LoggingAPI("Screen")
    first = io.StringIO()
    monkeypatch.setattr(sys, "stdout", first)
    log.info(lambda: "first stream")
    second = io.StringIO()
    monkeypatch.setattr(sys, "stdout", second)
    log.info(lambda: "second stream")
    assert "first stream" in first.getvalue()
    assert "second stream" in second.getvalue()
    assert "first stream" not in second.getvalue()

def test_unencodable_characters_do_not_raise(monkeypatch):
    """A character the stream's encoding lacks is replaced and the line is still written."""
    class Narrow(io.StringIO):
        """An output stream that, like a Windows console, only carries cp1252 characters."""

        encoding = "cp1252"

        def write(self, text):
            """
            Writes the text after checking it fits cp1252.

            Raises:
                UnicodeEncodeError: The text holds a character cp1252 lacks.
            """
            # StringIO accepts any character, so the encoding limit is enforced by hand
            text.encode("cp1252")
            return super().write(text)
    stream = Narrow()
    monkeypatch.setattr(sys, "stdout", stream)
    LoggingAPI.console.set_color(False)
    LoggingAPI.console.set_level(VerboseLevel.Debug)
    LoggingAPI("Narrow").info(lambda: "Phase Warmup: Completed · Done → ✔")
    assert "Phase Warmup" in stream.getvalue()

def test_write_to_a_broken_stream_never_raises(monkeypatch):
    """A stream that fails on write and flush never raises into the caller."""
    class Broken:
        """An output stream whose reader has gone away."""

        encoding = "utf-8"

        def isatty(self):
            """Returns False, so color detection passes and the write is reached."""
            return False

        def write(self, text):
            """Raises in place of writing."""
            raise OSError("pipe closed")

        def flush(self):
            """Raises in place of flushing."""
            raise OSError("pipe closed")
    monkeypatch.setattr(sys, "stdout", Broken())
    LoggingAPI.console.set_level(VerboseLevel.Debug)
    LoggingAPI("Broken").info(lambda: "should not raise")
    LoggingAPI.console.flush()

def test_virtual_terminal_probe_never_raises():
    """The Windows console probe answers True or False on every platform."""
    assert LoggingAPI.console._virtual_() in (True, False)

def test_supports_is_platform_aware(monkeypatch):
    """Off Windows a terminal gets color without the virtual terminal probe."""
    class Tty(io.StringIO):
        """An in-memory stream that claims to be a terminal."""

        def isatty(self):
            """Returns True, as an interactive terminal does."""
            return True
    monkeypatch.setattr(sys, "stdout", Tty())
    monkeypatch.setattr(sys, "platform", "linux")
    assert LoggingAPI.console._supports_() is True

def _kernel_(monkeypatch):
    """
    Makes the process look like a notebook kernel whose output is not a terminal.

    Args:
        monkeypatch: The fixture that undoes the patches after the test.
    """
    # The sink only probes for a notebook once IPython is imported, so an empty module stands in when it is not
    monkeypatch.setitem(sys.modules, "IPython", sys.modules.get("IPython") or type(sys)("IPython"))
    monkeypatch.setattr("Library.Logging.Logger.is_notebook", lambda: True)
    monkeypatch.setattr(sys, "stdout", io.StringIO())

def test_a_notebook_gets_color_although_its_output_is_not_a_tty(monkeypatch):
    """A notebook renders escape sequences, so it gets color without a terminal."""
    _kernel_(monkeypatch)
    LoggingAPI.console.set_color(None)
    # Color is decided when the sink opens, so it is reopened inside the fake kernel
    LoggingAPI.console.close()
    LoggingAPI.console.open()
    assert LoggingAPI.console.Color is True

def test_a_forced_false_overrides_the_notebook(monkeypatch):
    """`set_color(False)` keeps a notebook's output plain."""
    _kernel_(monkeypatch)
    LoggingAPI.console.set_color(False)
    # Color is decided when the sink opens, so it is reopened inside the fake kernel
    LoggingAPI.console.close()
    LoggingAPI.console.open()
    assert LoggingAPI.console.Color is False

def test_no_notebook_probe_without_ipython(monkeypatch):
    """A process that never imported IPython is not a notebook, and IPython is not probed to find out."""
    monkeypatch.delitem(sys.modules, "IPython", raising=False)
    monkeypatch.setattr("Library.Logging.Logger.is_notebook", lambda: pytest.fail("Probed IPython"))
    assert LoggerAPI._notebook_() is False