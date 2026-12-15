"""Pages of the V2 app: `PageAPI` and its refreshing, launchpad, login, settings and form variants."""
from Library.App.V2.Page.Page import (
    PageAPI,
    RefreshAPI
)
from Library.App.V2.Page.Launchpad import (
    LinkAPI,
    LaunchpadAPI,
    SectionPageAPI,
    LaunchpadPageAPI
)
from Library.App.V2.Page.Login import LoginPageAPI
from Library.App.V2.Page.Settings import SettingsPageAPI
from Library.App.V2.Page.Form import FormAPI

__all__ = [
    "PageAPI",
    "RefreshAPI",
    "LinkAPI",
    "LaunchpadAPI",
    "SectionPageAPI",
    "LaunchpadPageAPI",
    "LoginPageAPI",
    "SettingsPageAPI",
    "FormAPI"
]