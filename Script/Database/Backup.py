"""
Database.Backup: dumps the database without its tick data, encrypts it and keeps the newest copies in a synced folder.

`BackupAPI` runs `pg_dump` in its custom format with the hypertable chunks' rows left out (the ticks are re-downloaded
from the broker, never restored), encrypts the dump with AES-256-GCM under a key derived by scrypt from the vault's
`Framework · Backup` password, writes it to the folder and deletes the oldest copies past `keep`. `restore` reverses it
into a new database, so a copy is proven by restoring it.
"""
import os
import sys
import shutil
import secrets
import tempfile
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from Library.Credential.Credential import CredentialAPI
from Library.Credential.Type import CredentialType
from Library.Credential.Vault import VaultAPI
from Library.Database import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Logging import LoggingAPI
from Library.Utility.Datetime import utc_now
from Library.Utility.Memory import memory_to_string
from Library.Utility.Typing import MISSING, Missing
from Script.Task import attempt

class BackupAPI:
    """Encrypted, rotated dumps of one Postgres database, and their restore."""

    def __init__(self, *, database: str = "Quant", folder: Path | Missing = MISSING, keep: int = 14) -> None:
        """
        Prepares the backups of one database.

        Args:
            database: The database to dump.
            folder: Where the copies go; by default `Backups/<database>` in the user's OneDrive, which carries them off
                the machine.
            keep: How many copies stay; older ones are deleted after each new one.
        """
        self._database_ = database
        self._folder_ = folder if folder is not MISSING else self.onedrive() / "Backups" / database
        self._keep_ = keep

    @staticmethod
    def onedrive() -> Path:
        """
        Returns the user's OneDrive folder, from the variable its client sets.

        Raises:
            RuntimeError: No OneDrive client is set up for this user.
        """
        folder = os.environ.get("OneDrive")
        if not folder: raise RuntimeError("No OneDrive folder · Pass --folder")
        return Path(folder)

    @staticmethod
    def _key_(password: str, salt: bytes) -> bytes:
        """Derives the 256-bit key from the password, slowly enough to make guessing it expensive."""
        return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode("utf-8"))

    @staticmethod
    def _magic_() -> bytes:
        """The header every copy starts with: the format, authenticated with the payload."""
        return b"BACKUP-AES256GCM-SCRYPT-1\n"

    @classmethod
    def encrypt(cls, data: bytes, password: str) -> bytes:
        """
        Encrypts a dump in one piece: header, 16-byte salt, 12-byte nonce, then the ciphertext and its tag.

        The dump is small (37 MB on 2026-12-15, ticks excluded), so it is held in memory rather than streamed.

        Args:
            data: The dump.
            password: The backup password.

        Returns:
            The encrypted copy.
        """
        salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
        return cls._magic_() + salt + nonce + AESGCM(cls._key_(password, salt)).encrypt(nonce, data, cls._magic_())

    @classmethod
    def decrypt(cls, blob: bytes, password: str) -> bytes:
        """
        Decrypts a copy written by `encrypt`.

        Raises:
            ValueError: The file is not a backup of this format.
            cryptography.exceptions.InvalidTag: The password is wrong or the copy was altered.
        """
        magic = cls._magic_()
        if not blob.startswith(magic): raise ValueError("Not a backup of this format")
        salt, nonce, body = blob[len(magic):len(magic) + 16], blob[len(magic) + 16:len(magic) + 28], blob[len(magic) + 28:]
        return AESGCM(cls._key_(password, salt)).decrypt(nonce, body, magic)

    @staticmethod
    def password(database: str = "Quant") -> str:
        """
        Returns the backup password from the vault, creating it the first time.

        A new password is random and lives only in the vault, so it must also be copied somewhere outside this machine:
        a lost vault would take every copy with it.

        Args:
            database: The database whose vault holds it.

        Returns:
            The password.
        """
        vault = VaultAPI(database=database)
        owner = vault.administrator()
        stored = vault.ensure(service="Framework", name="Backup", secret=secrets.token_urlsafe(32), by=owner, Kind=CredentialType.Password.name, Identifier=CredentialAPI.pack("Backup"), Owner=owner)
        return stored.secrets()["Secret"].Value

    @staticmethod
    def binary(db: PostgresDatabaseAPI, name: str) -> str:
        """
        Finds a Postgres client program: on the path, else beside the server's data folder (`bin` next to `data`, the
        Windows installer's layout).

        Args:
            db: An open handle on the server.
            name: The program, such as `pg_dump`.

        Raises:
            FileNotFoundError: The program is in neither place.
        """
        found = shutil.which(name)
        if found: return found
        data = Path(db.executeone(QueryAPI("SHOW data_directory")).fetchone(legacy=False).item())
        candidate = data.parent / "bin" / (f"{name}.exe" if os.name == "nt" else name)
        if candidate.is_file(): return str(candidate)
        raise FileNotFoundError(f"{name} not found on the path or beside {data}")

    @staticmethod
    def _environment_() -> dict:
        """The child's environment with the handle's connection settings, which `pg_dump` and `pg_restore` read."""
        db = PostgresDatabaseAPI()
        # The password is the handle's local default, not a vault secret
        return {**os.environ, "PGHOST": db._host_, "PGPORT": str(db._port_), "PGUSER": db._user_, "PGPASSWORD": db._password_}

    def _dump_(self, target: Path) -> None:
        """Dumps the database to a file, schema and every row but the hypertable chunks'."""
        with PostgresDatabaseAPI(database=self._database_) as db: program = self.binary(db, "pg_dump")
        command = [program, "--format=custom", "--exclude-table-data=_timescaledb_internal.*", f"--file={target}", self._database_]
        subprocess.run(command, check=True, capture_output=True, env=self._environment_())

    def _rotate_(self) -> list[Path]:
        """Deletes the oldest copies past `keep` and returns them; names sort by their UTC stamp."""
        copies = sorted(self._folder_.glob(f"{self._database_} *.backup"))
        stale = copies[:max(0, len(copies) - self._keep_)]
        for path in stale: path.unlink()
        return stale

    def save(self, password: str) -> tuple[Path, int, int]:
        """
        Writes a new encrypted copy and rotates the folder.

        Args:
            password: The backup password.

        Returns:
            The copy, its size in bytes and how many old copies were deleted.
        """
        self._folder_.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as scratch:
            dump = Path(scratch) / "dump"
            self._dump_(dump)
            blob = self.encrypt(dump.read_bytes(), password)
        target = self._folder_ / f"{self._database_} {utc_now().strftime('%Y-%m-%d %H%M%S')}.backup"
        # Written beside the target and renamed, so a sync client never uploads half a copy
        partial = target.with_suffix(".partial")
        partial.write_bytes(blob)
        partial.replace(target)
        return target, len(blob), len(self._rotate_())

    @classmethod
    def restore(cls, path: Path, database: str, password: str) -> None:
        """
        Restores a copy into a new, empty database.

        TimescaleDB is put in restore mode around `pg_restore` when the dump carries it, as its documentation requires.

        Args:
            path: The encrypted copy.
            database: The database to create; it must not exist.
            password: The backup password.

        Raises:
            FileExistsError: The database exists.
            subprocess.CalledProcessError: `pg_restore` failed.
        """
        admin = PostgresDatabaseAPI(admin=True)
        try:
            admin.connect()
            if admin.exists(database=database): raise FileExistsError(f"Database {database} exists")
            admin.create(database=database)
            program = cls.binary(admin, "pg_restore")
        finally:
            admin.disconnect()
        with tempfile.TemporaryDirectory() as scratch:
            dump = Path(scratch) / "dump"
            dump.write_bytes(cls.decrypt(path.read_bytes(), password))
            listing = subprocess.run([program, "--list", str(dump)], check=True, capture_output=True, text=True, encoding="utf-8").stdout
            timescale = "EXTENSION - timescaledb" in listing
            with PostgresDatabaseAPI(database=database) as db:
                if timescale: db.executeone(QueryAPI("CREATE EXTENSION IF NOT EXISTS timescaledb")).executeone(QueryAPI("SELECT timescaledb_pre_restore()")).commit()
            subprocess.run([program, f"--dbname={database}", str(dump)], check=True, capture_output=True, env=cls._environment_())
            with PostgresDatabaseAPI(database=database) as db:
                if timescale: db.executeone(QueryAPI("SELECT timescaledb_post_restore()")).commit()

def main(database: str = "Quant", keep: int = 14) -> int:
    """Writes tonight's copy and returns the task's exit code."""
    def work():
        target, size, removed = BackupAPI(database=database, keep=keep).save(BackupAPI.password(database))
        return f"{target.name} · {memory_to_string(size)} · {removed} Removed · {keep} Kept"
    with LoggingAPI() as log: return attempt(log, "Backup", work, operation="Save")

if __name__ == "__main__":
    raise SystemExit(main())