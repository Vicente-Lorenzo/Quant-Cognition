"""Tests the encrypted database backup: the cipher round trip, the rotation, and a dump restored into a new database."""
import uuid

import pytest
from cryptography.exceptions import InvalidTag

from Library.Database import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Script.Database.Backup import BackupAPI

def test_a_copy_decrypts_only_with_its_password():
    """The round trip returns the dump unchanged; another password or a foreign file is refused."""
    blob = BackupAPI.encrypt(b"dump bytes", "right")
    assert b"dump bytes" not in blob and BackupAPI.decrypt(blob, "right") == b"dump bytes"
    with pytest.raises(InvalidTag):
        BackupAPI.decrypt(blob, "wrong")
    with pytest.raises(ValueError):
        BackupAPI.decrypt(b"not a backup", "right")

def test_rotation_keeps_the_newest_copies_of_its_own_database_only(tmp_path):
    """Copies sort by their stamp; the oldest go past `keep`, and files of another database or kind stay."""
    for stamp in ("2026-12-01 040000", "2026-12-02 040000", "2026-12-03 040000"): (tmp_path / f"Main {stamp}.backup").write_bytes(b"x")
    (tmp_path / "Other 2026-11-01 040000.backup").write_bytes(b"x")
    (tmp_path / "Notes.txt").write_bytes(b"x")
    removed = BackupAPI(database="Main", folder=tmp_path, keep=2)._rotate_()
    assert [path.name for path in removed] == ["Main 2026-12-01 040000.backup"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["Main 2026-12-02 040000.backup", "Main 2026-12-03 040000.backup", "Notes.txt", "Other 2026-11-01 040000.backup"]

def test_a_saved_copy_restores_into_a_new_database_with_every_table(tmp_path):
    """The test database, dumped, encrypted and restored, holds the same tables; the scratch database is dropped after."""
    try:
        with PostgresDatabaseAPI(database="Tests") as db:
            BackupAPI.binary(db, "pg_dump")
            BackupAPI.binary(db, "pg_restore")
    except Exception as error: pytest.skip(f"No Postgres client programs · {error}")
    target, size, removed = BackupAPI(database="Tests", folder=tmp_path, keep=1).save("password")
    assert target.exists() and size == target.stat().st_size and removed == 0 and not list(tmp_path.glob("*.partial"))
    scratch = f"Restore{uuid.uuid4().hex[:12]}"
    query = "SELECT table_schema, table_name FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog', 'information_schema') AND table_schema NOT LIKE '%timescaledb%' ORDER BY 1, 2"
    try:
        BackupAPI.restore(target, scratch, "password")
        with PostgresDatabaseAPI(database="Tests") as db: source = db.executeone(QueryAPI(query)).fetchall(legacy=False).rows()
        with PostgresDatabaseAPI(database=scratch) as db: copied = db.executeone(QueryAPI(query)).fetchall(legacy=False).rows()
        assert copied == source
        with pytest.raises(FileExistsError):
            BackupAPI.restore(target, scratch, "password")
    finally:
        admin = PostgresDatabaseAPI(admin=True)
        try:
            admin.connect()
            admin.delete(database=scratch)
        finally:
            admin.disconnect()