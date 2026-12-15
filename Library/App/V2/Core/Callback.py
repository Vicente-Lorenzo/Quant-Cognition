"""
Callback declaration for the V2 app: trigger specs, injection splicing and the serverside and clientside decorators.

`Output`, `Input` and `State` name a component by placeholder, dict id or string and are resolved against the app or page
only when callbacks are registered. `serverside_callback` and `clientside_callback` mark a method with its triggers and
lifecycle flags; `inject_serverside` and `inject_clientside` splice the injected arguments around the method at wiring time.
"""
from __future__ import annotations

import dash
from enum import Enum
from functools import wraps
from typing_extensions import Self
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, Callable

from Library.Utility.Typing import MISSING, hasattribute, getattribute

if TYPE_CHECKING: from Library.App.V2 import AppAPI, PageAPI, Component

class ComponentID:
    """A class-level placeholder for a component id: it remembers the attribute name it is bound to, and the app or page replaces it with the real id."""

    def __set_name__(self, owner, name) -> None:
        """
        Records the attribute name the placeholder is assigned to.

        Args:
            owner: The class that holds the placeholder.
            name: The attribute name.
        """
        self.name = name

    def __repr__(self) -> str:
        """Returns the placeholder with its attribute name, `Unbound` before it is assigned."""
        return f"<{self.__class__.__name__}: {getattr(self, 'name', 'Unbound')}>"

class Trigger(ABC):
    """A component property named in a callback: resolved to a Dash id against an app or page when the callback is registered."""

    def __init__(self, component: str | dict | ComponentID, property: str) -> None:
        """
        Args:
            component: A `ComponentID` placeholder, a dict id description, or a literal id string.
            property: The component property.
        """
        self.component = component
        self.property = property

    @abstractmethod
    def build(self, context: AppAPI | PageAPI) -> tuple[dict, str]:
        """
        Resolves the component to a Dash id.

        Lookup order: a dict is identified under the context; a name is read from the context, then from its app; a placeholder
        found nowhere is an error; anything else is taken as a literal id.

        Args:
            context: The app or page the callback is registered on.

        Returns:
            The id and the property.

        Raises:
            KeyError: A `ComponentID` placeholder that resolves on neither the context nor its app.
        """
        from Library.App.V2.Page.Page import PageAPI
        trigger = self.__class__.__name__
        component = self.component.name if isinstance(self.component, ComponentID) else self.component
        if isinstance(component, dict):
            cid = context.identify(**component)
            load = "Hardcode Dict"
        elif hasattribute(context, component):
            cid = getattribute(context, component)
            load = "Page Attribute" if isinstance(context, PageAPI) else "Global Attribute"
        elif isinstance(context, PageAPI) and hasattribute(context.app, component):
            cid = getattribute(context.app, component)
            load = "Global Attribute"
        elif isinstance(self.component, ComponentID):
            # A placeholder that resolves nowhere is a missing registration; with suppress_callback_exceptions Dash would
            # otherwise bind the callback to the attribute name and it would silently never fire
            raise KeyError(f"Trigger Resolution: Failed · {component} is not registered on {type(context).__name__}")
        else:
            cid = component
            load = "Hardcode String"
        context._log_.debug(lambda: f"Trigger Operation: Resolved ({load}) · {trigger} · {cid} @ {self.property}")
        return cid, self.property

class Output(Trigger):
    """An output of a callback."""

    def __init__(self, component: str | dict | ComponentID, property: str, allow_duplicate: bool = True) -> None:
        """
        Args:
            component: A `ComponentID` placeholder, a dict id description, or a literal id string.
            property: The component property written.
            allow_duplicate: Whether other callbacks may write the same output.
        """
        super().__init__(component=component, property=property)
        self.allow_duplicate = allow_duplicate

    def build(self, context: AppAPI | PageAPI) -> dash.Output:
        """
        Builds the Dash output.

        Args:
            context: The app or page the callback is registered on.
        """
        component, property = super().build(context=context)
        return dash.Output(component_id=component, component_property=property, allow_duplicate=self.allow_duplicate)

