"""Explicit, offline triage of the agency pages already collected.

The explicit preparation stores versioned facts; reports only read those facts.
Agency findings join the site goal without creating client relationships.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from html import escape
import json
from pathlib import Path
from urllib.parse import urlsplit

from .exporting import atomic_write
from .front_analysis import FRONT_ANALYZER_VERSION, analyze_front
from .link_policy import VERSION as LINK_POLICY_VERSION
from .paths import VERSION as PATH_VERSION, is_utility_url, published_links
from .qualification import _page_for_analysis
from .refresh import _date
from .storage import Store, dumps, now, site_key
from .technology import ANALYZER_VERSION, analyze_observation


VERSION = "source-triage-2"
ANALYSIS_VERSION = '|'.join((VERSION, ANALYZER_VERSION, FRONT_ANALYZER_VERSION, PATH_VERSION, LINK_POLICY_VERSION))
SOURCE_KINDS = {"agency", "portfolio", "project", "qualification"}
_FACT_KEYS = ('id', 'observed_at', 'final_url', 'sha256', 'fetched_at', 'status', 'error', 'external_redirect')


def _clock(value=None):
    value = value or datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("Une date avec fuseau est requise")
    return value


def _fresh(value, clock, hours):
    date = _date(value)
    return date is not None and clock - timedelta(hours=hours) <= date <= clock


def is_root_url(url):
    try:
        parsed = urlsplit(url)
        return parsed.path in {'', '/'} and not parsed.query
    except (ValueError, UnicodeError):
        return False


def _source_rows(store):
    # Project only transport metadata: a report never parses raw HTML. All roles
    # participate in precedence, so an unanalysed later response is still unknown.
    rows = store.rows("""SELECT o.id,o.observed_at,o.raw_expires_at,t.url,t.kind,
                         s.id agency_site_id,s.identity_key agency_site,
                         COALESCE(json_extract(o.page_json,'$.final_url'),t.url) final_url,
                         json_extract(o.page_json,'$.fetched_at') fetched_at,
                         json_extract(o.page_json,'$.sha256') sha256,
                         json_extract(o.page_json,'$.status') status,
                         json_extract(o.page_json,'$.error') error,
                         json_extract(o.page_json,'$.external_redirect') external_redirect
                         FROM observations o JOIN tasks t ON t.id=o.task_id
                         JOIN organizations a ON a.id=t.agency_id JOIN sites s ON s.id=a.site_id
                         ORDER BY o.id""")
    source_urls, own_sites = {}, {}
    for row in rows:
        try:
            row['site'] = site_key(row['final_url'])
            if row['kind'] in SOURCE_KINDS and row['site'] == row['agency_site']:
                source_urls[row['final_url']] = row['agency_site_id']
                own_sites[row['agency_site_id']] = row['site']
        except (ValueError, UnicodeError):
            row['site'] = None
    return [row for row in rows if row['final_url'] in source_urls], source_urls, own_sites


def _analyze_row(store, row):
    raw = store.one('SELECT page_json FROM observations WHERE id=?', (row['id'],))
    page = _page_for_analysis({**row, 'page_json': raw['page_json']})
    links = published_links(page)
    return {'analyzer_version': ANALYSIS_VERSION,
            'facts': {key: row[key] for key in _FACT_KEYS},
            'technical': analyze_observation(page), 'front': analyze_front(page),
            'links': links['links'], 'link_limits': links['limits']}


def prepare_source_analyses(store):
    """Incrementally analyse existing source responses, without collection."""
    rows, _, _ = _source_rows(store)
    present = {row['observation_id'] for row in store.rows(
        'SELECT observation_id FROM source_analyses WHERE analyzer_version=?', (ANALYSIS_VERSION,))}
    created = 0
    for row in rows:
        if row['id'] in present:
            continue
        result = _analyze_row(store, row)
        with store.transaction():
            store.db.execute('''INSERT OR IGNORE INTO source_analyses
                (observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)''',
                (row['id'], ANALYSIS_VERSION, now(), dumps(result)))
        created += 1
    return {'analyzer_version': ANALYSIS_VERSION, 'observations': len(rows),
            'analyses_created': created, 'network_calls': 0}


def _report(store, rows, source_urls, own_sites, analyses, *, max_age_hours, as_of, include_observations=False):
    # Imported lazily: preparation is independent of the goal module, and its
    # reader can call this projection without a circular import.
    from .anomaly_campaign import _wordpress
    if type(max_age_hours) is not int or not 1 <= max_age_hours <= 168:
        raise ValueError("Fraîcheur entre 1 et 168 heures requise")
    clock = _clock(as_of)
    source_urls = {row['final_url']: row['agency_site_id'] for row in rows
                   if row['kind'] in SOURCE_KINDS and row['site'] == row['agency_site']
                   and _date(row['observed_at']) is not None and _date(row['observed_at']) <= clock}
    own_sites = {site_id: origin for site_id, origin in own_sites.items() if site_id in source_urls.values()}
    latest, technical, validated = {}, {}, {}
    for row in rows:
        date = row['observed_at']
        if row['final_url'] not in source_urls or _date(date) is None or _date(date) > clock:
            continue
        result = analyses.get(row['id']) or {}
        facts = result.get('facts', {})
        if any(facts.get(key) != row[key] for key in _FACT_KEYS):
            result = {}
        validated[row['id']] = result
        technical.setdefault(row['site'], []).append({
            'observation_id': row['id'], 'url': row['final_url'],
            'observed_at': date, 'result': result.get('technical', {})})
        url = row['final_url']
        previous = latest.get(url)
        if previous is None or (_date(date), row['id']) > (_date(previous['observed_at']), previous['id']):
            latest[url] = row
    missing, publications = [], {}
    results = {}
    for url, row in latest.items():
        result = validated[row['id']]
        if not result:
            missing.append(row['id'])
        results[url] = result
        if (not _fresh(row['observed_at'], clock, max_age_hours) or not row['sha256']
                or row['fetched_at'] != row['observed_at'] or row['status'] != 200
                or row['error'] or row['external_redirect']):
            continue
        for link in result.get('links', []):
            if (link.get('source_url') != url or link.get('source_observed_at') != row['observed_at']
                    or link.get('source_sha256') != row['sha256']):
                continue
            publications.setdefault(link['url'], []).append({**link, 'source_observation_id': row['id']})
    wordpress, known_sites = {}, []
    for site_id, origin in own_sites.items():
        observations = technical.get(origin, [])
        newest = max(observations, key=lambda item: (_date(item['observed_at']), item['observation_id'])) if observations else {}
        metadata = {'site_id': site_id, 'site': origin, 'technical_observations': observations,
                    'cms': newest.get('result', {}).get('cms', {})}
        known_sites.append(metadata)
        wordpress[origin] = _wordpress(metadata)
    cases, observations = {}, []
    for url, row in sorted(latest.items()):
        site_id = source_urls[url]
        links = publications.get(url, [])
        front = results[url].get('front') or {'findings': [], 'triage': {'state': 'unknown', 'reasons': ['source_analysis_missing']}}
        observations.append({'site_id': site_id, 'site': row['site'], 'url': url,
                             'observation_id': row['id'], 'observed_at': row['observed_at'],
                             'technical': results[url].get('technical'), 'front': front,
                             'link_proofs': links})
        wp = wordpress.get(row['site'], {})
        if (not _fresh(row['observed_at'], clock, max_age_hours) or is_utility_url(url)
                or wp.get('state') not in {'current_detected', 'historical_detected'}
                or (not links and not is_root_url(url)) or front.get('triage', {}).get('state') != 'needs_review'):
            continue
        case = cases.setdefault(row['site'], {'site_id': site_id, 'site': row['site'], 'wordpress': wp, 'signals': []})
        case['signals'].append({'url': url, 'observation_id': row['id'], 'observed_at': row['observed_at'],
                                'front': front, 'link_proofs': links})
    report = {'version': VERSION, 'analysis_version': ANALYSIS_VERSION,
              'generated_at': clock.isoformat(timespec='seconds'), 'max_age_hours': max_age_hours,
              'network_calls': 0, 'summary': {'origins_with_signals': len(cases),
                  'source_urls': len(source_urls), 'missing_analyses': len(missing)},
              'sites': [cases[key] for key in sorted(cases)], 'missing_observation_ids': missing,
              'limitations': [
                  'Pages propres aux agences ; aucune relation cliente créée. Les cas éligibles rejoignent le même objectif de sites.',
                  'Ce complément sépare les origines exactes ; le rapport global rapproche seulement les alias racines prouvés.',
                  'Les dates originales sont conservées ; aucun nouveau contrôle réseau et aucune réanalyse implicite sur lecture.',
                  'Anomalie récente sur racine reçue ou URL encore publiée par un lien récent ; fraîcheur de 48 heures par défaut.',
                  'Cause et besoin commercial inconnus ; aucune compromission déduite.',
                  'Les réponses HTML ultérieures remplacent les anciennes ; rendu navigateur non évalué ici.']}
    if include_observations:
        report.update(known_sites=known_sites, observations=observations)
    return report


def source_triage_report(store, *, max_age_hours=48, as_of=None, include_observations=False):
    """Read current stored source facts only, including on an older read-only DB."""
    opened = not store.db.in_transaction
    if opened:
        store.db.execute("BEGIN")
    try:
        exists = store.one("SELECT name FROM sqlite_master WHERE type='table' AND name='source_analyses'")
        rows, urls, own_sites = _source_rows(store)
        analyses = {row['observation_id']: json.loads(row['result_json']) for row in store.rows(
            'SELECT observation_id,result_json FROM source_analyses WHERE analyzer_version=?', (ANALYSIS_VERSION,))} if exists else {}
        report = _report(store, rows, urls, own_sites, analyses, max_age_hours=max_age_hours,
                         as_of=as_of, include_observations=include_observations)
        report['analysis_state'] = ('not_prepared' if not exists else
                                    'partial' if report['missing_observation_ids'] else 'ready')
        return report
    finally:
        if opened:
            store.db.rollback()


def analyze_cached_sources(store, *, max_age_hours=48, as_of=None):
    """Compatibility: explicitly analyse a read-only cache without persisting it."""
    opened = not store.db.in_transaction
    if opened:
        store.db.execute('BEGIN')
    try:
        rows, urls, own_sites = _source_rows(store)
        analyses = {row['id']: _analyze_row(store, row) for row in rows}
        report = _report(store, rows, urls, own_sites, analyses, max_age_hours=max_age_hours, as_of=as_of)
        report['analysis_state'] = 'explicit_memory_analysis'
        return report
    finally:
        if opened:
            store.db.rollback()


def export_source_triage(report, output):
    output = Path(output)
    cards = []
    for case in report["sites"]:
        proof = case["wordpress"]["proof"]
        card = '<article><h2>' + escape(case["site"]) + '</h2><p>Preuve WordPress : '
        card += escape(proof["url"]) + ' · ' + escape(proof["observed_at"]) + ' · observation ' + str(proof["observation_id"]) + '</p>'
        for signal in case["signals"]:
            card += '<section><strong>' + escape(signal["url"]) + '</strong><p>'
            card += ' '.join(escape(item["summary"]) for item in signal["front"]["findings"]) + '</p><small>'
            card += escape(signal["observed_at"]) + ' · observation ' + str(signal["observation_id"]) + '</small>'
            for index, link in enumerate(signal["link_proofs"]):
                if index == 1:
                    card += '<details><summary>Autres preuves de publication (' + str(len(signal["link_proofs"]) - 1) + ')</summary>'
                card += '<p>Lien « ' + escape(link["anchor"]) + ' » publié sur ' + escape(link["source_url"])
                card += '<br><small>' + escape(link["source_observed_at"]) + ' · observation ' + str(link["source_observation_id"]) + '</small></p>'
            if len(signal["link_proofs"]) > 1:
                card += '</details>'
            card += '</section>'
        cards.append(card + '</article>')
    html = '''<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Erreurs sur les pages des agences</title><style>body{font:16px system-ui;max-width:1050px;margin:32px auto;padding:0 18px;color:#193347;background:#f4f7f9}article{background:#fff;padding:22px;margin:22px 0;overflow-wrap:anywhere}section{padding:12px;background:#fff6e9;margin:12px 0}p{line-height:1.5}</style>
<h1>Erreurs sur les pages des agences</h1>'''
    html += '<p>' + str(report["summary"]["origins_with_signals"]) + ' origines avec constats · bilan du ' + escape(report["generated_at"]) + '</p>'
    html += '<p>' + ' '.join(escape(value) for value in report["limitations"]) + '</p>'
    html += ''.join(cards) or '<p>Aucun cas avec preuve WordPress, erreur et lien publié récents.</p>'
    atomic_write(output / "index.html", html + '</html>')
    atomic_write(output / "source-anomalies.json", json.dumps(report, ensure_ascii=False, indent=2))
    return {"output": str(output), "summary": report["summary"], "network_calls": 0}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="data/triage.sqlite3")
    parser.add_argument("--output", default="data/exports/source-anomalies")
    args = parser.parse_args(argv)
    with Store(args.db, readonly=True) as store:
        report = analyze_cached_sources(store)
    print(json.dumps(export_source_triage(report, args.output), ensure_ascii=False))


if __name__ == "__main__":
    main()
