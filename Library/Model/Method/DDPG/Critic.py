"""
DDPG critic network — the action-value function Q(s, a | theta_Q).

Reference: Lillicrap et al. (2016), "Continuous control with deep reinforcement
learning", arXiv:1509.02971 (Algorithm 1; Section 7 "Experiment Details").

Paper architecture (Section 7, low-dimensional / non-pixel case):
  - Two hidden layers of 400 and 300 units, ReLU activations.
  - "Actions were not included until the 2nd hidden layer of Q": the state is
    processed by the first hidden layer, then the action is merged into the
    second hidden layer. Here the 300-unit state pathway (fc2) and a 300-unit
    action pathway (action_value) are summed and passed through ReLU, then the
    scalar Q head.
  - Hidden layers initialized from U[-1/sqrt(f), 1/sqrt(f)] (f = fan-in); the
    final layer weights AND biases from U[-3e-3, 3e-3] (low-dim case).
  - Adam at a critic learning rate of 1e-3, with L2 weight decay of 1e-2 applied
    to Q only (the actor has no weight decay).

Documented deviation from the paper (normalization):
  - The paper applies batch normalization to the state input and to all layers
    of Q prior to the action input. This module instead applies LayerNorm to the
    two state-pathway pre-activations (none on the raw state input, none after
    the action is merged). See the DDPG actor module docstring for the rationale;
    the layers are named ln* to reflect LayerNorm rather than BatchNorm.
"""

import torch as T
import torch.nn as nn
import torch.nn.functional as F
import torch.optim as optim
from pathlib import Path

from Library.Model.Core.Network import NetworkAPI

class CriticNetworkAPI(NetworkAPI):
    """The DDPG action-value network: a LayerNorm state pathway merged with an action pathway at the second hidden layer.

    Args:
        model: The model name.
        role: The network's role, naming its weight file.
        path: The folder holding the saved weights.
        input_shape: The shape of a state.
        action_shape: The size of an action.
        fc1_shape: The width of the first hidden layer.
        fc2_shape: The width of the second hidden layer.
        beta: The Adam learning rate.
    """

    def __init__(self,
                 model: str,
                 role: str,
                 path: Path,
                 input_shape: tuple,
                 action_shape: int,
                 fc1_shape: int,
                 fc2_shape: int,
                 beta: float):
        """Declares the layers and the optimizer (with the paper's L2 weight decay), then builds the network."""

        super().__init__(model=model, role=role, path=path)

        self.input_shape = input_shape
        self.action_shape = action_shape
        self.fc1_shape = fc1_shape
        self.fc2_shape = fc2_shape

        self.fc1 = nn.Linear(*self.input_shape, self.fc1_shape)
        self.fc2 = nn.Linear(self.fc1_shape, self.fc2_shape)

        self.ln1 = nn.LayerNorm(self.fc1_shape)
        self.ln2 = nn.LayerNorm(self.fc2_shape)

        self.action_value = nn.Linear(self.action_shape, self.fc2_shape)
        self.q = nn.Linear(self.fc2_shape, 1)

        # Section 7: Adam at the critic learning rate (1e-3) with L2 weight decay
        # of 1e-2 applied to Q only.
        self.optimizer = optim.Adam(self.parameters(), lr=beta, weight_decay=0.01)

        self.build()

    def init(self) -> None:
        """Initializes the hidden layers from the fan-in range and the Q head from the small range."""
        # Section 7: hidden layers from U[-1/sqrt(f), 1/sqrt(f)], f = fan-in = size()[1].
        self._uniform_(self.fc1)
        self._uniform_(self.fc2)
        # Section 7: final-layer (Q) weights AND biases from U[-3e-3, 3e-3].
        self._uniform_(self.q, 0.003)
        # The action-input layer is treated as a hidden layer (fan-in init).
        self._uniform_(self.action_value)

    def forward(self, state, action):
        """Computes the action value.

        Args:
            state: A batch of states.
            action: A batch of actions.

        Returns:
            Q(s, a), one value per row.
        """
        # State pathway (LayerNorm before ReLU; paper uses BatchNorm here).
        state_value = self.fc1(state)
        state_value = self.ln1(state_value)
        state_value = F.relu(state_value)
        state_value = self.fc2(state_value)
        state_value = self.ln2(state_value)
        # "Actions were not included until the 2nd hidden layer of Q": merge the
        # action pathway into the 300-unit state pathway, then ReLU, then Q head.
        action_value = self.action_value(action)
        state_action_value = F.relu(T.add(state_value, action_value))
        state_action_value = self.q(state_action_value)
        return state_action_value