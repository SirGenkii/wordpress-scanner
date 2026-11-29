"""Passive, bounded fingerprints from one already collected page.

No request is made and no script, expression or response header is executed.
Fingerprints describe the observed response; they do not certify the current
installation, active plugins, server software, security, or absence of WordPress.
"""
from __future__ import annotations

from collections import defaultdict
from html.parser import HTMLParser
import re
from urllib.parse import unquote, urljoin, urlsplit


ANALYZER_VERSION = "technology-3"
MAX_CHARS = 1024 * 1024
MAX_NODES = 20000
MAX_DEPTH = 256
MAX_SIGNALS = 100
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_QUOTED = {"pre", "code", "samp", "textarea", "template", "xmp"}
_GENERATORS = {
    "WordPress": r"wordpress(?:\s+(?P<version>[0-9]+(?:\.[0-9]+){0,3}))?",
    "Drupal": r"drupal(?:\s+(?P<version>[0-9]+(?:\.[0-9]+){0,3}))?(?:\s+\(https?://(?:www\.)?drupal\.org/?\))?",
    "Joomla": r"joomla!?(?:\s+(?P<version>[0-9]+(?:\.[0-9]+){0,3}))?(?:\s+-\s+Open Source Content Management)?",
    "PrestaShop": r"prestashop(?:\s+(?P<version>[0-9]+(?:\.[0-9]+){0,3}))?",
    "Wix": r"wix\.com\s+website\s+builder",
    "Shopify": r"shopify",
}
_PLUGIN_NAMES = {"woocommerce": "WooCommerce", "elementor": "Elementor", "elementor-pro": "Elementor Pro",
                 "wordpress-seo": "Yoast SEO", "seo-by-rank-math": "Rank Math", "contact-form-7": "Contact Form 7",
                 "wp-rocket": "WP Rocket", "litespeed-cache": "LiteSpeed Cache"}


class _LimitReached(ValueError):
    pass


def _clean(value, size=400):
    return " ".join(value.split())[:size]


def _web_url(base, value):
    try:
        result = urljoin(base, value)
        parsed = urlsplit(result)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return None
        return result
    except (ValueError, UnicodeError):
        return None


def _local(first, second):
    try:
        a, b = urlsplit(first), urlsplit(second)
        return bool(a.hostname and a.hostname.lower() == (b.hostname or "").lower()
                    and a.port in {None, 80, 443} and b.port in {None, 80, 443})
    except ValueError:
        return False


