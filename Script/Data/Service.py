"""The base classes of the Data services: `DataServiceAPI` carries the credential, the Spotware client, the readiness phase and the stop flag, and `SupervisorAPI` keeps one worker process per tracked item alive."""
import sys
import json
import time
import threading
import subprocess
from pathlib import Path
from typing import Union

from Library.Credential import VaultAPI
from Library.Database import PostgresDatabaseAPI
from Library.Database.Query import QueryAPI
from Library.Logging import LoggingAPI
from Library.Spotware import SpotwareAPI
from Library.Universe.Provider import ProviderAPI, Platform
from Library.Spotware.Token import TokenAPI
from Library.Utility.Progress import Phase, ProgressAPI
from Library.Utility.Runtime import terminate, windowless
from Library.Utility.Typing import MISSING, Missing

class DataServiceAPI:
    """A long-running service of the Data scripts: resolves the broker credential and runs `work` until it is stopped.

    Subclasses implement `work`; `serve` wraps it with the exit code and the lifecycle phases.
    """

    def __init__(self, *, database: str = "Quant", credential: str = "cTrader ID", vault: Union[str, Missing] = MISSING) -> None:
        """
        Args:
            database: The database the service stores into.
            credential: The name of the Spotware credential in the vault.
            vault: The database holding the vault; the same as `database` when missing.
        """
        self._database_ = database
        self._credential_ = credential
        self._keeper_ = database if vault is MISSING else vault
        self._vault_ = VaultAPI(database=self._keeper_, refreshers={"Spotware": TokenAPI.refresh})
        self._stop_ = threading.Event()
        self._ready_ = False
        self._log_ = LoggingAPI(database)

    def _values_(self) -> dict:
        """Returns the stored values of the Spotware credential.

        Raises:
            LookupError: When the vault has no such credential.
        """
        values = self._vault_.resolve(service="Spotware", name=self._credential_, by=self._vault_.administrator())
        if values is None: raise LookupError(f"Credential Resolve: Failed · No Spotware · {self._credential_} credential in the vault")
        return values

    def _stored_(self) -> Union[str, None]:
        """Returns the access token currently stored in the vault, in plain text."""
        return TokenAPI.plain(self._values_().get("AccessToken"))

    def _renew_(self, refused: Union[str, None]) -> str:
        """Returns a token newer than the refused one, rotating the stored token only when no other connection or service has yet."""
        administrator = self._vault_.administrator()
        row = next((row for row in self._vault_.credentials(service="Spotware", by=administrator) if row["Name"] == self._credential_), None)
        if row is None: raise LookupError(f"Credential Renew: Failed · No Spotware · {self._credential_} credential in the vault")
        with PostgresDatabaseAPI(database=self._keeper_) as db:
            # The advisory lock serializes the services: the second finds the token already rotated and skips the rotation
            db.executeone(QueryAPI("SELECT pg_advisory_lock(hashtext(:key:))"), key=f"Credential Renew {row['UID']}")
            try:
                if self._stored_() == refused: self._vault_.rotate(row["UID"])
                return self._stored_()
            finally: db.executeone(QueryAPI("SELECT pg_advisory_unlock(hashtext(:key:))"), key=f"Credential Renew {row['UID']}")

    def accounts(self, *, live: bool = False) -> list[dict]:
        """Lists the broker accounts of the credential.

        Args:
            live: True for live accounts, False for demo ones.

        Returns:
            The account records of that kind.
        """
        return [account for account in self._values_().get("Accounts") or [] if bool(account.get("Live")) == live]

    @staticmethod
    def provider(broker: str) -> str:
        """Builds the provider name of a broker.

        Args:
            broker: The broker's name.

        Returns:
            The normalized broker followed by the platform, for example `Broker(cTrader)`.
        """
        return f"{ProviderAPI.normalize(broker)}({Platform.cTrader.name})"

    def brokers(self) -> dict:
        """Maps each broker to its first demo account."""
        found = {}
        for account in self.accounts():
            if account.get("Broker") and account["Broker"] not in found: found[account["Broker"]] = account
        return found

    def account_at(self, provider: str) -> dict:
        """Finds the demo account at a provider.

        Args:
            provider: The provider name, as built by `provider`.

        Returns:
            The account record.

        Raises:
            LookupError: When no demo account is at that provider.
        """
        for broker, account in self.brokers().items():
            if self.provider(broker) == provider: return account
        raise LookupError(f"Account Lookup: Failed · No demo account at {provider}")

    def client(self, account: int) -> SpotwareAPI:
        """Builds a Spotware client for an account that renews its token through `_renew_`.

        Args:
            account: The account number.

        Returns:
            The client.
        """
        return SpotwareAPI.of(self._values_(), account=account, renew=self._renew_)

    def ready(self, detail: str = "") -> None:
        """Reports that the service caught up: logs the `Initializing` to `Running` transition once.

        Args:
            detail: Extra detail appended to the message.
        """
        if self._ready_: return
        self._ready_ = True
        ProgressAPI.phase(Phase.Running)
        self._log_.info(lambda: f"Service Readiness: [Initializing] → (Caught Up) → [Running]{f' · {detail}' if detail else ''}")

    def stop(self) -> None:
        """Asks the service to stop; `work` ends at its next check of `stopped`."""
        self._stop_.set()

    def stopped(self, timeout: Union[float, None] = None) -> bool:
        """Tells whether a stop was requested, optionally sleeping until it is.

        Args:
            timeout: Seconds to wait for the stop; a falsy value only checks.

        Returns:
            True when the service was asked to stop.
        """
        return self._stop_.wait(timeout) if timeout else self._stop_.is_set()

    def work(self) -> None:
        """The service's body; runs until `stopped`.

        Raises:
            NotImplementedError: Always, in the base class.
        """
        raise NotImplementedError

    def serve(self) -> int:
        """Runs `work`, framed by the lifecycle phases.

        Returns:
            The exit code: 0 on completion or Ctrl+C, 1 when `work` raised (the failure is logged).
        """
        try:
            self.work()
            return 0
        except KeyboardInterrupt:
            return 0
        except Exception as error:
            self._log_.failure(lambda error=error: f"Service Operation: Failed · {error}")
            return 1
        finally:
            ProgressAPI.phase(Phase.Terminating)

