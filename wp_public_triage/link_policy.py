"""Versioned facts for known email-protection anchors, never guessed URL shapes.

Preparation is explicit and cache-only. Readers consume stored assessments and
cannot execute JavaScript, decode an address or contact the AJAX endpoint.
"""
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import re
from urllib.parse import urljoin, urlsplit

from .collection import normalize_url
from .qualification import _page_for_analysis
from .refresh import _date
from .storage import dumps, now, site_key


VERSION = 'link-policy-1'
PROTECTED_EMAIL_CLASS = 'sc_protected_email'
_SCRIPT_ID = 'sc_protected_emails_script-js-extra'
_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}
_INERT = {'script', 'style', 'template', 'noscript', 'textarea', 'pre', 'code', 'blockquote'}


def is_protected_email_anchor(attrs):
    return PROTECTED_EMAIL_CLASS in (attrs.get('class') or '').split()


class _HelperLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.anchors, self.scripts, self.limits = [], [], [], []
        self.base = None
        self.nodes = 0

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > 20000 or len(self.stack) >= 128:
            raise ValueError('html_structure_limit')
        attrs = dict(attrs)
        parent = self.stack[-1] if self.stack else {}
        hidden = 'hidden' in attrs or bool(re.search(r'display\s*:\s*none|visibility\s*:\s*hidden', attrs.get('style') or '', re.I))
        node = {'tag': tag, 'skip': parent.get('skip', False) or hidden or tag in _INERT}
        if tag == 'script' and attrs.get('id') == _SCRIPT_ID and not parent.get('skip'):
            node.update(script=True, parts=[])
        href = attrs.get('href')
        if href and not node['skip']:
            if len(href) > 4096:
                self.limits.append('href_length_limit')
            elif tag == 'base' and self.base is None:
                self.base = href
            elif tag == 'a' and 'nofollow' not in (attrs.get('rel') or '').lower().split():
                if len(self.anchors) < 500:
                    line, col = self.getpos()
                    node.update(href_exact=href, anchor_parts=[], locator=f'line:{line}:{col}/a@href',
                                protected=is_protected_email_anchor(attrs))
                    self.anchors.append(node)
                else:
                    self.limits.append('anchor_limit')
        if tag not in _VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            node = self.stack[index]
            if node['tag'] == tag:
                if node.get('script'):
                    text = ''.join(node['parts'])[:8192]
                    fact = {'element_id': _SCRIPT_ID,
                            'configuration_variable_present': 'sc_protected_emails_vars' in text}
                    match = re.search(r'\bvar\s+sc_protected_emails_vars\s*=\s*(\{[^;]{0,4096}\})', text)
                    if match:
                        try:
                            value = json.loads(match.group(1)).get('ajax_url')
                            if isinstance(value, str) and len(value) <= 2048:
                                fact['ajax_url'] = value
                        except (ValueError, AttributeError):
                            pass
                    self.scripts.append(fact)
                del self.stack[index:]
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.stack and self.stack[-1].get('script'):
            node = self.stack[-1]
            if sum(map(len, node['parts'])) < 8192:
                node['parts'].append(data[:8192])
        if self.stack and self.stack[-1].get('skip'):
            return
        for node in self.stack:
            if 'anchor_parts' in node and len(node['anchor_parts']) < 20:
                node['anchor_parts'].append(data[:200])


def _assessment(row):
    page = _page_for_analysis(row)
    source = page.get('final_url') or row['url']
    facts = {'source_observation_id': row['id'], 'source_url': source,
             'source_observed_at': row['observed_at'], 'source_sha256': page.get('sha256'),
             'status': page.get('status'), 'fetched_at': page.get('fetched_at'),
             'error': page.get('error'), 'external_redirect': page.get('external_redirect')}
    result = {'policy_version': VERSION, 'facts': facts, 'helpers': [], 'document_urls': [], 'limits': []}
    if (page.get('status') != 200 or page.get('error') or not page.get('sha256')
            or page.get('fetched_at') != row['observed_at']
            or any(page.get(key) for key in ('raw_expired', 'truncated', 'compressed', 'external_redirect'))):
        result['limits'] = ['source_not_observable']
        return result
    parser = _HelperLinks()
    text = page.get('text', '')
    if len(text) > 1024 * 1024:
        result['limits'] = ['html_size_limit']
        return result
    try:
        parser.feed(text)
        parser.close()
    except (ValueError, RecursionError):
        result['limits'] = ['html_parse_limit']
        return result
    try:
        base = urljoin(source, parser.base) if parser.base is not None else source
        for anchor in parser.anchors:
            try:
                url = normalize_url(urljoin(base, anchor['href_exact']))
                if urlsplit(url).netloc != urlsplit(source).netloc or site_key(url) != site_key(source):
                    continue
            except (ValueError, UnicodeError):
                continue
            if anchor['protected']:
                result['helpers'].append({'url': url, 'href_exact': anchor['href_exact'],
                    'anchor': ' '.join(' '.join(anchor['anchor_parts']).split())[:300],
                    'locator': anchor['locator'], 'anchor_class': PROTECTED_EMAIL_CLASS,
                    'script_facts': parser.scripts})
            elif url not in result['document_urls']:
                result['document_urls'].append(url)
    except ValueError:
        result['limits'] = ['invalid_base']
    result['limits'].extend(sorted(set(parser.limits)))
    return result


