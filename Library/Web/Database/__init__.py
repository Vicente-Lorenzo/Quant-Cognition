"""The Database section of the web app: the section page and one page per database area (Universe, Market, Book)."""
from Library.Web.Database.Database import DatabaseTableAPI
from Library.Web.Database.Market import MarketDatabasePageAPI
from Library.Web.Database.Book import BookDatabasePageAPI
from Library.Web.Database.Universe import UniverseDatabasePageAPI
from Library.Web.Database.Database import DatabasePageAPI

__all__ = [
    "DatabaseTableAPI",
    "MarketDatabasePageAPI",
    "BookDatabasePageAPI",
    "UniverseDatabasePageAPI",
    "DatabasePageAPI"
]