class Input(Trigger):
    """An input of a callback: a change of the property fires it."""

    def __init__(self, component: str | dict | ComponentID, property: str, allow_optional: bool = True) -> None:
        """
        Args:
            component: A `ComponentID` placeholder, a dict id description, or a literal id string.
            property: The component property read.
            allow_optional: Whether the callback still fires when the component is not in the layout.
        """
        super().__init__(component=component, property=property)
        self.allow_optional = allow_optional

    def build(self, context: AppAPI | PageAPI) -> dash.Input:
        """
        Builds the Dash input.

        Args:
            context: The app or page the callback is registered on.
        """
        component, property = super().build(context=context)
        return dash.Input(component_id=component, component_property=property, allow_optional=self.allow_optional)

class State(Trigger):
    """A state of a callback: read when it fires, never a trigger."""

    def __init__(self, component: str | dict | ComponentID, property: str, allow_optional: bool = True) -> None:
        """
        Args:
            component: A `ComponentID` placeholder, a dict id description, or a literal id string.
            property: The component property read.
            allow_optional: Whether the callback still fires when the component is not in the layout.
        """
        super().__init__(component=component, property=property)
        self.allow_optional = allow_optional

    def build(self, context: AppAPI | PageAPI) -> dash.State:
        """
        Builds the Dash state.

        Args:
            context: The app or page the callback is registered on.
        """
        component, property = super().build(context=context)
        return dash.State(component_id=component, component_property=property, allow_optional=self.allow_optional)

def flatten(*args) -> list:
    """
    Flattens one level: tuples and lists are spread, everything else is kept.

    Args:
        *args: Triggers or lists of them.
    """
    flat = []
    for arg in args:
        if isinstance(arg, (tuple, list)): flat.extend(arg)
        else: flat.append(arg)
    return flat

def sort(*args) -> tuple[list, list, list, list]:
    """
    Splits the arguments into outputs, inputs, states and the rest, keeping their order within each kind.

    Args:
        *args: Triggers, Dash dependencies or lists of them.

    Returns:
        The outputs, the inputs, the states and the other arguments.
    """
    outputs, inputs, states, others = [], [], [], []
    for arg in flatten(*args):
        if isinstance(arg, (Output, dash.dependencies.Output)): outputs.append(arg)
        elif isinstance(arg, (Input, dash.dependencies.Input)): inputs.append(arg)
        elif isinstance(arg, (State, dash.dependencies.State)): states.append(arg)
        else: others.append(arg)
    return outputs, inputs, states, others

class InjectionType(Enum):
    """
    How an injected callback argument reaches the callback.

    `Hidden` wires the injected triggers without passing them to the function, `Prepend` and `Append` pass their values
    before or after the function's own arguments, and `Disabled` leaves the injection out.
    """

    Disabled = 0
    Hidden = 1
    Prepend = 2
    Append = 3

    @classmethod
    def coerce(cls, value, default: InjectionType = MISSING) -> Self:
        """
        Normalizes a decorator flag into an injection type.

        Args:
            value: An injection type, or a bool where True means the default.
            default: The type True stands for; `Hidden` when not given.

        Returns:
            The type; `Disabled` for False or anything else.
        """
        if isinstance(value, cls): return value
        if value is True: return cls.Hidden if default is MISSING else default
        return cls.Disabled

def _layout_(specs: list[dict], original_args: list | tuple) -> tuple[list, dict]:
    """
    Arranges the injected triggers around the callback's own.

    Args:
        specs: The injection specs: mode, arguments and hooks.
        original_args: The triggers the callback declared.

    Returns:
        The full argument list in Dash order, and the plan: each spec's slices into the inputs and states, the callback's own slices and its output counts.
    """
    o_out, o_in, o_st, o_oth = sort(original_args)
    prepared = []
    for spec in specs:
        io, ii, ist, _ = sort(spec["args"])
        prepared.append({**spec, "io": io, "ii": ii, "is": ist})
    # The layout is every Prepend injection, then the callback's own triggers, then the rest: each slice below follows it
    prepend = [spec for spec in prepared if spec["mode"] is InjectionType.Prepend]
    append = [spec for spec in prepared if spec["mode"] is not InjectionType.Prepend]
    inputs = []
    for spec in prepend: spec["in_slice"] = (len(inputs), len(inputs) + len(spec["ii"])); inputs += spec["ii"]
    o_in_slice = (len(inputs), len(inputs) + len(o_in)); inputs += o_in
    for spec in append: spec["in_slice"] = (len(inputs), len(inputs) + len(spec["ii"])); inputs += spec["ii"]
    base, states = len(inputs), []
    for spec in prepend: spec["st_slice"] = (base + len(states), base + len(states) + len(spec["is"])); states += spec["is"]
    o_st_slice = (base + len(states), base + len(states) + len(o_st)); states += o_st
    for spec in append: spec["st_slice"] = (base + len(states), base + len(states) + len(spec["is"])); states += spec["is"]
    outputs = [trigger for spec in prepend for trigger in spec["io"]] + o_out + [trigger for spec in append for trigger in spec["io"]]
    all_args = [*outputs, *inputs, *states, *o_oth]
    plan = {"prepared": prepared, "o_in_slice": o_in_slice, "o_st_slice": o_st_slice, "n_o_out": len(o_out), "n_out": len(outputs)}
    return all_args, plan

