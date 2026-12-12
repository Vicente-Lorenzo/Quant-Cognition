"""The Bloomberg server launcher: `python -m Library.Bloomberg.Main --port <port> --token <secret>` serves the local Terminal to remote `BloombergAPI(host=, port=)` clients.

Run it on the machine with the logged-in Terminal, as a long-running process (a Scheduler service task can supervise
it); remote clients then need neither xbbg nor the Bloomberg runtime.
"""
from argparse import ArgumentParser, Namespace

from Library.Logging import LoggingAPI, VerboseLevel
from Library.Utility.Command import CommandAPI
from Library.Utility.Typing import MISSING
from Library.Bloomberg.Bloomberg import BloombergAPI

class BloombergCommandAPI(CommandAPI):
    """The Bloomberg module CLI: every setting comes from its flags, and it refuses to serve without a token."""

    def __init__(self) -> None:
        """Names the CLI and maps a `ValueError` to a refusal (exit code 1)."""
        super().__init__(name="Bloomberg", refusals=(ValueError,))

    def arguments(self, parser: ArgumentParser) -> None:
        """Declares the server flags: port, token, bind address, address filters and the two sink levels."""
        parser.add_argument("--port", type=int, required=True)
        parser.add_argument("--token", default=MISSING)
        parser.add_argument("--bind", default="127.0.0.1")
        parser.add_argument("--whitelist", nargs="+", default=MISSING)
        parser.add_argument("--blacklist", nargs="+", default=MISSING)
        parser.add_argument("--console", default=VerboseLevel.Info.name, choices=VerboseLevel.names())
        parser.add_argument("--file", default=VerboseLevel.Debug.name, choices=VerboseLevel.names())

    def run(self, args: Namespace) -> int:
        """Serves until interrupted.

        Raises:
            ValueError: No token, or an empty one: an unprotected server answers anyone who reaches the port, and a
                whitelist alone does not count as protection.
        """
        # Checked before the logger or the server exists, so a refused launch leaves nothing behind
        if not args.token: raise ValueError("Unprotected Server · Pass --token")
        log = LoggingAPI()
        log.console.set_level(VerboseLevel[args.console])
        log.file.set_level(VerboseLevel[args.file])
        with log: BloombergAPI().serve(port=args.port, token=args.token, whitelist=args.whitelist, blacklist=args.blacklist, bind=args.bind)
        return 0

if __name__ == "__main__":
    raise SystemExit(BloombergCommandAPI().main())