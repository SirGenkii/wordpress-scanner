"""Small read-only briefs and finite waits for agents following a collector.

Waiting is ordinary Python work: no model call, provider request, collection or
human review is started here. A cursor acknowledges seen output, not analysis.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time

from .exporting import atomic_write
from .storage import Store


CURSOR_VERSION = "agent-watch-cursor-1"
MAX_CURSOR_BYTES = 8192
MAX_CURSOR_CHARS = 4096


def _binding(db_path):
    path = Path(db_path).resolve(strict=True)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("La base doit être un fichier SQLite existant")
    return {"path": str(path), "device": info.st_dev, "inode": info.st_ino}


def _cursor_path(path, binding):
    path = Path(path).absolute()
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("Un fichier de curseur ne peut pas traverser un lien symbolique")
    forbidden = {binding["path"] + suffix for suffix in ("", "-wal", "-shm", "-journal", ".lock")}
    if str(path.resolve()) in forbidden:
        raise ValueError("Le curseur doit être distinct de la base et de ses fichiers de travail")
    if path.exists():
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Le curseur doit être un fichier JSON ordinaire")
        if (info.st_dev, info.st_ino) == (binding["device"], binding["inode"]):
            raise ValueError("Le curseur ne peut pas désigner la base")
    return path


def load_cursor(path, binding):
    """Validate a small, corpus-bound cursor without following symlinks."""
    path = _cursor_path(path, binding)
    if not path.exists():
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_CURSOR_BYTES:
            raise ValueError("Fichier de curseur invalide ou trop volumineux")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(MAX_CURSOR_BYTES + 1)
        if len(raw) > MAX_CURSOR_BYTES:
            raise ValueError("Fichier de curseur trop volumineux")
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise ValueError("Le curseur doit contenir un objet JSON valide") from None
        if (not isinstance(payload, dict) or set(payload) != {"version", "database", "cursor"}
                or payload["version"] != CURSOR_VERSION or payload["database"] != binding):
            raise ValueError("Ce curseur appartient à une autre base ou à un format incompatible")
        cursor = payload["cursor"]
        if not isinstance(cursor, str) or not 1 <= len(cursor) <= MAX_CURSOR_CHARS:
            raise ValueError("Valeur de curseur invalide")
        return cursor
    finally:
        os.close(descriptor)


def save_cursor(path, binding, cursor):
    if not isinstance(cursor, str) or not 1 <= len(cursor) <= MAX_CURSOR_CHARS:
        raise ValueError("Valeur de curseur invalide")
    path = _cursor_path(path, binding)
    payload = {"version": CURSOR_VERSION, "database": binding, "cursor": cursor}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    if len(encoded.encode()) > MAX_CURSOR_BYTES:
        raise ValueError("Fichier de curseur trop volumineux")
    atomic_write(path, encoded)


def _validate_brief(packet):
    if (not isinstance(packet, dict) or not isinstance(packet.get("cursor"), str)
            or not 1 <= len(packet["cursor"]) <= MAX_CURSOR_CHARS
            or not isinstance(packet.get("state"), str)):
        raise ValueError("Résumé de suivi invalide")
    return packet


def wait_for_update(reader, *, cursor=None, timeout=300, interval=30,
                    clock=time.monotonic, sleep=time.sleep):
    """Wait for one useful packet; routine counter changes stay out of stdout."""
    if not 0 < timeout <= 3600 or not 5 <= interval <= 60:
        raise ValueError("Attente de 1 à 3600 secondes, intervalle de 5 à 60 secondes")
    deadline = clock() + timeout
    previous_state = None
    while True:
        packet = _validate_brief(reader(cursor))
        cursor = packet["cursor"]
        if packet.get("actionable") or packet.get("recommendation") == "analyze":
            return {**packet, "watch_reason": "new_signals"}
        if packet.get("terminal") or packet.get("recommendation") in {"done", "inspect_stop"}:
            return {**packet, "watch_reason": "collector_state"}
        if previous_state is not None and packet["state"] != previous_state:
            return {**packet, "watch_reason": "status_changed"}
        previous_state = packet["state"]
        remaining = deadline - clock()
        if remaining <= 0:
            return {**packet, "watch_reason": "timeout", "wait_timed_out": True}
        sleep(min(interval, remaining))


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--db", type=Path, default=Path("data/triage.sqlite3"))
    mode = result.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Un résumé compact immédiat (défaut)")
    mode.add_argument("--watch", "--until-actionable", action="store_true",
                      help="Attendre puis rendre un seul résultat utile ou une expiration")
    mode.add_argument("--details", type=int, metavar="OBS_ID", help="Preuves bornées d’une observation, sans HTML brut")
    mode.add_argument("--queue", action="store_true", help="Page bornée des dossiers courants à examiner, sans déplacer le curseur")
    result.add_argument("--cursor-file", type=Path, help="Petit état local propre à cet agent ; ne décide aucune revue")
    result.add_argument("--limit", type=int, default=5, help="De 1 à 10 nouveaux signaux par résumé")
    result.add_argument("--offset", type=int, default=0, help="Position dans les dossiers courants, avec --queue seulement")
    result.add_argument("--timeout", type=float, default=300, help="Durée maximale de veille : 1 à 3600 secondes")
    result.add_argument("--interval", type=float, default=30, help="Intervalle de lecture : 5 à 60 secondes")
    return result


def main(argv=None, *, stdout=None, stderr=None):
    args_parser = parser()
    args = args_parser.parse_args(argv)
    stdout, stderr = stdout or sys.stdout, stderr or sys.stderr
    if not 1 <= args.limit <= 10 or not 0 < args.timeout <= 3600 or not 5 <= args.interval <= 60:
        args_parser.error("Limite de 1 à 10, durée positive jusqu’à 3600 s et intervalle de 5 à 60 s requis")
    if args.details is not None and not 1 <= args.details <= 2 ** 63 - 1:
        args_parser.error("Identifiant d’observation invalide")
    if not 0 <= args.offset <= 100000 or (args.offset and not args.queue):
        args_parser.error("Position de 0 à 100000 réservée à --queue")
    try:
        from .monitoring import agent_brief, observation_detail
        binding = _binding(args.db)
        cursor = load_cursor(args.cursor_file, binding) if args.cursor_file and args.details is None and not args.queue else None
        with Store(binding["path"], readonly=True) as store:
            if args.queue:
                from .monitoring import review_queue
                packet = review_queue(store, limit=args.limit, offset=args.offset)
            elif args.details is not None:
                packet = observation_detail(store, args.details)
            else:
                reader = lambda current: agent_brief(store, cursor=current, limit=args.limit)
                packet = (wait_for_update(reader, cursor=cursor, timeout=args.timeout, interval=args.interval)
                          if args.watch else _validate_brief(reader(cursor)))
            assert store.db.total_changes == 0, "Le suivi doit rester en lecture seule"
        # Printing precedes persistence: a crash can repeat a brief, never silently
        # acknowledge an actionable packet that was not emitted.
        stdout.write(json.dumps(packet, ensure_ascii=False, separators=(",", ":")) + "\n")
        stdout.flush()
        if args.cursor_file and args.details is None and not args.queue:
            save_cursor(args.cursor_file, binding, packet["cursor"])
        return 0
    except (ValueError, OSError, sqlite3.Error) as error:
        stderr.write(json.dumps({"error": str(error)[:240], "network_calls": 0},
                                ensure_ascii=False, separators=(",", ":")) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
