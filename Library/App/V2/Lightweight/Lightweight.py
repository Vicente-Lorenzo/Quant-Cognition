"""Lightweight Charts hosts for the V2 app: `LightweightAPI`, a div that carries a JSON workspace payload for `Lightweight.js` to draw, with its chart and table variants."""
import json
from dash import html
from typing import Any
from dataclasses import dataclass

from Library.App.V2.Component.Component import Component, ComponentAPI, StorageAPI
from Library.Statistic.Workspace import PointAPI, WorkspaceAPI
from Library.Utility.Typing import MISSING

@dataclass(kw_only=True)
class LightweightAPI(ComponentAPI):
    """
    A host the browser script fills: it holds the payload as JSON and the stores the script writes its selection and edits to.

    Attributes:
        role: What the script draws: `chart` or `table`.
        workspace: The name the script keys the state of the host by.
        payload: The workspace to draw: a `WorkspaceAPI`, a dict or JSON text.
        carrier: The id of the payload element, for a callback to replace its content.
        selection: The id of the store the script writes the selection to.
        edition: The id of the store the script writes cell edits to.
        height: A CSS maximum height, or `fill` to take the room of the parent.
    """

    classname: str = "lightweight"
    builder: type[Component] = html.Div
    role: str = "chart"

    workspace: str = "default"
    payload: Any = MISSING
    carrier: dict = MISSING
    selection: dict = MISSING
    edition: dict = MISSING
    height: str = MISSING

    PAYLOAD = "lightweight-payload"

    _FILL_ = "fill"

    def __post_init__(self):
        """Turns a given height into a maximum-height style."""
        super().__post_init__()
        if self.height is not MISSING and self.height != self._FILL_: self.style = {**self.style, "maxHeight": self.height}

    def arguments(self) -> dict:
        """Collects the keyword arguments, adding the workspace, the role and the fill flag as data attributes."""
        arguments = {**super().arguments(), "data-workspace": self.workspace, "data-role": self.role}
        if self.height == self._FILL_: arguments["data-fill"] = "1"
        return arguments

    def encode(self) -> str:
        """
        Serializes the payload.

        Returns:
            The JSON text; `{}` without a payload. The selection and edition ids are filled in unless the payload names its own.
        """
        payload = self.payload
        if payload is MISSING or payload is None: return "{}"
        if isinstance(payload, WorkspaceAPI):
            if self.selection is not MISSING and payload.outbound is None: payload.outbound = self.selection
            if self.edition is not MISSING and payload.edition is None: payload.edition = self.edition
            return payload.encode()
        if isinstance(payload, str): return payload
        data = dict(payload)
        if self.selection is not MISSING: data.setdefault("outbound", self.selection)
        if self.edition is not MISSING: data.setdefault("edition", self.edition)
        return json.dumps(PointAPI.compact(data), default=str, separators=(",", ":"))

    def build(self) -> list[Component]:
        """Builds the host with its payload element, the body the script draws into, and the selection and edition stores."""
        carrier = {"id": self.carrier} if self.carrier is not MISSING else {}
        elements = [html.Script(self.encode(), type="application/json", className=self.PAYLOAD, **carrier),
                    html.Div(className="lightweight-body")]
        hidden = [StorageAPI(id=self.selection, data=None)] if self.selection is not MISSING else []
        if self.edition is not MISSING: hidden.append(StorageAPI(id=self.edition, data=None))
        host = self.builder(elements, **self.arguments())
        return self.serialize([host], self.flatten(hidden))

@dataclass(kw_only=True)
class LightweightChartAPI(LightweightAPI):
    """A host that draws charts."""

    typename: str = "lightweight-chart"
    role: str = "chart"

@dataclass(kw_only=True)
class LightweightTableAPI(LightweightAPI):
    """A host that draws a table."""

    typename: str = "lightweight-table"
    role: str = "table"