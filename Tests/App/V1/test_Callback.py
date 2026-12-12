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
        def debug(self, content, *args) -> None: pass

    _log_ = _Log_()

    def identify(self, **kwargs) -> dict:
        """Returns the dict id unchanged."""
        return kwargs

class TestTrigger:
    """AC1: an unresolved placeholder fails at registration."""

    def test_unresolved_placeholder_raises(self):
        with pytest.raises(KeyError, match="MY_ID is not registered on StubAPI"):
            Output(Holder.MY_ID, "data").build(StubAPI())

    def test_registered_placeholder_resolves(self):
        stub = StubAPI()
        stub.MY_ID = {"type": "x"}
        assert Output(Holder.MY_ID, "data").build(stub).component_id == {"type": "x"}

    def test_plain_string_passes_through(self):
        assert Output("plain", "data").build(StubAPI()).component_id == "plain"

class TestCoerce:
    """AC11: `True` coerces to the `Hidden` member."""

    def test_true_is_hidden(self):
        assert InjectionType.coerce(True) is InjectionType.Hidden

    def test_explicit_default_and_disabled(self):
        assert InjectionType.coerce(True, InjectionType.Append) is InjectionType.Append and InjectionType.coerce(False) is InjectionType.Disabled

class TestServerWrapper:
    """AC12: a multi-output callback may return a single `no_update`."""

    def _wrap_(self, func):
        injected = [Input("button", "n_clicks")]
        original = [Output("a", "data"), Output("b", "data"), Input("trigger", "n_clicks")]
        return inject_serverside_callback(mode=InjectionType.Hidden, injected_func=lambda payload: None, injected_args=injected, original_func=func, original_args=original)[0]

    def test_single_no_update_is_spread(self):
        assert self._wrap_(lambda clicks: dash.no_update)(1, 1) == (dash.no_update, dash.no_update)

    def test_non_sequence_still_raises_value_error(self):
        with pytest.raises(ValueError): self._wrap_(lambda clicks: None)(1, 1)

class TestDecorator:
    """AC13: initial calls are derived from the lifecycle flags only."""

    def test_explicit_prevent_initial_call_raises(self):
        with pytest.raises(TypeError, match="prevent_initial_call"):
            serverside_callback(Input("x", "value"), prevent_initial_call=False)