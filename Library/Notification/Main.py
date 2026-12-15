"""The Notification CLI: `python -m Library.Notification.Main --database <name> <list|add|remove|enable|disable|test>` manages recipients."""
import sys
import uuid
from pathlib import Path
from argparse import ArgumentParser, Namespace

# Run as a file, the project root must be importable before the package imports below
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from Library.Database import PostgresDatabaseAPI
from Library.Logging import LoggingAPI, VerboseLevel
from Library.Notification.Message import Severity, RecipientAPI
from Library.Notification.Notification import NotificationAPI
from Library.Utility.Command import CommandAPI

class NotificationCommandAPI(CommandAPI):
    """The Notification module CLI: lists, adds, removes, enables and disables recipients, and queues a test message."""

    def __init__(self) -> None:
        """Names the CLI."""
        super().__init__(name="Notification")

    def arguments(self, parser: ArgumentParser) -> None:
        """Declares the database and one subcommand per action."""
        parser.add_argument("--database", required=True)
        action = parser.add_subparsers(dest="action", required=True)
        action.add_parser("list")
        add = action.add_parser("add")
        add.add_argument("--name", required=True)
        add.add_argument("--audience", required=True, help="The group the recipient belongs to · any name, such as Operations")
        add.add_argument("--email", default=None)
        add.add_argument("--chat", default=None, help="A Telegram chat id, a group's starting with -")
        add.add_argument("--email-from", default=None, choices=Severity.names(), help="The lowest severity sent by e-mail · none sends no e-mail")
        for name in ("remove", "enable", "disable"):
            each = action.add_parser(name)
            each.add_argument("--name", required=True)
            each.add_argument("--audience", default=None)
        test = action.add_parser("test")
        test.add_argument("--audience", required=True)
        test.add_argument("--severity", default=Severity.Info.name, choices=Severity.names())
        test.add_argument("--text", default="Test message")

    @staticmethod
    def _condition_(args: Namespace) -> tuple:
        """Returns the condition and parameters selecting recipients by name, and by audience when one is given."""
        if args.audience: return '"Name" = :name: AND "Audience" = :audience:', {"name": args.name, "audience": args.audience}
        return '"Name" = :name:', {"name": args.name}

    def run(self, args: Namespace) -> int:
        """
        Migrates the schema, then runs the action.

        Raises:
            ValueError: A recipient was added with neither an e-mail address nor a chat.
        """
        with PostgresDatabaseAPI(database=args.database) as db:
            NotificationAPI.migrate(db)
            match args.action:
                case "list":
                    rows = db.records(schema=RecipientAPI.Schema, table=RecipientAPI.Table, order='"Audience" ASC, "Name" ASC')
                    self.table([{"Name": row["Name"], "Audience": row["Audience"], "E-mail": row["Email"], "Chat": row["Chat"], "E-mail From": row["EmailFrom"], "Enabled": row["Enabled"]} for row in rows])
                case "add":
                    if not args.email and not args.chat: raise ValueError("Recipient Add: Refused · Give an --email, a --chat or both")
                    RecipientAPI(UID=uuid.uuid4().hex, Name=args.name, Audience=args.audience, Email=args.email, Chat=args.chat, EmailFrom=Severity[args.email_from] if args.email_from else None, Enabled=True, db=db).save(by="Notification")
                    print(f"Recipient '{args.name}' added to {args.audience}")
                case "remove":
                    condition, parameters = self._condition_(args)
                    db.remove(schema=RecipientAPI.Schema, table=RecipientAPI.Table, condition=condition, parameters=parameters)
                    print(f"Recipient '{args.name}' removed")
                case "enable" | "disable":
                    condition, parameters = self._condition_(args)
                    db.update(schema=RecipientAPI.Schema, table=RecipientAPI.Table, data={"Enabled": args.action == "enable"}, condition=condition, parameters=parameters)
                    print(f"Recipient '{args.name}' {args.action}d")
                case "test":
                    uid = NotificationAPI(database=args.database).notify(args.audience, args.severity, args.text)
                    print(f"Message queued · {uid} · the Notification service sends it within 15 seconds")
        return 0

if __name__ == "__main__":
    # Only warnings reach the sinks, so the printed table or confirmation stays readable
    log = LoggingAPI()
    log.console.set_level(VerboseLevel.Warning)
    log.file.set_level(VerboseLevel.Warning)
    with log: raise SystemExit(NotificationCommandAPI().main())