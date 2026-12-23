"""Tests for `Library.Utility.IO`: removing, copying and linking files and folders, reading the tail of a text file, text and JSON round trips, safe reads and the permission probes."""
import shutil
from concurrent.futures import ThreadPoolExecutor

import pytest

from Library.Utility.IO import copy, copy_tree, hardlink, is_readable, is_writable, mkdir, read_json, read_text, read_yaml, remove, smartlink, symlink, tail_text, write_json, write_text
from Library.Utility.Typing import MISSING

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

@pytest.mark.parametrize("replace", (copy, hardlink, symlink, smartlink))
def test_replacing_a_file_with_itself_keeps_it(tmp_path, replace):
    """A file copied or linked onto itself is refused and keeps its content, however the path is spelled."""
    path = tmp_path / "File.txt"
    path.write_text("x", encoding="utf-8")
    (tmp_path / "Folder").mkdir()
    assert not replace(path, path)
    assert not replace(path, tmp_path / "Folder" / ".." / "File.txt")
    with pytest.raises((shutil.SameFileError, RuntimeError)): replace(path, path, safe=False)
    assert path.read_text(encoding="utf-8") == "x"

@pytest.mark.parametrize("replace", (copy, hardlink, copy_tree))
def test_a_missing_source_leaves_the_destination_alone(tmp_path, replace):
    """Nothing is cleared for a source that does not exist."""
    path = tmp_path / "File.txt"
    path.write_text("x", encoding="utf-8")
    assert replace(path, tmp_path / "Absent") is False
    assert path.read_text(encoding="utf-8") == "x"

def test_a_tree_is_never_replaced_by_itself_or_its_own_content(tmp_path):
    """Replacing a folder with itself or with a folder inside it is refused and keeps every file."""
    nested = tmp_path / "Folder" / "Nested"
    nested.mkdir(parents=True)
    (nested / "File.txt").write_text("x", encoding="utf-8")
    assert copy_tree(tmp_path / "Folder", tmp_path / "Folder") is False
    assert copy_tree(tmp_path / "Folder", nested) is False
    assert (nested / "File.txt").read_text(encoding="utf-8") == "x"

def test_copies_replace_an_existing_destination(tmp_path):
    """A copy replaces a different file, and a hard link to its source with an independent file."""
    source, other, linked = tmp_path / "Source.txt", tmp_path / "Other.txt", tmp_path / "Linked.txt"
    source.write_text("x", encoding="utf-8")
    other.write_text("y", encoding="utf-8")
    assert copy(other, source) is True and other.read_text(encoding="utf-8") == "x"
    if not hardlink(linked, source): pytest.skip("The file system has no hard links")
    assert copy(linked, source) is True
    source.write_text("z", encoding="utf-8")
    assert linked.read_text(encoding="utf-8") == "x"

def test_text_round_trips_through_new_folders(tmp_path):
    """Writing text creates the missing parent folders, and reading returns the same text."""
    target = tmp_path / "Deep" / "File.txt"
    assert write_text(target, "Content")
    assert read_text(target) == "Content"

def test_json_round_trips_its_keys(tmp_path):
    """A written object reads back equal."""
    target = tmp_path / "Data.json"
    assert write_json(target, {"B": 2, "A": 1})
    assert read_json(target) == {"A": 1, "B": 2}

def test_a_safe_read_of_a_missing_file_is_empty(tmp_path):
    """A safe read of a missing file gives empty text or an empty object; an unsafe one raises."""
    missing = tmp_path / "Missing.txt"
    assert read_text(missing) == ""
    assert read_json(missing) == {}
    with pytest.raises(FileNotFoundError):
        read_text(missing, safe=False)

def test_json_that_is_not_an_object_reads_as_empty(tmp_path):
    """A JSON list is not an object, so it reads as an empty one."""
    target = tmp_path / "List.json"
    target.write_text("[1, 2]", encoding="utf-8")
    assert read_json(target) == {}

def test_mkdir_then_remove_a_folder_tree(tmp_path):
    """`mkdir` creates nested folders, and `remove` deletes the tree with its files."""
    folder = tmp_path / "A" / "B"
    assert mkdir(folder) and folder.is_dir()
    (folder / "File.txt").write_text("x", encoding="utf-8")
    assert remove(tmp_path / "A") and not (tmp_path / "A").exists()

def test_readability_and_writability_are_probed(tmp_path):
    """An existing file is readable, a temporary folder writable, and a missing file not readable."""
    target = tmp_path / "File.txt"
    target.write_text("x", encoding="utf-8")
    assert is_readable(target)
    assert is_writable(tmp_path)
    assert not is_readable(tmp_path / "Missing.txt")

def test_a_folder_probed_by_many_at_once_is_writable_for_all(tmp_path):
    """Probes made at the same moment never hinder each other, and leave nothing behind."""
    with ThreadPoolExecutor(max_workers=8) as pool: answers = list(pool.map(is_writable, [tmp_path] * 2000))
    assert all(answers) and not list(tmp_path.iterdir())

@pytest.mark.parametrize("text, key", [("a: 1\nb: 2\na: 3", "a is written twice · Line 3"), ("top:\n  a: 1\n  a: 1", "a is written twice · Line 3"), ("{a: 1, a: 2}", "a is written twice · Line 1")])
def test_a_yaml_key_written_twice_is_refused_only_when_asked(tmp_path, text, key):
    """`read_yaml(unique=True)` refuses a repeated key at any depth and names its line; without it the last value wins.

    Args:
        tmp_path: Folder that receives the file.
        text: The file's content.
        key: Text the error must hold.
    """
    (tmp_path / "File.yml").write_text(text, encoding="utf-8")
    assert read_yaml(tmp_path / "File.yml", safe=False)
    with pytest.raises(ValueError, match=key): read_yaml(tmp_path / "File.yml", safe=False, unique=True)
    with pytest.raises(ValueError, match=key): read_yaml(tmp_path / "File.yml", safe=False, unique=True, sets=set)
    assert read_yaml(tmp_path / "File.yml", unique=True) == {}

def test_a_yaml_file_with_unique_keys_reads_the_same_either_way(tmp_path):
    """Asking for unique keys changes nothing for a file that has them, sets included."""
    (tmp_path / "File.yml").write_text("a: {x, y}\nb: {x: 1}\nc: [1, 2]", encoding="utf-8")
    for sets in (MISSING, lambda *items: frozenset(items)): assert read_yaml(tmp_path / "File.yml", safe=False, unique=True, sets=sets) == read_yaml(tmp_path / "File.yml", safe=False, sets=sets)