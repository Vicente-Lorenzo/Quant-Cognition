"""Setup.Action: renders the `ActionID` enumeration as a C# enum for the Connector."""
from Library.Protocol.Action.Action import ActionID
from Script.Setup.Enum import enum_block

def action_block() -> str:
    """Returns the C# source of the `ActionID` enumeration."""
    return enum_block("ActionID", ActionID)