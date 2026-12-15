"""The web app's services: the system tray (kept out of the package `__init__` so importing `Library.Web` does not load waitress or pystray)."""
from Library.Web.Service.Tray import TrayAPI

__all__ = [
    "TrayAPI"
]