def prepare_link_policy_assessments(store):
    """Assess only cached responses containing the known literal, once/version."""
    rows = store.rows('''SELECT o.*,t.url FROM observations o JOIN tasks t ON t.id=o.task_id
        LEFT JOIN link_policy_assessments a ON a.observation_id=o.id AND a.policy_version=?
        WHERE a.id IS NULL AND instr(o.page_json,?)>0 ORDER BY o.id''', (VERSION, PROTECTED_EMAIL_CLASS))
    helpers = 0
    for row in rows:
        result = _assessment(row)
        with store.transaction():
            store.db.execute('''INSERT OR IGNORE INTO link_policy_assessments
                (observation_id,policy_version,analyzed_at,result_json) VALUES (?,?,?,?)''',
                (row['id'], VERSION, now(), dumps(result)))
        helpers += len(result['helpers'])
    return {'policy_version': VERSION, 'assessments_created': len(rows), 'helper_links': helpers, 'network_calls': 0}


def read_link_policy_assessments(store, *, as_of=None, max_age_hours=48):
    """Read coherent dated classification facts; never parse HTML or create tables."""
    if not store.one("SELECT name FROM sqlite_master WHERE type='table' AND name='link_policy_assessments'"):
        return {}
    clock = as_of or datetime.now(timezone.utc)
    result = {}
    for row in store.rows('''SELECT a.result_json,o.id,o.observed_at,o.page_json,t.url
        FROM link_policy_assessments a JOIN observations o ON o.id=a.observation_id
        JOIN tasks t ON t.id=o.task_id WHERE a.policy_version=?''', (VERSION,)):
        date = _date(row['observed_at'])
        if date is None or not clock - timedelta(hours=max_age_hours) <= date <= clock:
            continue
        assessed = json.loads(row['result_json'])
        page = json.loads(row['page_json'])
        facts = assessed.get('facts', {})
        actual = {'source_observation_id': row['id'], 'source_url': page.get('final_url') or row['url'],
                  'source_observed_at': row['observed_at'], 'source_sha256': page.get('sha256'),
                  'status': page.get('status'), 'fetched_at': page.get('fetched_at'),
                  'error': page.get('error'), 'external_redirect': page.get('external_redirect')}
        if (facts != actual or facts['status'] != 200 or not facts['source_sha256']
                or facts['fetched_at'] != facts['source_observed_at'] or facts['error'] or facts['external_redirect']):
            continue
        result[row['id']] = assessed
    return result


def is_technical_helper_proof(proof, assessments, *, source_observation_id=None):
    source_id = source_observation_id or proof.get('source_observation_id')
    assessed = assessments.get(source_id)
    if not assessed:
        return False
    facts = assessed['facts']
    if any(proof.get(key) != facts[key] for key in ('source_url', 'source_observed_at', 'source_sha256')):
        return False
    for helper in assessed['helpers']:
        if helper['url'] != proof.get('url'):
            continue
        if proof.get('href_exact') is not None and proof['href_exact'] != helper['href_exact']:
            continue
        if proof.get('locator'):
            if proof['locator'] == helper['locator']:
                return True
        elif helper['url'] not in assessed.get('document_urls', []):
            return True
    return False


def all_publication_proofs_are_helpers(edges, assessments):
    proofs = [edge.get('evidence', {}) for edge in edges
              if edge.get('evidence', {}).get('kind') == 'published_internal_link']
    return bool(proofs) and all(is_technical_helper_proof(proof, assessments) for proof in proofs)
