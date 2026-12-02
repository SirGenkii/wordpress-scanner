"""SQLite : identités, observations, décisions humaines et budgets transactionnels.

Les montants sont des entiers en millionièmes de dollar, jamais des flottants.
Le registre API est partagé par tous les lots de cette base : une reprise ou un
nouveau lot ne remet pas les compteurs à zéro. Le plafond historique de 0,10 USD
reste le défaut ; une instruction propriétaire explicite peut déléguer la limite
financière au compte fournisseur, avec preuve conservée et bornes d'appels intactes.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from urllib.parse import urlsplit
import uuid

from .collection import normalize_url


HARD_CAP = 100_000
MAX_API_CALLS = 20
DEFAULT_CAMPAIGN_API_CALLS = 100
HARD_MAX_API_CALLS = 1000


class BudgetExceeded(ValueError):
    """Une limite persistante empêche une nouvelle tentative."""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def fingerprint(*values):
    return hashlib.sha256(dumps(values).encode()).hexdigest()


def microusd(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0 or amount * 1_000_000 != (amount * 1_000_000).to_integral():
            raise ValueError
        return int(amount * 1_000_000)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Montant USD invalide") from None


def usd(value):
    return str(Decimal(value) / 1_000_000)


def site_key(url):
    """Origine exacte, sans fusion www ; chemins conservés pour hôtes partagés connus."""
    p = urlsplit(normalize_url(url))
    key = p.scheme.lower() + "://" + p.netloc.lower()
    if (p.hostname or "").lower() in {"sites.google.com", "www.notion.so", "notion.so"}:
        parts = [x for x in p.path.split("/") if x]
        take = 2 if parts and parts[0] in {"view", "site"} else 1
        key += "/" + "/".join(parts[:take])
    return key


class Store:
    def __init__(self, path, *, readonly=False, maintenance=True):
        """Ouvrir le corpus, sans initialisation ni purge pour une lecture seule.

        Les lecteurs d'une base vivante utilisent le WAL normal : ``immutable``
        ignorerait les changements des collecteurs. ``mode=ro`` interdit aussi
        toute création de base ; ``query_only`` protège la connexion des écritures.
        """
        self.path = Path(path)
        self.readonly = readonly
        if readonly:
            self.db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(self.path, timeout=10)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys=ON")
            if readonly:
                self.db.execute("PRAGMA query_only=ON")
            elif maintenance:
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.executescript(Path(__file__).with_name("schema.sql").read_text())
            version = self.db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
            if version is None or version[0] != "1":
                raise ValueError("Version de base non prise en charge")
            if not readonly and maintenance:
                self.purge_raw()
        except BaseException:
            self.close()
            raise

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @contextmanager
    def transaction(self):
        nested = self.db.in_transaction
        if not nested:
            self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self
            if not nested:
                self.db.commit()
        except BaseException:
            if not nested:
                self.db.rollback()
            raise

    def rows(self, sql, args=()):
        return [dict(row) for row in self.db.execute(sql, args)]

    def one(self, sql, args=()):
        row = self.db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def create_batch(self, config, source="dataforseo"):
        batch_id = uuid.uuid4().hex[:12]
        cap = microusd(config.get("max_cost_usd", "0.10"))
        if not 0 < cap <= HARD_CAP:
            raise ValueError("Le plafond doit être compris entre 0 et 0,10 USD")
        limit = config.get("max_api_calls", MAX_API_CALLS)
        if type(limit) is not int or not 1 <= limit <= HARD_MAX_API_CALLS:
            raise ValueError("Limite d'appels API invalide")
        with self.transaction():
            self.db.execute("INSERT INTO batches(id,created_at,city,source,config_json) VALUES (?,?,?,?,?)",
                            (batch_id, now(), config["city"], source, dumps(config)))
        return batch_id

    def batch(self, batch_id):
        row = self.one("SELECT * FROM batches WHERE id=?", (batch_id,))
        if not row:
            raise ValueError("Lot inconnu")
        row["config"] = json.loads(row.pop("config_json"))
        return row

    def api_totals(self):
        return self.one("SELECT COUNT(*) AS calls, COALESCE(SUM(COALESCE(actual_microusd,reserved_microusd)),0) AS committed_microusd FROM api_calls")

    def authorize_provider_budget(self, account_call_id, reason):
        """Explicit owner instruction only; never inferred from a provider reply.

        The provider enforces its account-wide daily limit. Keep the original
        ledger and batch configurations; do not convert that limit into a new
        lifetime allowance or reset counters at midnight.
        """
        if type(account_call_id) is not int or not isinstance(reason, str) or not reason.strip():
            raise ValueError("Appel de compte et instruction explicite requis")
        call = self.one("SELECT * FROM api_calls WHERE id=?", (account_call_id,))
        if (not call or call['operation'] != 'account' or call['state'] != 'done'
                or call['actual_microusd'] != 0):
            raise ValueError("Contrôle de compte gratuit confirmé requis")
        result = json.loads(call['result_json'])
        limit = result.get('cost_limits', {}).get('day', {}).get('total')
        if isinstance(limit, bool) or microusd(limit) <= 0:
            raise ValueError("Limite quotidienne positive observée requise")
        policy = {'mode': 'provider_account', 'authorized_at': now(), 'reason': reason.strip()[:2000],
                  'account_call_id': account_call_id, 'daily_limit_usd': usd(microusd(limit)),
                  'account_result_sha256': hashlib.sha256(call['result_json'].encode()).hexdigest()}
        with self.transaction():
            self.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)",
                            ('api_budget_authorization:' + uuid.uuid4().hex, dumps(policy)))
            self.db.execute("INSERT INTO metadata(key,value) VALUES ('api_budget_policy',?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (dumps(policy),))
        return policy

    def api_budget_status(self):
        row = self.one("SELECT value FROM metadata WHERE key='api_budget_policy'")
        if row is None:
            return {'cap_usd': '0.10'}
        policy = json.loads(row['value'])
        call = self.one("SELECT * FROM api_calls WHERE id=?", (policy.get('account_call_id'),))
        if (policy.get('mode') != 'provider_account' or not policy.get('reason') or not policy.get('authorized_at')
                or not call or call['operation'] != 'account' or call['state'] != 'done'
                or call['actual_microusd'] != 0
                or hashlib.sha256(call['result_json'].encode()).hexdigest() != policy.get('account_result_sha256')):
            raise ValueError("Autorisation de budget fournisseur incohérente")
        observed = json.loads(call['result_json']).get('cost_limits', {}).get('day', {}).get('total')
        if (isinstance(observed, bool) or microusd(observed) <= 0
                or microusd(observed) != microusd(policy.get('daily_limit_usd'))):
            raise ValueError("Preuve de limite fournisseur incohérente")
        return {'cap_usd': None, 'budget_mode': 'provider_account',
                'provider_daily_limit_usd': policy['daily_limit_usd'],
                'provider_limit_observed_at': call['created_at'],
                'budget_authorized_at': policy['authorized_at']}

    def check_api_cost(self, batch_id, additional_microusd):
        if type(additional_microusd) is not int or additional_microusd < 0:
            raise ValueError("Réservation de coût invalide")
        from .provider_settings import check_operator_api
        check_operator_api(self, additional_microusd)
        policy = self.api_budget_status()
        if policy.get('budget_mode') == 'provider_account':
            # This is a preflight for one finite submission group. Aggregate
            # account usage and its timezone remain authoritative at the provider.
            if additional_microusd > microusd(policy['provider_daily_limit_usd']):
                raise BudgetExceeded("Groupe de requêtes supérieur à la limite quotidienne observée du compte")
            return
        cap = min(HARD_CAP, microusd(self.batch(batch_id)['config']['max_cost_usd']))
        if self.api_totals()['committed_microusd'] + additional_microusd > cap:
            raise BudgetExceeded("Plafond API persistant atteint")

    def api_call_limit(self, batch_id):
        config = self.batch(batch_id)["config"]
        limit = config.get("max_api_calls", MAX_API_CALLS)
        if type(limit) is not int or not 1 <= limit <= HARD_MAX_API_CALLS:
            raise ValueError("Limite d'appels API invalide")
        if "managed_campaign_id" in config or "managed_api_call_allowance" in config:
            group = config.get("managed_campaign_id")
            allowance = config.get("managed_api_call_allowance")
            if (not isinstance(group, str) or len(group) != 12 or any(c not in "0123456789abcdef" for c in group)
                    or type(allowance) is not int or not 1 <= allowance <= HARD_MAX_API_CALLS):
                raise ValueError("Quota de campagne gérée invalide")
            used = self.one("SELECT COUNT(*) n FROM api_calls WHERE batch_id IN "
                            "(SELECT id FROM batches WHERE json_extract(config_json,'$.managed_campaign_id')=?)", (group,))["n"]
            # Existing preflights compare against the lifetime ledger. Return a
            # compatible absolute threshold without resetting that ledger.
            return self.api_totals()["calls"] + max(0, allowance - used)
        return limit

    def reserve_api(self, batch_id, operation, query, estimate):
        reserve = microusd(estimate)
        with self.transaction():
            existing = self.one("SELECT * FROM api_calls WHERE batch_id=? AND operation=? AND query=?",
                                (batch_id, operation, query))
            if existing:
                return existing, False
            from .provider_settings import check_operator_api
            check_operator_api(self, reserve, new_call=True)
            totals = self.api_totals()
            if totals["calls"] >= self.api_call_limit(batch_id):
                raise BudgetExceeded("Plafond API persistant atteint")
            self.check_api_cost(batch_id, reserve)
            cursor = self.db.execute("INSERT INTO api_calls(batch_id,operation,query,created_at,state,reserved_microusd) VALUES (?,?,?,?,?,?)",
                                     (batch_id, operation, query, now(), "running", reserve))
            return self.one("SELECT * FROM api_calls WHERE id=?", (cursor.lastrowid,)), True

    def finish_api(self, call_id, result=None, error=None, indeterminate=False, reported_cost=None):
        with self.transaction():
            cost = result.get("cost_usd") if result is not None else reported_cost
            actual = microusd(cost) if cost is not None else None
            state = "done" if result is not None else ("indeterminate" if indeterminate else "failed")
            self.db.execute("UPDATE api_calls SET state=?,actual_microusd=?,result_json=?,error=? WHERE id=?",
                            (state, actual, dumps(result) if result is not None else None, error, call_id))

    def recover(self, batch_id):
        with self.transaction():
            previous = self.one("SELECT active_started_at,elapsed_seconds FROM batches WHERE id=?", (batch_id,))
            if previous and previous["active_started_at"] is not None:
                # Un SIGKILL ne rend pas du temps au lot. Le temps depuis le dernier
                # checkpoint est facturé conservativement, y compris l'arrêt éventuel.
                elapsed = previous["elapsed_seconds"] + max(0, time.time() - previous["active_started_at"])
                self.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=NULL WHERE id=?", (elapsed, batch_id))
            self.db.execute("UPDATE tasks SET state='pending',error='Tâche interrompue, reprise',updated_at=? WHERE batch_id=? AND state='running'", (now(), batch_id))
            # Une réservation API peut avoir déjà été facturée : jamais de répétition automatique.
            self.db.execute("UPDATE api_calls SET state='indeterminate',error='Appel interrompu ; non répété automatiquement' WHERE batch_id=? AND state='running'", (batch_id,))

    def site(self, url):
        key = site_key(url)
        self.db.execute("INSERT OR IGNORE INTO sites(identity_key,first_seen) VALUES (?,?)", (key, now()))
        return self.db.execute("SELECT id FROM sites WHERE identity_key=?", (key,)).fetchone()[0]

    def agency(self, url, name):
        site_id = self.site(url)
        self.db.execute("INSERT OR IGNORE INTO organizations(site_id,name) VALUES (?,?)", (site_id, name or urlsplit(url).hostname))
        organization_id = self.db.execute("SELECT id FROM organizations WHERE site_id=?", (site_id,)).fetchone()[0]
        self.db.execute("INSERT OR IGNORE INTO organization_roles(organization_id,role) VALUES (?,'agency')", (organization_id,))
        return organization_id

    def add_discovery(self, batch_id, source, query, item, api_call_id=None, *, observed_at=None):
        with self.transaction():
            self.db.execute("INSERT OR IGNORE INTO discoveries(batch_id,api_call_id,source,query,observed_at,url,data_json) VALUES (?,?,?,?,?,?,?)",
                            (batch_id, api_call_id, source, query, observed_at or now(), item["url"], dumps(item)))
            return self.db.execute("SELECT id FROM discoveries WHERE batch_id=? AND source=? AND query=? AND url=?",
                                   (batch_id, source, query, item["url"])).fetchone()[0]

    def copy_discoveries(self, parent_batch_id, batch_id):
        """Réutiliser les résultats exacts, sans nouvelle recherche ni nouvelle date.

        Le mapping explicite permet de suivre chaque résultat jusqu'au lot parent ;
        l'identifiant API pointe toujours sur l'appel d'origine, y compris entre lots.
        """
        origins = {}
        with self.transaction():
            for row in self.rows("SELECT * FROM discoveries WHERE batch_id=? ORDER BY id", (parent_batch_id,)):
                copied_id = self.add_discovery(batch_id, row["source"], row["query"],
                                               json.loads(row["data_json"]), row["api_call_id"],
                                               observed_at=row["observed_at"])
                origins[str(copied_id)] = row["id"]
        return origins

    def enqueue(self, batch_id, agency_id, url, kind, depth=0, priority=10,
                parent_task_id=None, discovery_id=None, evidence=None):
        self.db.execute("INSERT OR IGNORE INTO tasks(batch_id,agency_id,url,kind,depth,priority,updated_at) VALUES (?,?,?,?,?,?,?)",
                        (batch_id, agency_id, url, kind, depth, priority, now()))
        task_id = self.db.execute("SELECT id FROM tasks WHERE batch_id=? AND agency_id=? AND kind=? AND url=?",
                                  (batch_id, agency_id, kind, url)).fetchone()[0]
        data = evidence or {}
        key = fingerprint(task_id, parent_task_id, discovery_id, data)
        self.db.execute("INSERT OR IGNORE INTO task_edges(task_id,parent_task_id,discovery_id,evidence_json,fingerprint) VALUES (?,?,?,?,?)",
                        (task_id, parent_task_id, discovery_id, dumps(data), key))
        return task_id

    def reserve_get(self, batch_id, task_id, url):
        host = (urlsplit(url).hostname or "").lower()
        with self.transaction():
            limit = self.batch(batch_id)["config"]["max_gets"]
            count = self.db.execute("SELECT COUNT(*) FROM http_calls WHERE batch_id=?", (batch_id,)).fetchone()[0]
            if count >= limit:
                raise BudgetExceeded("Budget GET du lot atteint")
            host_row = self.one("SELECT * FROM host_limits WHERE host=?", (host,))
            delay = max(1.05, host_row["delay_seconds"] if host_row else 0)
            start = max(time.time(), (host_row["last_start"] + delay) if host_row else 0)
            self.db.execute("INSERT INTO http_calls(batch_id,task_id,url,reserved_at) VALUES (?,?,?,?)", (batch_id, task_id, url, now()))
            self.db.execute("INSERT INTO host_limits(host,last_start,delay_seconds) VALUES (?,?,?) ON CONFLICT(host) DO UPDATE SET last_start=excluded.last_start",
                            (host, start, delay))
        remaining = start - time.time()
        if remaining > 0:
            time.sleep(remaining)

    def claim(self, agency_id, observation_id, ref):
        target = ref.get("url")
        site_id = self.site(target) if target else None
        # Une relation stable agrège les preuves de plusieurs lots, fiches et dates.
        identity = fingerprint(agency_id, site_key(target) if target else (ref.get("client_name"), ref.get("project_url"), ref.get("locator")))
        self.db.execute("INSERT OR IGNORE INTO relations(agency_id,site_id,identity_key) VALUES (?,?,?)", (agency_id, site_id, identity))
        relation_id = self.db.execute("SELECT id FROM relations WHERE identity_key=?", (identity,)).fetchone()[0]
        self.db.execute("INSERT OR IGNORE INTO claims(relation_id,observation_id,data_json,fingerprint) VALUES (?,?,?,?)",
                        (relation_id, observation_id, dumps(ref), fingerprint(observation_id, ref)))
        return relation_id

    def review(self, relation_id, decision, reason, actor="owner"):
        if not reason.strip() or decision not in {"accepted", "rejected", "ambiguous"}:
            raise ValueError("Décision valide et motif requis")
        with self.transaction():
            self.db.execute("INSERT INTO reviews(relation_id,decision,reason,actor,reviewed_at) VALUES (?,?,?,?,?)",
                            (relation_id, decision, reason, actor, now()))

    def purge_raw(self):
        with self.transaction():
            for row in self.rows("SELECT id,page_json FROM observations WHERE raw_expires_at<?", (now(),)):
                page = json.loads(row["page_json"])
                if "text" in page:
                    page.pop("text")
                    page["raw_expired"] = True
                    self.db.execute("UPDATE observations SET page_json=? WHERE id=?", (dumps(page), row["id"]))
        # Screenshot files have the same explicit retention as raw HTML. Their
        # hashes and dated browser facts remain available after physical purge.
        from .browsing import purge_browser_artifacts
        purge_browser_artifacts(self)

    def counts(self, batch_id):
        batch = self.batch(batch_id)
        return {
            "batch": batch,
            "api_global": {**self.api_totals(), **self.api_budget_status()},
            "http_attempts": self.db.execute("SELECT COUNT(*) FROM http_calls WHERE batch_id=?", (batch_id,)).fetchone()[0],
            "tasks": self.rows("SELECT state,COUNT(*) AS count FROM tasks WHERE batch_id=? GROUP BY state", (batch_id,)),
            "agencies": self.db.execute("SELECT COUNT(DISTINCT agency_id) FROM tasks WHERE batch_id=?", (batch_id,)).fetchone()[0],
            "relations": self.db.execute("SELECT COUNT(DISTINCT c.relation_id) FROM claims c JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (batch_id,)).fetchone()[0],
        }

    def summary(self, batch_id):
        from .reporting import batch_summary
        return batch_summary(self, batch_id)