def _block_(value: Any, count: int) -> list:
    """
    Spreads one callback's return value over the number of outputs it owns.

    Args:
        value: What the callback returned: `None` or a single `dash.no_update` for "no change", one value, or a sequence.
        count: The number of outputs the value fills.

    Returns:
        Exactly `count` values.
    """
    # Dash accepts one no_update for a multi-output callback; spreading it keeps the other blocks' outputs merging in
    if value is None or isinstance(value, type(dash.no_update)): return [dash.no_update] * count
    return [value] if count == 1 else list(value)

def inject_serverside(specs: list[dict], original_func: Callable, original_args: list | tuple) -> tuple[Callable, list]:
    """
    Wraps a function so the injected inputs reach the `pre` hooks, the function and the `post` hooks in turn.

    Args:
        specs: The injection specs: mode, arguments and hooks.
        original_func: The callback function.
        original_args: The triggers the callback declared.

    Returns:
        The wrapped function and the full argument list to register it with.
    """
    all_args, plan = _layout_(specs, original_args)
    prepared, o_in_slice, o_st_slice = plan["prepared"], plan["o_in_slice"], plan["o_st_slice"]
    n_o_out, n_out = plan["n_o_out"], plan["n_out"]
    @wraps(original_func)
    def wrapped(*args, **kwargs):
        """
        Runs the hooks around the original function; a `pre` hook may raise `PreventUpdate` to skip the whole callback.

        Args:
            *args: The values Dash passes, in the order of the full argument list.
            **kwargs: Forwarded to the original function.

        Returns:
            The outputs in the order of the full argument list.
        """
        ni, ns = list(args[o_in_slice[0]:o_in_slice[1]]), list(args[o_st_slice[0]:o_st_slice[1]])
        ii = [list(args[spec["in_slice"][0]:spec["in_slice"][1]]) for spec in prepared]
        iss = [list(args[spec["st_slice"][0]:spec["st_slice"][1]]) for spec in prepared]
        pre_out = [spec["pre"]({"injected_inputs": ii[i], "injected_states": iss[i], "original_inputs": ni, "original_states": ns}) if spec["pre"] else None for i, spec in enumerate(prepared)]
        fwd_in = [value for i, spec in enumerate(prepared) if spec["mode"] is InjectionType.Prepend for value in ii[i]] + ni + [value for i, spec in enumerate(prepared) if spec["mode"] is InjectionType.Append for value in ii[i]]
        fwd_st = [value for i, spec in enumerate(prepared) if spec["mode"] is InjectionType.Prepend for value in iss[i]] + ns + [value for i, spec in enumerate(prepared) if spec["mode"] is InjectionType.Append for value in iss[i]]
        original_outputs = original_func(*fwd_in, *fwd_st, **kwargs)
        no = _block_(original_outputs, n_o_out) if n_o_out > 1 else [original_outputs] if n_o_out == 1 else []
        io = [spec["post"]({"injected_inputs": ii[i], "injected_states": iss[i], "original_inputs": ni, "original_states": ns, "injected_outputs": pre_out[i], "original_outputs": no}) if spec["post"] else pre_out[i] for i, spec in enumerate(prepared)]
        result = [value for i, spec in enumerate(prepared) if spec["mode"] is InjectionType.Prepend for value in _block_(io[i], len(spec["io"]))] + no + [value for i, spec in enumerate(prepared) if spec["mode"] is not InjectionType.Prepend for value in _block_(io[i], len(spec["io"]))]
        if n_out == 0: return None
        return result[0] if n_out == 1 else tuple(result)
    return wrapped, all_args

