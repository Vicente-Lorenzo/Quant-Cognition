"""Setup.Strategy: renders the `StrategyType` enumeration as a C# enum for the Connector."""
from Library.Strategy.Strategy import StrategyType
from Script.Setup.Enum import enum_block

def strategy_block() -> str:
    """Returns the C# source of the `StrategyType` enumeration."""
    return enum_block("StrategyType", StrategyType)