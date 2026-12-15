"""The base of the neural networks: a saveable module with a fan-in uniform initializer."""
import torch as T
import torch.nn as nn
from pathlib import Path
from abc import ABC, abstractmethod

from Library.Database.Dataframe import np
from Library.Logging import LoggingAPI
from Library.Utility.IO import mkdir
from Library.Utility.Typing import MISSING

class NetworkAPI(nn.Module, ABC):
    """A torch module that moves to the best device once built and saves and loads its weights under `<path>/<model>/<role>`.

    Args:
        model: The model name, a folder of the saved weights.
        role: The network's role (actor, critic and so on), the weight file's name.
        path: The folder holding the saved weights.
    """

    def __init__(self, model: str, role: str, path: Path):
        """Stores the identity and builds the weight file's path."""
        super().__init__()
        self._model = model
        self._role = role

        self._path = path
        self._file = path / model / role
        self._log: LoggingAPI = LoggingAPI("Network Management")

    @staticmethod
    def _uniform_(layer: nn.Linear, bound: float = MISSING) -> None:
        """Initializes a linear layer's weights and biases uniformly in `[-bound, bound]`.

        Args:
            layer: The layer, changed in place.
            bound: The bound; the inverse square root of the layer's fan-in when missing.
        """
        bound = 1. / np.sqrt(layer.weight.data.size()[1]) if bound is MISSING else bound
        layer.weight.data.uniform_(-bound, bound)
        layer.bias.data.uniform_(-bound, bound)

    @abstractmethod
    def init(self) -> None:
        """Declares the layers.

        Raises:
            NotImplementedError: Until a subclass implements it.
        """
        raise NotImplementedError

    def build(self) -> None:
        """Declares the layers and moves the network to the GPU when one is available."""
        self.init()
        self.device = T.device("cuda:0" if T.cuda.is_available() else "cpu")
        self.to(self.device)

    def save(self) -> None:
        """Saves the weights, creating the folder."""
        mkdir(self._file.parent, safe=False)
        T.save(self.state_dict(), str(self._file))
        self._log.debug(lambda: f"Saved network state for {self._model} {self._role}")

    def load(self) -> None:
        """Loads the weights onto the network's device, accepting tensors only.

        Raises:
            FileNotFoundError: When no weights were saved.
        """
        self.load_state_dict(T.load(str(self._file), map_location=self.device, weights_only=True))
        self._log.debug(lambda: f"Loaded network state for {self._model} {self._role}")