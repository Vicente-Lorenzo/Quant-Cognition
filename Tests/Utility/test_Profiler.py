from Library.Utility.Profiler import PROFILE, profiler

def _work_(value: int) -> int:
    return value * 2

def test_an_unwritable_destination_still_returns_the_result(tmp_path):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    assert profiler(_work_, tmp_path / "file" / "x")(21) == 42

def test_a_valid_destination_receives_one_snapshot(tmp_path):
    assert profiler(_work_, tmp_path)(21) == 42
    assert len(list(tmp_path.glob(f"*{PROFILE}"))) == 1