def inject_clientside(specs: list[dict], original_js: str, original_args: list | tuple) -> tuple[str, list]:
    """
    Wraps clientside JavaScript so the injected inputs reach the `pre` hooks, the function and the `post` hooks in turn.

    Args:
        specs: The injection specs: mode, arguments and hooks, with the hooks as JavaScript source.
        original_js: The source of the callback function.
        original_args: The triggers the callback declared.

    Returns:
        The wrapped JavaScript and the full argument list to register it with.
    """
    all_args, plan = _layout_(specs, original_args)
    prepared, n_o_out, n_out = plan["prepared"], plan["n_o_out"], plan["n_out"]
    prepend, append = InjectionType.Prepend.value, InjectionType.Append.value
    entries = ["{inA:%d,inB:%d,stA:%d,stB:%d,nio:%d,mode:%d,pre:%s,post:%s}" % (spec["in_slice"][0], spec["in_slice"][1], spec["st_slice"][0], spec["st_slice"][1], len(spec["io"]), spec["mode"].value, f"({spec['pre_js']})" if spec["pre_js"] else "null", f"({spec['post_js']})" if spec["post_js"] else "null") for spec in prepared]
    # A `pre` hook that returns no_update aborts the callback: every output is left unchanged
    abort = "nu" if n_out <= 1 else "[" + ",".join(["nu"] * n_out) + "]"
    wrapped_js = f"""
    function() {{
        var nu = window.dash_clientside.no_update;
        var args = Array.from(arguments);
        var specs = [{",".join(entries)}];
        var original = {original_js};
        var ni = args.slice({plan["o_in_slice"][0]}, {plan["o_in_slice"][1]});
        var ns = args.slice({plan["o_st_slice"][0]}, {plan["o_st_slice"][1]});
        var ii = [], iss = [], preOut = [];
        for (var i = 0; i < specs.length; i++) {{ ii.push(args.slice(specs[i].inA, specs[i].inB)); iss.push(args.slice(specs[i].stA, specs[i].stB)); preOut.push(null); }}
        for (var i = 0; i < specs.length; i++) if (specs[i].pre) {{
            var r = specs[i].pre({{injected_inputs: ii[i], injected_states: iss[i], original_inputs: ni, original_states: ns}});
            if (r === nu) return {abort};
            preOut[i] = r;
        }}
        var fin = [], fst = [];
        for (var i = 0; i < specs.length; i++) if (specs[i].mode === {prepend}) {{ fin = fin.concat(ii[i]); fst = fst.concat(iss[i]); }}
        fin = fin.concat(ni); fst = fst.concat(ns);
        for (var i = 0; i < specs.length; i++) if (specs[i].mode === {append}) {{ fin = fin.concat(ii[i]); fst = fst.concat(iss[i]); }}
        var oo = original.apply(null, fin.concat(fst));
        var no = ({n_o_out} > 1) ? oo : (({n_o_out} === 1) ? [oo] : []);
        var io = [];
        for (var i = 0; i < specs.length; i++) io.push(specs[i].post ? specs[i].post({{injected_inputs: ii[i], injected_states: iss[i], original_inputs: ni, original_states: ns, injected_outputs: preOut[i], original_outputs: no}}) : preOut[i]);
        function block(v, c) {{ if (v === null || v === undefined) {{ var a = []; for (var j = 0; j < c; j++) a.push(nu); return a; }} return Array.isArray(v) ? v : [v]; }}
        var res = [];
        for (var i = 0; i < specs.length; i++) if (specs[i].mode === {prepend}) res = res.concat(block(io[i], specs[i].nio));
        res = res.concat(no);
        for (var i = 0; i < specs.length; i++) if (specs[i].mode !== {prepend}) res = res.concat(block(io[i], specs[i].nio));
        if ({n_out} <= 1) return res.length > 0 ? res[0] : undefined;
        return res;
    }}
    """
    return wrapped_js, all_args

