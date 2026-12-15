"""The base of off-policy agents, which learn from random batches of a replay memory."""
import torch as T
from typing import Union
from pathlib import Path

from Library.Database.Dataframe import np
from Library.Model.Core.Agent.Agent import AgentAPI
from Library.Model.Core.Memory import MemoryAPI

class OffPolicyAgentAPI(AgentAPI):
    """An agent holding a replay memory and the soft update of its target networks.

    Args:
        model: The agent's model name.
        path: The folder holding the agent's saved state.
        input_shape: The shape of a state.
        action_shape: The size of an action.
        memory_size: The replay memory capacity.
        seed: The seed of torch and of the replay sampling; both are left unseeded when None.
    """

    def __init__(self, model: str, path: Path, input_shape: tuple, action_shape: int, memory_size: int, seed: Union[int, None] = None):
        """Seeds torch and creates the replay memory."""
        super().__init__(model=model, path=path)
        if seed is not None:
            T.manual_seed(seed)
        self.memory = MemoryAPI(size=memory_size, input_shape=input_shape, action_shape=action_shape, seed=seed)

    @staticmethod
    def _soft_update_(source, target, tau) -> None:
        """Moves a target network towards its online network by a fraction tau.

        Args:
            source: The online network.
            target: The target network, changed in place.
            tau: The fraction of the online weights taken (1 copies them).
        """
        with T.no_grad():
            for online, target_param in zip(source.parameters(), target.parameters()):
                target_param.copy_(tau * online + (1.0 - tau) * target_param)

    def memorize(self, state, action, reward, next_state, done) -> None:
        """Stores one transition in the replay memory."""
        self.memory.memorize(state, action, reward, next_state, done)

    def remember(self, batch_size) -> (np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray):
        """Samples a random batch from the replay memory.

        Args:
            batch_size: The number of transitions to sample.

        Returns:
            The states, actions, rewards, next states and done flags.
        """
        return self.memory.remember(batch_size)