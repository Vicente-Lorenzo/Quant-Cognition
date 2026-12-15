"""The Database section: the section page and `DatabaseTableAPI`, the table base the Universe, Market and Book pages share."""
from dash import html

from Library.App.V2 import SectionPageAPI, TableAPI, PointAPI
from Library.Auth import RoleAPI

class DatabasePageAPI(SectionPageAPI):
    """The `/database` section page, a launchpad over the Universe, Market and Book pages."""

    def __init__(self, *, app) -> None:
        """
        Registers the page under `/database`.

        Args:
            app: The owning app.
        """
        super().__init__(app=app, path="/database", button="Database", icon="bi bi-database", description="Browse the universe, the tick tape and the mirrored accounts the data services keep current")

class DatabaseTableAPI(TableAPI):
    """A table of one database area, without row navigation, with the permission check and the card helpers its pages use."""

    _NAVIGABLE_ = False

    def _permitted_(self, role: RoleAPI = RoleAPI.Editor) -> bool:
        """
        Checks that the signed-in user may change data, and tells them when not.

        Args:
            role: The role the change requires.

        Returns:
            True when the user holds the role; otherwise False after a `Forbidden` notification.
        """
        from flask_login import current_user
        if current_user.grants(role): return True
        self.app.notify.error(f"The {role.name} role is required for this change", header="Forbidden")
        return False

    @staticmethod
    def _card_(label: str, value, tone: str = "") -> html.Div:
        """
        Builds one label and value card.

        Args:
            label: The caption.
            value: The value, shown with the table's cell formatting; a dash when empty.
            tone: An extra CSS class suffix for the value.

        Returns:
            The card.
        """
        return html.Div([html.Span(label, className="result-card-key"), html.Span(PointAPI.cell(value) if value not in (None, "") else "—", className=f"result-card-val{tone}")], className="result-card")

    @classmethod
    def _group_(cls, title: str, pairs: list, wide: bool = False) -> html.Div | None:
        """
        Builds a titled group of cards.

        Args:
            title: The group heading.
            pairs: `(label, value)` pairs, one card each.
            wide: Whether the cards use the wide layout.

        Returns:
            The group, or None when there are no pairs.
        """
        if not pairs: return None
        return html.Div([html.Div(title, className="result-group-title"), html.Div([cls._card_(label, value) for label, value in pairs], className="result-cards result-cards-wide" if wide else "result-cards")], className="result-group")

    @staticmethod
    def _key_(value) -> str | None:
        """Returns a row key as text, or None when it is None."""
        return None if value is None else str(value)

    @staticmethod
    def _hint_(text: str) -> html.Span:
        """Returns an inline hint span with the given text."""
        return html.Span(text, className="app-hint")