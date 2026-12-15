"""
The words that name this environment, which no shared file may contain.

`Tests/Platform/test_Shared.py` scans the shared modules and their tests for them, so the list lives
here, in the wiring, and the shared side names nothing itself.
"""

# Whole words matched case-insensitively: this project, its database, its trading platform and brokers
WORDS = ("Quant", "cAlgo", "cTrader", "Spotware", "Pepperstone", "ICMarkets", "QuantCognition")