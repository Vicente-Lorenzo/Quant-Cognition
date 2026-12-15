"""Tests of `DDPGAgentAPI`: bounded and reproducible decisions, warmup, learning and save and load."""
import numpy as np
import torch as T

from Library.Model import DDPGAgentAPI

def _agent_(path, seed=42, state_dim=4, action_dim=1, batch_size=8, memory_size=100, warmup=0):
    """Builds a small DDPG agent in a temporary folder."""
    return DDPGAgentAPI(path=path, input_shape=(state_dim,), action_shape=action_dim, batch_size=batch_size, memory_size=memory_size, warmup=warmup, seed=seed)

def _fill_(agent, n, state_dim=4, action_dim=1):
    """Fills the agent's memory with seeded random transitions."""
    rng = np.random.default_rng(0)
    for _ in range(n):
        agent.memorize(rng.normal(size=state_dim), rng.uniform(-1.0, 1.0, size=action_dim), rng.normal(), rng.normal(size=state_dim), False)

def test_decide_is_bounded(tmp_path):
    """Decide is bounded."""
    agent = _agent_(tmp_path)
    state = np.zeros(4)
    for _ in range(50):
        action = agent.decide(state, explore=True)
        assert action.shape == (1,)
        assert np.all(action >= -1.0) and np.all(action <= 1.0)

def test_decide_greedy_is_deterministic(tmp_path):
    """Decide greedy is deterministic."""
    agent = _agent_(tmp_path)
    state = np.linspace(-1.0, 1.0, 4)
    assert np.allclose(agent.decide(state, explore=False), agent.decide(state, explore=False))

def test_same_seed_reproduces_policy(tmp_path):
    """Same seed reproduces policy."""
    state = np.linspace(-1.0, 1.0, 4)
    first = _agent_(tmp_path, seed=123).decide(state, explore=False)
    second = _agent_(tmp_path, seed=123).decide(state, explore=False)
    assert np.allclose(first, second)

def test_different_seeds_differ(tmp_path):
    """Different seeds differ."""
    state = np.linspace(-1.0, 1.0, 4)
    first = _agent_(tmp_path, seed=1).decide(state, explore=False)
    second = _agent_(tmp_path, seed=2).decide(state, explore=False)
    assert not np.allclose(first, second)

def test_learn_warmup_guard_does_not_crash(tmp_path):
    """Learn warmup guard does not crash."""
    agent = _agent_(tmp_path)
    before = agent.critic.fc1.weight.detach().clone()
    agent.learn()
    assert T.equal(before, agent.critic.fc1.weight.detach())

def test_learn_updates_parameters(tmp_path):
    """Learn updates parameters."""
    agent = _agent_(tmp_path, batch_size=8, memory_size=100)
    _fill_(agent, 32)
    before = agent.critic.fc1.weight.detach().clone()
    agent.learn()
    assert not T.allclose(before, agent.critic.fc1.weight.detach())

def test_memorize_and_remember_shapes(tmp_path):
    """Memorize and remember shapes."""
    agent = _agent_(tmp_path, memory_size=100)
    _fill_(agent, 10)
    states, actions, rewards, next_states, dones = agent.remember(5)
    assert states.shape == (5, 4)
    assert actions.shape == (5, 1)
    assert rewards.shape == (5,)
    assert next_states.shape == (5, 4)
    assert dones.shape == (5,)

def test_warmup_explores_uniformly_and_reproducibly(tmp_path):
    """Warmup explores uniformly and reproducibly."""
    state = np.zeros(4)
    agent = _agent_(tmp_path, seed=7, warmup=5)
    first = agent.decide(state, explore=True)
    second = agent.decide(state, explore=True)
    assert first.shape == (1,) and np.all(np.abs(first) <= 1.0)
    assert not np.allclose(first, second)
    twin = _agent_(tmp_path, seed=7, warmup=5)
    assert np.allclose(twin.decide(state, explore=True), first)

def test_warmup_never_affects_greedy_evaluation(tmp_path):
    """Warmup never affects greedy evaluation."""
    state = np.linspace(-1.0, 1.0, 4)
    agent = _agent_(tmp_path, seed=7, warmup=5)
    assert np.allclose(agent.decide(state, explore=False), agent.decide(state, explore=False))

def test_warmup_switches_to_actor_once_buffer_seeded(tmp_path):
    """Warmup switches to actor once buffer seeded."""
    agent = _agent_(tmp_path, seed=7, warmup=5)
    _fill_(agent, 5)
    state = np.zeros(4)
    with_noise = agent.decide(state, explore=True)
    assert with_noise.shape == (1,) and np.all(np.abs(with_noise) <= 1.0)
    assert agent.memory.counter == 5

def test_warmup_defers_learning_until_seeded(tmp_path):
    """Warmup defers learning until seeded."""
    agent = _agent_(tmp_path, batch_size=8, memory_size=100, warmup=32)
    _fill_(agent, 16)
    before = agent.critic.fc1.weight.detach().clone()
    agent.learn()
    assert T.equal(before, agent.critic.fc1.weight.detach())
    _fill_(agent, 16)
    agent.learn()
    assert not T.allclose(before, agent.critic.fc1.weight.detach())

def test_save_load_roundtrip(tmp_path):
    """Saving and loading round-trips the weights."""
    state = np.linspace(-1.0, 1.0, 4)
    source = _agent_(tmp_path, seed=1)
    source.save()
    target = _agent_(tmp_path, seed=2)
    target.load()
    assert np.allclose(source.decide(state, explore=False), target.decide(state, explore=False))