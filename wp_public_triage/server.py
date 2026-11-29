"""Petit serveur de revue local, sans dépendance ni collecte sur simple lecture."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
from urllib.parse import parse_qs, urlsplit

from .cli import runner_lock
from .dashboard import snapshot, site_detail, sites_csv, collection_parent, revision
from .review import create_list, add_to_list, remove_from_list, add_note
from .storage import Store
from .business_review import review_business


ROOT = Path(__file__).resolve().parent.parent
MAX_JOB_LOG_BYTES = 64 * 1024
MAX_JOB_LOGS = 20
JOB_STOP_SECONDS = (8, 2, 2)


class ReviewServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, db_path, port=8765, *, process_factory=None):
        self.db_path = Path(db_path).resolve()
        self.process_factory = process_factory if process_factory is not None else subprocess.Popen
        self.csrf_token = secrets.token_urlsafe(32)
        self.job_guard = threading.Lock()
        self.process_guard = threading.Lock()
        self.stop_requested = threading.Event()
        self.job_thread = None
        self.job_process = None
        self.job = None
        super().__init__(("127.0.0.1", port), Handler)
        self.port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    @property
    def busy(self):
        thread, process = self.job_thread, self.job_process
        return ((thread is not None and thread.is_alive())
                or (process is not None and process.poll() is None))

    def start_refresh(self, batch_id, site_ids=None, *, inspect=False, render=False):
        from .refresh import create_refresh
        with self.job_guard:
            if self.busy:
                raise ValueError("Une actualisation est déjà en cours")
            with runner_lock(self.db_path), Store(self.db_path) as store:
                if site_ids is not None:
                    parent = collection_parent(store, batch_id, site_ids)
                    if render:
                        from .browsing import create_browser_check
                        batch_id = create_browser_check(store, parent, site_ids)
                    elif inspect:
                        from .front import create_front_check
                        batch_id = create_front_check(store, parent, site_ids)
                    else:
                        batch_id = create_refresh(store, parent, site_ids)
                elif store.batch(batch_id)["source"] not in {"refresh", "front_check", "browser", "path_check"}:
                    raise ValueError("Ce lot n'est pas une actualisation")
            self.stop_requested.clear()
            self.job = {"batch_id": batch_id, "message": "Actualisation démarrée", "error": None}
            self.job_thread = threading.Thread(target=self._refresh_worker, args=(batch_id,), daemon=True)
            self.job_thread.start()
            return batch_id

    def _open_job_log(self):
        directory = self.db_path.parent / "jobs"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / ("job-" + secrets.token_hex(12) + ".log")
        stream = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")
        try:
            logs = sorted((item for item in directory.iterdir()
                           if item != path and re.fullmatch(r"job-[0-9a-f]{24}\.log", item.name)
                           and item.is_file() and not item.is_symlink()),
                          key=lambda item: item.stat().st_mtime_ns, reverse=True)
            for old in logs[MAX_JOB_LOGS - 1:]:
                old.unlink()
        except BaseException:
            stream.close()
            raise
        return stream

    def _stop_job_process(self, process):
        """Stop only the CLI we started in its own session, and reap it.

        SIGINT lets the CLI's collector/browser finally blocks clean their own
        subprocesses and leave tasks resumable. Forced fallback concerns only
        this CLI's group; it never targets the server or an unrelated service.
        """
        with self.process_guard:
            if process.poll() is not None:
                return
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=JOB_STOP_SECONDS[0])
                return
            except subprocess.TimeoutExpired:
                pass
            for sig, seconds in zip((signal.SIGTERM, signal.SIGKILL), JOB_STOP_SECONDS[1:]):
                if process.poll() is not None:
                    return
                try:
                    # start_new_session=True establishes this exact ownership.
                    if os.getpgid(process.pid) == process.pid and process.pid != os.getpgrp():
                        os.killpg(process.pid, sig)
                    else:
                        process.send_signal(sig)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=seconds)
                    return
                except subprocess.TimeoutExpired:
                    continue
            raise TimeoutError("Le processus CLI ne s'est pas arrêté dans le délai prévu")

    def _refresh_worker(self, batch_id):
        """Supervise an exec'ed CLI; no collector runs in a server thread."""
        process = None
        try:
            # Creation/validation released the runner lock and SQLite connection
            # before this exec. The CLI reacquires that same existing lock.
            command = [sys.executable, "-m", "wp_public_triage", "--db", str(self.db_path), "resume", batch_id]
            with self._open_job_log() as log:
                process = self.process_factory(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                               env={**os.environ, "PYTHONUNBUFFERED": "1"},
                                               start_new_session=True, bufsize=0)
                with self.job_guard:
                    self.job_process = process
                self.job["message"] = "Contrôle CLI en cours ; progression conservée dans le lot"
                if self.stop_requested.is_set():
                    self._stop_job_process(process)
                written = 0
                while True:
                    chunk = process.stdout.read(4096)
                    if not chunk:
                        break
                    if written < MAX_JOB_LOG_BYTES:
                        saved = chunk[:MAX_JOB_LOG_BYTES - written]
                        log.write(saved)
                        log.flush()
                        written += len(saved)
                returncode = process.wait()
            with Store(self.db_path, readonly=True) as store:
                state = store.batch(batch_id)["state"]
            self.job.update(returncode=returncode, state=state)
            if self.stop_requested.is_set() or returncode == 130:
                self.job["message"] = "Contrôle interrompu ; reprendre le même lot"
            elif returncode == 0:
                self.job["message"] = "Contrôle terminé" if state == "complete" else "CLI terminé ; état du lot : " + state
            elif state in {"limited", "paused", "interrupted"}:
                self.job["message"] = "Contrôle " + state + " ; reprendre le même lot si nécessaire"
            else:
                self.job["error"] = "Échec du processus CLI (code %s) ; consulter le lot avant reprise" % returncode
        except (ValueError, OSError, sqlite3.Error) as error:
            self.job["error"] = str(error)[:250]
        except Exception as error:
            self.job["error"] = "Échec de l'actualisation (%s) ; consulter le lot avant reprise" % type(error).__name__
        finally:
            if process is not None:
                try:
                    if process.poll() is None:
                        self._stop_job_process(process)
                except (OSError, TimeoutError) as error:
                    self.job["error"] = str(error)[:250]
                finally:
                    process.stdout.close()
                    with self.job_guard:
                        if self.job_process is process and process.poll() is not None:
                            self.job_process = None

    def finish_jobs(self):
        self.stop_requested.set()
        with self.job_guard:
            process = self.job_process
        if process is not None:
            try:
                self._stop_job_process(process)
            except (OSError, TimeoutError) as error:
                self.job["error"] = str(error)[:250]
        if self.job_thread:
            # A stop requested during Popen is handled by the worker as soon as
            # its child exists. No server thread ever waits a whole page budget.
            self.job_thread.join(timeout=sum(JOB_STOP_SECONDS) + 2)


