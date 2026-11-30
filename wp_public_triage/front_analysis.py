"""Bounded passive triage of collected HTML or a narrow plain PHP response.

Messages are observations, never proof of compromise or of working CSS/JS.
Nothing is fetched, rendered or executed. Editorial/quoted messages and ordinary
medical or gambling vocabulary must not become diagnoses of the site hosting them.
"""
from __future__ import annotations

from html.parser import HTMLParser
import re
from urllib.parse import parse_qsl, urljoin, urlsplit

from .technology import analyze_observation


FRONT_ANALYZER_VERSION = "front-8"
MAX_CHARS = 1024 * 1024
MAX_NODES = 20000
MAX_DEPTH = 256
MAX_VISIBLE_CHARS = 32000
MAX_RECORDS = 2000
MAX_ANCHORS = 500
MAX_FINDINGS = 12
MAX_EVIDENCE = 5
MAX_EVIDENCE_CHARS = 400
MAX_ATTRIBUTE_CHARS = 4096
MIN_VISIBLE_CHARS = 60
MAX_ERROR_PAGE_CHARS = 2500
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_INERT = {"script", "style", "template", "textarea", "xmp", "noscript"}
_QUOTED = {"article", "pre", "code", "samp", "kbd", "blockquote", "q", "nav", "footer"}
_STRICT_QUOTED = _QUOTED - {"article"}
_EDITORIAL_CLASS = re.compile(r"(?:^|[\s_-])(?:testimonial[s]?|t[ée]moignage[s]?|comment[s]?|quote|citation|example|syntaxhighlighter)(?:$|[\s_-])", re.I)
_PHP_EDITORIAL_CLASS = re.compile(r"(?:^|[\s_-])(?:questions?|answers?|dwqa|type-post)(?:$|[\s_-])", re.I)
_PHP_EDITORIAL_SCHEMA = re.compile(r"https?://(?:www\.)?schema\.org/(?:Question|QAPage|Answer|DiscussionForumPosting|Article|BlogPosting|NewsArticle)/?", re.I)
_EDITORIAL_TITLE = re.compile(r"\b(?:comment|how\s+to|tutorial|tutoriel|guide|documentation|r[ée]soudre|corriger|fix(?:ing)?|troubleshoot(?:ing)?)\b", re.I)
_SOURCE_DOWNLOAD_PATH = re.compile(r"(?:^|/)(?:docs?|documentation|downloads?|examples?|samples?|snippets?|tutorials?|tutoriels?|guides?|tests?|fixtures?|logs?)(?:/|[-_.]|$)", re.I)
_SOURCE_PHP_STRUCTURES = (
    ("include_or_require", re.compile(r"\b(?:require|include)(?:_once)?\b\s*(?:\(|[\"'$\\]|__DIR__\b|__FILE__\b|ABSPATH\b)", re.I)),
    ("variable_assignment", re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*\s*=(?!=)")),
    ("constant_definition", re.compile(r"\bdefine\s*\(\s*['\"]", re.I)),
    ("function_declaration", re.compile(r"\bfunction\s+[A-Za-z_][A-Za-z0-9_]*\s*\([^;{}]*\)\s*\{", re.I)),
    ("control_structure", re.compile(r"\b(?:if|foreach|while)\s*\([^;{}]*\)\s*\{", re.I)),
)
_DB_ERROR = re.compile(r"\berror establishing (?:a )?database connection\b|\berreur (?:lors de (?:la )?connexion|de connexion) [àa] la base de donn[ée]es\b", re.I)
_CRITICAL_ERROR = re.compile(r"\bthere has been a critical error on (?:this|your) website\b|\bune erreur critique est survenue sur (?:ce|votre) site\b|\bil y a eu une erreur critique sur (?:ce|votre) site\b", re.I)
_PHP_ERROR = re.compile(r"\b(?:PHP\s+)?(?:fatal error|recoverable fatal error|parse error)\s*:|\b(?:PHP\s+)?Warning\s*:.{0,500}?\bin\s+(?:/|[A-Z]:[\\/]).{0,300}?\bon line\s+\d+", re.I)
_PHP_ABSOLUTE_FILE = re.compile(r"(?:/[^\x00\r\n<>]+|[A-Z]:[\\/][^\x00\r\n<>]+)\.php", re.I)
_MAINTENANCE = re.compile(r"\bbriefly unavailable for scheduled maintenance\b|\bindisponibilit[ée] temporaire pour cause de maintenance\b|^(?:site (?:web )?en maintenance|maintenance en cours|under maintenance|maintenance mode|scheduled maintenance)[.!\s]*$", re.I)
_MISSING_PAGE_WORDS = r"page (?:not found|introuvable|non trouv[ée]e)|not found|cette page n['’]existe pas"
_SOFT_PREFIX = r"^(?:(?:error|erreur)\s*)?"
_SOFT_SUFFIX = r"(?:\s*[|–—-].{0,80})?$"
_SOFT_404 = re.compile(_SOFT_PREFIX + r"(?:404(?:\s*[-:–—]?\s*(?:page not found|not found|page introuvable|introuvable|error|erreur))?|" + _MISSING_PAGE_WORDS + r")" + _SOFT_SUFFIX, re.I)
_EXPLICIT_SOFT_404 = re.compile(_SOFT_PREFIX + r"(?:404\s*[-:–—]?\s*(?:page not found|not found|page introuvable|introuvable)|" + _MISSING_PAGE_WORDS + r")" + _SOFT_SUFFIX, re.I)
_SOFT_ERROR = re.compile(_SOFT_PREFIX + r"(?:404(?:\s*[-:–—]?\s*(?:page not found|not found|page introuvable|introuvable|error|erreur))?|410(?:\s+(?:gone|disparu))?|50[0-9](?:\s*[-:–—]?\s*(?:internal server error|service unavailable|bad gateway|gateway timeout|erreur (?:interne|serveur)))?|" + _MISSING_PAGE_WORDS + r"|internal server error|service unavailable)" + _SOFT_SUFFIX, re.I)
_DEFACEMENT = re.compile(r"^(?:(?:this (?:web)?site (?:has been|was)|site (?:web )?)\s+)?(?:hacked|defaced|owned)\s+by\b|^(?:ce site a [ée]t[ée] |site )?pirat[ée](?:e)? par\b", re.I)
_SPAM_TERMS = re.compile(r"\b(?:casino|viagra|cialis|payday loans?|poker|slot(?:s| machines?)?|acheter du viagra|buy (?:cheap )?(?:viagra|cialis))\b", re.I)
_DISCUSSION = re.compile(r"\b(?:message|example|exemple|tutorial|tutoriel|guide|affich(?:e|ait|er)|display(?:s|ed)?|encounter(?:ed)?|rencontr(?:e|ait)|signifie|means|r[ée]par(?:er|ation)|fix|r[ée]soudre|citation)\b", re.I)
_TRACKING_ASSET = re.compile(r"(?:^|[/_.-])(?:analytics|gtag|gtm|ga|fbevents|facebook|doubleclick|adsbygoogle|adserver|advertising|tracker|tracking|pixel|clarity|matomo|plausible|hotjar|segment)(?:$|[/_.?-])", re.I)
_TEXT_CONTEXT_ATTRIBUTES = {"style", "class", "id", "hidden", "role", "itemtype"}
_TAG_ATTRIBUTES = {"a": {"href"}, "base": {"href"},
                   "link": {"href", "rel", "disabled", "media"}, "script": {"src", "type"}}


def _clean(value, size=MAX_EVIDENCE_CHARS):
    return " ".join(value.split())[:size]


def corroborated_soft_404(title, heading):
    """Two explicit prominent messages survive a long navigation/footer.

    Callers must already have complete bounded text and a visible, non-editorial
    H1. Two numeric labels alone cannot turn product number404 into an error.
    """
    return bool(_SOFT_404.fullmatch(title) and _SOFT_404.fullmatch(heading)
                and (_EXPLICIT_SOFT_404.fullmatch(title) or _EXPLICIT_SOFT_404.fullmatch(heading)))


class _LimitReached(ValueError):
    pass


class _TextPage(HTMLParser):
    """Keep bounded visible text and a few inline-hidden link examples.

    CSS stylesheets are deliberately not interpreted. ``hidden`` here means an
    HTML hidden attribute or explicit inline display/visibility hiding only.
    """
    def __init__(self, source_url):
        super().__init__(convert_charrefs=True)
        self.source_url = source_url
        self.stack, self.visible, self.runtime, self.headings, self.anchors, self.assets = [], [], [], [], [], []
        self.main_php_runtime = []
        self.nodes = self.visible_size = self.record_count = 0
        self.title_parts = []
        self.limits = []
        self.ignored_attributes = []
        self.base_url = source_url
        self.base_seen = False

    def _limit(self, name):
        if name not in self.limits:
            self.limits.append(name)

    def _attributes(self, tag, attrs):
        """Bound the attributes actually used, without decoding other payloads.

        SVG geometry, srcdoc and embedded data are not text-triage inputs. A long
        one cannot invalidate otherwise complete visible text. Relevant oversized
        attributes stay a coverage limit and are dropped, never truncated into a
        different URL or a misleading visibility/editorial rule.
        """
        meaningful = _TEXT_CONTEXT_ATTRIBUTES | _TAG_ATTRIBUTES.get(tag, set())
        selected = {}
        for key, value in attrs:
            oversized = len(value or "") > MAX_ATTRIBUTE_CHARS
            outside_scope = key not in meaningful
            embedded_payload = (key in {"href", "src"} and isinstance(value, str)
                                and re.match(r"^\s*(?:data|javascript|vbscript):", value, re.I))
            if outside_scope or embedded_payload:
                if oversized and len(self.ignored_attributes) < MAX_EVIDENCE:
                    line, column = self.getpos()
                    self.ignored_attributes.append({"tag": tag, "attribute": key, "characters": len(value),
                                                    "locator": f"line:{line}:{column}/{tag}@{key}",
                                                    "reason": "outside_text_triage" if outside_scope else "non_http_payload"})
                continue
            if oversized:
                self._limit("attribute_limit")
                continue
            selected[key] = value
        return selected

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > MAX_NODES:
            self._limit("node_limit")
            raise _LimitReached
        if len(self.stack) >= MAX_DEPTH:
            self._limit("depth_limit")
            raise _LimitReached
        attrs = self._attributes(tag, attrs)
        style = attrs.get("style") or ""
        hidden = "hidden" in attrs or bool(re.search(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden|content-visibility\s*:\s*hidden)\b", style, re.I))
        editorial_class = bool(_EDITORIAL_CLASS.search(" ".join((attrs.get("class") or "", attrs.get("id") or ""))))
        editorial = tag in _QUOTED or editorial_class
        php_editorial = (bool(_PHP_EDITORIAL_CLASS.search(" ".join((attrs.get("class") or "", attrs.get("id") or ""))))
                         or any(_PHP_EDITORIAL_SCHEMA.fullmatch(value) for value in (attrs.get("itemtype") or "").split()))
        parent = self.stack[-1] if self.stack else {}
        line, column = self.getpos()
        node = {"tag": tag, "hidden": hidden or parent.get("hidden", False),
                "inert": tag in _INERT or parent.get("inert", False),
                "editorial": editorial or parent.get("editorial", False),
                "strict_editorial": tag in _STRICT_QUOTED or editorial_class or parent.get("strict_editorial", False),
                "php_editorial": php_editorial or parent.get("php_editorial", False),
                "main": tag == "main" or (attrs.get("role") or "").strip().lower() == "main" or parent.get("main", False),
                "head": tag == "head" or parent.get("head", False),
                "locator": f"line:{line}:{column}/{tag}", "text": []}
        if not parent.get("inert") and not node["editorial"]:
            if tag == "base" and not self.base_seen and "href" in attrs:
                self.base_seen = True
                try:
                    self.base_url = urljoin(self.source_url, attrs["href"] or "")
                except (ValueError, UnicodeError):
                    self.base_url = self.source_url
            rel = (attrs.get("rel") or "").lower().split()
            if (tag == "link" and "stylesheet" in rel and "alternate" not in rel
                    and attrs.get("href") and "disabled" not in attrs
                    and not re.match(r"^(?:only\s+)?(?:print|speech)\b|^not\s+all$", (attrs.get("media") or "").strip(), re.I)):
                self.assets.append({"url": attrs["href"], "base_url": self.base_url,
                                    "kind": "stylesheet", "locator": node["locator"] + "@href"})
            if (tag == "script" and attrs.get("src") and (attrs.get("type") or "").lower().strip()
                    in {"", "module", "text/javascript", "application/javascript", "text/ecmascript", "application/ecmascript"}):
                self.assets.append({"url": attrs["src"], "base_url": self.base_url,
                                    "kind": "script", "locator": node["locator"] + "@src"})
        if tag == "a" and attrs.get("href") and len(self.anchors) < MAX_ANCHORS:
            # Preserve the attribute, never visit it; a <base> cannot silently
            # attribute a relative link to another organisation.
            node["href"] = attrs["href"]
            self.anchors.append(node)
        elif tag == "a" and attrs.get("href"):
            self._limit("anchor_limit")
        if tag == "h1":
            self.headings.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]["tag"] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not data.strip():
            return
        if any(node["tag"] == "title" for node in self.stack):
            if sum(map(len, self.title_parts)) < 800:
                self.title_parts.append(data[:800])
        current = self.stack[-1] if self.stack else {}
        for node in self.stack:
            if (node["tag"] in {"a", "h1"} and not current.get("inert")
                    and not current.get("editorial") and (node["tag"] == "a" or not current.get("hidden"))
                    and len(node["text"]) < 20):
                node["text"].append(data[:400])
        if current.get("inert") or current.get("hidden") or current.get("head"):
            return
        self.record_count += 1
        if self.record_count > MAX_RECORDS:
            self._limit("text_record_limit")
            raise _LimitReached
        remaining = MAX_VISIBLE_CHARS - self.visible_size
        if len(data) > remaining:
            self._limit("visible_text_limit")
        value = data[:max(0, remaining)]
        self.visible_size += len(value)
        if value:
            self.visible.append(value)
            if not current.get("editorial"):
                self.runtime.append((value, current.get("locator", "document/text")))
            # Only the two-native-diagnostics rule may also read an article
            # under a main landmark. Keep ordinary runtime context as a prefix,
            # and retain every strict quotation/editorial/visibility exclusion.
            main_php = (current.get("main") and not current.get("strict_editorial")
                        and not current.get("php_editorial"))
            if not current.get("php_editorial") and (not current.get("editorial") or main_php):
                self.main_php_runtime.append((value, current.get("locator", "document/text")))
            if main_php:
                for node in self.stack:
                    if node["tag"] == "h1":
                        node.setdefault("main_php_text", []).append(value)
        if not remaining:
            raise _LimitReached


def _evidence(kind, locator, value):
    return {"kind": kind, "locator": locator, "value": _clean(str(value))}


def _text_evidence(pattern, text, records):
    match = pattern.search(text)
    locator = next((loc for value, loc in records if pattern.search(value)), "document/text")
    value = text[max(0, match.start() - 50):match.end() + 180]
    return _evidence("visible_text", locator, value)


def _primary_message(pattern, text):
    """Prefer an actual short error page over prose discussing that message."""
    match = pattern.search(text)
    if not match:
        return False
    prefix = text[:match.start()]
    return len(prefix) <= 160 and not _DISCUSSION.search(prefix) and not re.search(r'[«“"\u2018\u2019]\s*$', prefix)


def _corroborated_php_warnings(records):
    """Keep two distinct native PHP HTML traces, never a quoted log example.

    A middle-of-page warning needs stronger evidence than a primary message:
    actual visible bold nodes for Warning, an absolute PHP file and its line,
    separated by native diagnostic text. Repeats of one file/line are not
    corroboration. Callers require a complete bounded parse and retain the
    dedicated editorial/quotation exclusions when using this on a long page.
    """
    diagnostics, seen = [], set()
    for index in range(len(records) - 4):
        chunk = records[index:index + 5]
        values = [_clean(value, 600) for value, _ in chunk]
        label, message, path, separator, line = values
        if (label != 'Warning' or not chunk[0][1].endswith('/b')
                or not chunk[2][1].endswith('/b') or not chunk[4][1].endswith('/b')
                or not re.fullmatch(r':\s*\S.{0,480}\s+in', message)
                or len(message) > 500 or len(path) > 300
                or not _PHP_ABSOLUTE_FILE.fullmatch(path) or separator != 'on line'
                or not re.fullmatch(r'[0-9]{1,9}', line) or int(line) < 1):
            continue
        prefix = _clean(' '.join(value for value, _ in records[:index]), MAX_VISIBLE_CHARS)
        # Apply the existing quotation-boundary guard to preceding text nodes.
        # Quotes inside a PHP key or a malformed attribute are not delimiters.
        if (_DISCUSSION.search(prefix)
                or re.search(r'\b(?:example|exemple|tutorial|tutoriel|guide|citation|message)s\b', prefix, re.I)
                or any(re.search(r'[«“"\u2018\u2019]\s*$', _clean(value))
                       for value, _ in records[:index])):
            continue
        key = (path.casefold() if re.match(r'^[A-Z]:', path, re.I) else path, int(line))
        if key in seen:
            continue
        seen.add(key)
        diagnostics.append(_evidence('visible_php_diagnostic', chunk[0][1], ' '.join(values)))
        if len(diagnostics) >= MAX_EVIDENCE:
            break
    return diagnostics if len(diagnostics) >= 2 else []


def _hidden_external_links(parser, source_url):
    try:
        local_host = (urlsplit(source_url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return []
    examples, hosts, seen = [], set(), set()
    for anchor in parser.anchors:
        if not anchor["hidden"] or anchor["inert"] or anchor["editorial"]:
            continue
        text = _clean(" ".join(anchor["text"]))
        if not _SPAM_TERMS.search(text):
            continue
        try:
            href = urljoin(source_url, anchor["href"])
            parsed = urlsplit(href)
            host = (parsed.hostname or "").lower().removeprefix("www.")
            if parsed.scheme not in {"http", "https"} or not host or host == local_host or parsed.username or parsed.password:
                continue
        except (ValueError, UnicodeError):
            continue
        if href in seen:
            continue
        seen.add(href)
        hosts.add(host)
        if len(examples) < MAX_EVIDENCE:
            examples.append(_evidence("inline_hidden_link", anchor["locator"] + "@href", f"{text} → {href}"))
    # Several distinct external destinations, rather than one medication link
    # or an ordinary navigation label. Still only a weak reason for review.
    return examples if len(seen) >= 3 and len(hosts) >= 2 else []


def critical_assets(page, max_assets=2):
    """Select at most one local stylesheet and one script, without fetching.

    These are declared candidates in DOM order, not a proof that the browser
    needs them. Only explicit HTTP(S) links on the page's host (www alias allowed)
    survive; an external base, examples, tracking, inline scripts and other
    document types do not expand the collection perimeter.
    """
    limit = min(2, max(0, max_assets)) if isinstance(max_assets, int) else 2
    if not limit:
        return []
    technical = analyze_observation(page)
    if technical["public_state"]["state"] != "observable":
        return []
    source_url = technical["source_url"]
    parser = _TextPage(source_url)
    try:
        parser.feed(page["text"][:MAX_CHARS])
        parser.close()
    except (_LimitReached, ValueError):
        return []
    if parser.limits:
        return []
    source = urlsplit(source_url)
    source_host = (source.hostname or "").lower().removeprefix("www.")
    candidates, seen = [], set()
    for kind in ("stylesheet", "script"):
        for asset in parser.assets:
            if asset["kind"] != kind:
                continue
            try:
                url = urljoin(asset["base_url"], asset["url"])
                parsed = urlsplit(url)
                host = (parsed.hostname or "").lower().removeprefix("www.")
                if (parsed.scheme not in {"http", "https"} or host != source_host
                        or parsed.username or parsed.password or parsed.port not in {None, 80, 443}):
                    continue
                url = parsed._replace(fragment="").geturl()
            except (ValueError, UnicodeError):
                continue
            if url in seen or (kind == "script" and _TRACKING_ASSET.search(parsed.path)):
                continue
            seen.add(url)
            candidates.append({"url": url, "kind": kind, "locator": asset["locator"], "source_url": source_url})
            break
        if len(candidates) >= limit:
            break
    return candidates


def _plain_php_source(page):
    """Recognise a narrow raw script response without retaining its contents.

    Public code downloads and examples are intentionally excluded. This is a
    configuration-review signal, not proof that a script was meant to execute.
    Credentials or arbitrary source snippets never enter the evidence object.
    """
    if ((page.get("content_type") or "").split(";", 1)[0].strip().lower() != "text/plain"
            or re.search(r"\battachment\b", str(page.get("content_disposition", "")), re.I)):
        return None
    text = page.get("text")
    if not isinstance(text, str) or not 24 <= len(text) <= MAX_CHARS or not re.match(r"^\ufeff?\s*<\?php(?:\s|$)", text, re.I):
        return None
    try:
        source_url = page.get("final_url") or page.get("requested_url") or ""
        if not isinstance(source_url, str) or len(source_url) > 4096 or any(char.isspace() for char in source_url):
            return None
        parsed = urlsplit(source_url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.port not in {None, 80, 443}
                or (parsed.path not in {"", "/"} and not parsed.path.lower().endswith(".php"))
                or _SOURCE_DOWNLOAD_PATH.search(parsed.path)
                or any(key.lower() in {"download", "raw", "source", "view-source", "attachment", "file"}
                       for key, _ in parse_qsl(parsed.query, keep_blank_values=True))):
            return None
    except (ValueError, TypeError):
        return None
    # A lone PHP tag, quoted HTML sample or malformed server transcript is not
    # enough. Remove comments before corroborating independent PHP structures.
    syntax = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    syntax = re.sub(r"(?m)^\s*(?://|\#)[^\r\n]*", "", syntax)
    structures = [name for name, pattern in _SOURCE_PHP_STRUCTURES if pattern.search(syntax)]
    if len(structures) < 2 or syntax.count(";") < 2:
        return None
    return {"kind": "raw_php_response_structure", "locator": "response/body/php_prologue",
            "value": "Balise PHP en prologue et structures syntaxiques corroborées dans une réponse text/plain ; source omise.",
            "structures": structures}


def analyze_front(page):
    """Describe visible message evidence from one collected response, without I/O.

    ``no_signal`` is absence of these narrow indicators, never a clean bill of
    health. ``unknown`` preserves incomplete, blocked, expired and JS-only pages.
    Findings never infer a cause, an exploit, malware or a vulnerable version.
    """
    technical = analyze_observation(page)
    result = {
        "analyzer_version": FRONT_ANALYZER_VERSION,
        "source_url": technical["source_url"], "observed_at": technical["observed_at"],
        "title": technical["title"], "public_state": dict(technical["public_state"]),
        "findings": [], "triage": {"state": "unknown", "reasons": []}, "ignored_attributes": [],
        "limitations": [
            "Observation passive d'une réponse datée ; aucune URL additionnelle visitée ni script exécuté.",
            "HTML seul : rendu CSS/JavaScript, interactions et fonctionnement complet non vérifiés.",
            "Un message, une panne ou un lien suspect ne prouve ni piratage ni vulnérabilité ; cause non établie.",
            "Absence de signal non concluante ; expressions reconnues et contextes volontairement limités.",
        ],
    }
    public, triage = result["public_state"], result["triage"]

    def finding(code, category, summary, evidence, confidence="observed", severity="warning"):
        if len(result["findings"]) < MAX_FINDINGS:
            result["findings"].append({"code": code, "category": category, "severity": severity,
                                       "summary": summary, "evidence": evidence[:MAX_EVIDENCE], "confidence": confidence})

    status = page.get("status")
    if public["state"] == "http_error" and isinstance(status, int):
        if 500 <= status <= 599:
            finding("http_server_error", "availability", f"Réponse HTTP {status} observée ; erreur serveur ou intermédiaire, cause inconnue.", [_evidence("http_status", "response/status", status)])
        elif status in {404, 410}:
            finding("http_page_missing", "availability", f"Cette URL répond HTTP {status} ; cela ne détermine pas l'état des autres pages du site.", [_evidence("http_status", "response/status", status)])
        triage.update(state="needs_review" if result["findings"] else "unknown", reasons=[item["code"] for item in result["findings"]] or [public["reason"]])
        return result
    # The CMS parser intentionally does not interpret text/plain. A complete
    # received plain script can still support this separate front observation.
    source_evidence = (_plain_php_source(page)
                       if status == 200 and public["state"] == "unsupported"
                       and not any(page.get(key) for key in ("error", "external_redirect", "compressed", "raw_expired", "truncated", "challenge"))
                       else None)
    if source_evidence:
        public.update(state="observable_source", reason="Source PHP text/plain reçue ; document HTML non observé", coverage="complete")
        finding("php_source_exposed", "runtime_error",
                "Source PHP reçue en clair ; exécution attendue et configuration à vérifier, publication volontaire possible.",
                [source_evidence], confidence="weak")
        triage.update(state="needs_review", reasons=["php_source_exposed"])
        result["limitations"].append("Le contenu source et ses éventuels identifiants sont omis des preuves structurées ; aucun code exécuté.")
        return result
    if public["state"] != "observable":
        triage["reasons"] = [public["reason"]]
        return result

    parser = _TextPage(result["source_url"])
    text = page["text"]
    if len(text) > MAX_CHARS:
        parser._limit("size_limit")
    try:
        parser.feed(text[:MAX_CHARS])
        parser.close()
    except _LimitReached:
        pass
    result["ignored_attributes"] = parser.ignored_attributes
    if parser.limits:
        public.update(state="partial", reason="Analyse textuelle incomplète", coverage="partial")
        result["limitations"].append("Limites d'analyse atteintes : " + ", ".join(sorted(set(parser.limits))))
        triage["reasons"] = ["partial_text_analysis"]
        return result
    visible = _clean(" ".join(parser.visible), MAX_VISIBLE_CHARS)
    runtime = _clean(" ".join(value for value, _ in parser.runtime), MAX_VISIBLE_CHARS)
    headings = [(node, _clean(" ".join(node["text"]))) for node in parser.headings
                if not node["hidden"] and not node["inert"] and not node["editorial"]]
    prominent = [("page_title", "document/title", result["title"])] + [("heading", node["locator"], value) for node, value in headings]
    editorial = any(_EDITORIAL_TITLE.search(value) for _, _, value in prominent)

    if not editorial and len(visible) <= MAX_ERROR_PAGE_CHARS:
        for code, pattern, summary in (
            ("wordpress_database_error", _DB_ERROR, "Message de connexion à la base de données affiché ; cause non établie."),
            ("wordpress_critical_error", _CRITICAL_ERROR, "Message d'erreur critique WordPress affiché ; cause non établie."),
            ("php_runtime_error", _PHP_ERROR, "Message d'erreur d'exécution PHP affiché ; cause non établie."),
        ):
            if _primary_message(pattern, runtime):
                finding(code, "runtime_error", summary, [_text_evidence(pattern, runtime, parser.runtime)])
        for kind, locator, value in prominent:
            if value and _SOFT_ERROR.fullmatch(value):
                finding("declared_error_page", "availability", "Le titre ou H1 annonce une page d'erreur malgré HTTP 200 ; message déclaratif à vérifier.", [_evidence(kind, locator, value)])
                break
        if _primary_message(_MAINTENANCE, runtime):
            finding("maintenance_message", "availability", "Message de maintenance affiché ; état prévu ou temporaire possible.", [_text_evidence(_MAINTENANCE, runtime, parser.runtime)], severity="info")
        else:
            for kind, locator, value in prominent:
                if value and _MAINTENANCE.search(value):
                    finding("maintenance_message", "availability", "Message de maintenance affiché ; état prévu ou temporaire possible.", [_evidence(kind, locator, value)], severity="info")
                    break
    if not editorial and not any(item['code'] == 'php_runtime_error' for item in result['findings']):
        # Preserve the historical short-page path; long pages require the stream
        # that also excludes explicit Q&A and editorial document semantics.
        diagnostics = _corroborated_php_warnings(parser.runtime) if len(visible) <= MAX_ERROR_PAGE_CHARS else []
        main_editorial = any(_EDITORIAL_TITLE.search(_clean(" ".join(node.get("main_php_text", [])), MAX_VISIBLE_CHARS))
                             for node in parser.headings)
        if not diagnostics and not main_editorial:
            diagnostics = _corroborated_php_warnings(parser.main_php_runtime)
        if diagnostics:
            finding('php_runtime_error', 'runtime_error',
                    'Plusieurs avertissements PHP distincts sont affichés ; cause et impact fonctionnel non établis.', diagnostics)
    if not editorial and len(visible) > MAX_ERROR_PAGE_CHARS:
        corroborating = next(((node, value) for node, value in headings
                              if corroborated_soft_404(result["title"], value)), None)
        if corroborating:
            node, value = corroborating
            finding("declared_error_page", "availability", "Le titre et un H1 visible annoncent une page introuvable malgré HTTP 200 ; message déclaratif à vérifier.",
                    [_evidence("page_title", "document/title", result["title"]),
                     _evidence("heading", node["locator"], value)])
    if not editorial:
        for kind, locator, value in prominent:
            if _DEFACEMENT.search(value):
                finding("defacement_claim", "review", "Le titre ou H1 revendique une défiguration ; déclaration à vérifier manuellement.", [_evidence(kind, locator, value)], confidence="weak")
                break
    hidden_links = _hidden_external_links(parser, result["source_url"])
    if hidden_links:
        finding("hidden_external_link_cluster", "review", "Plusieurs liens externes à vocabulaire sensible sont masqués en HTML/style inline ; contexte et légitimité à vérifier.", hidden_links, confidence="weak")
        result["limitations"].append("Masquage limité aux attributs HTML et styles inline ; stylesheets et visibilité rendue non évalués.")
    if result["findings"]:
        triage.update(state="needs_review", reasons=[item["code"] for item in result["findings"]])
    elif len(visible) < MIN_VISIBLE_CHARS:
        triage["reasons"] = ["limited_visible_content"]
        result["limitations"].append("Peu de texte visible dans le HTML ; page minimale, rendu JavaScript ou autre présentation possibles, sans preuve de panne.")
    else:
        triage.update(state="no_signal", reasons=["no_supported_indicator"])
    return result
