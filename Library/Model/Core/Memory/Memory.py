"""The replay memory of off-policy agents."""
from typing import Union

from Library.Database.Dataframe import np

class MemoryAPI:
    """A ring buffer of transitions, sampled uniformly with replacement.

    Storage grows on demand, doubling up to the capacity, so a large capacity costs nothing until it is used; once full, the oldest transitions are overwritten.

    Args:
        size: The capacity in transitions.
        input_shape: The shape of a state.
        action_shape: The size of an action.
        seed: The seed of the sampling generator.
    """

    def __init__(self,
                 size: int,
                 input_shape: tuple,
                 action_shape: int,
                 seed: Union[int, None] = None):
        """Allocates the first block of storage (at most 4096 transitions) and the sampling generator."""
        self.size = size
        self.counter = 0
        self._rng = np.random.default_rng(seed)
        capacity = min(self.size, 4096)
        self.state_memory: np.ndarray = np.zeros((capacity, *input_shape))
        self.action_memory: np.ndarray = np.zeros((capacity, action_shape))
        self.reward_memory: np.ndarray = np.zeros(capacity)
        self.next_state_memory: np.ndarray = np.zeros((capacity, *input_shape))
        self.terminal_memory: np.ndarray = np.zeros(capacity, dtype=np.bool_)

    @staticmethod
    def _grown_(memory: np.ndarray, capacity: int) -> np.ndarray:
        """Copies an array into a larger zero-filled one of the same row shape and type.

        Args:
            memory: The array to grow.
            capacity: The new number of rows.
        """
        grown = np.zeros((capacity, *memory.shape[1:]), dtype=memory.dtype)
        grown[:memory.shape[0]] = memory
        return grown

    def _reserve_(self, index: int) -> None:
        """Grows every array so the row at an index exists, doubling up to the capacity.

        Args:
            index: The row about to be written.
        """
        capacity = self.reward_memory.shape[0]
        if index < capacity: return
        capacity = min(self.size, max(2 * capacity, index + 1))
        self.state_memory = self._grown_(self.state_memory, capacity)
        self.action_memory = self._grown_(self.action_memory, capacity)
        self.reward_memory = self._grown_(self.reward_memory, capacity)
        self.next_state_memory = self._grown_(self.next_state_memory, capacity)
        self.terminal_memory = self._grown_(self.terminal_memory, capacity)

    def memorize(self, state, action, reward, next_state, done) -> None:
        """Writes one transition at the next ring position, overwriting the oldest when full."""
        index = self.counter % self.size
        self._reserve_(index)
        self.state_memory[index] = state
        self.action_memory[index] = action
        self.reward_memory[index] = reward
        self.next_state_memory[index] = next_state
        self.terminal_memory[index] = done
        self.counter += 1

    def remember(self, batch_size) -> (np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray):
        """Samples a batch uniformly with replacement from the stored transitions.

        Args:
            batch_size: The number of transitions.

        Returns:
            The states, actions, rewards, next states and done flags.
        """
        max_mem = min(self.counter, self.size)
        batch = self._rng.choice(max_mem, batch_size)
        states = self.state_memory[batch]
        actions = self.action_memory[batch]
        rewards = self.reward_memory[batch]
        next_states = self.next_state_memory[batch]
        dones = self.terminal_memory[batch]
        return states, actions, rewards, next_states, dones