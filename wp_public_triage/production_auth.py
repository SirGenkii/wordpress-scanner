"""Explicit public origin and htpasswd-compatible application gate."""
import base64
import binascii
import os
import re
from urllib.parse import urlsplit


def public_origin(value):
    if not value:
        return None
    parsed = urlsplit(value)
    _ = parsed.port  # Reject invalid authorities before binding a public socket.
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
            or any(char.isspace() for char in value)):
        raise ValueError("L'origine publique doit être une URL HTTPS sans chemin ni identifiants")
    return "https://" + parsed.netloc.lower()


def auth_users(value=None):
    value = os.environ.get("WP_BASIC_AUTH_USERS", "") if value is None else value
    users = {}
    for line in value.replace(",", "\n").splitlines():
        if not line.strip():
            continue
        name, separator, password_hash = line.strip().partition(":")
        if (not separator or not re.fullmatch(r"[A-Za-z0-9_.@-]{1,64}", name)
                or not re.fullmatch(r"\$2[aby]\$(?:0[4-9]|1[0-4])\$[./A-Za-z0-9]{53}", password_hash)
                or name in users or len(users) >= 20):
            raise ValueError("Configuration htpasswd invalide ; un hash bcrypt est requis")
        users[name] = password_hash.encode("ascii")
    return users


def authenticated(header, users):
    if not users:
        return True
    try:
        import bcrypt
        scheme, encoded = header.split(" ", 1)
        if scheme.lower() != "basic" or len(encoded) > 2048:
            return False
        name, separator, password = base64.b64decode(encoded, validate=True).decode("utf-8").partition(":")
        if not separator or name not in users or len(password.encode()) > 72:
            return False
        return bcrypt.checkpw(password.encode(), users[name])
    except (AttributeError, ImportError, ValueError, UnicodeError, binascii.Error):
        return False
