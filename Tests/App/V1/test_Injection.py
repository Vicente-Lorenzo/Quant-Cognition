"""Tests for `Library.App.V1.Injection`: the wait for an injection's completed runs."""
import time
import threading

from Library.App.V1.Injection import OnCleanMemoryInjectionAPI

def test_the_wait_ends_with_the_last_completed_run():
    """The wait returns as soon as the runs are complete, long before its limit."""
    injection = OnCleanMemoryInjectionAPI()
    injection.reset()
    thread = threading.Thread(target=lambda: [injection.increment() for _ in range(3)], daemon=True)
    clock = time.monotonic()
    thread.start()
    assert injection.wait(3, 30) and time.monotonic() - clock < 10
    thread.join(10)

def test_the_wait_gives_up_at_its_limit_and_a_reset_starts_the_count_again():
    """A missing run ends the wait at its limit, and runs from before a reset do not count."""
    injection = OnCleanMemoryInjectionAPI()
    injection.reset()
    injection.increment()
    assert injection.wait(1, 0)
    injection.reset()
    assert not injection.wait(1, 0.05) and injection.wait(0, 0)

def test_each_browser_is_counted_apart():
    """A browser's runs never end another's wait, a browser nobody awaits is not counted, and a finished wait is forgotten."""
    injection = OnCleanMemoryInjectionAPI()
    injection.reset("one")
    injection.reset("two")
    injection.increment("one")
    injection.increment("stranger")
    assert injection.index == {"one": 1, "two": 0}
    assert injection.wait(1, 0, "one") and not injection.wait(1, 0.05, "two")
    assert injection.index == {}