"""Read-only, neutral commercial candidates with dated source provenance.

No technical observation, vulnerability/error search, site note or repair
classification participates in selection, filtering or ranking.  SQL groups
the exact stored identities and paginates the resulting commercial view.
"""
from __future__ import annotations

import json
import ipaddress
import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .business import business_selection, is_standard_business_search
from .collection import normalize_url
from .storage import site_key
from .business_identity import IDENTITY_VERSION


CHANNELS = {"all", "business", "agency_references"}
DECISIONS = {"all", "accepted", "rejected", "ambiguous", "mixed", "not_reviewed"}
ORDERS = {"recent", "alphabetical"}
MAX_SEARCH = 120
MIN_LIMIT, MAX_LIMIT = 25, 100
MAX_OFFSET = 1_000_000
MAX_PROVENANCE = 3
_BUSINESS_SOURCES = {"dataforseo", "firecrawl", "import", "dataforseo_business_listings"}
_DIRECT_LINK_SOURCE = "published_business_website"
_NORMAL_PROFILES = {"sector", "booking", "quote", "online_order", "membership"}
_TECHNICAL_SCOPE = re.compile(
    r"\b(?:vuln[eé]rabilit[eé]s?|vulnerabilit(?:y|ies)|vulnerable|hacked|pirat[eé]s?|"
    r"fatal error|php warning|erreurs? php|undefined array|exposed source)\b", re.I)


def _clean(value, limit=240):
    if not isinstance(value, str):
        return None
    value = " ".join("".join(char for char in value
                           if not unicodedata.category(char).startswith("C")).split())[:limit].strip()
    return value or None


def _fold(value):
    return "".join(char for char in unicodedata.normalize("NFKD", (value or "").casefold())
                   if not unicodedata.combining(char))


def _host(value):
    try:
        return urlsplit(value).hostname or ""
    except (TypeError, ValueError):
        return ""


def _public_url(value):
    """Shape only: do not resolve, fetch or repair a saved destination."""
    if not isinstance(value, str) or len(value) > 2048 or any(ord(char) < 32 for char in value):
        return None
    try:
        normalize_url(value)
        parsed = urlsplit(value)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 80 if parsed.scheme == "http" else 443)):
            return None
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            return None
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
            return None
        return value
    except (ValueError, UnicodeError):
        return None


def _same_identity(value, identity):
    try:
        return int(_public_url(value) is not None and site_key(value) == identity)
    except (ValueError, TypeError, UnicodeError):
        return 0


