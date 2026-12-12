"""
The databases this environment runs against.

Shared modules take a database name as an argument and never name one themselves; the entry points
read the name from here.
"""

# The production database every service, script and deployment of this environment uses.
DATABASE = "Quant"