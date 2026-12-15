"""The observation encoder base of the reinforcement-learning strategies.

Main class: `ObservationAPI`, which normalizes the per-bar features of a subclass and stacks the last frames.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from typing import Union, TYPE_CHECKING

from Library.Database.Dataframe import np
from Library.Strategy.Model.Normalizer import NormalizerAPI

if TYPE_CHECKING:
    from Library.Protocol.Update import BarUpdateAPI

class ObservationAPI(ABC):
    """
    Generic observation encoder — turns a per-bar update into a fixed-length
    float32 vector, with pluggable normalization and optional frame stacking.

    Subclasses define the feature design by implementing _features_ (the ordered
    (value, standardize) pairs for one bar) and _frame_size_ (the per-bar feature
    count). The standardize flag routes a feature through the normalizer; features
    that are bounded by construction pass it as False to bypass that layer.

    The base owns the shared, strategy-agnostic machinery: normalization via a
    NormalizerAPI, a rolling window of the last `window` frames (oldest -> newest,
    repeat-padded on the first bar so the shape is constant from step one), and
    reset. Encoders are stateful and must be reset per episode; subclasses that
    carry their own running state override _reset_state_.
    """

    def __init__(self, normalizer: NormalizerAPI, window: int) -> None:
        """
        Stores the normalizer and the frame window.

        Args:
            normalizer: The normalizer applied to the features flagged for standardization.
            window: The number of frames stacked in an observation; at least 1.
        """
        self._normalizer_ = normalizer
        self._window_ = max(1, window)
        self._frames_: deque = deque(maxlen=self._window_)

    def reset(self) -> None:
        """Clears the normalizer, the stacked frames and the subclass state for a new episode."""
        self._normalizer_.reset()
        self._frames_.clear()
        self._reset_state_()

    def shape(self) -> int:
        """
        Returns the length of an encoded observation.

        Returns:
            The window length times the per-bar feature count.
        """
        return self._window_ * self._frame_size_()

    def layout(self) -> dict:
        """
        Describes the observation layout.

        Returns:
            The total `Shape` and the `Window`.
        """
        return {"Shape": self.shape(), "Window": self._window_}

    def _reset_state_(self) -> None:
        """Clears the subclass's own running state; the base keeps none."""
        pass

    @abstractmethod
    def _frame_size_(self) -> int:
        """
        Returns the number of features of one bar.

        Returns:
            The per-bar feature count.
        """
        raise NotImplementedError

    @abstractmethod
    def _features_(self, update: BarUpdateAPI) -> list:
        """
        Extracts the features of one bar.

        Args:
            update: The bar update.

        Returns:
            The `(value, standardize)` pairs in a fixed order.
        """
        raise NotImplementedError

    @staticmethod
    def plain(array: Union[np.ndarray, None]) -> Union[dict, None]:
        """Returns an array as its dtype and values, or None."""
        return None if array is None else {"Type": str(array.dtype), "Values": array.tolist()}

    @staticmethod
    def array(record: Union[dict, None]) -> Union[np.ndarray, None]:
        """Rebuilds an array saved by plain()."""
        return None if record is None else np.asarray(record["Values"], dtype=record["Type"])

    def _memory_(self) -> dict:
        """Returns the subclass's own running state as plain values; the base keeps none."""
        return {}

    def _recall_(self, memory: dict) -> None:
        """
        Restores the subclass's own running state.

        Args:
            memory: The snapshot taken by `memory`, which includes the subclass's entries.
        """
        pass

    def memory(self) -> dict:
        """Returns the encoder's running state, the normalizer's statistics and the frames, as plain values."""
        return {"Normalizer": self._normalizer_.memory(), "Frames": [self.plain(frame) for frame in self._frames_], **self._memory_()}

    def recall(self, memory: dict) -> None:
        """Restores the running state saved by memory()."""
        self._normalizer_.recall(memory["Normalizer"])
        self._frames_.clear()
        for frame in memory["Frames"]: self._frames_.append(self.array(frame))
        self._recall_(memory)

    def encode(self, update: BarUpdateAPI) -> np.ndarray:
        """
        Encodes a bar update as an observation.

        The first bar fills the window by repeating its frame, so the shape is constant from the first step.

        Args:
            update: The bar update.

        Returns:
            The float32 observation: one frame, or the window's frames from oldest to newest.
        """
        features = self._features_(update)
        values = np.array([value for value, _ in features], dtype=np.float32)
        mask = np.array([flag for _, flag in features], dtype=bool)
        frame = self._normalizer_.transform(values, mask)
        if self._window_ == 1: return frame
        # The first bar fills the window by repeating its frame, so the shape is constant from the first step
        if not self._frames_:
            for _ in range(self._window_): self._frames_.append(frame)
        else:
            self._frames_.append(frame)
        return np.concatenate(self._frames_)