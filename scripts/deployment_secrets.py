"""Generate operator-only deployment files without echoing secret values."""
from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import re
import stat
import sys


def _write_new_secret(output, value):
    path = Path(os.path.abspath(os.fspath(output)))
    for parent in reversed(path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise ValueError("Répertoire direct requis pour le secret")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())
    return path


def create_htpasswd(username, output, *, password_prompt=getpass.getpass):
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9_.@-]{1,64}", username):
        raise ValueError("Nom de connexion invalide")
    import bcrypt
    password = password_prompt("Mot de passe Web : ")
    confirmation = password_prompt("Confirmation : ")
    if not password or password != confirmation or not 12 <= len(password.encode()) <= 72:
        raise ValueError("Deux mots de passe identiques de 12 à 72 octets sont requis")
    value = username.encode() + b":" + bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=10)) + b"\n"
    return _write_new_secret(output, value)


def create_vault_key(output):
    from cryptography.fernet import Fernet
    return _write_new_secret(output, Fernet.generate_key() + b"\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="kind", required=True)
    auth = sub.add_parser("auth", help="Demander le mot de passe au terminal et créer une ligne htpasswd bcrypt")
    auth.add_argument("--username", required=True)
    auth.add_argument("--output", required=True, type=Path)
    vault = sub.add_parser("vault", help="Créer une clé maître Fernet dans un nouveau fichier privé")
    vault.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.kind == "auth":
            if not sys.stdin.isatty():
                raise ValueError("Un terminal interactif est requis ; aucun mot de passe par argument ou stdin")
            create_htpasswd(args.username, args.output)
        else:
            create_vault_key(args.output)
        print("Fichier privé créé à la destination demandée ; aucune valeur affichée.")
        return 0
    except (ValueError, OSError, ImportError) as error:
        print("Secret non créé : " + str(error), file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("Création interrompue.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