class Handler(BaseHTTPRequestHandler):
    server_version = "WP-Public-Triage"

    def log_message(self, *_):
        pass

    def _send(self, status, body, content_type="application/json; charset=utf-8", attachment=None,
              content_security_policy=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", content_security_policy or "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        self.wfile.write(body)

    def _local_request(self):
        host = self.headers.get("Host", "")
        if host not in self.server.hosts:
            self._send(403, {"error": "Accès local uniquement"})
            return False
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + host:
            self._send(403, {"error": "Origine non autorisée"})
            return False
        return True

    def do_GET(self):
        if not self._local_request():
            return
        parsed = urlsplit(self.path)
        params = parse_qs(parsed.query)
        batch_id = params.get("batch", [None])[0]
        try:
            static = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"), "/app.js": ("app.js", "text/javascript")}
            if parsed.path in static:
                name, mime = static[parsed.path]
                return self._send(200, Path(__file__).with_name("web").joinpath(name).read_bytes(), mime + "; charset=utf-8")
            if parsed.path in {"/reports/anomalies", "/reports/repairs"}:
                base = self.server.db_path.parent
                folder = "repairs" if parsed.path == "/reports/repairs" else "anomalies"
                report = base / "exports" / folder / "index.html"
                if (not report.is_file() or report.is_symlink()
                        or any(parent.is_symlink() for parent in (report.parent, report.parent.parent))):
                    return self._send(404, {"error": "Le premier rapport n'a pas encore été publié"})
                return self._send(200, report.read_bytes(), "text/html; charset=utf-8",
                                  content_security_policy="default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            with Store(self.server.db_path, readonly=True) as store:
                if parsed.path == "/api/revision":
                    return self._send(200, {"revision": revision(store), "busy": self.server.busy})
                if parsed.path == "/api/state":
                    state = snapshot(store, batch_id)
                    state.update(csrf_token=self.server.csrf_token, busy=self.server.busy, job=self.server.job)
                    return self._send(200, state)
                if parsed.path == "/api/site":
                    site_id = int(params.get("id", ["0"])[0])
                    if not 1 <= site_id <= 2 ** 63 - 1:
                        raise ValueError("Site invalide")
                    return self._send(200, site_detail(store, batch_id, site_id))
                if parsed.path == "/api/sites.csv":
                    return self._send(200, sites_csv(snapshot(store, batch_id)), "text/csv; charset=utf-8", "sites.csv")
                if parsed.path == "/api/browser/screenshot":
                    from .browsing import screenshot_path
                    path = screenshot_path(store, int(params.get("id", ["0"])[0]))
                    return self._send(200, path.read_bytes(), "image/png")
            self._send(404, {"error": "Page inconnue"})
        except (ValueError, KeyError):
            self._send(400, {"error": "Lot ou site invalide"})
        except (OSError, sqlite3.Error):
            self._send(500, {"error": "Lecture locale impossible"})

    def do_POST(self):
        if not self._local_request():
            return
        if not secrets.compare_digest(self.headers.get("X-CSRF-Token", "").encode("utf-8"), self.server.csrf_token.encode("utf-8")):
            return self._send(403, {"error": "Jeton de session manquant ou invalide"})
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json" or self.headers.get("Transfer-Encoding"):
            return self._send(415, {"error": "Corps JSON requis"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384:
                return self._send(413, {"error": "Requête trop volumineuse ou vide"})
            self.connection.settimeout(5)
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Objet JSON requis")
            path = urlsplit(self.path).path
            if path in {"/api/refresh", "/api/inspect", "/api/render", "/api/refresh/resume"}:
                batch_id = data["batch_id"]
                if not isinstance(batch_id, str):
                    raise ValueError("Lot invalide")
                if path != "/api/refresh/resume" and not isinstance(data.get("site_ids"), list):
                    raise ValueError("Sélection de sites requise")
                if path == "/api/render":
                    result = self.server.start_refresh(batch_id, data["site_ids"], render=True)
                elif path == "/api/inspect":
                    result = self.server.start_refresh(batch_id, data["site_ids"], inspect=True)
                else:
                    result = self.server.start_refresh(batch_id, data["site_ids"] if path == "/api/refresh" else None)
                return self._send(202, {"ok": True, "batch_id": result})
            with Store(self.server.db_path) as store:
                if path == "/api/lists":
                    result = create_list(store, data["name"])
                elif path == "/api/membership":
                    action = data["action"]
                    if action not in {"add", "remove"}:
                        raise ValueError("Action de liste inconnue")
                    result = (add_to_list if action == "add" else remove_from_list)(store, data["list_id"], data["site_id"])
                elif path == "/api/notes":
                    result = add_note(store, data["site_id"], data["body"])
                elif path == "/api/reviews":
                    relation_id = data["relation_id"]
                    if type(relation_id) is not int or not 1 <= relation_id <= 2 ** 63 - 1 or not store.one("SELECT id FROM relations WHERE id=?", (relation_id,)):
                        raise ValueError("Relation inconnue")
                    decision, reason = data["decision"], data["reason"]
                    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 4000:
                        raise ValueError("Motif requis, limité à 4000 caractères")
                    store.review(relation_id, decision, reason)
                    result = {"relation_id": relation_id}
                elif path == "/api/business-reviews":
                    result = review_business(store, data["target_id"], data["decision"], data["reason"])
                else:
                    return self._send(404, {"error": "Action inconnue"})
            self._send(200, {"ok": True, "result": result})
        except (ValueError, KeyError, TypeError) as error:
            self._send(400, {"error": str(error)[:250] if not isinstance(error, KeyError) else "Champ obligatoire manquant"})
        except (sqlite3.Error, OSError):
            self._send(500, {"error": "Écriture locale impossible"})


def serve(db_path, port=8765):
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("Port local invalide")
    with Store(db_path):
        pass
    server = ReviewServer(db_path, port)
    print(f"Tableau local : http://127.0.0.1:{server.port}", flush=True)
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.finish_jobs()
