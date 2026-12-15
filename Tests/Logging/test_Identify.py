"""Tests for logger identity: the owner tag derived from the calling frame and the subsystem tag derived from its package.

`LoggingAPI` resolves its leading tags from whoever constructs it, so these tests build loggers from instances,
class methods, static methods, plain and nested functions and module level, and check the frame helpers of
`Library.Utility.Runtime` the derivation is built on.
"""
import sys
import types
from pathlib import Path

import pytest

from Library.Logging import LoggingAPI, VerboseLevel
from Library.Utility.Runtime import find_caller_class, find_caller_module, find_caller_package, find_frame_class, find_frame_module, find_frame_package, find_root_package

class OwnerAPI:
    """An owner that builds loggers from instance methods."""

    def __init__(self):
        """Builds the logger in the constructor, the usual place."""
        self.log = LoggingAPI()

    def rebuild(self):
        """Returns a logger built from an ordinary method, outside the constructor."""
        return LoggingAPI()

class FactoryAPI:
    """An owner that builds loggers without an instance."""

    @classmethod
    def build(cls):
        """Returns a logger built from a class method, where only `cls` is in the frame."""
        return LoggingAPI()

    @staticmethod
    def detached():
        """Returns a logger built from a static method, where only the qualified name names the class."""
        return LoggingAPI()

def _function_():
    """Returns a logger built from a module-level function, which has no owning class."""
    return LoggingAPI()

def _nested_():
    """Returns a logger built from a function nested in a module-level function."""
    def inner():
        """Builds the logger one frame deeper."""
        return LoggingAPI()
    return inner()

_MODULE_ = None

def test_class_comes_from_the_owning_instance():
    """The owner tag is the class of the instance that builds the logger."""
    assert OwnerAPI().log.InstanceTags[0] == "OwnerAPI"

def test_class_is_derived_in_any_method_not_just_init():
    """The owner tag is derived in any instance method, not only in `__init__`."""
    assert OwnerAPI().rebuild().InstanceTags[0] == "OwnerAPI"

def test_class_comes_from_the_owning_class_in_a_classmethod():
    """A class method yields the class as the owner tag."""
    assert FactoryAPI.build().InstanceTags[0] == "FactoryAPI"

@pytest.mark.skipif(sys.version_info < (3, 11), reason="Code objects carry co_qualname from Python 3.11")
def test_class_comes_from_the_qualname_in_a_staticmethod():
    """A static method yields the class read from its qualified name."""
    assert FactoryAPI.detached().InstanceTags[0] == "FactoryAPI"

def test_class_falls_back_to_the_module_in_a_function():
    """A plain function falls back to the module name as the owner tag."""
    assert _function_().InstanceTags[0] == "test_Identify"

def test_class_falls_back_to_the_module_in_a_nested_function():
    """A nested function also falls back to the module name."""
    assert _nested_().InstanceTags[0] == "test_Identify"

def test_class_falls_back_to_the_module_at_module_level():
    """Module-level code (here a test function) falls back to the module name."""
    assert LoggingAPI().InstanceTags[0] == "test_Identify"

def test_subclass_comes_from_the_subsystem_under_the_callers_own_top_package():
    """The second tag is the subsystem under the caller's own top package."""
    assert OwnerAPI().log.InstanceTags[1] == "Logging"

def test_identity_matches_writing_it_by_hand():
    """The derived owner equals passing `type(self).__name__` explicitly."""
    class HandWrittenAPI:
        """An owner that builds one derived and one hand-tagged logger."""

        def __init__(self):
            """Builds both loggers from the same frame."""
            self.automatic = LoggingAPI()
            self.manual = LoggingAPI(type(self).__name__)
    subject = HandWrittenAPI()
    assert subject.automatic.InstanceTags[0] == subject.manual.InstanceTags[0] == "HandWrittenAPI"

def test_given_tags_follow_the_derived_owner():
    """Explicit tags render after the derived owner."""
    assert LoggingAPI("Explicit").InstanceTags == ("test_Identify", "Explicit")

