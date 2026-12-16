"""Memory helpers: human-readable sizes and shared-memory transport between processes.

`memory_to_string` renders a byte count; `BlockAPI` is a shared-memory block that closes quietly when collected;
`ParcelAPI` hands any picklable value to child processes through one block.
"""
import os
import sys
import pickle
import threading

from typing import Any, Union
from multiprocessing.shared_memory import SharedMemory

# Serializes the swap of the resource tracker's `register` an attachment makes before Python 3.13, so two threads
# attaching at once never restore each other's stand-in
_TRACKER_ = threading.Lock()

def memory_to_string(size: Union[int, float, None]) -> str:
    """Renders a byte count with 1024-scaled units: whole bytes, one decimal from kB up.

    Args:
        size: The byte count; `None` reads as zero.

    Returns:
        The text, such as `"512 B"` or `"1.5 MB"`; sizes past the petabyte stay in `PB`.
    """
    size, units, index = float(size or 0), ("B", "kB", "MB", "GB", "TB", "PB"), 0
    while abs(size) >= 1024 and index < len(units) - 1: size, index = size / 1024, index + 1
    return f"{size:.0f} {units[index]}" if not index else f"{size:.1f} {units[index]}"

class BlockAPI(SharedMemory):
    """A shared-memory block that closes itself when collected and leaves cleanup of attached blocks to their creator.

    A view taken on `buf` keeps the pages mapped: closing then raises `BufferError`, which collection swallows.
    """

    def __init__(self, name: Union[str, None] = None, create: bool = False, size: int = 0) -> None:
        """Creates or attaches a block.

        Args:
            name: The block's name; `None` with `create` lets the system choose one.
            create: Whether to create the block rather than attach to an existing one.
            size: The size in bytes when creating.
        """
        # On POSIX an attachment must never touch the resource tracker: registered, the block is unlinked when the
        # attaching process's tracker ends; unregistered afterwards, a tracker shared with the creator (any process
        # multiprocessing started) forgets the creator's own registration. Only the creator owns the block
        if create or os.name != "posix": super().__init__(name=name, create=create, size=size)
        elif sys.version_info >= (3, 13): super().__init__(name=name, size=size, track=False)
        else: self._attach_(name, size)

    def _attach_(self, name: str, size: int) -> None:
        """Attaches to a block without registering it, for Python before 3.13, which has no `track` argument.

        The tracker's `register` is swapped for one that passes over this block's registration alone; any other
        registration made meanwhile, by another thread, still goes through.
        """
        from multiprocessing import resource_tracker
        with _TRACKER_:
            original = resource_tracker.register
            # The tracker sees the name with the leading slash `SharedMemory` adds on POSIX
            resource_tracker.register = lambda named, kind: None if kind == "shared_memory" and named.lstrip("/") == name.lstrip("/") else original(named, kind)
            try: super().__init__(name=name, size=size)
            finally: resource_tracker.register = original

    def __del__(self) -> None:
        """Closes the mapping on collection, ignoring a live view or an already released handle."""
        try: self.close()
        except (BufferError, OSError): pass

class ParcelAPI:
    """Any picklable value handed to child processes through shared memory instead of pickling it into each one.

    The parent builds the parcel and passes `handle()` (a small tuple) to the children, which call `attach`;
    the parent calls `close()` once every child has read it.
    """

    def __init__(self, value: Any) -> None:
        """Pickles a value into a new block.

        Args:
            value: Any picklable value.
        """
        data = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
        # A block cannot be empty, and the system may round the size up, so the true length is kept apart
        self._block_ = BlockAPI(create=True, size=max(1, len(data)))
        self._block_.buf[:len(data)] = data
        self._size_ = len(data)

    @staticmethod
    def attach(handle: tuple[str, int]) -> Any:
        """Reads the value of a parcel from another process.

        Args:
            handle: The `(name, size)` pair `handle()` returned.

        Returns:
            An unpickled copy of the value.
        """
        name, size = handle
        block = BlockAPI(name=name)
        # The view is released before the close, so the mapping is freed at once
        try:
            with block.buf[:size] as view: return pickle.loads(view)
        finally: block.close()

    def handle(self) -> tuple[str, int]:
        """Returns the `(name, size)` pair a child passes to `attach`."""
        return self._block_.name, self._size_

    def close(self) -> None:
        """Removes the block from the system and closes this process's mapping; a live view leaves the mapping to collection."""
        self._block_.unlink()
        try: self._block_.close()
        except BufferError: pass