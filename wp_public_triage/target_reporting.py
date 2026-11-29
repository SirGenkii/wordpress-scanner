"""Read-only, evidence-backed view of the requested fifty WordPress cases."""
from html import escape
import csv
import io
import json
from pathlib import Path
from urllib.parse import urlsplit

from .anomaly_campaign import wordpress_anomaly_report
from .exporting import atomic_write, safe_cell


_CATEGORIES = (
    ('server_runtime', 'Erreur serveur ou d’exécution'),
    ('http_404_410', 'Page HTTP 404 / 410'),
    ('declared_http_200', 'Page d’erreur déclarée sous HTTP 200'),
    ('other_signal', 'Autre signal public'),
)
_CATEGORY_LABELS = dict(_CATEGORIES)
_RUNTIME_CODES = {'wordpress_database_error', 'wordpress_critical_error', 'php_runtime_error',
                  'rendered_database_error_message', 'rendered_critical_error_message',
                  'blank_page_with_local_js_exception'}


def _finding_category(finding):
    code = finding.get('code')
    statuses = [proof.get('status') for proof in finding.get('evidence', [])
                if type(proof.get('status')) is int]
    if (code == 'http_server_error' or code in _RUNTIME_CODES or finding.get('category') == 'runtime_error'
            or code == 'main_document_http_error' and any(500 <= status <= 599 for status in statuses)):
        return 'server_runtime'
    if code == 'http_page_missing' or code == 'main_document_http_error' and any(status in {404, 410} for status in statuses):
        return 'http_404_410'
    if code in {'declared_error_page', 'rendered_declared_error_page'}:
        return 'declared_http_200'
    return 'other_signal'


def _case_profile(case):
    found = {_finding_category(finding) for signal in case['signals'] for finding in signal['findings']}
    types = [key for key, _ in _CATEGORIES if key in found] or ['other_signal']
    count = len({signal['url'] for signal in case['signals']})
    scope = 'Une seule URL signalée' if count == 1 else str(count) + ' URL distinctes signalées'
    return {'category': types[0], 'types': types, 'url_count': count,
            'description': scope + ' ; types observés : ' + ' / '.join(_CATEGORY_LABELS[key] for key in types)}


def _url_html(url):
    label = escape(url)
    try:
        parsed = urlsplit(url)
        if parsed.scheme in {'http', 'https'} and parsed.hostname and parsed.username is None and parsed.password is None:
            return '<a href="' + escape(url, quote=True) + '" target="_blank" rel="noopener noreferrer">' + label + '</a>'
    except (ValueError, UnicodeError):
        pass
    return label


def _case_order(case):
    category = _case_profile(case)['category']
    contact = any('/contact' in signal['url'].lower() or '/rendez-vous' in signal['url'].lower()
                  for signal in case['signals'])
    return (next(index for index, (key, _) in enumerate(_CATEGORIES) if key == category),
            0 if contact else 1, ' | '.join(case['sites']))


def export_anomaly_target(store, output):
    opened = not store.db.in_transaction
    if opened:
        store.db.execute('BEGIN')
    try:
        report = wordpress_anomaly_report(store)
    except BaseException:
        if opened:
            store.db.rollback()
        raise
    if opened:
        store.db.commit()
    return export_anomaly_report(report, output)


