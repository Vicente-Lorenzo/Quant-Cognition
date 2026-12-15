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
    """An unresolved placeholder fails at registration."""

    def test_unresolved_placeholder_raises(self):
        """A placeholder the context never registered raises a KeyError naming the trigger kind, the placeholder and the context."""
        with pytest.raises(KeyError, match="Output MY_ID is not registered on StubAPI"):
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
    """`True` coerces to the `Hidden` member."""

    def test_true_is_hidden(self):
        """`True` with no default gives the enum member, not its raw value."""
        assert InjectionType.coerce(True) is InjectionType.Hidden

    def test_explicit_default_and_disabled(self):
        """`True` takes the default it is given and `False` disables the injection."""
        assert InjectionType.coerce(True, InjectionType.Append) is InjectionType.Append and InjectionType.coerce(False) is InjectionType.Disabled

    def test_member_passes_through(self):
        """A member is returned unchanged, whatever the default."""
        assert InjectionType.coerce(InjectionType.Prepend) is InjectionType.Prepend

class TestServerWrapper:
    """A multi-output callback may return a single `no_update`."""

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
        with pytest.raises(ValueError, match="Callback Outputs: Failed · Expected 2 outputs"): self._wrap_(lambda clicks: None)(1, 1)

    def test_single_no_update_keeps_injected_outputs(self):
        """A single `no_update` from the callback still lets the injection's own output through."""
        original = [Output("a", "data"), Output("b", "data"), Input("trigger", "n_clicks")]
        wrapped, _ = inject_serverside_callback(mode=InjectionType.Hidden, injected_func=lambda payload: {"index": 1}, injected_args=[Output("d", "data")], original_func=lambda clicks: dash.no_update, original_args=original)
        assert wrapped(1) == (dash.no_update, dash.no_update, {"index": 1})

class TestDecorator:
    """Initial calls are derived from the lifecycle flags; an explicit value may only repeat them."""

    def test_conflicting_prevent_initial_call_raises(self):
        """A value the lifecycle flags contradict is refused, in either direction."""
        with pytest.raises(TypeError, match="conflicts with the lifecycle flags"):
            serverside_callback(Input("a", "value"), prevent_initial_call=False)
        with pytest.raises(TypeError, match="conflicts with the lifecycle flags"):
            serverside_callback(Input("a", "value"), on_init=True, prevent_initial_call=True)

    def test_matching_prevent_initial_call_is_accepted(self):
        """A value equal to the one the flags derive is kept as is."""
        decorated = serverside_callback(Input("a", "value"), prevent_initial_call=True)(lambda self, value: value)
        assert decorated.kwargs["prevent_initial_call"] is True

    def test_lifecycle_flags_derive_the_initial_call(self):
        """No lifecycle flag prevents the initial call; `on_init` allows it."""
        assert serverside_callback(Input("a", "value"))(lambda self, value: value).kwargs["prevent_initial_call"] is True
        assert serverside_callback(Input("a", "value"), on_init=True)(lambda self, value: value).kwargs["prevent_initial_call"] is False