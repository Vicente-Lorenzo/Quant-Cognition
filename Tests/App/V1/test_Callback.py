"""Tests for V1 callback declarations: trigger resolution, injection coercion, the server-side wrapper and the decorator."""
import dash
import pytest

from Library.App.V1.Callback import ComponentID, Output, Input, InjectionType, inject_serverside_callback, serverside_callback

class Holder:
    """Declares one placeholder, bound by name."""

    MY_ID = ComponentID()

class StubAPI:
    """An app-like context: a logger and an `identify` method."""

    class _Log_:
        """A logger that drops everything."""
        def debug(self, content, *args) -> None:
            """Ignores the message."""
            pass

    _log_ = _Log_()

    def identify(self, **kwargs) -> dict:
        """Returns the dict id unchanged."""
        return kwargs

class TestTrigger:
    """AC1: an unresolved placeholder fails at registration."""

    def test_unresolved_placeholder_raises(self):
        """A placeholder the context never registered raises a KeyError naming both."""
        with pytest.raises(KeyError, match="MY_ID is not registered on StubAPI"):
            Output(Holder.MY_ID, "data").build(StubAPI())

    def test_registered_placeholder_resolves(self):
        """A placeholder resolves to the id the context holds under the same attribute name."""
        stub = StubAPI()
        stub.MY_ID = {"type": "x"}
        assert Output(Holder.MY_ID, "data").build(stub).component_id == {"type": "x"}

    def test_plain_string_passes_through(self):
        """A string that names no attribute of the context is used as the id itself."""
        assert Output("plain", "data").build(StubAPI()).component_id == "plain"

class TestCoerce:
    """AC11: `True` coerces to the `Hidden` member."""

    def test_true_is_hidden(self):
        """`True` with no default gives the enum member, not its raw value."""
        assert InjectionType.coerce(True) is InjectionType.Hidden

    def test_explicit_default_and_disabled(self):
        """`True` takes the default it is given and `False` disables the injection."""
        assert InjectionType.coerce(True, InjectionType.Append) is InjectionType.Append and InjectionType.coerce(False) is InjectionType.Disabled

class TestServerWrapper:
    """AC12: a multi-output callback may return a single `no_update`."""

    def _wrap_(self, func):
        """Wraps a one-input, two-output callback with a hidden injection that adds one input."""
        injected = [Input("button", "n_clicks")]
        original = [Output("a", "data"), Output("b", "data"), Input("trigger", "n_clicks")]
        return inject_serverside_callback(mode=InjectionType.Hidden, injected_func=lambda payload: None, injected_args=injected, original_func=func, original_args=original)[0]

    def test_single_no_update_is_spread(self):
        """One `no_update` becomes one per output."""
        assert self._wrap_(lambda clicks: dash.no_update)(1, 1) == (dash.no_update, dash.no_update)

    def test_non_sequence_still_raises_value_error(self):
        """Any other single value from a multi-output callback is an error."""
        with pytest.raises(ValueError): self._wrap_(lambda clicks: None)(1, 1)

class TestDecorator:
    """AC13: initial calls are derived from the lifecycle flags only."""

    def test_explicit_prevent_initial_call_raises(self):
        """Passing `prevent_initial_call` is refused, since the flags would overwrite it silently."""
        with pytest.raises(TypeError, match="prevent_initial_call"):
            serverside_callback(Input("x", "value"), prevent_initial_call=False)