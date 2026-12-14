"""Progress reporting: `ProgressAPI` draws a bar on a terminal's stderr or writes `~progress~` JSON lines for a supervisor reading stdout, and `Phase` marks a run's lifecycle on the same wire."""
import json
import sys
import time
from typing import Union
from typing_extensions import Self

from Library.Utility.Datetime import seconds_to_clock
from Library.Utility.Enumeration import EnumerationAPI

class Phase(EnumerationAPI):
    """The lifecycle stages of a run that `ProgressAPI.phase` reports to a supervisor."""

    Initializing = 0
    Running = 1
    Terminating = 2

class ProgressAPI:
    """A progress tracker over a known total, plus the process-wide mute switch and the phase lines.

    `mute()` silences every phase line from the moment it is called and every tracker built while it holds. A tracker
    decides at construction: one built before `mute()` keeps reporting, so an outer tracker survives the mute that
    silences the trackers nested inside it (a sweep over many nested runs).

    Output goes to two independent channels: a bar on stderr when stderr is a terminal, and JSON lines prefixed with
    `SENTINEL` on stdout when stdout is not a terminal (a supervisor's pipe). Rendering is throttled twice: a render is
    tried only every `fraction` of the total, and happens only when `interval` seconds passed since the last one.
    """

    # The prefix a supervisor scans stdout for; public, so readers can match it
    SENTINEL: str = "~progress~"
    # The process-wide mute switch, read by every tracker at construction and by `phase` at write time
    _MUTED_: bool = False
    # Bar width in characters
    _WIDTH_: int = 28
    # Smoothing weight of the newest pace sample in the exponential moving average
    _ALPHA_: float = 0.2
    # Default seconds between renders
    _INTERVAL_: float = 0.25
    # Default share of the total between render attempts
    _FRACTION_: float = 0.01

    def __init__(self, total: int, *, label: Union[str, None] = None, unit: str = "step",
                 interval: Union[float, None] = None, fraction: Union[float, None] = None) -> None:
        """
        Args:
            total: The number of steps; a missing or negative total counts as 0, which disables the fraction and estimate.
            label: The stage shown before the bar and sent as `stage`.
            unit: The step's name in the bar.
            interval: Minimum seconds between renders; `_INTERVAL_` when None.
            fraction: Share of the total between render attempts; `_FRACTION_` when None, at least one step.
        """
        self._total_ = max(0, int(total or 0))
        self._label_ = label
        self._unit_ = unit
        self._interval_ = self._INTERVAL_ if interval is None else interval
        self._stride_ = max(1, int(self._total_ * (self._FRACTION_ if fraction is None else fraction)))
        self._position_ = 0
        # The position at which `advance` next tries to render; keeps the per-step cost to one comparison
        self._threshold_ = self._stride_
        self._started_ = time.monotonic()
        # The time and position of the last measured render, the base of the next pace sample
        self._stamp_ = self._started_
        self._anchor_ = 0
        self._pace_: Union[float, None] = None
        self._closed_ = False
        # Each channel is chosen once here, so a later mute() leaves this tracker reporting
        self._bar_ = not self._MUTED_ and self._attached_(sys.stderr)
        self._wire_ = not self._MUTED_ and not self._attached_(sys.stdout)

    def __enter__(self) -> Self:
        """Renders the empty bar at once and returns the tracker."""
        self._render_(force=True)
        return self

    def __exit__(self, *error) -> None:
        """Closes the tracker, whether the block succeeded or raised; the exception, if any, propagates."""
        self.close()

    @classmethod
    def mute(cls, muted: bool = True) -> None:
        """Turns the process-wide mute on or off (see the class docstring for what it silences)."""
        cls._MUTED_ = muted

    @classmethod
    def phase(cls, phase: Phase) -> None:
        """Writes a phase line for a supervisor reading stdout; nothing on a terminal or while muted.

        The mute is read at write time, so muting mid-run silences every later phase line. The line goes to the
        original stdout, so a redirection of `sys.stdout` inside the process does not swallow it; a failed write is
        ignored, since a phase line must never break the run.
        """
        stream = sys.__stdout__
        if cls._MUTED_ or stream is None or cls._attached_(stream): return
        try:
            stream.write(cls.SENTINEL + json.dumps({"phase": phase.name}, separators=(",", ":")) + "\n")
            stream.flush()
        except Exception:
            pass

    @staticmethod
    def _attached_(stream) -> bool:
        """Returns whether a stream is an interactive terminal; a missing or closed stream counts as not attached."""
        try: return bool(stream) and stream.isatty()
        except Exception: return False

    @property
    def fraction(self) -> float:
        """Returns the share done, capped at 1; 0 when the total is 0."""
        return min(1.0, self._position_ / self._total_) if self._total_ else 0.0

    @property
    def remaining(self) -> Union[float, None]:
        """Returns the estimated seconds left from the smoothed pace; None before the first pace sample or with no total."""
        if self._pace_ is None or not self._total_: return None
        return max(0.0, self._pace_ * (self._total_ - self._position_))

    def stage(self, label: Union[str, None]) -> None:
        """Changes the stage label and renders at once, so the new stage shows without waiting for progress."""
        self._label_ = label
        self._render_(force=True)

    def advance(self, step: int = 1) -> None:
        """Moves the position forward; renders only once the position reaches the next threshold, so it is cheap per step."""
        self._position_ += step
        if self._position_ < self._threshold_: return
        self._render_()

    def close(self) -> None:
        """
        Renders the final state once and ends the bar's line; later calls do nothing.

        The position jumps to the total, so a finished tracker always reports 100%; with no total it stays where it is.
        """
        if self._closed_: return
        self._closed_ = True
        self._position_ = self._total_ or self._position_
        self._render_(force=True, final=True)
        if self._bar_:
            try: sys.stderr.write("\n"); sys.stderr.flush()
            except Exception: pass

    def _measure_(self, now: float) -> None:
        """
        Folds the seconds per step since the last measurement into the smoothed pace.

        Nothing is measured without movement, so a forced render with no progress leaves the pace untouched.

        Args:
            now: The current monotonic time.
        """
        moved = self._position_ - self._anchor_
        if moved <= 0: return
        sample = (now - self._stamp_) / moved
        self._pace_ = sample if self._pace_ is None else self._pace_ * (1.0 - self._ALPHA_) + sample * self._ALPHA_
        self._anchor_, self._stamp_ = self._position_, now

    def _render_(self, force: bool = False, final: bool = False) -> None:
        """
        Draws the bar and emits the wire record, unless throttled.

        Any failure turns both channels off for good: progress output must never break the run it reports on.

        Args:
            force: Renders even within `interval` of the last render.
            final: Marks the wire record as the last one.
        """
        try:
            now = time.monotonic()
            if not force and now - self._stamp_ < self._interval_:
                # Too soon: push the threshold one stride further instead of rendering
                self._threshold_ = self._position_ + self._stride_
                return
            self._measure_(now)
            self._threshold_ = self._position_ + self._stride_
            if self._bar_: self._paint_(now)
            if self._wire_: self._emit_(now, final)
        except Exception:
            self._bar_ = self._wire_ = False

    def _paint_(self, now: float) -> None:
        """Redraws the bar in place on stderr (a carriage return, no newline); the trailing space covers the last character of a line one longer."""
        filled = int(self._WIDTH_ * self.fraction)
        bar = "█" * filled + "·" * (self._WIDTH_ - filled)
        head = f"{self._label_} " if self._label_ else ""
        sys.stderr.write(f"\r{head}[{bar}] {self.fraction * 100.0:5.1f}% · {self._position_:,}/{self._total_:,} {self._unit_}"
                         f" · {seconds_to_clock(now - self._started_)} elapsed · {seconds_to_clock(self.remaining)} left ")
        sys.stderr.flush()

    def _emit_(self, now: float, final: bool) -> None:
        """Writes one compact `SENTINEL`-prefixed JSON progress record on stdout for the supervisor."""
        record = {"fraction": round(self.fraction, 4), "position": self._position_, "total": self._total_,
                  "elapsed": round(now - self._started_, 2), "remaining": None if self.remaining is None else round(self.remaining, 2),
                  "stage": self._label_, "unit": self._unit_, "final": final}
        sys.stdout.write(self.SENTINEL + json.dumps(record, separators=(",", ":")) + "\n")
        sys.stdout.flush()