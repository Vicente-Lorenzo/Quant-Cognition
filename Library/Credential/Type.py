"""Credential kinds and the identifier and secret fields each kind carries."""
from Library.Utility.Enumeration import EnumerationAPI

class CredentialType(EnumerationAPI):
    """Kind of a stored credential."""

    Password = 0
    Token = 1
    API = 2
    OAuth2 = 3
    Certificate = 4

class LayoutAPI:
    """Field layout (identifier names and secret names) of each credential kind."""

    @staticmethod
    def layout(kind) -> tuple:
        """Return the identifier names and the secret names of a kind.

        Args:
            kind: A CredentialType or anything it parses from.

        Returns:
            A pair of tuples (identifier names, secret names); an unknown kind gets the Password layout.
        """
        match CredentialType.parse(kind):
            case CredentialType.Password: return ("Identifier",), ("Secret",)
            case CredentialType.Token: return ("Identifier",), ("Secret",)
            case CredentialType.API: return ("Identifier",), ("Secret", "Passphrase")
            case CredentialType.OAuth2: return ("Identifier", "Account"), ("Secret", "AccessToken", "RefreshToken")
            case CredentialType.Certificate: return ("Identifier",), ("Secret", "Passphrase")
            case _: return ("Identifier",), ("Secret",)

    @classmethod
    def identifiers(cls, kind) -> tuple:
        """Return the identifier names of a kind."""
        return cls.layout(kind)[0]

    @classmethod
    def secrets(cls, kind) -> tuple:
        """Return the secret names of a kind."""
        return cls.layout(kind)[1]

    @classmethod
    def identifier(cls, kind) -> str:
        """Return the primary (first) identifier name of a kind."""
        return cls.identifiers(kind)[0]

    @classmethod
    def secret(cls, kind) -> str:
        """Return the primary (first) secret name of a kind."""
        return cls.secrets(kind)[0]

    @classmethod
    def template(cls, kind, secret: bool = False) -> dict:
        """Return an empty value for every identifier name of a kind, or for every secret name when secret is True."""
        return {name: "" for name in (cls.secrets(kind) if secret else cls.identifiers(kind))}