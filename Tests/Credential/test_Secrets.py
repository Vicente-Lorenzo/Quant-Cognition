"""Guard test: no tracked source file holds a secret-shaped literal."""
import re
import subprocess

from pathlib import Path

from Library.Utility.Path import traceback_root

ROOT = traceback_root()

SECRET = re.compile(r"""(password|passwd|passphrase|secret|api_?key|access_?token|refresh_?token|client_?secret)["']?\s*(?::\s*\w+\s*)?[=:]\s*["']([^"']{8,})["']""", re.IGNORECASE)

FIXTURES = ("Tests/", "Library/Database/Postgres/Postgres.py", "Library/Database/Oracle/Oracle.py", "Library/Database/Microsoft/Microsoft.py")

def tracked() -> list:
    """Return the tracked files of the repository with a source, data or documentation extension."""
    listing = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    return [line for line in listing.stdout.splitlines() if line.endswith((".py", ".cs", ".js", ".yml", ".yaml", ".json", ".sql", ".md"))]

def exempt(path: str) -> bool:
    """Return whether a path is one of the fixtures allowed to hold secret-shaped literals."""
    return any(path.startswith(allowed) or path == allowed for allowed in FIXTURES)

def test_no_tracked_file_holds_a_secret_literal():
    """No tracked file outside the exempt fixtures holds a literal that looks like a secret."""
    offenders = []
    for name in tracked():
        if exempt(name): continue
        path = ROOT / name
        if not path.is_file(): continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            match = SECRET.search(line)
            # A placeholder (`<token>`, `...`) or a literal spelling its own name (an enum label such as `Password = "Password"`) holds no secret
            if match and "<" not in match.group(2) and "..." not in match.group(2) and match.group(2).lower() != match.group(1).lower(): offenders.append(f"{name}:{number} {match.group(1)}")
    assert not offenders, "secret-shaped literals found: " + " · ".join(offenders)

def test_the_guard_recognises_a_secret_literal():
    """The secret pattern matches assignments and JSON, YAML and keyword forms of a secret literal."""
    for line in ('client_secret = "8f3c2a9d7e1b4f60"', 'AccessToken="8f3c2a9d7e1b4f60"', '{"Secret": "8f3c2a9d7e1b4f60"}', "RefreshToken: '8f3c2a9d7e1b4f60'"):
        assert SECRET.search(line) is not None, line

def test_the_database_drivers_are_the_only_exempt_library_files():
    """The only exempt files under Library are the three database drivers."""
    assert [name for name in FIXTURES if name.startswith("Library/")] == [
        "Library/Database/Postgres/Postgres.py",
        "Library/Database/Oracle/Oracle.py",
        "Library/Database/Microsoft/Microsoft.py"
    ]