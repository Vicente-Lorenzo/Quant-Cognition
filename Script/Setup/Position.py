"""Setup.Position: renders the `PositionType` enumeration as a C# enum for the Connector."""
from Library.Book.Position import PositionType
from Script.Setup.Enum import enum_block

def position_block() -> str:
    """Returns the C# source of the `PositionType` enumeration, named `PositionTypeID`."""
    return enum_block("PositionTypeID", PositionType)