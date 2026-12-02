"""Encrypted provider credentials and additional operator limits.

Only credential status is public. The encryption key is supplied by the runtime,
separately from the corpus and downloadable analysis archives.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import secrets
import stat
import uuid

from .dataforseo import Credentials, ProviderError, load_credentials
from .paths import MAX_PAGES_PER_SITE
from .storage import BudgetExceeded, dumps, microusd, now, usd

PROVIDERS = {
    "dataforseo": {"id": "dataforseo", "label": "DataForSEO", "connector_supported": True},
    "firecrawl": {"id": "firecrawl", "label": "Firecrawl", "connector_supported": True},
    "scrapfly": {"id": "scrapfly", "label": "Scrapfly", "connector_supported": False},
    "scrapingbee": {"id": "scrapingbee", "label": "ScrapingBee", "connector_supported": False},
}
DEFAULT_LIMITS = {"daily_api_usd": None, "daily_api_calls": None,
                  "max_gets_per_campaign": 300, "max_seconds_per_campaign": 600,
                  "max_pages_per_site": MAX_PAGES_PER_SITE, "max_api_calls_per_campaign": 1000,
                  "public_http_concurrency": 1, "paused": False}
_INTEGER_LIMITS = {"daily_api_calls": 100000, "max_gets_per_campaign": 300,
                   "max_seconds_per_campaign": 600, "max_pages_per_site": MAX_PAGES_PER_SITE,
                   "max_api_calls_per_campaign": 1000, "public_http_concurrency": 4}
MAX_VAULT_BYTES = 65536


class VaultError(ValueError):
    """Safe error: never contains a value submitted in a credentials form."""


class OperatorLimitDeferred(Exception):
    """A daily limit postpones work; it never consumes a child's hard quota."""
    def __init__(self, message):
        super().__init__(message)
        clock = datetime.now(timezone.utc)
        tomorrow = (clock + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        self.not_before = tomorrow.isoformat(timespec="seconds")
        self.retry_after_seconds = max(1, int((tomorrow - clock).total_seconds()) + 1)


def _cipher():
    try:
        from cryptography.fernet import Fernet
        key = os.environ.get("WP_VAULT_KEY", "")
        if not key and os.environ.get("WP_VAULT_KEY_FILE"):
            fd = os.open(os.environ["WP_VAULT_KEY_FILE"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise VaultError("Fichier de clé maître invalide")
                key = stream.read(1025).strip()
        if not key:
            raise VaultError("Configurer la clé maître du coffre dans Coolify avant d'enregistrer des accès")
        return Fernet(key.encode() if isinstance(key, str) else key)
    except VaultError:
        raise
    except (ImportError, OSError, ValueError, TypeError):
        raise VaultError("Clé maître du coffre absente, invalide ou inaccessible") from None


def _private_directory(db_path, *, create=False):
    path = Path(db_path).resolve().parent / "private"
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError:
        raise VaultError("Répertoire du coffre invalide") from None
    if create:
        os.fchmod(fd, 0o700)
    return fd


def _read_vault(db_path, cipher):
    directory = _private_directory(db_path)
    if directory is None:
        return {}
    try:
        try:
            fd = os.open("providers.enc", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return {}
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_VAULT_BYTES:
                raise VaultError("Coffre invalide")
            encrypted = stream.read(MAX_VAULT_BYTES + 1)
        value = json.loads(cipher.decrypt(encrypted))
        if not isinstance(value, dict) or set(value) - set(PROVIDERS):
            raise VaultError("Structure du coffre invalide")
        if any(not isinstance(entry, dict) for entry in value.values()):
            raise VaultError("Structure du coffre invalide")
        return value
    except VaultError:
        raise
    except Exception:
        raise VaultError("Coffre illisible : vérifier la clé maître et la sauvegarde") from None
    finally:
        os.close(directory)


@contextmanager
def _vault_write_lock(db_path):
    directory = _private_directory(db_path, create=True)
    fd = None
    try:
        fd = os.open("providers.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise VaultError("Verrou du coffre invalide")
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield directory
    except OSError:
        raise VaultError("Écriture du coffre impossible") from None
    finally:
        if fd is not None:
            os.close(fd)
        os.close(directory)


def _credential(value, *, login=False):
    if (not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > 4096
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise VaultError("Identifiants incomplets ou format invalide")
    return value.strip() if login else value


def save_provider(db_path, payload):
    if not isinstance(payload, dict) or payload.get("provider") not in PROVIDERS:
        raise VaultError("Fournisseur non reconnu")
    provider = payload["provider"]
    action = payload.get("action", "save")
    if action not in {"save", "disable"}:
        raise VaultError("Action de coffre invalide")
    allowed = {"provider", "action"} | ({"login", "password"} if provider == "dataforseo" else {"api_key"})
    if set(payload) - allowed:
        raise VaultError("Champ de coffre non reconnu")
    entry = {"enabled": action == "save", "updated_at": now()}
    if action == "save":
        if provider == "dataforseo":
            entry.update(login=_credential(payload.get("login"), login=True), password=_credential(payload.get("password")))
        else:
            entry["api_key"] = _credential(payload.get("api_key"))
    cipher = _cipher()
    with _vault_write_lock(db_path) as directory:
        values = _read_vault(db_path, cipher)
        values[provider] = entry
        encrypted = cipher.encrypt(dumps(values).encode())
        temporary = ".providers-" + secrets.token_hex(12)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encrypted)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, "providers.enc", src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass
    return provider_status(db_path)


def provider_status(db_path):
    ready, error, values = True, None, {}
    try:
        values = _read_vault(db_path, _cipher())
    except VaultError as problem:
        ready, error = False, str(problem)
    configured = []
    vault_file = Path(db_path).resolve().parent / "private" / "providers.enc"
    unreadable_existing_vault = not ready and (vault_file.exists() or vault_file.is_symlink())
    for provider, definition in PROVIDERS.items():
        entry = values.get(provider)
        source, present = "none", False
        if entry is not None:
            source = "vault" if entry.get("enabled") else "disabled"
            present = bool(entry.get("enabled"))
        elif provider == "dataforseo":
            try:
                load_credentials(Path(os.environ.get("WP_LEGACY_CREDENTIALS_FILE", ".env.local")))
                source, present = "environment", True
            except (ProviderError, ValueError, OSError):
                pass
        configured.append({**definition, "configured": present, "source": source,
                           "credentials_available": present and definition["connector_supported"] and not unreadable_existing_vault,
                           "updated_at": entry.get("updated_at") if entry else None})
    return {"vault_ready": ready, "error": error, "configured": configured,
            "supported": list(PROVIDERS.values()),
            "notice": "Les accès sont remplacés ou désactivés pour les prochains lancements ; aucune valeur secrète n'est renvoyée."}


def provider_credentials(db_path):
    # An unreadable existing vault must never silently reactivate legacy keys.
    private = Path(db_path).resolve().parent / "private"
    if (private / "providers.enc").exists() or (private / "providers.enc").is_symlink():
        try:
            values = _read_vault(db_path, _cipher())
            entry = values.get("dataforseo")
            if entry is not None:
                if not entry.get("enabled"):
                    raise ProviderError("Accès DataForSEO désactivé par le propriétaire")
                return Credentials(_credential(entry.get("login"), login=True), _credential(entry.get("password")))
        except VaultError:
            raise ProviderError("Accès DataForSEO indisponible : coffre verrouillé ou illisible") from None
    return load_credentials(Path(os.environ.get("WP_LEGACY_CREDENTIALS_FILE", ".env.local")))


def firecrawl_credentials(db_path):
    try:
        entry = _read_vault(db_path, _cipher()).get("firecrawl", {})
        if not entry.get("enabled"):
            raise ProviderError("Accès Firecrawl non configuré ou désactivé")
        return _credential(entry.get("api_key"))
    except VaultError:
        raise ProviderError("Accès Firecrawl indisponible : coffre verrouillé ou illisible") from None


def get_limits(store):
    row = store.one("SELECT value FROM metadata WHERE key='operator_limits'")
    return {**DEFAULT_LIMITS, **(json.loads(row["value"]) if row else {})}


def set_limits(store, payload):
    if not isinstance(payload, dict) or set(payload) - set(DEFAULT_LIMITS):
        raise ValueError("Paramètre de limite inconnu")
    selected = {**get_limits(store), **payload}
    if type(selected["paused"]) is not bool:
        raise ValueError("État de pause invalide")
    for field, maximum in _INTEGER_LIMITS.items():
        value = selected[field]
        if value is None and field == "daily_api_calls":
            continue
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("Limite entière positive hors plage : " + field)
    if selected["daily_api_usd"] is not None:
        amount = microusd(selected["daily_api_usd"])
        if not 0 < amount <= 100000000:
            raise ValueError("Limite quotidienne USD hors plage")
        selected["daily_api_usd"] = usd(amount)
    with store.transaction():
        store.db.execute("INSERT INTO metadata(key,value) VALUES ('operator_limits',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (dumps(selected),))
        audit = {"at": now(), "limits": selected, "actor": "owner_web_ui", "timezone": "UTC"}
        store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", ("operator_limits_audit:" + uuid.uuid4().hex, dumps(audit)))
    return selected


def limit_status(store):
    limits = get_limits(store)
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    daily = store.one("SELECT COUNT(*) calls,COALESCE(SUM(COALESCE(actual_microusd,reserved_microusd)),0) committed_microusd FROM api_calls WHERE created_at>=?", (start,))
    return {**limits, "timezone": "UTC", "daily_usage": {**daily, "usd": usd(daily["committed_microusd"])},
            "persistent_budget": store.api_budget_status(), "api_totals": store.api_totals(),
            "notice": "Plafonds locaux additionnels ; les plafonds persistants et ceux du fournisseur restent appliqués. Les limites de campagne concernent les nouveaux travaux."}


def check_operator_api(store, additional_microusd, *, new_call=False, calls_needed=1):
    row = store.one("SELECT value FROM metadata WHERE key='operator_limits'")
    if row is None:
        return
    settings = limit_status(store)
    daily = settings["daily_usage"]
    if additional_microusd and settings["daily_api_usd"] is not None and daily["committed_microusd"] + additional_microusd > microusd(settings["daily_api_usd"]):
        raise OperatorLimitDeferred("Plafond quotidien local API atteint ; reprise différée (UTC)")
    if new_call and settings["daily_api_calls"] is not None:
        if calls_needed > settings["daily_api_calls"]:
            raise BudgetExceeded("Plafond quotidien local inférieur au nombre d’appels nécessaires")
        if daily["calls"] + calls_needed > settings["daily_api_calls"]:
            raise OperatorLimitDeferred("Nombre quotidien local d'appels API atteint ; reprise différée (UTC)")


