"""Password hashing: `PasswordAPI` hashes, verifies and detects hashes due for rehashing (Argon2id)."""
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

class PasswordAPI:
    """Argon2id password hashing with the library's default parameters."""

    # One hasher for the process: it holds only parameters, so sharing it is safe
    _HASHER_: PasswordHasher = PasswordHasher()

    @classmethod
    def hash(cls, password: str) -> str:
        """Returns the salted hash of a password."""
        return cls._HASHER_.hash(password)

    @classmethod
    def verify(cls, digest: str, password: str) -> bool:
        """Tells whether a password matches a hash; a malformed hash matches nothing."""
        try:
            return cls._HASHER_.verify(digest, password)
        except (InvalidHashError, VerificationError, VerifyMismatchError):
            return False

    @classmethod
    def stale(cls, digest: str) -> bool:
        """Tells whether a hash was made with other parameters than the current ones and should be rehashed at the next sign-in."""
        try:
            return cls._HASHER_.check_needs_rehash(digest)
        except (InvalidHashError, VerificationError):
            return False