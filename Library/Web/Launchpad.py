"""The landing page of the web app: `WebLaunchpadPageAPI`, the launchpad pinned to a 3x3 matrix of tiles."""
from Library.App.V2 import LaunchpadPageAPI

class WebLaunchpadPageAPI(LaunchpadPageAPI):
    """The root launchpad page of the web app, with its tiles laid out on a 3x3 matrix."""

    _MATRIX_ = (3, 3)