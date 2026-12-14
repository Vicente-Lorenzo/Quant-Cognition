"""
The brand this environment puts on its apps.

`AppAPI(assets=)` layers this folder between an application's own assets and the library's neutral
ones, so a file here (`Images/logo.png`, `favicon.ico`, a stylesheet) replaces the library's.
"""
from Library.Utility.Path import traceback_current_module

# The folder holding this environment's logo and favicon
ASSETS = traceback_current_module(resolve=True) / "Assets"