class _Fingerprints(HTMLParser):
    def __init__(self, source_url):
        super().__init__(convert_charrefs=True)
        self.source_url = self.base_url = source_url
        self.base_seen = False
        self.stack = []
        self.nodes = 0
        self.title_parts, self.visible = [], []
        self.visible_size = 0
        self.cms = defaultdict(list)
        self.components = defaultdict(list)
        self.families = set()
        self.strong = set()
        self.seen = set()
        self.signal_count = 0
        self.limits = []
        self.challenge_marker = False
        self.error_body = self.error_message = False
        self.deferred_declarations = False

    def _signal(self, destination, key, kind, locator, value, scope, version=None, *, declaration=None):
        # Keep a few exact examples per fingerprint rather than every repeated asset.
        if sum(item["kind"] == kind for item in destination[key]) >= 3:
            return
        identity = (key, kind, locator, value)
        if identity in self.seen:
            return
        if self.signal_count >= MAX_SIGNALS:
            if "signal_limit" not in self.limits:
                self.limits.append("signal_limit")
            return
        self.seen.add(identity)
        self.signal_count += 1
        evidence = {"kind": kind, "locator": locator, "value": value,
                    "version": version, "scope": scope}
        if declaration is not None:
            evidence["declaration"] = declaration
        destination[key].append(evidence)

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > MAX_NODES:
            self.limits.append("node_limit")
            raise _LimitReached
        if len(self.stack) >= MAX_DEPTH:
            self.limits.append("depth_limit")
            raise _LimitReached
        attrs = dict(attrs)
        quoted = any(item in _QUOTED for item in self.stack)
        line, column = self.getpos()
        locator = f"line:{line}:{column}/{tag}"
        if not quoted and tag not in _QUOTED:
            self._tag(tag, attrs, locator)
        if tag not in _VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if "script" in self.stack and not any(item in _QUOTED for item in self.stack):
            self.challenge_marker |= bool(re.search(r"cf-chl-|/cdn-cgi/challenge-platform/", data, re.I))
        if "title" in self.stack:
            self.title_parts.append(data[:400])
        if not any(item in _QUOTED | {"script", "style", "head"} for item in self.stack):
            if self.visible_size < 4000:
                self.visible.append(data[:4000 - self.visible_size])
                self.visible_size += len(self.visible[-1])

    def _asset_url(self, value):
        if not value or value.lstrip().lower().startswith(("data:", "javascript:", "blob:")):
            return None
        if len(value) > 4096:
            if "attribute_limit" not in self.limits:
                self.limits.append("attribute_limit")
            return None
        return _web_url(self.base_url, value)

    def _tag(self, tag, attrs, locator):
        if tag == "body" and attrs.get("id") == "error-page":
            self.error_body = True
        if tag == "div" and "wp-die-message" in (attrs.get("class") or "").split() and self.error_body:
            self.error_message = True
        if tag == "base" and not self.base_seen and attrs.get("href"):
            # A base on another host must not turn relative remote assets into local proof.
            self.base_seen = True
            self.base_url = self._asset_url(attrs["href"]) or self.source_url
        if tag == "meta" and (attrs.get("name") or "").lower() == "generator":
            value = attrs.get("content") or ""
            if len(value) > 4096:
                if "attribute_limit" not in self.limits:
                    self.limits.append("attribute_limit")
                return
            for name, expression in _GENERATORS.items():
                match = re.fullmatch(expression, value.strip(), re.I)
                if match:
                    version = match.groupdict().get("version")
                    self._signal(self.cms, name, "generator", locator + "@content", value, "declared", version)
                    self.strong.add(name)
            astro = re.fullmatch(r"Astro(?:\s+v(?P<version>[0-9]+(?:\.[0-9]+){0,3}))?", value.strip(), re.I)
            if astro:
                self._signal(self.components, ("Astro", "frontend_framework"), "generator", locator + "@content", value,
                             "declared", astro.group("version"))
        if tag == "link" and attrs.get("href") and "https://api.w.org/" in (attrs.get("rel") or "").split():
            value = self._asset_url(attrs["href"])
            if value:
                local = _local(self.source_url, value)
                self._signal(self.cms, "WordPress", "rest_api_link", locator + "@href", value,
                             "local" if local else "external")
                if local:
                    self.strong.add("WordPress")
        attribute, deferred = None, False
        if tag in {"script", "img", "source", "video", "audio", "input"}:
            attribute = "src"
            # LiteSpeed explicitly declares a script to load later. Preserve
            # that declaration without executing it or treating arbitrary lazy
            # attributes as resources. A normal src always takes precedence,
            # including an unsupported one; never fall back around its guards.
            if (tag == "script" and not attrs.get("src")
                    and (attrs.get("type") or "").strip().lower() == "litespeed/javascript"):
                attribute, deferred = "data-src", True
        elif tag == "link" and set((attrs.get("rel") or "").lower().split()) & {"stylesheet", "preload", "modulepreload", "icon"}:
            attribute = "href"
        if not attribute or not attrs.get(attribute):
            return
        value = self._asset_url(attrs[attribute])
        if not value:
            return
        if re.search(r"/cdn-cgi/challenge-platform/|cf-chl-", value, re.I):
            self.challenge_marker = True
        path = unquote(urlsplit(value).path)
        local = _local(self.source_url, value)
        scope = "local" if local else "external"
        asset_locator = locator + "@" + attribute
        if deferred:
            if not local or not re.search(r"/wp-(?:content|includes)/", path, re.I):
                return
            self.deferred_declarations = True
        declaration = "deferred" if deferred else None
        if not deferred and local and re.search(r"(?:^|/)_nuxt/", path) and tag in {"script", "link"}:
            self._signal(self.components, ("Nuxt", "frontend_framework"), "asset_path", asset_locator, value, scope)
        for family in ("wp-content", "wp-includes"):
            if re.search(r"/" + family + r"/", path, re.I):
                self._signal(self.cms, "WordPress", family + "_asset", asset_locator, value, scope,
                             declaration=declaration)
                if local:
                    self.families.add(family)
        component = re.search(r"/wp-content/(plugins|themes)/([a-zA-Z0-9_-]{1,100})(?:/|$)", path, re.I)
        if component:
            category = "wordpress_plugin" if component[1].lower() == "plugins" else "wordpress_theme"
            slug = component[2]
            name = _PLUGIN_NAMES.get(slug.lower(), slug)
            self._signal(self.components, (name, category), "asset_path", asset_locator, value, scope,
                         declaration=declaration)


