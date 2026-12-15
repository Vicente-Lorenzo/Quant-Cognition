"""Setup.Update: renders the `UpdateID` enumeration as a C# enum for the Connector."""
from Library.Protocol.Update.Update import UpdateID
from Script.Setup.Enum import enum_block

def update_block() -> str:
    """Returns the C# source of the `UpdateID` enumeration."""
    return enum_block("UpdateID", UpdateID)