class SupervisorAPI(DataServiceAPI):
    """A service that runs one worker process per tracked item and respawns a crashed one.

    A worker is the same script started with `flag <key>`. Workers report the `Running` phase through the progress lines on their stdout, which the supervisor reads and hides; the supervisor is ready once every tracked worker has.
    """

    def __init__(self, *, script: Path, flag: str, name: str, database: str = "Quant", credential: str = "cTrader ID", vault: Union[str, Missing] = MISSING, interval: float = 30.0, backoff: float = 60.0) -> None:
        """
        Args:
            script: The script each worker runs.
            flag: The argument that selects a worker and precedes its key.
            name: The label of the service in logs and thread names.
            database: The database the workers store into.
            credential: The name of the Spotware credential in the vault.
            vault: The database holding the vault; the same as `database` when missing.
            interval: Seconds between two supervision passes.
            backoff: Seconds a crashed worker waits per crash in a row, capped by `_longest_`.
        """
        super().__init__(database=database, credential=credential, vault=vault)
        self._script_ = script
        self._flag_ = flag
        self._name_ = name
        self._interval_ = interval
        self._backoff_ = backoff
        self._workers_: dict = {}
        self._crashes_: dict = {}
        self._spawned_: dict = {}
        self._ready_workers_: set = set()
        self._lock_ = threading.Lock()

    @staticmethod
    def _longest_() -> float:
        """Returns the longest wait in seconds before a crashed worker starts again."""
        return 900.0

    def tracked(self) -> dict:
        """Returns the workers that should run, as key to label.

        Raises:
            NotImplementedError: Always, in the base class.
        """
        raise NotImplementedError

    def live(self, tracked: dict) -> int:
        """Counts the tracked workers that reported `Running`.

        Args:
            tracked: Key to label, as returned by `tracked`.
        """
        with self._lock_: return len(set(tracked) & self._ready_workers_)

    def _forward_(self, key: int, process: subprocess.Popen) -> None:
        """Relays a worker's stdout to ours, consuming its progress lines.

        Runs on a thread per worker until the worker closes its output.

        Args:
            key: The worker's key.
            process: The worker process.
        """
        for line in process.stdout:
            # Progress lines are protocol and consumed here; every other line is relayed under the lock so workers never interleave mid-line
            marker = line.find(ProgressAPI.SENTINEL)
            if marker >= 0:
                try: record = json.loads(line[marker + len(ProgressAPI.SENTINEL):])
                except ValueError: continue
                if record.get("phase") == Phase.Running.name:
                    with self._lock_: self._ready_workers_.add(key)
                continue
            with self._lock_:
                sys.stdout.write(line)
                sys.stdout.flush()

    def _spawn_(self, key: int, label: str) -> None:
        """Starts a worker and the thread that relays its output.

        Args:
            key: The worker's key, passed after the flag.
            label: The worker's name in logs.
        """
        command = [sys.executable, str(self._script_), self._flag_, str(key), "--database", self._database_]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **windowless())
        threading.Thread(target=self._forward_, args=(key, process), name=f"{self._name_} {label}", daemon=True).start()
        self._workers_[key] = process
        self._spawned_[key] = time.monotonic()
        self._log_.info(lambda: f"{self._name_} Worker: Spawned ({label}) · {key}")

    def _halt_(self, key: int) -> None:
        """Terminates a worker and forgets that it was ready.

        Args:
            key: The worker's key.
        """
        terminate(self._workers_.pop(key).pid)
        with self._lock_: self._ready_workers_.discard(key)

    def _supervise_(self) -> None:
        """One pass: stops the workers no longer tracked, then respawns the exited ones once their backoff passed and spawns the missing ones."""
        tracked = self.tracked()
        for key in [key for key in self._workers_ if key not in tracked]:
            self._halt_(key)
            self._log_.info(lambda key=key: f"{self._name_} Worker: Stopped · {key} Untracked")
        clock = time.monotonic()
        for key, label in tracked.items():
            if key in self._workers_:
                process = self._workers_[key]
                if process.poll() is None: continue
                self._workers_.pop(key)
                with self._lock_: self._ready_workers_.discard(key)
                # Only crashes in a row lengthen the wait: a worker that outlived the longest wait starts the count again
                steady = clock - self._spawned_.get(key, clock) >= self._longest_()
                self._crashes_[key] = (1 if steady else self._crashes_.get(key, (0, 0.0))[0] + 1, clock)
                self._log_.warning(lambda label=label, code=process.returncode: f"{self._name_} Worker: Exited ({label}) · Exit {code} · Restarting")
            crashes, last = self._crashes_.get(key, (0, 0.0))
            if crashes and clock - last < min(self._backoff_ * crashes, self._longest_()): continue
            self._spawn_(key, label)
        if self.live(tracked) == len(tracked): self.ready(f"{len(tracked)} Workers Caught Up")

    def work(self) -> None:
        """Supervises until stopped, then terminates every worker."""
        try:
            while True:
                try: self._supervise_()
                except Exception as error: self._log_.warning(lambda error=error: f"{self._name_} Supervision: Failed · {error}")
                if self.stopped(self._interval_): break
        finally:
            for key in list(self._workers_): self._halt_(key)