def analyze_observation(page):
    """Return technical observations about this response only, without network I/O.

    ``not_observed`` means no supported fingerprint was found in usable complete
    HTML. ``unknown`` means the document could not support a conclusion. Neither
    state means a site is not using WordPress, and no current installation is
    inferred from a historical agency claim or an asset version parameter.
    """
    result = {
        "analyzer_version": ANALYZER_VERSION,
        "source_url": page.get("final_url") or page.get("requested_url"),
        "observed_at": page.get("fetched_at"), "title": "",
        "public_state": {"state": "not_observed", "reason": "Contenu non observé", "status": page.get("status"), "coverage": "none"},
        "cms": {"state": "unknown", "name": None, "version": None, "candidates": [], "evidence": []},
        "technologies": [],
        "limitations": ["Identification passive d'une réponse datée ; pas une preuve de l'installation actuelle.",
                        "Absence de marqueur non concluante : chemins personnalisés, cache, CDN ou architecture headless possibles.",
                        "Aucun script exécuté, aucune URL additionnelle visitée, aucun diagnostic de sécurité."],
    }
    public = result["public_state"]

    def unavailable(state, reason):
        public.update(state=state, reason=reason)
        return result

    if page.get("external_redirect"):
        return unavailable("redirected", "Destination externe non suivie ; contenu cible non observé")
    if page.get("error"):
        error = str(page["error"])[:250]
        refusal = (page.get("status") in {401, 403, 407, 429, 451} or page.get("challenge")
                   or re.search(r"robots\.txt|challenge anti-robot|accès (?:interdit|limité)|refus HTTP (?:401|403|407|429|451)", error, re.I))
        return unavailable("blocked" if refusal else "collection_error", error)
    status = page.get("status")
    if status in {401, 403, 407, 429, 451}:
        return unavailable("blocked", f"Accès limité (HTTP {status})")
    if isinstance(status, int) and status >= 400:
        # A received error response can carry CMS evidence of its own. Analyze
        # that body with the normal bounded parser while retaining the actual
        # HTTP error; no successful response or working installation is inferred.
        unavailable("http_error", f"Réponse HTTP {status} ; cause non établie")
        body = analyze_observation({**page, "status": 200})
        if body["public_state"]["state"] == "blocked":
            return unavailable("blocked", body["public_state"]["reason"])
        if body["public_state"]["state"] in {"observable", "partial"}:
            result.update(title=body["title"], cms=body["cms"], technologies=body["technologies"])
            public["coverage"] = body["public_state"]["coverage"]
            result["limitations"].extend(body["limitations"][3:])
            result["limitations"].append("Marqueurs portés par le corps d'une réponse HTTP d'erreur ; pas une preuve de rétablissement.")
        return result
    if status != 200:
        return unavailable("not_observed", "Aucune page HTTP 200 exploitable enregistrée")
    if page.get("compressed"):
        return unavailable("unsupported", "Réponse compressée non interprétée")
    if page.get("raw_expired") or not isinstance(page.get("text"), str):
        return unavailable("not_observed", "HTML absent ou expiré ; aucune nouvelle collecte")
    content_type = (page.get("content_type") or "").lower().split(";", 1)[0].strip()
    if content_type not in {"", "text/html", "application/xhtml+xml"}:
        return unavailable("unsupported", "Type de contenu non HTML")
    if not isinstance(result["source_url"], str) or len(result["source_url"]) > 4096 or _web_url(result["source_url"], "") is None:
        return unavailable("not_observed", "URL source HTTP(S) non exploitable")
    text = page["text"]
    if not text.strip():
        return unavailable("not_observed", "Réponse vide")
    parser = _Fingerprints(result["source_url"])
    if len(text) > MAX_CHARS:
        parser.limits.append("size_limit")
    try:
        parser.feed(text[:MAX_CHARS])
        parser.close()
    except _LimitReached:
        pass
    result["title"] = _clean(" ".join(parser.title_parts))
    if (parser.error_body and parser.error_message
            and re.fullmatch(r"WordPress\s*[>›»—–-]\s*(?:Erreur|Error)", result["title"], re.I)):
        parser._signal(parser.cms, "WordPress", "wordpress_error_template", "document/title + body#error-page div.wp-die-message",
                       result["title"] + " ; body#error-page ; div.wp-die-message", "declared")
    visible = _clean(" ".join(parser.visible), 4000)
    challenge_title = re.fullmatch(r"just a moment[.!…]*|attention required!?\s*\|\s*cloudflare|verify (?:that )?you are human[.!…]*|checking your browser[.!…]*|security verification|captcha", result["title"], re.I)
    if page.get("challenge") or challenge_title or (parser.challenge_marker and len(visible) < 1500 and re.search(r"verify|verifying|checking|vérifi", visible, re.I)):
        return unavailable("blocked", "Challenge anti-robot ; contenu du site non observé")
    partial = bool(page.get("truncated") or parser.limits)
    public.update(state="partial" if partial else "observable",
                  reason="Réponse ou analyse incomplète" if partial else "Page HTML observée ; le statut HTTP ne certifie pas le bon fonctionnement du site",
                  coverage="partial" if partial else "complete")
    if parser.limits:
        result["limitations"].append("Limites d'analyse atteintes : " + ", ".join(sorted(set(parser.limits))))
    if parser.deferred_declarations:
        result["limitations"].append("Ressources LiteSpeed différées déclarées dans le HTML ; chargement et exécution JavaScript non vérifiés.")
    cms = result["cms"]
    cms["candidates"] = sorted(parser.cms)
    cms["evidence"] = [evidence for name in sorted(parser.cms) for evidence in parser.cms[name]]
    detected = set(parser.strong)
    if len(parser.families) >= 2:
        detected.add("WordPress")
    if not partial:
        if len(detected) > 1:
            cms["state"] = "ambiguous"
        elif len(detected) == 1:
            cms.update(state="detected", name=next(iter(detected)))
        elif parser.families or any(e["kind"] == "wordpress_error_template" for e in parser.cms.get("WordPress", [])):
            cms.update(state="probable", name="WordPress")
        elif not parser.cms:
            cms["state"] = "not_observed"
        if cms["name"]:
            versions = {e["version"] for e in parser.cms[cms["name"]] if e.get("version")}
            if len(versions) == 1:
                cms["version"] = next(iter(versions))
            elif len(versions) > 1:
                result["limitations"].append("Versions déclarées contradictoires ; version non retenue.")
    for (name, category), evidence in sorted(parser.components.items()):
        result["technologies"].append({"name": name, "category": category, "evidence": evidence})
    if any(item["category"].startswith("wordpress_") for item in result["technologies"]):
        result["limitations"].append("Chemins d'assets de plugins/thèmes observés ; activité, installation et versions non vérifiées.")
    if any(item["category"] == "frontend_framework" for item in result["technologies"]):
        result["limitations"].append("Framework frontend observé ; ne détermine ni CMS arrière-plan ni mode de rendu statique ou serveur.")
    return result