def export_anomaly_report(report, output):
    """Publish an already computed checkpoint without database or network I/O."""
    output = Path(output)
    atomic_write(output / 'anomalies.json', json.dumps(report, ensure_ascii=False, indent=2))
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(['site_id_canonique', 'sites', 'wordpress_etat', 'wordpress_preuves', 'url_anomalie',
                     'date_anomalie', 'observation_anomalie', 'constats', 'source_liens'])
    site_stream = io.StringIO(newline='')
    site_writer = csv.writer(site_stream)
    site_writer.writerow(['site_id_canonique', 'sites', 'canaux', 'nombre_urls_en_anomalie',
                          'url_anomalies', 'dates_constats', 'wordpress_observations',
                          'categorie_principale', 'profil_constats'])
    cards = []
    category_counts = {key: 0 for key, _ in _CATEGORIES}
    single_url_sites = 0
    for case in sorted(report['sites'], key=_case_order):
        profile = _case_profile(case)
        category_counts[profile['category']] += 1
        single_url_sites += profile['url_count'] == 1
        site_writer.writerow([safe_cell(value) for value in (
            case['canonical_site_id'], ' | '.join(case['sites']), ' | '.join(case.get('roles', [])),
            profile['url_count'], ' | '.join(dict.fromkeys(signal['url'] for signal in case['signals'])),
            ' | '.join(dict.fromkeys(signal['observed_at'] for signal in case['signals'])),
            ' | '.join(str(proof['proof']['observation_id']) for proof in case['wordpress']),
            _CATEGORY_LABELS[profile['category']], profile['description'])])
        card = '<article><h2>' + escape(' / '.join(case['sites'])) + '</h2>'
        card += '<p><strong>Catégorie principale : ' + escape(_CATEGORY_LABELS[profile['category']]) + '</strong><br>'
        card += escape(profile['description']) + '.</p>'
        for proof in case['wordpress']:
            fact = proof['proof']
            card += '<p>WordPress : ' + escape(proof['state']) + ' · ' + _url_html(fact['url']) + '<br><small>' + escape(fact['observed_at']) + ' · observation ' + str(fact['observation_id']) + '</small></p>'
        for signal in case['signals']:
            summaries = ' | '.join(f['summary'] for f in signal['findings'])
            sources = list(dict.fromkeys(edge['evidence'].get('source_url', '') for edge in signal.get('link_proofs', []) if edge.get('evidence', {}).get('kind') == 'published_internal_link'))
            writer.writerow([safe_cell(value) for value in (case['canonical_site_id'], ' | '.join(case['sites']),
                             ' | '.join(proof['state'] for proof in case['wordpress']),
                             ' | '.join(str(proof['proof']['observation_id']) for proof in case['wordpress']),
                             signal['url'], signal['observed_at'], signal['observation_id'], summaries, ' | '.join(sources))])
            card += '<section><strong>' + _url_html(signal['url']) + '</strong><p>' + escape(summaries) + '</p><small>' + escape(signal['observed_at']) + ' · observation ' + str(signal['observation_id']) + '</small>'
            if sources:
                card += '<p>Lien publié sur : ' + _url_html(sources[0]) + '</p>'
                if len(sources) > 1:
                    card += '<details><summary>Autres pages sources (' + str(len(sources) - 1) + ')</summary>'
                    card += ''.join('<p>' + _url_html(source) + '</p>' for source in sources[1:]) + '</details>'
            card += '</section>'
        cards.append(card + '</article>')
    summary = report['summary']
    html = '<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'"><title>Objectif 50 · WordPress avec anomalie</title><style>body{font:16px system-ui;max-width:1050px;margin:32px auto;padding:0 18px;color:#193347;background:#f4f7f9}article{background:#fff;border-left:5px solid #d87829;padding:22px;margin:22px 0;overflow-wrap:anywhere}section{padding:12px;background:#fff6e9;margin:12px 0}p{line-height:1.5}</style><h1>Objectif 50 : dossiers WordPress avec anomalie</h1>'
    html += '<p><strong>' + str(summary['count']) + ' / 50 sites distincts qualifiables</strong> · bilan du ' + escape(report['generated_at']) + '</p><p>' + str(summary['checked_wordpress_sites']) + ' WordPress contrôlés récemment ; ' + str(summary['unchecked_wordpress_sites']) + ' restant à contrôler ; ' + str(summary['probable_wordpress_sites']) + ' WordPress seulement probables, hors compteur strict.</p><p>'
    if 'agency_anomaly_sites' in summary:
        html += str(summary['client_anomaly_sites']) + ' dossiers issus du corpus clients et ' + str(summary['agency_anomaly_sites']) + ' dossiers sur les sites des agences. Chaque site compte une seule fois dans le total.</p><p>'
    html += ' '.join(escape(text) for text in report['limitations']) + '</p>'
    html += '<section aria-labelledby="case-types"><h2 id="case-types">Nature des constats par site</h2><ul>'
    html += ''.join('<li>' + escape(label) + ' : <strong>' + str(category_counts[key]) + ' site' + ('s' if category_counts[key] != 1 else '') + '</strong></li>'
                    for key, label in _CATEGORIES)
    html += '</ul><p><strong>' + str(single_url_sites) + ' site' + ('s' if single_url_sites != 1 else '') + ' avec une seule URL signalée.</strong> Ces constats concernent les URL observées ; l’état du reste du site reste à vérifier.</p>'
    html += '<p>Catégories principales exclusives : chaque site compte une fois. En présence de plusieurs types, priorité à serveur/exécution, puis HTTP 404/410, puis erreur déclarée sous HTTP 200, puis autre signal. Le profil de chaque dossier conserve tous les types observés.</p></section>'
    html += ''.join(cards) or '<p>Aucun dossier ne satisfait encore simultanément les critères. La recherche peut être en cours ; ce rapport ne compte pas les refus, les notes seules ou les anciennes références cassées non republiées.</p>'
    atomic_write(output / 'index.html', html + '</html>')
    atomic_write(output / 'anomalies.csv', stream.getvalue())
    atomic_write(output / 'sites.csv', site_stream.getvalue())
    return {'output': str(output), 'summary': summary, 'network_calls': 0,
            'presentation': {'primary_category_counts': category_counts, 'single_url_sites': single_url_sites}}
