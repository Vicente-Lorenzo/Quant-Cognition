"""
DDPG agent — Deep Deterministic Policy Gradient (off-policy, actor-critic).

Reference: Lillicrap, Hunt, Pritzel, Heess, Erez, Tassa, Silver, Wierstra (2016),
"Continuous control with deep reinforcement learning", arXiv:1509.02971.
This module implements Algorithm 1 ("DDPG algorithm") with the Section 7
hyperparameters. Notation below mirrors the paper.

Components: an online actor mu(s|theta_mu) and critic Q(s,a|theta_Q), their target
networks mu' and Q', a replay buffer R (MemoryAPI), and an Ornstein-Uhlenbeck
exploration process N (OrnsteinUhlenbeckNoiseAPI).

Default hyperparameters (Section 7, low-dimensional case):
  - alpha (actor lr) = 1e-4 · beta (critic lr) = 1e-3 (Adam).
  - tau = 1e-3 (soft target update) · gamma = 0.99.
  - replay buffer = 1e6 · minibatch N = 64.
  - fc1 = 400 · fc2 = 300.
  - L2 weight decay 1e-2 on Q only (set in CriticNetworkAPI).
  - OU exploration: theta = 0.15, sigma = 0.2, mu = 0 (passed below).

Reference-implementation conventions (not specified by the paper):
  - The OU process discretization step dt = 1 (the paper gives only the
    continuous process; unit steps make the per-step noise scale sigma = 0.2,
    matching the standard reference implementations); this is the
    OrnsteinUhlenbeckNoiseAPI default.
  - Terminal masking V(terminal) = 0 in the critic target (standard episodic
    handling; Algorithm 1 is written for the continuing case).

Extension (NOT in the paper — the "Extended DDPG" variant, default OFF):
  - actor_regularization (lambda): adds lambda * mean(u^2) to the actor loss,
    where u = mu_pre-tanh(s) is the actor's pre-squash activation. The
    deterministic policy gradient only ever ascends dQ/da, so when the critic is
    locally monotone in the action nothing pulls u back and tanh(u) pins at +-1
    where its gradient vanishes (constant-action collapse). Penalizing u^2 keeps
    the actor inside the responsive region of the tanh while leaving the optimum
    of a genuinely informative critic essentially unchanged for small lambda.
    With lambda = 0.0 (the default) the exact paper-pure code path runs.
  - warmup (steps): before `warmup` transitions have been collected the
    exploratory policy is uniform on [-1, 1] and no gradient steps run, so the
    replay buffer is seeded with action-diverse experience before the critic
    shapes the actor (the standard reference-implementation start_steps device,
    e.g. Spinning Up; it counters the early-commitment path to constant-action
    collapse). Greedy evaluation (explore=False) is never affected. With
    warmup = 0 (the default) the exact paper-pure code path runs.
"""

import torch as T
import torch.nn.functional as F
from typing import Union
from pathlib import Path

from Library.Database.Dataframe import np
from Library.Model.Core.Agent import OffPolicyAgentAPI
from Library.Model.Core.Noise import OrnsteinUhlenbeckNoiseAPI
from Library.Model.Method.DDPG import ActorNetworkAPI, CriticNetworkAPI