def callback(*args,
             js: bool,
             on_init: bool | InjectionType,
             on_click: bool | InjectionType,
             on_enter: bool | InjectionType,
             on_reenter: bool | InjectionType,
             on_route: bool | InjectionType,
             on_leave: bool | InjectionType,
             on_clean_memory: bool | InjectionType,
             on_clean_session: bool | InjectionType,
             on_clean_local: bool | InjectionType,
             on_clean_reset: bool | InjectionType,
             on_loading: bool | InjectionType,
             on_loading_content: bool | InjectionType,
             on_loading_sidebar: bool | InjectionType,
             on_email: bool | InjectionType,
             running: list[tuple],
             progress: Component | list[Component],
             cancel: list[Component],
             interval: int,
             progress_default: Any,
             **kwargs) -> Callable:
    """
    Marks a function as a callback: records its triggers and flags on it for the app to wire.

    Args:
        *args: The outputs, inputs and states.
        js: Whether the function returns JavaScript source rather than running on the server.
        on_init: Fire on the initial load of the app.
        on_click: Skip the call unless one of its own inputs is truthy, as a click on a button that is only just rendered is not.
        on_enter: Fire when the page is entered.
        on_reenter: Fire when the page is shown again.
        on_route: Fire on every route to the page.
        on_leave: Fire when the page is left.
        on_clean_memory: Fire when the memory storage is cleaned.
        on_clean_session: Fire when the session storage is cleaned.
        on_clean_local: Fire when the local storage is cleaned.
        on_clean_reset: Fire when everything is reset.
        on_loading: Show the content and sidebar loading overlays while it runs.
        on_loading_content: Show the content loading overlay while it runs.
        on_loading_sidebar: Show the sidebar loading overlay while it runs.
        on_email: Copy its first output to the email store.
        running: Dash `running` triples to apply while it runs.
        progress: The progress outputs of a background callback.
        cancel: The triggers that cancel a background callback.
        interval: The polling interval of a background callback in milliseconds.
        progress_default: The initial value of the progress outputs.
        **kwargs: Forwarded to Dash.

    Returns:
        The decorator.

    Raises:
        TypeError: `prevent_initial_call` is given: it is derived from the lifecycle flags.
    """
    # A callback with no lifecycle trigger must not fire on the initial load
    prevent = (
        InjectionType.coerce(on_init) is InjectionType.Disabled and
        InjectionType.coerce(on_enter) is InjectionType.Disabled and
        InjectionType.coerce(on_reenter) is InjectionType.Disabled and
        InjectionType.coerce(on_route) is InjectionType.Disabled and
        InjectionType.coerce(on_leave) is InjectionType.Disabled
    )
    # prevent_initial_call is derived from the lifecycle flags; a caller's own value would be silently overwritten
    if "prevent_initial_call" in kwargs: raise TypeError("Callback Declaration: Failed · prevent_initial_call is derived from on_init · on_enter · on_reenter · on_route · on_leave")
    kwargs["prevent_initial_call"] = True if prevent else "initial_duplicate"
    def decorator(func):
        """Stores the declaration on the function."""
        func.callback = True
        func.js = js
        func.kwargs = kwargs
        func.on_init = on_init
        func.on_click = on_click
        func.on_enter = on_enter
        func.on_reenter = on_reenter
        func.on_route = on_route
        func.on_leave = on_leave
        func.on_clean_memory = on_clean_memory
        func.on_clean_session = on_clean_session
        func.on_clean_local = on_clean_local
        func.on_clean_reset = on_clean_reset
        func.on_loading = on_loading
        func.on_loading_content = on_loading_content
        func.on_loading_sidebar = on_loading_sidebar
        func.running = running
        func.progress = progress
        func.cancel = cancel
        func.on_email = on_email
        func.interval = interval
        func.progress_default = progress_default
        func.args = flatten(*sort(args))
        return func
    return decorator

