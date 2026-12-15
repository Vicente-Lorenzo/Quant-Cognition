"""Tests of `MemoryAPI`: lazy growth, sampling and ring wrap-around."""
from Library.Database.Dataframe import np
from Library.Model.Core.Memory.Memory import MemoryAPI

def test_the_replay_memory_grows_as_it_fills_and_samples_as_if_allocated_whole():
    """The replay memory grows as it fills and samples as if allocated whole."""
    memory = MemoryAPI(size=10_000, input_shape=(3,), action_shape=1, seed=5)
    assert memory.state_memory.shape[0] == 4096
    for index in range(5000): memory.memorize(np.full(3, index, dtype=float), np.array([index]), float(index), np.full(3, index + 1, dtype=float), False)
    assert memory.state_memory.shape[0] == 8192 and memory.reward_memory[4999] == 4999.0 and memory.next_state_memory[0, 0] == 1.0
    states, actions, rewards, next_states, dones = memory.remember(64)
    assert (states[:, 0] == rewards).all() and (next_states[:, 0] == rewards + 1).all() and rewards.max() < 5000

def test_the_replay_memory_never_grows_past_its_size_and_wraps():
    """The replay memory never grows past its size and wraps."""
    memory = MemoryAPI(size=5000, input_shape=(2,), action_shape=1, seed=1)
    for index in range(6000): memory.memorize(np.zeros(2), np.zeros(1), float(index), np.zeros(2), False)
    assert memory.reward_memory.shape[0] == 5000 and memory.reward_memory[0] == 5000.0 and memory.reward_memory[999] == 5999.0