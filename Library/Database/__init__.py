"""Database access: `DatabaseAPI` with its Oracle, Postgres and SQL Server dialects, `QueryAPI` and the structure markers."""
from Library.Database.Query import QueryAPI
from Library.Database.Database import (
    DatabaseAPI,
    IdentityKey,
    PrimaryKey,
    ForeignKey,
    Text
)

from Library.Database import Oracle
from Library.Database.Oracle import *

from Library.Database import Postgres
from Library.Database.Postgres import *

from Library.Database import Microsoft
from Library.Database.Microsoft import *

__all__ = [
    "QueryAPI",
    "DatabaseAPI",
    "IdentityKey",
    "PrimaryKey",
    "ForeignKey",
    "Text",
    *Oracle.__all__,
    *Postgres.__all__,
    *Microsoft.__all__
]