def clientside_callback(*args,
                        on_init: bool | InjectionType = InjectionType.Disabled,
                        on_click: bool | InjectionType = InjectionType.Disabled,
                        on_enter: bool | InjectionType = InjectionType.Disabled,
                        on_reenter: bool | InjectionType = InjectionType.Disabled,
                        on_route: bool | InjectionType = InjectionType.Disabled,
                        on_leave: bool | InjectionType = InjectionType.Disabled,
                        on_clean_memory: bool | InjectionType = InjectionType.Disabled,
                        on_clean_session: bool | InjectionType = InjectionType.Disabled,
                        on_clean_local: bool | InjectionType = InjectionType.Disabled,
                        on_clean_reset: bool | InjectionType = InjectionType.Disabled,
                        on_loading: bool | InjectionType = InjectionType.Disabled,
                        on_loading_content: bool | InjectionType = InjectionType.Disabled,
                        on_loading_sidebar: bool | InjectionType = InjectionType.Disabled,
                        on_email: bool | InjectionType = InjectionType.Disabled,
                        running: list[tuple] = None,
                        progress: Component | list[Component] = None,
                        cancel: list[Component] = None,
                        interval: int = None,
                        progress_default: Any = None,
                        **kwargs) -> Callable:
    """Declares a clientside callback: the decorated method returns the JavaScript source; see `callback` for the arguments."""
    return callback(*args, js=True, on_init=on_init, on_click=on_click, on_enter=on_enter, on_reenter=on_reenter, on_route=on_route, on_leave=on_leave, on_clean_memory=on_clean_memory, on_clean_session=on_clean_session, on_clean_local=on_clean_local, on_clean_reset=on_clean_reset, on_loading=on_loading, on_loading_content=on_loading_content, on_loading_sidebar=on_loading_sidebar, on_email=on_email, running=running, progress=progress, cancel=cancel, interval=interval, progress_default=progress_default, **kwargs)

def serverside_callback(*args,
                        on_init: bool | InjectionType = InjectionType.Disabled,
                        on_click: bool | InjectionType = InjectionType.Disabled,
                        on_enter: bool | InjectionType = InjectionType.Disabled,
                        on_reenter: bool | InjectionType = InjectionType.Disabled,
                        on_route: bool | InjectionType = InjectionType.Disabled,
                        on_leave: bool | InjectionType = InjectionType.Disabled,
                        on_clean_memory: bool | InjectionType = InjectionType.Disabled,
                        on_clean_session: bool | InjectionType = InjectionType.Disabled,
                        on_clean_local: bool | InjectionType = InjectionType.Disabled,
                        on_clean_reset: bool | InjectionType = InjectionType.Disabled,
                        on_loading: bool | InjectionType = InjectionType.Disabled,
                        on_loading_content: bool | InjectionType = InjectionType.Disabled,
                        on_loading_sidebar: bool | InjectionType = InjectionType.Disabled,
                        on_email: bool | InjectionType = InjectionType.Disabled,
                        background: bool = False,
                        memoize: bool = False,
                        manager: str = None,
                        running: list[tuple] = None,
                        progress: Component | list[Component] = None,
                        cancel: list[Component] = None,
                        interval: int = None,
                        progress_default: Any = None,
                        **kwargs) -> Callable:
    """
    Declares a serverside callback: the decorated method runs in Python; see `callback` for the arguments.

    Args:
        background: Whether it runs as a Dash background callback.
        memoize: Dropped when wiring; kept so the flag can be declared.
        manager: The background callback manager.
    """
    return callback(*args, js=False, on_init=on_init, on_click=on_click, on_enter=on_enter, on_reenter=on_reenter, on_route=on_route, on_leave=on_leave, on_clean_memory=on_clean_memory, on_clean_session=on_clean_session, on_clean_local=on_clean_local, on_clean_reset=on_clean_reset, on_loading=on_loading, on_loading_content=on_loading_content, on_loading_sidebar=on_loading_sidebar, on_email=on_email, background=background, memoize=memoize, manager=manager, running=running, progress=progress, cancel=cancel, interval=interval, progress_default=progress_default, **kwargs)

def modal_callbacks(modal: ComponentID, opener: ComponentID = MISSING, closer: ComponentID = MISSING) -> tuple:
    """
    Builds the callbacks that open and close a modal from a button.

    Args:
        modal: The modal.
        opener: The button that opens it; no open callback when not given.
        closer: The button that closes it; no close callback when not given.

    Returns:
        The callbacks, to be set as methods of the app or page.
    """
    callbacks = []
    if opener is not MISSING:
        @serverside_callback(Output(modal, "is_open"), Input(opener, "n_clicks"), on_click=InjectionType.Hidden)
        def _open_modal_(self, clicks):
            """Opens the modal."""
            return True
        callbacks.append(_open_modal_)
    if closer is not MISSING:
        @serverside_callback(Output(modal, "is_open"), Input(closer, "n_clicks"), on_click=InjectionType.Hidden)
        def _close_modal_(self, clicks):
            """Closes the modal."""
            return False
        callbacks.append(_close_modal_)
    return tuple(callbacks)