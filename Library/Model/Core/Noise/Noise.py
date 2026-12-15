"""The base of the exploration and simulation noise processes."""
from typing import Union
from abc import ABC, abstractmethod

from Library.Database.Dataframe import np

class NoiseAPI(ABC):
    """A seeded random process that returns a new sample at each call.

    Subclasses implement the sampling in `__call__` and the return to the initial state in `reset`; `mu` is the process location, either a scalar or an array whose shape sets the shape of every sample.

    Args:
        seed: The seed of the random generator; unseeded when None.
    """

    def __init__(self,
                 seed: Union[int, None] = None):
        """Creates the seeded random generator."""
        self._rng = np.random.default_rng(seed)

    @staticmethod
    def _origin_(start: Union[np.ndarray, float, None], mu: Union[np.ndarray, float], fill) -> Union[np.ndarray, float]:
        """Builds the initial state of a stateful process.

        Args:
            start: The configured start, copied; None to derive it from `mu`.
            mu: The process location, which fixes the shape.
            fill: The function (`np.zeros_like` or `np.ones_like`) that builds the default start from `mu`.
        """
        return np.copy(start) if start is not None else fill(mu)

    def _sample_(self) -> Union[np.ndarray, float]:
        """Draws one standard normal sample, a scalar or an array shaped like `mu`."""
        return self._rng.normal() if np.isscalar(self._mu) else self._rng.normal(size=self._mu.shape)

    @abstractmethod
    def __call__(self) -> np.ndarray:
        """Advances the process and returns its new value."""
        pass

    @abstractmethod
    def reset(self) -> None:
        """Returns the process to its initial state."""
        pass