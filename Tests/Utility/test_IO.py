"""Tests for `Library.Utility.IO`: removing files and folders and reading the tail of a text file."""
import shutil

import pytest

from Library.Utility.IO import remove, tail_text

def test_remove_deletes_files_and_folders(tmp_path):
    """`remove` deletes a single file and a nested folder tree, returning True for each."""
    folder = tmp_path / "Folder"
    (folder / "Nested").mkdir(parents=True)
    (folder / "Nested" / "File.txt").write_text("x")
    single = tmp_path / "Single.txt"
    single.write_text("x")
    assert remove(single) is True
    assert remove(folder, safe=False) is True
    assert not single.exists() and not folder.exists()

def test_tail_text_reads_only_the_last_bytes(tmp_path):
    """`tail_text` returns the last bytes decoded as UTF-8, the whole file when it is shorter, and empty text for a missing file."""
    path = tmp_path / "Run.log"
    # The `·` takes two bytes in UTF-8, so the full read also proves the text is decoded as UTF-8
    path.write_bytes("first line\nsecond line · done\n".encode("utf-8"))
    assert tail_text(path, 1000) == "first line\nsecond line · done\n"
    assert tail_text(path, 5) == "done\n"
    assert tail_text(tmp_path / "Missing.log", 5) == ""

def test_remove_of_a_missing_path_succeeds(tmp_path):
    """Removing a path that does not exist counts as success, even when not safe."""
    assert remove(tmp_path / "Absent", safe=False) is True

def test_remove_reports_a_folder_that_survives(tmp_path, monkeypatch):
    """A folder still present after removal returns False when safe and raises OSError when not."""
    folder = tmp_path / "Locked"
    folder.mkdir()
    # Simulates a removal that fails silently, as `rmtree` can under OneDrive
    monkeypatch.setattr(shutil, "rmtree", lambda path, onerror=None: None)
    assert remove(folder) is False
    with pytest.raises(OSError, match="Failed to remove"):
        remove(folder, safe=False)
    assert folder.exists()