def test_given_tags_replace_the_derived_subsystem():
    """Explicit tags replace the derived subsystem instead of adding to it."""
    assert LoggingAPI().InstanceTags[1] == "Logging"
    assert LoggingAPI("Explicit").InstanceTags[1] == "Explicit"

def test_identify_false_leaves_both_absent():
    """`identify=False` drops both the owner and the subsystem."""
    assert LoggingAPI(identify=False).InstanceTags == ()

def test_identify_false_keeps_explicit_tags():
    """`identify=False` still keeps every explicit tag, in order."""
    assert LoggingAPI("A", "B", identify=False).InstanceTags == ("A", "B")

def test_identify_false_keeps_positional_tags():
    """`identify=False` keeps a single positional tag."""
    assert LoggingAPI("Extra", identify=False).InstanceTags == ("Extra",)

def test_derivation_never_sees_the_logging_package():
    """The derivation skips the logging package's own frames and never tags a logger class."""
    # The owner is the caller, never a frame of the logging package itself; "Logging" here is this test's own package
    assert LoggingAPI().InstanceTags == ("test_Identify", "Logging")
    for tag in LoggingAPI().InstanceTags:
        assert tag not in ("LoggingAPI", "LoggerAPI")

@pytest.mark.parametrize("module,expected", [
    ("{root}.Utility.Runtime", "Utility"),
    ("{root}.Database.Microsoft.Microsoft", "Database"),
    ("Jobs.Daily.Report", "Daily"),
    ("Jobs.Weekly.Summary", "Weekly"),
    ("Analytics.Report.Daily", "Report"),
    ("Tests.Logging.test_Identify", "Logging"),
    ("Solo", None),
    ("__main__", None),
    ("", None)])
def test_logger_subsystem_is_resolved_under_the_frames_own_top_package(module, expected):
    """The subsystem is the package right under the frame's own top package, or None without one."""
    assert LoggingAPI._subsystem_(types.SimpleNamespace(f_globals={"__name__": module.format(root=find_root_package())})) == expected

def test_logger_subsystem_of_a_main_script_is_its_folder():
    """A script run as `__main__` takes its folder as the subsystem."""
    frame = types.SimpleNamespace(f_globals={"__name__": "__main__", "__file__": str(Path("Jobs") / "Daily" / "Report.py")})
    assert LoggingAPI._subsystem_(frame) == "Daily"

def test_name_is_the_derived_class():
    """The logger's `name` is the derived owner."""
    assert OwnerAPI().log.name == "OwnerAPI"

def test_logger_records_carry_the_derived_identity(recorder):
    """A written record carries the derived owner and subsystem after the level."""
    recorder.set_level(VerboseLevel.Debug)
    OwnerAPI().log.info(lambda: "message")
    assert " - Info - OwnerAPI - Logging - message" in recorder.written[0]

@pytest.mark.parametrize("module,expected", [
    ("{root}.Utility.Runtime", "Utility"),
    ("{root}.Logging.Storage", "Logging"),
    ("{root}.Database.Database", "Database"),
    ("{root}.Database.Microsoft.Microsoft", "Database"),
    ("{root}.App.V1.Page", "App"),
    ("Analytics.Report.Daily", "Analytics"),
    ("Tests.Logging.test_Identify", "Tests"),
    ("__main__", None),
    ("", None)])
def test_frame_package_resolution(module, expected):
    """`find_frame_package` returns the package under the root package, else the top package, else None."""
    # The root is derived from the package, so the same cases hold under any root package name
    assert find_frame_package(types.SimpleNamespace(f_globals={"__name__": module.format(root=find_root_package())})) == expected

@pytest.mark.parametrize("module,expected", [
    ("Jobs.Daily.Report", "Daily"),
    ("Jobs.Weekly.Summary", "Weekly"),
    ("{root}.Utility.Runtime", "Utility")])
def test_frame_package_resolution_with_several_roots(module, expected):
    """`find_frame_package` accepts several roots and resolves under whichever one matches."""
    frame = types.SimpleNamespace(f_globals={"__name__": module.format(root=find_root_package())})
    assert find_frame_package(frame, package=(find_root_package(), "Jobs")) == expected

