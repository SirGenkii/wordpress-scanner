"""Private web application with a separately supervised persistent worker."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading

from .server import ReviewServer
from .storage import Store


def worker_command(db_path, adopt_key=None):
    command = [sys.executable, "-m", "wp_public_triage.management_worker", "--db", str(db_path), "--poll-seconds", "5"]
    if adopt_key:
        with Store(db_path, readonly=True) as store:
            row = store.one("SELECT value FROM metadata WHERE key=?", (adopt_key,))
        if row and json.loads(row["value"]).get("state") != "complete":
            command.extend(["--adopt-research", adopt_key])
    return command


def stop_owned_worker(process):
    """Cooperative interruption first; forced signals only to our own group."""
    if process.poll() is not None:
        return
    process.send_signal(signal.SIGINT)
    try:
        process.wait(timeout=12)
        return
    except subprocess.TimeoutExpired:
        pass
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if process.poll() is not None:
            return
        try:
            if os.getpgid(process.pid) == process.pid and process.pid != os.getpgrp():
                os.killpg(process.pid, sig)
            else:
                process.send_signal(sig)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=3)
            return
        except subprocess.TimeoutExpired:
            continue


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("WP_DB", "data/triage.sqlite3")))
    parser.add_argument("--host", default=os.environ.get("WP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("WP_PORT", "8766")))
    parser.add_argument("--with-worker", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("Port invalide")
    os.umask(0o077)
    from .production_auth import public_origin, auth_users
    origin = public_origin(os.environ.get("WP_PUBLIC_ORIGIN"))
    users = auth_users()
    if args.host not in {"127.0.0.1", "localhost", "::1"} and (not origin or not users):
        raise ValueError("Configurer l'origine HTTPS et les accès htpasswd avant l'écoute publique")
    if origin:
        from .provider_settings import _cipher
        _cipher()
    with Store(args.db):
        pass
    server = ReviewServer(args.db, args.port, host=args.host, public_url=origin)
    stopping = threading.Event()
    server.managed_worker = None
    enabled = args.with_worker and os.environ.get("WP_WORKER_ENABLED", "1") != "0"
    command = worker_command(args.db, os.environ.get("WP_ADOPT_RESEARCH_KEY")) if enabled else None

    def supervise():
        while not stopping.is_set():
            try:
                child = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True,
                                         env={**os.environ, "PYTHONUNBUFFERED": "1"})
                server.managed_worker = child
                while not stopping.wait(2) and child.poll() is None:
                    pass
                if stopping.is_set():
                    stop_owned_worker(child)
                if not stopping.is_set():
                    print("Worker arrêté ; reprise du service dans cinq secondes, file conservée", flush=True)
                    stopping.wait(5)
            except OSError:
                print("Démarrage du worker indisponible ; nouvel essai dans cinq secondes", flush=True)
                stopping.wait(5)

    worker = threading.Thread(target=supervise, daemon=True) if enabled else None
    if worker:
        worker.start()

    def shutdown(_signum, _frame):
        if not stopping.is_set():
            stopping.set()
            threading.Thread(target=server.shutdown, daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, shutdown)
    print("WP Public Triage prêt sur " + (server.public_origin or f"http://127.0.0.1:{server.port}") + "; worker " + ("actif" if enabled else "désactivé"), flush=True)
    try:
        server.serve_forever(poll_interval=0.3)
    finally:
        stopping.set()
        if worker:
            worker.join(timeout=22)
        server.server_close()
        server.finish_jobs()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
