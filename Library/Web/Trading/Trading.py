"""The live trading page: `TradingPageAPI`, a placeholder panel until positions, orders and account monitoring arrive."""
from dash import html

from Library.App.V2 import PageAPI, ContainerAPI, TextAPI

class TradingPageAPI(PageAPI):
    """The `/trading` page; it only announces that live monitoring is coming."""

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/trading`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/trading", button="Trading", icon="bi bi-broadcast", description="Monitor and control live trading strategies in real time")

    def content(self) -> list:
        """Returns the title, the lead and the placeholder panel."""
        return [
            TextAPI(text="Live Trading", classname="page-title", builder=html.H1),
            TextAPI(text="Monitor and control live trading strategies in real time.", classname="page-lead", builder=html.P),
            ContainerAPI(fluid=True, classname="panel", elements=[
                TextAPI(text="Active Strategies", classname="panel-title", builder=html.H5),
                TextAPI(text="No strategies running. Live positions, orders and account monitoring coming soon.", builder=html.P),
            ]),
        ]