def test_the_logger_skips_its_own_package_whatever_the_root_is_called():
    """The package the logger skips follows the root package name, so a renamed root still works."""
    assert LoggingAPI._PACKAGE_ == f"{find_root_package()}.Logging"

@pytest.mark.parametrize("module,expected", [
    ("{root}.Database.Query", "Query"),
    ("Jobs.Daily.Report", "Report"),
    ("Solo", "Solo")])
def test_frame_module_resolution(module, expected):
    """`find_frame_module` returns the last part of the module name."""
    assert find_frame_module(types.SimpleNamespace(f_globals={"__name__": module.format(root=find_root_package())})) == expected

def test_frame_module_falls_back_to_the_file_stem():
    """`find_frame_module` of a `__main__` frame is its file stem."""
    frame = types.SimpleNamespace(f_globals={"__name__": "__main__", "__file__": "/some/dir/Runner.py"})
    assert find_frame_module(frame) == "Runner"

def test_frame_helpers_tolerate_a_missing_frame():
    """Every frame helper returns None for a missing frame instead of raising."""
    assert find_frame_class(None) is None
    assert find_frame_module(None) is None
    assert find_frame_package(None) is None

def test_frame_package_falls_back_to_the_parent_folder_when_main():
    """`find_frame_package` of a `__main__` frame is the script's parent folder."""
    frame = types.SimpleNamespace(f_globals={"__name__": "__main__", "__file__": str(Path("Jobs") / "Weekly" / "Summary.py")})
    assert find_frame_package(frame) == "Weekly"

def test_frame_package_fallback_covers_direct_script_execution():
    """A library module run directly as a script still resolves to its folder."""
    frame = types.SimpleNamespace(f_globals={"__name__": "__main__", "__file__": str(Path(find_root_package()) / "Database" / "Query.py")})
    assert find_frame_package(frame) == "Database"

def test_frame_package_without_a_file_is_none():
    """A `__main__` frame without a file (an interactive session) has no package."""
    assert find_frame_package(types.SimpleNamespace(f_globals={"__name__": "__main__"})) is None

def test_frame_package_honors_a_custom_root():
    """`find_frame_package` resolves under a root given by the caller."""
    frame = types.SimpleNamespace(f_globals={"__name__": "Vendor.Module.Thing"})
    assert find_frame_package(frame, package="Vendor") == "Module"

def test_frame_package_resolves_under_a_prefixed_root():
    """A dotted root matches as a whole prefix."""
    frame = types.SimpleNamespace(f_globals={"__name__": "Acme.Toolkit.Database.Query"})
    assert find_frame_package(frame, package="Acme.Toolkit") == "Database"

def test_no_root_package_name_is_hard_coded():
    """No logging module spells the root package name in a string literal, so the package runs under any root name."""
    root = find_root_package()
    for source in Path(sys.modules[LoggingAPI.__module__].__file__).parent.glob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert f'"{root}' not in text and f"'{root}" not in text, source.name

def test_caller_helpers_describe_their_direct_caller():
    """The caller helpers describe the frame that calls them: its class, module and package."""
    class ProbeAPI:
        """An owner whose method calls every caller helper."""

        def look(self):
            """Returns the caller class, module and package seen from this method."""
            return find_caller_class(), find_caller_module(), find_caller_package()
    klass, module, package = ProbeAPI().look()
    assert klass == "ProbeAPI"
    assert module == "test_Identify"
    assert package == "Tests"

def test_caller_helpers_respect_depth():
    """`depth` walks further up the stack past intermediate frames."""
    def outer():
        """Calls `inner`, adding one frame."""
        return inner()
    def inner():
        """Returns the module one frame above its caller."""
        return find_caller_module(depth=1)
    assert outer() == "test_Identify"

def test_caller_skip_walks_past_a_package():
    """`skip` walks past frames of the given package."""
    assert find_caller_package(skip="Tests.Logging") != "Tests"