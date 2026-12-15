"""Setup.Stream: renders the `Stream` flags enumeration as a C# enum for the Connector."""
from Library.Protocol.Action.Action import Stream
from Script.Setup.Enum import enum_block

def stream_block() -> str:
    """Returns the C# source of the `Stream` enumeration, marked as flags."""
    return enum_block("Stream", Stream, flags=True)