def _date(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def _business_item(raw, identity, source):
    """Use the existing publisher/own-site selector, not search-result titles."""
    if source not in _BUSINESS_SOURCES | {_DIRECT_LINK_SOURCE}:
        return 0
    try:
        item = json.loads(raw)
        return int(isinstance(item, dict) and business_selection(item) == "business_candidate"
                   and _same_identity(item.get("import_fetch_url", item.get("url")) if source == _DIRECT_LINK_SOURCE
                                      else item.get("url"), identity))
    except (TypeError, ValueError, KeyError, UnicodeError, AttributeError):
        return 0


def _allowed_scope(config):
    if not isinstance(config, dict):
        return False
    if (config.get("prepared_for_hunt") or config.get("search_preset")
            or config.get("error_query_key") or config.get("error_query_history")
            or config.get("candidate_collection_plan_id") or config.get("candidate_collection_policy")
            or config.get("channel") == "candidate_collection"
            or config.get("database_source") == "technology" or config.get("database_technology")
            or config.get("search_profile") not in {None, *_NORMAL_PROFILES}):
        return False
    values = [config.get("activity"), config.get("city"), *(config.get("queries") or [])]
    return not any(isinstance(value, str) and _TECHNICAL_SCOPE.search(value) for value in values)


def _ordinary_business(config):
    if config.get("channel") != "business":
        return False
    if config.get("direct_discovery_kind"):
        return config["direct_discovery_kind"] == "public-business-links-1"
    try:
        if config.get("database_source") == "business_listings":
            from .database_discovery import validate_database_discovery_configuration
            validate_database_discovery_configuration(config)
            return True
        if config.get("database_source") or config.get("database_discovery_kind"):
            return False
        if config.get("search_profile"):
            from .discovery_profiles import validate_discovery_profile_configuration
            validate_discovery_profile_configuration(config)
            return True
        if config.get("search_provider") == "firecrawl":
            # Same ordinary city/business query as Standard, different transport.
            config = {key: value for key, value in config.items() if key != "search_provider"}
        return is_standard_business_search(config)
    except (ValueError, KeyError, TypeError):
        return False


def _ordinary_agency(source, config):
    if config.get("channel") not in (None, "agency") or config.get("direct_discovery_kind"):
        return False
    if source == "import":
        return True
    if source not in {"dataforseo", "firecrawl"}:
        return False
    # Recognize only the already supported product scopes (agency portfolios),
    # never an arbitrary search merely because its batch source is DataForSEO.
    cities = config.get("cities") or [config.get("city")]
    allowed = set()
    for city in cities:
        if not isinstance(city, str) or not city.strip():
            return False
        allowed.update({f"agence WordPress {city}", f"agence développement WordPress {city}",
                        f"agence création site WordPress {city}", f"agence WordPress réalisations {city}",
                        f"agence WordPress {city} réalisations", f'"nos réalisations" "WordPress" "agence" {city}'})
    queries = config.get("queries")
    return isinstance(queries, list) and bool(queries) and all(isinstance(q, str) and q in allowed for q in queries)


def _approved_batches(store):
    """Allow only explicit ordinary sources and their authorized agency lineage."""
    batches = {}
    for row in store.rows("""SELECT id,source,config_json FROM batches
                            WHERE source IN ('dataforseo','firecrawl','import','extension','business')"""):
        try:
            config = json.loads(row["config_json"])
        except (TypeError, ValueError):
            continue
        if _allowed_scope(config):
            batches[row["id"]] = (row["source"], config)
    agency = {batch_id for batch_id, (source, config) in batches.items()
              if _ordinary_agency(source, config)}
    extensions = {batch_id for batch_id, (source, config) in batches.items()
                  if source == "extension" and config.get("channel") in (None, "agency")}
    while extensions:
        admitted = {batch_id for batch_id in extensions
                    if batches[batch_id][1].get("parent_batch_id") in agency}
        if not admitted:
            break
        agency.update(admitted)
        extensions.difference_update(admitted)
    business = {batch_id for batch_id, (source, config) in batches.items()
                if source == "business" and not config.get("direct_discovery_kind") and _ordinary_business(config)}
    published = set()
    imports = {batch_id for batch_id, (source, config) in batches.items()
               if source == "business" and config.get("direct_discovery_kind") == "public-business-links-1"
               and _ordinary_business(config)}
    if imports:
        from .public_business_links import source_context_allowed, validate_child
        for batch_id in sorted(imports):
            try:
                # Frozen source proof and immutable discovery receipt; do not
                # reopen the original page body just to render the list.
                manifest = validate_child(store, batch_id, sources=False)
                allowed_links = [link for link in manifest["links"] if link["source_batch_id"] in business
                                 and source_context_allowed(store, link)]
                for row in store.rows("SELECT id,data_json,source FROM discoveries WHERE batch_id=?", (batch_id,)):
                    item = json.loads(row["data_json"])
                    link = item.get("public_business_link")
                    if row["source"] == _DIRECT_LINK_SOURCE and link in allowed_links:
                        published.add(row["id"])
                business.add(batch_id)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return sorted(agency), sorted(business), sorted(published)


# Materialize restricted commercial proofs before grouping/filtering.  Only
# scalar fields from claim/discovery/identity rows are selected: no page_json,
# technical_analyses, anomaly or security tables, free-text notes or queries.
_CTE = """
WITH agency_proofs AS MATERIALIZED (
    SELECT r.site_id, c.id proof_id, 'agency_references' channel,t.batch_id,
           prospect_public_url(json_extract(c.data_json,'$.source_url')) source_url,
           prospect_date(o.observed_at) observed_at,
           prospect_clean(json_extract(c.data_json,'$.client_name')) claimed_name,
           prospect_clean(org.name) agency_name, NULL observed_name, 0 identity_ambiguous,
           (SELECT v.decision FROM reviews v WHERE v.relation_id=r.id ORDER BY v.id DESC LIMIT 1) decision,
           'Référence publiée par une agence · relation non confirmée' context
    FROM json_each(:agency_batches) allowed JOIN tasks t ON t.batch_id=allowed.value
    JOIN observations o ON o.task_id=t.id JOIN claims c ON c.observation_id=o.id
    JOIN relations r ON r.id=c.relation_id JOIN sites s ON s.id=r.site_id
    JOIN organizations org ON org.id=r.agency_id
    WHERE t.agency_id=r.agency_id
      AND json_extract(c.data_json,'$.state')='candidate'
      AND COALESCE(json_extract(c.data_json,'$.partial_source'),0)=0
      AND COALESCE((SELECT a.state FROM claim_assessments a WHERE a.claim_id=c.id ORDER BY a.id DESC LIMIT 1),'active')='active'
      AND prospect_same_identity(json_extract(c.data_json,'$.url'),s.identity_key)=1
      AND prospect_public_url(json_extract(c.data_json,'$.source_url')) IS NOT NULL
      AND prospect_date(o.observed_at) IS NOT NULL
),
business_contexts AS MATERIALIZED (
    SELECT bt.id target_id,bt.site_id,bt.batch_id,bt.organization_id,s.identity_key,
           prospect_clean(b.city) city,prospect_clean(json_extract(b.config_json,'$.activity')) activity,
           (SELECT v.decision FROM business_reviews v JOIN business_targets prior ON prior.id=v.target_id
            JOIN batches pb ON pb.id=prior.batch_id WHERE prior.site_id=bt.site_id
            AND lower(pb.city)=lower(b.city)
            AND lower(json_extract(pb.config_json,'$.activity'))=lower(json_extract(b.config_json,'$.activity'))
            ORDER BY v.id DESC LIMIT 1) decision
    FROM json_each(:business_batches) allowed JOIN business_targets bt ON bt.batch_id=allowed.value
    JOIN sites s ON s.id=bt.site_id JOIN batches b ON b.id=bt.batch_id
),
business_sources AS MATERIALIZED (
    SELECT DISTINCT ctx.target_id,ctx.site_id,ctx.batch_id,ctx.decision,ctx.activity,ctx.city,
           d.id proof_id,d.source,
           CASE WHEN d.source='published_business_website'
                THEN prospect_public_url(json_extract(d.data_json,'$.public_business_link.source_url'))
                ELSE prospect_public_url(d.url) END source_url,
           prospect_date(d.observed_at) observed_at
    FROM business_contexts ctx JOIN tasks t ON t.batch_id=ctx.batch_id AND t.agency_id=ctx.organization_id
    JOIN task_edges e ON e.task_id=t.id JOIN discoveries d ON d.id=e.discovery_id AND d.batch_id=ctx.batch_id
    WHERE t.kind='client'
      AND prospect_business_item(d.data_json,ctx.identity_key,d.source)=1
      AND (d.source!='published_business_website' OR d.id IN (SELECT value FROM json_each(:published_ids)))
      AND prospect_date(d.observed_at) IS NOT NULL
),
business_identity AS MATERIALIZED (
    SELECT a.target_id,
           COUNT(DISTINCT CASE WHEN json_extract(a.result_json,'$.identity_state')='observed'
                 THEN prospect_clean(json_extract(a.result_json,'$.name')) END) observed_count,
           MAX(CASE WHEN json_extract(a.result_json,'$.identity_state')='observed'
                 THEN prospect_clean(json_extract(a.result_json,'$.name')) END) observed_name,
           MAX(json_extract(a.result_json,'$.identity_state')='ambiguous') ambiguous
    FROM business_assessments a JOIN (SELECT DISTINCT target_id FROM business_sources) b ON b.target_id=a.target_id
    WHERE a.analyzer_version=:identity_version AND COALESCE(json_extract(a.result_json,'$.partial_source'),0)=0
    GROUP BY a.target_id
),
proofs AS MATERIALIZED (
    SELECT * FROM agency_proofs
    UNION ALL
    SELECT bs.site_id,bs.proof_id,'business',bs.batch_id,bs.source_url,bs.observed_at,
           NULL,NULL,CASE WHEN i.observed_count=1 AND NOT COALESCE(i.ambiguous,0) THEN i.observed_name END,
           CASE WHEN COALESCE(i.observed_count,0)>1 OR COALESCE(i.ambiguous,0) THEN 1 ELSE 0 END,
           bs.decision,
           (CASE bs.source WHEN 'published_business_website' THEN 'Site désigné dans une fiche publique'
                    WHEN 'dataforseo_business_listings' THEN 'Fiche entreprise fournisseur'
                    WHEN 'firecrawl' THEN 'Recherche entreprise Firecrawl'
                    WHEN 'dataforseo' THEN 'Recherche entreprise DataForSEO'
                    ELSE 'Import de résultat entreprise' END)
                || COALESCE(' · activité recherchée : '||bs.activity,'')
                || COALESCE(' · zone recherchée : '||bs.city,'')
    FROM business_sources bs LEFT JOIN business_identity i ON i.target_id=bs.target_id
    WHERE bs.source_url IS NOT NULL
),
grouped AS (
    SELECT site_id,COUNT(*) provenance_count,MAX(observed_at) observed_at,
           MAX(channel='business') has_business,MAX(channel='agency_references') has_agency,
           COUNT(DISTINCT observed_name) observed_name_count,MAX(observed_name) observed_name,
           COUNT(DISTINCT claimed_name) claimed_name_count,MAX(claimed_name) claimed_name,
           MAX(identity_ambiguous) identity_ambiguous,
           COUNT(DISTINCT decision) decision_count,MAX(decision) decision
    FROM proofs GROUP BY site_id
),
commercial AS (
    SELECT g.site_id,s.identity_key site,g.provenance_count,g.observed_at,g.has_business,g.has_agency,
           CASE WHEN identity_ambiguous OR observed_name_count>1 THEN NULL
                WHEN observed_name_count=1 THEN observed_name
                WHEN claimed_name_count=1 THEN claimed_name END name,
           CASE WHEN identity_ambiguous OR observed_name_count>1 THEN 'unknown'
                WHEN observed_name_count=1 THEN 'identity_observed'
                WHEN claimed_name_count>1 THEN 'unknown' ELSE 'candidate' END qualification,
           CASE WHEN identity_ambiguous OR observed_name_count>1 THEN 'unknown'
                WHEN observed_name_count=1 THEN 'observed'
                WHEN claimed_name_count=1 THEN 'claimed' ELSE 'unknown' END name_kind,
           CASE decision_count WHEN 0 THEN 'not_reviewed' WHEN 1 THEN decision ELSE 'mixed' END decision
    FROM grouped g JOIN sites s ON s.id=g.site_id
),
filtered AS MATERIALIZED (
    SELECT * FROM commercial
    WHERE (:channel='all' OR (:channel='business' AND has_business) OR (:channel='agency_references' AND has_agency))
      AND (:decision='all' OR decision=:decision)
      AND (:search='' OR instr(prospect_fold(name),:search)>0
           OR instr(prospect_fold(prospect_host(site)),:search)>0)
)
"""


def prospect_catalog(store, *, channel="all", decision="all", search="", order="recent",
                     limit=50, offset=0):
    """Finite SQL-paginated read of commercial source candidates, no network."""
    if (not isinstance(channel, str) or channel not in CHANNELS
            or not isinstance(decision, str) or decision not in DECISIONS
            or not isinstance(order, str) or order not in ORDERS):
        raise ValueError("Filtre de prospects invalide")
    if (not isinstance(search, str) or len(search) > MAX_SEARCH
            or any(unicodedata.category(char).startswith("C") for char in search)):
        raise ValueError("Recherche de prospects invalide")
    if (type(limit) is not int or not MIN_LIMIT <= limit <= MAX_LIMIT
            or type(offset) is not int or not 0 <= offset <= MAX_OFFSET):
        raise ValueError("Pagination de prospects invalide")
    search = search.strip()
    funcs = {
        "prospect_clean": (1, _clean), "prospect_fold": (1, _fold),
        "prospect_host": (1, _host), "prospect_public_url": (1, _public_url),
        "prospect_same_identity": (2, _same_identity), "prospect_date": (1, _date),
        "prospect_business_item": (3, _business_item),
    }
    opened = not store.db.in_transaction
    if opened:
        store.db.execute("BEGIN")
    try:
        for name, (arity, func) in funcs.items():
            store.db.create_function(name, arity, func, deterministic=True)
        agency, business, published = _approved_batches(store)
        params = {"agency_batches": json.dumps(agency), "business_batches": json.dumps(business),
                  "published_ids": json.dumps(published), "identity_version": IDENTITY_VERSION,
                  "channel": channel, "decision": decision, "search": _fold(search), "limit": limit,
                  "offset": offset, "provenance_limit": MAX_PROVENANCE}
        ordering = ("observed_at DESC,site_id" if order == "recent" else
                    "prospect_fold(COALESCE(name,prospect_host(site))),site_id")
        # Count in the same read snapshot as the page; an offset beyond the
        # last result still returns the correct total, not zero.
        rows = store.rows(_CTE + f"""
            , page AS MATERIALIZED (
                SELECT *,COUNT(*) OVER() total FROM filtered ORDER BY {ordering} LIMIT :limit OFFSET :offset
            )
            SELECT p.*, (SELECT json_group_array(json_object('channel',channel,'batch_id',batch_id,
                                   'source_url',source_url,'observed_at',observed_at,'context',context,
                                   'agency_name',agency_name))
                         FROM (SELECT channel,batch_id,source_url,observed_at,context,agency_name
                               FROM proofs WHERE site_id=p.site_id
                               ORDER BY CASE WHEN channel=:channel THEN 0 ELSE 1 END,
                                        observed_at DESC,channel,proof_id DESC LIMIT :provenance_limit))
                         provenance_json
            FROM page p ORDER BY {ordering}
        """, params)
        total = rows[0]["total"] if rows else store.one(_CTE + "SELECT COUNT(*) total FROM filtered", params)["total"]
        prospects = []
        for row in rows:
            channels = (["business"] if row["has_business"] else []) + (["agency_references"] if row["has_agency"] else [])
            prospect = {key: row[key] for key in ("site_id", "site", "name", "name_kind", "qualification",
                                                "decision", "observed_at", "provenance_count")}
            prospect.update(channel=channels[0] if len(channels)==1 else "mixed", channels=channels,
                            provenance=json.loads(row["provenance_json"]))
            prospects.append(prospect)
        result = {"available": True, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "filters": {"channel": channel, "decision": decision, "search": search, "order": order},
                  "total": total, "limit": limit, "offset": offset,
                  "next_offset": offset+len(rows) if offset+len(rows)<total else None, "prospects": prospects,
                  "notice": "Candidats issus de preuves commerciales publiques ; identité et relation à vérifier."}
    except BaseException:
        if opened:
            store.db.rollback()
        raise
    finally:
        for name, (arity, _) in funcs.items():
            store.db.create_function(name, arity, None)
    if opened:
        store.db.commit()
    return result
