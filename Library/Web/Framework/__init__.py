"""The Framework section of the web app: the section page, the credential page and the hierarchy page."""
from Library.Web.Framework.Credential import CredentialPageAPI
from Library.Web.Framework.Hierarchy import HierarchyPageAPI
from Library.Web.Framework.Framework import FrameworkPageAPI

__all__ = [
    "CredentialPageAPI",
    "HierarchyPageAPI",
    "FrameworkPageAPI"
]