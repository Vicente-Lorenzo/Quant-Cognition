"""Fixtures of the web tests: the app built against the `Tests` database, and the pages the `Library.Web` package itself declares."""
import pytest

from Library.Web.App import WebAppAPI

@pytest.fixture(scope="session")
def application() -> WebAppAPI:
    """Builds the web app once per session, pointed at the `Tests` database and restored afterwards."""
    database, WebAppAPI.Database = WebAppAPI.Database, "Tests"
    try: yield WebAppAPI(name="Quant Cognition", title="Quant Cognition", team="Team", contact="team@quant.test", host="127.0.0.1", port=8098)
    finally: WebAppAPI.Database = database

@pytest.fixture(scope="session")
def owned(application) -> dict:
    """Returns the registered pages declared inside `Library.Web`, by endpoint, leaving out the framework's own pages."""
    import inspect
    from pathlib import Path
    from Library.Utility.Path import inspect_module
    root = inspect_module(inspect.getfile(WebAppAPI), resolve=True)
    return {endpoint: page for endpoint, page in application._pages_.items()
            if root in Path(inspect.getfile(type(page))).resolve().parents or Path(inspect.getfile(type(page))).resolve().parent == root}