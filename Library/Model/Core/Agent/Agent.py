"""The abstract contract of a reinforcement-learning agent."""
from typing import Union
from pathlib import Path
from abc import ABC, abstractmethod

from Library.Database.Dataframe import np
from Library.Logging import LoggingAPI

class AgentAPI(ABC):
    """Defines what every agent offers: saving and loading its state, remembering transitions, deciding, updating and learning.

    Args:
        model: The agent's model name, used to name its saved files and logs.
        path: The folder holding the agent's saved state.
    """

    def __init__(self, model: str, path: Path):
        """Stores the model name and the folder."""
        super().__init__()
        self._model = model
        self._path = path
        self._log: LoggingAPI = LoggingAPI("Agent Management")

    @abstractmethod
    def save(self) -> None:
        """Saves the agent's state; the subclass writes it and calls this to log."""
        self._log.debug(lambda: f"Saved agent state for {self._model}")

    @abstractmethod
    def load(self) -> None:
        """Loads the agent's state; the subclass reads it and calls this to log."""
        self._log.debug(lambda: f"Loaded agent state for {self._model}")

    @abstractmethod
    def reset(self) -> None:
        """Resets the agent to its initial state.

        Raises:
            NotImplementedError: Until a subclass implements it.
        """
        raise NotImplementedError

    @abstractmethod
    def memorize(self, state, action, reward, next_state, done) -> None:
        """Stores one transition.

        Args:
            state: The state acted in.
            action: The action taken.
            reward: The reward received.
            next_state: The state reached.
            done: True when the episode ended.

        Raises:
            NotImplementedError: Until a subclass implements it.
        """
        raise NotImplementedError

    @abstractmethod
    def remember(self, batch_size) -> (np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray):
        """Reads transitions back.

        Args:
            batch_size: How many transitions to read.

        Returns:
            The states, actions, rewards, next states and done flags.

        Raises:
            NotImplementedError: Until a subclass implements it.
        """
        raise NotImplementedError

    @abstractmethod
    def decide(self, state, explore: bool = True) -> Union[np.ndarray, float, int]:
        """Chooses an action for a state.

        Args:
            state: The state to act in.
            explore: True to add exploration.

        Returns:
            The action.

        Raises:
            NotImplementedError: Until a subclass implements it.
        """
        raise NotImplementedError

    @abstractmethod
    def update(self, *args) -> None:
        """Performs one learning update.

        Raises:
            NotImplementedError: Until a subclass implements it.
        """
        raise NotImplementedError

    @abstractmethod
    def learn(self) -> None:
        """Learns from what the agent remembers.

        Raises:
            NotImplementedError: Until a subclass implements it.
        """
        raise NotImplementedError