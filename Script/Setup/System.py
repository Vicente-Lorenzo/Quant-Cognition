"""Setup.System: renders the `SystemType` enumeration as a C# enum for the Connector."""
from Library.System.System import SystemType
from Script.Setup.Enum import enum_block

def system_block() -> str:
    """Returns the C# source of the `SystemType` enumeration, named `SystemMode`."""
    return enum_block("SystemMode", SystemType)