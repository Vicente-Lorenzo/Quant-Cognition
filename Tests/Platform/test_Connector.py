"""Tests for the generated C# connector enums that mirror a shared module's enum."""
from Library.Logging import VerboseLevel

def test_the_generated_verbose_level_matches_the_library(connector_enums):
    """The generated C# enum carries the same names and values in the same order."""
    assert list(connector_enums["VerboseLevel"].items()) == [(level.name, level.value) for level in VerboseLevel]