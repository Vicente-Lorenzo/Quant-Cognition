"""The base of the pages that show Scheduler data: `ManagedPageAPI`, a page that holds a `ManagerAPI` and refreshes when the runs change."""
from dash import html

from Library.App.V2 import PageAPI
from Library.Scheduler import ManagerAPI
from Library.Web.Core.Status import StatusAPI

class ManagedPageAPI(StatusAPI, PageAPI):
    """
    A page over the Scheduler's data: it owns a manager, renders run statuses and detail lists, and polls the run table's fingerprint.

    It is the one base of the Result and Scheduler page families.
    """

    _MARKDOWN_COLUMNS_ = {"Status"}

    def __init__(self, *, app, **kwargs) -> None:
        """
        Builds the page and its manager on the app's database.

        Args:
            app: The owning app.
            **kwargs: Forwarded to the page base.
        """
        super().__init__(app=app, **kwargs)
        self._manager_ = ManagerAPI(database=app.Database)

    @staticmethod
    def _details_(pairs) -> html.Div:
        """
        Builds a key-value list, leaving out the pairs without a value.

        Args:
            pairs: `(label, value)` pairs; plain values are shown as text, components as they are.

        Returns:
            The list of rows.
        """
        rows = []
        for label, value in pairs:
            if value is None or value == "": continue
            display = str(value) if isinstance(value, (str, int, float, bool)) else value
            rows.append(html.Div([html.Span(label, className="scheduler-detail-key"), html.Span(display, className="scheduler-detail-val")], className="scheduler-detail-row"))
        return html.Div(rows, className="scheduler-detail")

    def _markdown_columns_(self) -> set:
        """Returns the grid columns rendered as Markdown (the status LEDs)."""
        return self._MARKDOWN_COLUMNS_

    def _fingerprint_(self):
        """Returns the fingerprint of the run table, which the page's poll compares to decide whether to reload."""
        return self._manager_.fingerprint("Scheduler", "Run")