class DDPGAgentAPI(OffPolicyAgentAPI):
    """A DDPG agent: an actor and a critic with their target networks, a replay memory and Ornstein-Uhlenbeck exploration.

    Args:
        path: The folder holding the saved weights.
        input_shape: The shape of a state.
        action_shape: The size of an action.
        alpha: The actor learning rate.
        beta: The critic learning rate.
        tau: The soft target update rate.
        fc1_shape: The width of the first hidden layer.
        fc2_shape: The width of the second hidden layer.
        memory_size: The replay memory capacity.
        batch_size: The minibatch size.
        gamma: The discount factor.
        grad_clip: The gradient norm bound; zero disables clipping.
        actor_regularization: The weight of the pre-tanh penalty of the extended variant; zero keeps the paper's loss.
        warmup: The transitions to collect with uniform random actions before learning; zero disables it.
        seed: The seed of torch, the replay sampling, the noise and the warmup actions.
    """

    def __init__(self,
                 path: Path,
                 input_shape: tuple,
                 action_shape: int,
                 alpha: float = 0.0001,
                 beta: float = 0.001,
                 tau: float = 0.001,
                 fc1_shape: int = 400,
                 fc2_shape: int = 300,
                 memory_size: int = 1000000,
                 batch_size: int = 64,
                 gamma: float = 0.99,
                 grad_clip: float = 1.0,
                 actor_regularization: float = 0.0,
                 warmup: int = 0,
                 seed: Union[int, None] = None):
        """Creates the networks and the memory, then copies the online weights into the targets."""

        super().__init__(model="DDPG", path=path, input_shape=input_shape, action_shape=action_shape, memory_size=memory_size, seed=seed)

        self.batch_size = batch_size
        self.gamma = gamma
        self.tau = tau
        self.grad_clip = grad_clip
        self.actor_regularization = actor_regularization
        self.warmup = warmup
        self.rng = np.random.default_rng(seed)

        # Ornstein-Uhlenbeck exploration N (Section 7): theta = 0.15 (mean
        # reversion), sigma = 0.2 (volatility), mu = 0 ("centered around 0").
        self.noise = OrnsteinUhlenbeckNoiseAPI(mu=np.zeros(action_shape), sigma=0.2, theta=0.15, seed=seed)

        self.actor = ActorNetworkAPI(
            model=self._model,
            role="actor",
            path=path,
            input_shape=input_shape,
            action_shape=action_shape,
            fc1_shape=fc1_shape,
            fc2_shape=fc2_shape,
            alpha=alpha
        )

        self.target_actor = ActorNetworkAPI(
            model=self._model,
            role="target_actor",
            path=path,
            input_shape=input_shape,
            action_shape=action_shape,
            fc1_shape=fc1_shape,
            fc2_shape=fc2_shape,
            alpha=alpha
        )

        self.critic = CriticNetworkAPI(
            model=self._model,
            role="critic",
            path=path,
            input_shape=input_shape,
            action_shape=action_shape,
            fc1_shape=fc1_shape,
            fc2_shape=fc2_shape,
            beta=beta
        )

        self.target_critic = CriticNetworkAPI(
            model=self._model,
            role="target_critic",
            path=path,
            input_shape=input_shape,
            action_shape=action_shape,
            fc1_shape=fc1_shape,
            fc2_shape=fc2_shape,
            beta=beta
        )

        # Initialize the targets equal to the online networks (Algorithm 1):
        # theta_Q' <- theta_Q and theta_mu' <- theta_mu (a hard copy, tau = 1).
        self.update(force_tau=1)

    def save(self) -> None:
        """Saves the four networks."""
        self.actor.save()
        self.target_actor.save()
        self.critic.save()
        self.target_critic.save()
        super().save()

    def load(self) -> None:
        """Loads the four networks."""
        self.actor.load()
        self.target_actor.load()
        self.critic.load()
        self.target_critic.load()
        super().load()

    def reset(self) -> None:
        """Resets the exploration noise."""
        # Reset the OU process state between episodes (it is temporally correlated).
        self.noise.reset()

    def decide(self, state, explore: bool = True):
        """Chooses an action for a state.

        Args:
            state: The state to act in.
            explore: True to add exploration noise, or to draw a uniform random action during the warmup.

        Returns:
            The action, clipped to [-1, 1].
        """
        # Warmup (see module docstring): uniform exploratory actions until the
        # buffer holds `warmup` transitions; never applied to greedy evaluation.
        if explore and self.warmup > 0 and self.memory.counter < self.warmup:
            return self.rng.uniform(-1.0, 1.0, size=self.actor.action_shape)
        # Algorithm 1: a_t = mu(s_t | theta_mu) + N_t, then bound to [-1, 1].
        # eval()/train() bracket the forward pass; with LayerNorm this is a no-op
        # (no batch statistics) but is kept so a BatchNorm swap stays correct.
        self.actor.eval()
        with T.no_grad():
            state = T.as_tensor(np.asarray(state, dtype=np.float32), device=self.actor.device).unsqueeze(0)
            mu = self.actor.forward(state)
            if explore:
                mu = mu + T.tensor(self.noise(), dtype=T.float).to(self.actor.device)
            mu = T.clamp(mu, -1.0, 1.0)
        self.actor.train()
        return mu.cpu().numpy()[0]

    def update(self, force_tau=None):
        """Moves both target networks towards their online networks.

        Args:
            force_tau: The rate to use in place of `tau`; 1 copies the online weights.
        """
        # Soft target update (Algorithm 1): theta' <- tau*theta + (1-tau)*theta'.
        # force_tau=1 performs the hard copy used to initialize the targets.
        # Applied in place (no clone/state-dict round-trip) for speed; the
        # arithmetic is identical to tau*theta + (1-tau)*theta'.
        tau = force_tau if force_tau is not None else self.tau
        self._soft_update_(self.critic, self.target_critic, tau)
        self._soft_update_(self.actor, self.target_actor, tau)

    def learn(self) -> None:
        """Runs one gradient step on a sampled minibatch: the critic towards the bootstrapped target, then the actor along the critic's gradient, then the soft target update.

        Does nothing until the memory holds a full batch and the warmup transitions.
        """
        # Wait until the replay buffer holds at least one full minibatch and the
        # warmup transitions have been collected (see module docstring).
        if self.memory.counter < max(self.batch_size, self.warmup):
            return

        # Sample a random minibatch of N transitions from R (Algorithm 1).
        states, actions, rewards, next_states, dones = self.remember(self.batch_size)

        states = T.tensor(states, dtype=T.float).to(self.actor.device)
        actions = T.tensor(actions, dtype=T.float).to(self.actor.device)
        rewards = T.tensor(rewards, dtype=T.float).to(self.actor.device)
        next_states = T.tensor(next_states, dtype=T.float).to(self.actor.device)
        dones = T.tensor(dones).to(self.actor.device)

        # Critic target using the TARGET actor and TARGET critic (no gradient):
        #   y_i = r_i + gamma * Q'(s_{i+1}, mu'(s_{i+1})).
        # Terminal next-states contribute 0 (V(terminal) = 0).
        with T.no_grad():
            target_next_actions = self.target_actor.forward(next_states)
            target_next_state_action_value = self.target_critic.forward(next_states, target_next_actions)
            target_next_state_action_value[dones] = 0.0
            target_next_state_action_value = target_next_state_action_value.view(-1)
            target_state_action_value = rewards + self.gamma*target_next_state_action_value
            target_state_action_value = target_state_action_value.view(self.batch_size, 1)

        # Critic update: minimize L = (1/N) sum_i (y_i - Q(s_i, a_i))^2 (Algorithm 1).
        state_action_value = self.critic.forward(states, actions)

        self.critic.optimizer.zero_grad()
        critic_loss = F.mse_loss(target_state_action_value, state_action_value)
        critic_loss.backward()
        # Gradient-norm clipping (not in the paper): a standard optimization
        # stabilizer that bounds the per-step update. It does not alter the DDPG
        # objective or Algorithm 1; it prevents the actor's final layer from being
        # slammed into tanh saturation (dead gradient -> constant-action collapse).
        if self.grad_clip > 0.0:
            T.nn.utils.clip_grad_norm_(self.critic.parameters(), self.grad_clip)
        self.critic.optimizer.step()

        # Actor update via the deterministic policy gradient (Algorithm 1):
        #   grad_theta_mu J ~= (1/N) sum_i grad_a Q(s,a)|_{a=mu(s_i)} grad_theta_mu mu(s_i).
        # Realized as ascent on Q(s, mu(s)), i.e. descent on -mean Q(s, mu(s)).
        # The critic parameters are frozen for this backward pass (gradients still
        # flow THROUGH the critic to the actor); this only skips accumulating
        # critic parameter gradients that the next zero_grad would discard, so the
        # actor update is numerically identical (standard reference-impl practice).
        self.critic.requires_grad_(False)
        self.actor.optimizer.zero_grad()
        if self.actor_regularization > 0.0:
            # Extended DDPG (see module docstring): penalize the pre-tanh
            # activation u so the policy stays inside the responsive region of
            # the tanh; tanh(u) keeps the graph identical to forward(states).
            preactivation = self.actor.preactivation(states)
            actor_loss = -self.critic.forward(states, T.tanh(preactivation))
            actor_loss = T.mean(actor_loss) + self.actor_regularization * T.mean(preactivation.pow(2))
        else:
            actor_loss = -self.critic.forward(states, self.actor.forward(states))
            actor_loss = T.mean(actor_loss)
        actor_loss.backward()
        if self.grad_clip > 0.0:
            T.nn.utils.clip_grad_norm_(self.actor.parameters(), self.grad_clip)
        self.actor.optimizer.step()
        self.critic.requires_grad_(True)

        # Soft-update both target networks (Algorithm 1).
        self.update()