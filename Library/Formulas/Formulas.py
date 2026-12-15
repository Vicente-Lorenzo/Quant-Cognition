"""The `formula` decorator that exposes a Python function to Excel through xlwings."""
import xlwings as xw
from functools import wraps

def formula(func):
    """
    Registers a function as an Excel formula that reports failures as text instead of raising.

    Args:
        func: The function to expose.

    Returns:
        The xlwings-registered wrapper.
    """
    @xw.func
    @wraps(func)
    def wrapper(*args):
        """
        Calls the formula and turns an empty result or an exception into an error string.

        Args:
            *args: The arguments from the worksheet cell.

        Returns:
            The result, `Error: No Data` for None or an empty result, or `Error: <message>` when the call raises.
        """
        try:
            result = func(*args)
            if result is None or (hasattr(result, "__len__") and len(result) == 0):
                return "Error: No Data"
            return result
        except Exception as e:
            return f"Error: {e}"
    return wrapper