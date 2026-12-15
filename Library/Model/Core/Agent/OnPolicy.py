"""The base of on-policy agents, which learn from the rollout their current policy just produced."""
import torch as T
from typing import Union
from pathlib import Path

from Library.Database.Dataframe import np
from Library.Model.Core.Agent.Agent import AgentAPI
from Library.Model.Core.Memory import RolloutAPI
from Library.Utility.Typing import MISSING

class OnPolicyAgentAPI(AgentAPI):
    """An agent holding an ordered rollout that is read in order and cleared after every update.

    Args:
        model: The agent's model name.
        path: The folder holding the agent's saved state.
        input_shape: The shape of a state.
        action_shape: The size of an action.
        seed: The torch seed; torch is left unseeded when None.
    """

    def __init__(self, model: str, path: Path, input_shape: tuple, action_shape: int, seed: Union[int, None] = None):
        """Seeds torch and creates the rollout."""
        super().__init__(model=model, path=path)
        if seed is not None:
            T.manual_seed(seed)
        self.rollout = RolloutAPI(input_shape=input_shape, action_shape=action_shape)

    def forget(self) -> None:
        """Clears the rollout, as an on-policy method does after every update."""
        self.rollout.forget()

    def memorize(self, state, action, reward, next_state, done) -> None:
        """Appends one transition to the rollout."""
        self.rollout.memorize(state, action, reward, next_state, done)

    def remember(self, batch_size: int = MISSING) -> (np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray):
        """Reads the rollout in order.

        Args:
            batch_size: The number of latest transitions to read; all of them when missing.

        Returns:
            The states, actions, rewards, next states and done flags.
        """
        return self.rollout.remember(batch_size)