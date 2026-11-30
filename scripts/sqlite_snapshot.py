"""Create a new coherent SQLite backup without modifying the source database.

Run explicitly for private deployment backups, never as an agent export route.
The source remains in normal read-only WAL mode, not SQLite immutable mode.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import time


def _absolute(path):
    return Path(os.path.abspath(os.fspath(path)))


def _regular_path(path, *, must_exist):
    for parent in reversed(path.parents):
        info = parent.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise ValueError("Un parent du chemin n'est pas un répertoire direct")
    try:
        info = path.lstat()
    except FileNotFoundError:
        if must_exist:
            raise ValueError("Base source introuvable") from None
        return
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ValueError("Fichier SQLite direct requis, sans lien symbolique")
    if not must_exist:
        raise ValueError("La destination doit être un nouveau fichier")


def _same_identity(path, identity):
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == identity
    except FileNotFoundError:
        return False


def create_snapshot(source, output, *, timeout_seconds=3600, pages=256, on_progress=None):
    """Back up committed state, quick-check it and write a private manifest.

    Output and its manifest must be new files in an existing directory. Refuse
    aliases, source sidecars and symbolic links. A failure removes only files
    that this invocation created and still owns by inode.
    """
    if (type(timeout_seconds) not in {int, float} or not 0 < timeout_seconds <= 86400
            or type(pages) is not int or not 1 <= pages <= 8192):
        raise ValueError("Durée ou taille de copie invalide")
    source, output = _absolute(source), _absolute(output)
    if (source == output or str(output) in {str(source) + suffix for suffix in ("-wal", "-shm", "-journal", ".lock")}
            or output.name.endswith(("-wal", "-shm", "-journal", ".lock"))
            or output.suffix.lower() not in {".sqlite3", ".sqlite", ".db"}):
        raise ValueError("Destination distincte requise, hors base source et fichiers annexes")
    _regular_path(source, must_exist=True)
    _regular_path(output, must_exist=False)
    for suffix in ("-wal", "-shm", "-journal"):
        source_sidecar = Path(str(source) + suffix)
        if os.path.lexists(source_sidecar):
            _regular_path(source_sidecar, must_exist=True)
        if os.path.lexists(Path(str(output) + suffix)):
            raise ValueError("Un fichier annexe de la destination existe déjà")
    manifest_path = output.with_name(output.name + ".manifest.json")
    _regular_path(manifest_path, must_exist=False)
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    descriptor = None
    manifest_fd = None
    source_db = destination_db = None
    created = []
    started = time.monotonic()

    def check_deadline():
        if time.monotonic() - started > timeout_seconds:
            raise TimeoutError("Délai du snapshot atteint")

    def progress(status, remaining, total):
        check_deadline()
        if on_progress:
            on_progress(status, remaining, total)

    try:
        source_info = os.fstat(source_fd)
        if not stat.S_ISREG(source_info.st_mode):
            raise ValueError("Base source régulière requise")
        source_identity = (source_info.st_dev, source_info.st_ino)
        source_db = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)
        source_db.execute("PRAGMA query_only=ON")
        if not _same_identity(source, source_identity):
            raise ValueError("L'identité de la base source a changé")
        descriptor = os.open(output, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        output_info = os.fstat(descriptor)
        output_identity = (output_info.st_dev, output_info.st_ino)
        created.append((output, output_identity))
        destination_db = sqlite3.connect(output.as_uri() + "?mode=rw", uri=True, timeout=5)
        if not _same_identity(output, output_identity):
            raise ValueError("L'identité de la destination a changé")
        source_db.backup(destination_db, pages=pages, progress=progress, sleep=0.05)
        check_deadline()
        destination_db.set_progress_handler(lambda: int(time.monotonic() - started > timeout_seconds), 10000)
        destination_db.execute("PRAGMA journal_mode=DELETE")
        integrity = destination_db.execute("PRAGMA quick_check").fetchall()
        if integrity != [("ok",)]:
            raise ValueError("La vérification SQLite du snapshot a échoué")
        destination_db.close()
        destination_db = None
        source_db.close()
        source_db = None
        os.fsync(descriptor)
        os.lseek(descriptor, 0, os.SEEK_SET)
        digest = hashlib.sha256()
        while chunk := os.read(descriptor, 1024 * 1024):
            check_deadline()
            digest.update(chunk)
        if not _same_identity(output, output_identity):
            raise ValueError("La destination a été remplacée pendant la copie")
        manifest = {"version": "sqlite-snapshot-1", "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "source_name": source.name, "snapshot_name": output.name,
                    "bytes": os.fstat(descriptor).st_size, "sha256": digest.hexdigest(),
                    "sqlite_version": sqlite3.sqlite_version, "quick_check": "ok",
                    "method": "SQLite online backup, source mode=ro, committed state including WAL",
                    "private_backup": True, "agent_export": False}
        manifest_fd = os.open(manifest_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        manifest_info = os.fstat(manifest_fd)
        created.append((manifest_path, (manifest_info.st_dev, manifest_info.st_ino)))
        raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
        with os.fdopen(manifest_fd, "wb", closefd=False) as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(manifest_fd)
        return manifest
    except BaseException:
        if destination_db is not None:
            destination_db.close()
            destination_db = None
        for path, identity in reversed(created):
            if _same_identity(path, identity):
                path.unlink()
        raise
    finally:
        if source_db is not None:
            source_db.close()
        if destination_db is not None:
            destination_db.close()
        for descriptor_to_close in (manifest_fd, descriptor, source_fd):
            if descriptor_to_close is not None:
                os.close(descriptor_to_close)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=3600)
    args = parser.parse_args(argv)
    try:
        manifest = create_snapshot(args.source, args.output, timeout_seconds=args.timeout)
        print(json.dumps(manifest, ensure_ascii=False))
        return 0
    except (ValueError, OSError, sqlite3.Error, TimeoutError) as error:
        print("Snapshot non créé : " + str(error), file=__import__("sys").stderr)
        return 2
    except KeyboardInterrupt:
        print("Snapshot interrompu ; destination partielle retirée.", file=__import__("sys").stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
