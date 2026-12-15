"""Tests for the V1 notifier: per-browser queues, the client cookie and per-level durations."""
import flask

from Library.Logging import VerboseLevel
from Library.App.V1 import NotifierAPI
from Tests.App.V1.Harness import EchoAppAPI

def toast_duration(component) -> int | None:
    """Reads the duration Dash will render for a built toast."""
    return component.duration

class TestQueues:
    """Toasts are queued per browser."""

    def _notifier_(self) -> tuple[NotifierAPI, flask.Flask]:
        """Builds a notifier and a bare Flask app to open request contexts with."""
        return NotifierAPI(duration=5000, dismissable=True, persistence=None), flask.Flask("notifier")

    def test_toast_reaches_only_its_browser(self):
        """A toast raised in browser A's request is invisible to B and delivered to A."""
        notifier, server = self._notifier_()
        with server.test_request_context(headers={"Cookie": f"{NotifierAPI.cookie()}=a"}):
            notifier.info("For A")
        with server.test_request_context(headers={"Cookie": f"{NotifierAPI.cookie()}=b"}):
            assert notifier.stream() == []
        with server.test_request_context(headers={"Cookie": f"{NotifierAPI.cookie()}=a"}):
            assert len(notifier.stream()) == 1

    def test_toast_outside_a_request_reaches_the_next_browser(self):
        """A background toast goes, once, to the first browser that polls."""
        notifier, server = self._notifier_()
        notifier.warning("Background")
        with server.test_request_context(headers={"Cookie": f"{NotifierAPI.cookie()}=b"}):
            assert len(notifier.stream()) == 1
            assert notifier.stream() == []

    def test_queues_are_capped(self):
        """At most 1000 browser queues are kept, the oldest dropped first."""
        notifier, server = self._notifier_()
        for index in range(1005):
            with server.test_request_context(headers={"Cookie": f"{NotifierAPI.cookie()}={index}"}):
                notifier.info("Toast")
        assert len(notifier._buffers_) == 1000 and "0" not in notifier._buffers_ and "1004" in notifier._buffers_

    def test_cookie_is_set_once(self):
        """The first response sets the HttpOnly, same-site client cookie for the whole site, and later ones leave it alone."""
        client = EchoAppAPI().app.server.test_client()
        first = client.get("/_version_")
        assert f"{NotifierAPI.cookie()}=" in first.headers.get("Set-Cookie", "") and "HttpOnly" in first.headers["Set-Cookie"]
        assert "SameSite=Lax" in first.headers["Set-Cookie"] and "Path=/" in first.headers["Set-Cookie"]
        assert "Set-Cookie" not in client.get("/_version_").headers

class TestDurations:
    """Durations per level."""

    def test_dict_durations_reach_the_toast(self):
        """Each level's toast gets its own duration, `None` included."""
        notifier = NotifierAPI(duration={VerboseLevel.Info: 3000, VerboseLevel.Error: None}, dismissable=True, persistence=None)
        notifier.info("Info")
        notifier.error("Error")
        info, error = notifier.stream()
        assert toast_duration(info) == 3000 and toast_duration(error) is None

    def test_int_applies_to_every_level(self):
        """A single duration is used by every level."""
        notifier = NotifierAPI(duration=4000, dismissable=True, persistence=None)
        notifier.debug("Debug")
        notifier.exception("Exception")
        assert [toast_duration(toast) for toast in notifier.stream()] == [4000, 4000]

    def test_unlisted_level_has_no_duration(self):
        """A level missing from a duration dict keeps its toast until dismissed."""
        notifier = NotifierAPI(duration={VerboseLevel.Info: 1000}, dismissable=True, persistence=None)
        notifier.warning("Warning")
        assert [toast_duration(toast) for toast in notifier.stream()] == [None]

    def test_explicit_duration_wins(self):
        """A duration given to the call overrides the notifier's."""
        notifier = NotifierAPI(duration=3000, dismissable=True, persistence=None)
        notifier.info("Info", duration=10)
        assert [toast_duration(toast) for toast in notifier.stream()] == [10]