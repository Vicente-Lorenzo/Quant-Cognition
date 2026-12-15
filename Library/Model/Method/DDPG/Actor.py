"""
DDPG actor network — the deterministic policy mu(s | theta_mu).

Reference: Lillicrap, Hunt, Pritzel, Heess, Erez, Tassa, Silver, Wierstra (2016),
"Continuous control with deep reinforcement learning", arXiv:1509.02971
(Algorithm 1; architecture and hyperparameters in Section 7 "Experiment Details").

Paper architecture (Section 7, low-dimensional / non-pixel case):
  - Two hidden layers of 400 and 300 units, ReLU activations.
  - Final layer is a tanh that bounds the action to [-1, 1].
  - Hidden layers initialized from U[-1/sqrt(f), 1/sqrt(f)] with f the fan-in;
    the final layer weights AND biases from U[-3e-3, 3e-3] (low-dim case).
  - Optimized with Adam at an actor learning rate of 1e-4.

Documented deviation from the paper (normalization):
  - The paper applies batch normalization to the state input and to every layer
    of the actor. This module instead applies LayerNorm to the two hidden
    pre-activations and none to the raw state input. This follows the Phil Tabor
    reference implementation (https://www.youtube.com/watch?v=4jh32CvwKYw).
    Rationale: LayerNorm normalizes per sample, so single-sample action selection
    (batch size 1) and minibatch training behave identically; this avoids the
    BatchNorm running-statistic and target-network pitfalls of the original and
    is a widely used, more stable substitution. The layers are named ln* (not the
    paper's bn*) to reflect that they are LayerNorm, not BatchNorm.
"""

import torch as T
import torch.nn as nn
import torch.nn.functional as F
import torch.optim as optim
from pathlib import Path

from Library.Model.Core.Network import NetworkAPI

class ActorNetworkAPI(NetworkAPI):
    """The DDPG policy network: two LayerNorm hidden layers and a tanh output that bounds the action to [-1, 1].

    Args:
        model: The model name.
        role: The network's role, naming its weight file.
        path: The folder holding the saved weights.
        input_shape: The shape of a state.
        action_shape: The size of an action.
        fc1_shape: The width of the first hidden layer.
        fc2_shape: The width of the second hidden layer.
        alpha: The Adam learning rate.
    """

    def __init__(self,
                 model: str,
                 role: str,
                 path: Path,
                 input_shape: tuple,
                 action_shape: int,
                 fc1_shape: int,
                 fc2_shape: int,
                 alpha: float):
        """Declares the layers and the optimizer, then builds the network."""

        super().__init__(model=model, role=role, path=path)

        self.input_shape = input_shape
        self.action_shape = action_shape
        self.fc1_shape = fc1_shape
        self.fc2_shape = fc2_shape

        self.fc1 = nn.Linear(*self.input_shape, self.fc1_shape)
        self.fc2 = nn.Linear(self.fc1_shape, self.fc2_shape)

        self.ln1 = nn.LayerNorm(self.fc1_shape)
        self.ln2 = nn.LayerNorm(self.fc2_shape)

        self.mu = nn.Linear(self.fc2_shape, self.action_shape)

        self.optimizer = optim.Adam(self.parameters(), lr=alpha)

        self.build()

    def init(self) -> None:
        """Initializes the hidden layers from the fan-in range and the output layer from the small range."""
        # Section 7: hidden layers from U[-1/sqrt(f), 1/sqrt(f)], f = fan-in.
        # For an nn.Linear weight of shape (out, in), fan-in is size()[1].
        self._uniform_(self.fc1)
        self._uniform_(self.fc2)
        # Section 7: final-layer weights AND biases from U[-3e-3, 3e-3] (low-dim).
        self._uniform_(self.mu, 0.003)

    def preactivation(self, state):
        """Computes the output layer's value before the tanh.

        Args:
            state: A batch of states.

        Returns:
            The pre-tanh action.
        """
        # The pre-tanh activation u(s) = mu_linear( fc2( fc1(s) ) ) with LayerNorm
        # before each ReLU. Exposed separately so the Extended DDPG variant can
        # regularize u directly; forward() is exactly tanh(preactivation).
        action = self.fc1(state)
        action = self.ln1(action)
        action = F.relu(action)
        action = self.fc2(action)
        action = self.ln2(action)
        action = F.relu(action)
        return self.mu(action)

    def forward(self, state):
        """Computes the action as the tanh of the preactivation.

        Args:
            state: A batch of states.

        Returns:
            The actions in [-1, 1].
        """
        # mu(s) = tanh( u(s) ) (paper uses BatchNorm in u; see module docstring).
        # Final tanh bounds the deterministic action to [-1, 1] (Section 7).
        return T.tanh(self.preactivation(state))