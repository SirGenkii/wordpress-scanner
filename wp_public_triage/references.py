"""Extract explainable agency claims and portfolio references from inert HTML.

This module performs no network requests and makes no commercial relationship
decision. A portfolio claim is evidence of what the publisher claims, never proof
of current ownership or maintenance. Every extraction retains its local context.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
import re
import unicodedata
from urllib.parse import parse_qs, urljoin, urlsplit

try:
    from .collection import normalize_url
except ImportError:  # Also usable from the legacy script/test working directory.
    from collection import normalize_url


MAX_HTML_CHARS = 1024 * 1024
MAX_NODES = 15000
MAX_DEPTH = 80
MAX_LINKS = 500
MAX_TEXT_CHARS = 120000
EXTRACTOR_VERSION = "references-20"
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_MUTED = {"script", "style", "head", "template", "noscript"}
_BOUNDARIES = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "article", "section", "div", "address", "figure", "td"}
_CHROME = {"header", "footer", "nav", "aside"}
_SOCIAL = {"facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "youtube.com", "youtu.be", "tiktok.com", "pinterest.com", "wa.me", "wordpress.org", "maps.app.goo.gl", "maps.google.com", "maps.google.fr", "goo.gl"}
_PORTFOLIO = re.compile(r"(?<![a-z0-9])(?:portfolio|realisations?|references?|projets?|projects?|case[- ]?stud(?:y|ies)|etudes?[- ]de[- ]cas|nos[- ]clients|our[- ]work)(?![a-z0-9])", re.I)
_PORTFOLIO_SEGMENTS = {"portfolio", "realisations", "realisation", "references", "reference", "projets", "projet", "projects", "project", "work", "works", "case-studies", "case-study", "etudes-de-cas", "nos-clients", "our-work", "our-clients", "nos-realisations", "nos-references", "nos-projets"}
_PORTFOLIO_HEADING = re.compile(r"(?:(?:decouvrez|decouvrir|voir|quelques)\s+)?(?:(?:nos|mes|notre|our)\s+)?(?:(?:derniers|dernieres|recents|recentes|latest)\s+)?(?:portfolio|realisations?|references?|projets?|projects?|clients?|work|case studies|etudes? de cas)(?:\s+(?:clients?|recents|recentes|selectionnes|selectionnees))?", re.I)
_QUALIFICATION_SEGMENTS = {"contact", "mentions-legales", "a-propos", "qui-sommes-nous", "about", "agence", "services", "service", "expertises", "expertise", "prestations", "prestation", "wordpress"}
_EDITORIAL_HEADING = re.compile(r"^(?:(?:les?\s+)?\d+\s+(?:meilleur(?:e)?s?\s+)?agences?\b|(?:(?:les?|un|une|nos|notre|\d+)\s+)?(?:comment\b|pourquoi\b|quand\b|quel(?:le)?s?\b|guides?\b|conseils?\b|comparati[fs]\b|comparaison\b|meilleur(?:e)?s?\b|choisir\b|verifiez\b|demandez\b))", re.I)
_EDITORIAL_PATH = re.compile(r"(?:^|/)(?:comment-|guide-|conseils?-|comparatif-|meilleur(?:e)?s?-)", re.I)
_BLOG = re.compile(r"(?:^|/)(?:blog|actualites?|news|articles?|guides?|tutoriels?)(?:/|$)", re.I)
_CARD = re.compile(r"(?:^|[\s_-])(?:card|tile|portfolio-item|project-item|reference-item|realisation-item|work-item|case-study|client-item)(?:$|[\s_-])", re.I)
_CLIENT_SECTION = re.compile(r"(?:^|[\s_-])(?:nos[-_ ]?)?clients?(?:$|[\s_-])", re.I)
_VENDOR = re.compile(r"partenaires?|partners?|hebergeur|hebergement|hosting|powered[- ]by|credits?|fournisseurs?|sponsors?|outils?[- ](?:utilises|recommandes)", re.I)
_DEMO = re.compile(r"\b(?:demo|demonstration|preview|maquette|template|staging|preproduction|bac[- ]a[- ]sable)\b", re.I)
_VISIT = re.compile(r"\b(?:visiter|voir|decouvrir|acceder|visit|view|voir le projet|en savoir plus|read more|decouvrir le projet|site (?:web|internet|du client|de notre client)|site officiel)\b", re.I)
_OFFER = re.compile(r"\b(?:creation|creons|creer|concevons|conception|developpement|developpons|developpeur|refonte|maintenance|maintenons|reparation|depannage|specialis(?:e|ee|es|ees|ation)|expert(?:s|ise)?|prestation|services?|agence)\b", re.I)
_PROJECT_SERVICE = re.compile(r"\b(?:creation|creons|conception|concevons|developpement|developpons|refonte|maintenance|reparation|depannage|realisation)\b", re.I)
_WEB_TARGET = r"(?:\bweb(?:sites?|design)?\b|(?<!sur )(?<!sur-)\bsites?\b)"
_CREATION = re.compile(r"(?:creati(?:on|ons)|cre(?:e|ee|es|ees|ons)|conception|refonte|developpement|developpons).{0,90}" + _WEB_TARGET + r"|" + _WEB_TARGET + r".{0,70}(?:creati(?:on|ons)|conception|refonte|developpement)", re.I)
_TECHNICAL_CITATION = re.compile(r"^(?:(?:le|la|les|un|une|notre|du|des)\s+)?(?:themes?|plugins?|extensions?)\s+wordpress\b", re.I)
_USEFUL_RESOURCES = re.compile(r"(?:nos\s+)?ressources?\s+utiles?|(?:our\s+)?useful\s+resources?", re.I)
_BIOGRAPHICAL_PREFIX = re.compile(r"\b(?:fondateur|fondatrice|cofondateur|cofondatrice|createur|creatrice)\s+(?:de|du|d['’])\s*$|\b(?:co[- ]?)?founder\s+of\s*$", re.I)
_MAINTENANCE = re.compile(r"\bmaintenance\b|\bmainten(?:ance|ons|u|ue)\b", re.I)
_SEO = re.compile(r"\bseo\b|referencement|optimisation.{0,35}moteurs", re.I)
_CTA_HEADING = re.compile(r"^(?:besoin d['’ ]aide|parlons de votre projet|contactez[- ]nous|nous contacter|estimez votre projet|votre site pourrait etre le prochain)\b", re.I)
_TEAM = re.compile(r"(?:^|[\s_-])(?:team|equipe|expert-grid|author-bio|bio|founder|fondateur)(?:$|[\s_-])", re.I)
_SHOWCASE = re.compile(r"(?:sites?|projets?).{0,90}(?:concu|developpe).{0,90}(?:pour|afin de).{0,35}(?:montrer|illustrer|presenter).{0,35}(?:notre|leur|une|l['’])?\s*approche", re.I)
_FICTIONAL_DEMO = re.compile(r"^(?:ces|les|des)\s+sites?\s+de\s+demonstration\s+(?:presentent|illustrent|representent)\s+des\s+entreprises?\s+fictives?\b", re.I)
_GENERIC_NAMES = {"le projet", "notre projet", "ce projet", "le contexte", "notre contexte", "enjeux", "enjeux du projet", "enjeux de ce projet", "the project", "project context"}
_RELATION_ACTION = r"\b(?:creati(?:on|ons)|cre(?:e|ee|es|ees|ons)|conception|refonte|developpement|developp(?:e|ee|es|ees|ons)|realis(?:ation|e|ee|es|ees|ons))\b"
_RELATION_TARGET = (r"\bsites?(?:\s+(?:web|internet))?\s+intranets?\b|\bintranets?\b|"
                    r"\bconfigurateurs?(?:\s+(?:de\s+)?produits?)?\b|"
                    r"\b(?:sites?\s+(?:e[- ]?commerce|marchands?)|boutiques?\s+(?:en\s+ligne|e[- ]?commerce)|e[- ]?commerce)\b|" + _WEB_TARGET)
_ACTION_TARGET = re.compile(r"(?P<action>" + _RELATION_ACTION + r")[^.!?;]{0,90}?(?P<target>" + _RELATION_TARGET + r")", re.I)
_TARGET_ACTION = re.compile(r"(?P<target>" + _RELATION_TARGET + r")[^.!?;]{0,70}?(?P<action>" + _RELATION_ACTION + r")", re.I)
_DESIGN = re.compile(r"\b(?:design|designer|ux|ui|ergonomie|ergonomique)\b", re.I)


def _clean(text: str, limit: int = 8000) -> str:
    return " ".join(text.split())[:limit]


def _fold(text: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(char))


@dataclass(eq=False)
class _Node:
    tag: str
    attrs: dict[str, str]
    parent: _Node | None
    locator: str
    hidden: bool = False
    children: list = field(default_factory=list)
    text: str = ""

    def descendants(self):
        pending = list(reversed(self.children))
        while pending:
            child = pending.pop()
            if isinstance(child, _Node):
                yield child
                pending.extend(reversed(child.children))

    def ancestors(self):
        node = self
        while node:
            yield node
            node = node.parent

    @property
    def semantic(self):
        return _fold(" ".join(self.attrs.get(key, "") for key in ("id", "class", "role", "itemprop")))


class _ParsingLimit(Exception):
    pass


class _Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("document", {}, None, "")
        self.stack = [self.root]
        self.nodes = []
        self.anchors = []
        self.title_parts = []
        self.text_chars = 0
        self.limits = []
        self.script_count = 0
        self.noscript_parts = []

    def handle_starttag(self, tag, attrs):
        if len(self.nodes) >= MAX_NODES or len(self.stack) >= MAX_DEPTH:
            self.limits.append("nodes" if len(self.nodes) >= MAX_NODES else "depth")
            raise _ParsingLimit
        # Common optional closing tags otherwise merge adjacent portfolio cards.
        if tag in {"p", "li"} and self.stack[-1].tag == tag:
            self.stack.pop()
        attributes = {key: value or "" for key, value in attrs}
        parent = self.stack[-1]
        position = 1 + sum(isinstance(child, _Node) and child.tag == tag for child in parent.children)
        style = re.sub(r"\s+", "", attributes.get("style", "")).lower()
        hidden = parent.hidden or tag in _MUTED or "hidden" in attributes or attributes.get("aria-hidden") == "true" or "display:none" in style or "visibility:hidden" in style
        node = _Node(tag, attributes, parent, parent.locator + "/" + tag + "[" + str(position) + "]", hidden)
        parent.children.append(node)
        self.nodes.append(node)
        if tag == "a":
            if len(self.anchors) < MAX_LINKS:
                self.anchors.append(node)
            elif "links" not in self.limits:
                self.limits.append("links")
        if tag == "script":
            self.script_count += 1
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if any(node.tag == "title" for node in self.stack):
            self.title_parts.append(data[:500])
        if any(node.tag == "noscript" for node in self.stack):
            self.noscript_parts.append(data[:1000])
        if not self.stack[-1].hidden:
            self.text_chars += len(data)
            if self.text_chars > MAX_TEXT_CHARS:
                self.limits.append("text")
                raise _ParsingLimit
            self.stack[-1].children.append(data)

    def finish(self):
        for node in reversed([self.root] + self.nodes):
            if node.hidden:
                continue
            parts = [child.text if isinstance(child, _Node) else child for child in node.children]
            if node.tag == "img" and node.attrs.get("alt"):
                parts.append(node.attrs["alt"])
            node.text = _clean(" ".join(parts), MAX_TEXT_CHARS if node is self.root else 8000)


def _in_chrome(node: _Node) -> bool:
    return any(ancestor.tag in _CHROME or ancestor.attrs.get("role") in {"navigation", "contentinfo", "banner"} for ancestor in node.ancestors())


def _first_heading(node: _Node) -> str:
    return next((child.text for child in node.descendants() if child.tag in {"h1", "h2", "h3", "h4"} and child.text and not child.hidden), "")


def _is_card(node: _Node) -> bool:
    if node.tag in {"article", "figure", "li"} or _CARD.search(node.semantic):
        return True
    # A whole linked visual card often has no conventional CSS class. Its
    # accessible label or emphasized title belongs to this link, not its grid.
    if node.tag == "a" and len(node.text) <= 1500:
        children = list(node.descendants())
        visual = any((child.tag == "img" or "background-image" in child.attrs.get("style", "").lower()) and not child.hidden for child in children)
        label = node.attrs.get("aria-label") or any(child.tag in {"b", "strong", "h2", "h3", "h4"} and child.text and not child.hidden for child in children)
        return bool(visual and label)
    return False


def _absolute_link_hosts(node: _Node):
    hosts = set()
    for child in node.descendants():
        href = child.attrs.get("href", "")
        if child.tag == "a" and href.startswith(("http://", "https://")):
            try:
                hosts.add((urlsplit(href).hostname or "").lower())
            except ValueError:
                continue
    return hosts


def _context_node(node: _Node) -> _Node:
    """Prefer one card, never a neighboring card or the whole portfolio grid."""
    if _is_card(node):
        return node
    ancestors = list(node.ancestors())
    for ancestor in ancestors[1:]:
        if _is_card(ancestor) and len(ancestor.text) <= 4500:
            return ancestor
        if ancestor.tag in {"main", "body", "html", "document"}:
            break
        if ancestor.tag in {"div", "section"} and _first_heading(ancestor) and len(ancestor.text) <= 1800:
            # A collection with several cards is not one local attribution context.
            card_children = [child for child in ancestor.descendants() if _is_card(child)
                             and (child.tag != "li" or _first_heading(child)
                                  or _CARD.search(child.semantic))]
            absolute_hosts = _absolute_link_hosts(ancestor)
            screenshots_only = (card_children and all(child.tag == "figure" for child in card_children)
                                and len(absolute_hosts) <= 1)
            if len(card_children) <= 1 or screenshots_only:
                return ancestor
    for ancestor in ancestors[1:]:
        if ancestor.tag in _BOUNDARIES and ancestor.text:
            return ancestor
    return node


def _portfolio_heading(text: str) -> bool:
    folded = _fold(_clean(text))
    return bool(_PORTFOLIO_HEADING.fullmatch(folded) or re.fullmatch(r"(?:des|les|quelques)\s+(?:sites?|projets?)\s+que\s+nous\s+avons\s+(?:crees?|realises?|developpes?)", folded))


def _portfolio_semantic(node: _Node) -> bool:
    # A class such as project-contact is not a portfolio marker. Conversely a
    # bounded grid marker can establish a local section without inspecting all
    # prose of the enclosing article or page.
    for token in node.semantic.split():
        token = token.replace("_", "-")
        if token in _PORTFOLIO_SEGMENTS or _CLIENT_SECTION.fullmatch(token):
            return True
        if re.fullmatch(r"(?:portfolio|realisations?|references?|projets?|projects?|clients?|work)-(?:grid|section|list|wrapper|container|items)", token):
            return True
    return False


def _portfolio_path(path: str):
    parts = [piece for piece in _fold(path).split("/") if piece]
    indices = [index for index, piece in enumerate(parts) if piece in _PORTFOLIO_SEGMENTS]
    # These terminal service labels are portfolio filters, not client names.
    category = bool(indices and len(parts) == indices[-1] + 2 and parts[-1] in {
        "refonte", "migration", "formation", "tma", "infogerance", "seo", "ux-ui", "accessibilite",
        "optimisation-des-performances", "specifications-fonctionnelles-et-techniques", "conception-et-cadrage",
    })
    return bool(indices), bool(indices and indices[-1] < len(parts) - 1 and not category)


def _editorial_path(path: str) -> bool:
    folded = _fold(path)
    # Explicit case-study routes can live under a CMS's news/blog tree. A
    # generic article mentioning a project still remains editorial.
    explicit_case = re.search(r"(?:^|/)(?:case-stud(?:y|ies)|etudes?-de-cas)/[^/]+", folded)
    return bool((_BLOG.search(folded) or _EDITORIAL_PATH.search(folded)) and not explicit_case)


def _qualification_link(path: str, anchor: str) -> bool:
    parts = [piece for piece in _fold(path).split("/") if piece]
    if any(piece in _QUALIFICATION_SEGMENTS for piece in parts):
        return True
    if any(re.match(r"(?:agence|creation|refonte|maintenance|depannage|developpement|services?|expertises?|prestations?|audit)-", piece) for piece in parts):
        return True
    return bool(re.fullmatch(r"(?:notre agence|nos services|nos expertises|contact|nous contacter|a propos|qui sommes.nous)", _fold(anchor)))


def _section_marker(node: _Node, pattern: re.Pattern) -> bool:
    for ancestor in node.ancestors():
        if pattern is _PORTFOLIO:
            if _portfolio_semantic(ancestor):
                return True
            if ancestor.tag in {"section", "article", "figure", "li"} or _is_card(ancestor):
                if _portfolio_heading(_first_heading(ancestor)):
                    return True
        else:
            if pattern.search(ancestor.semantic):
                return True
            if ancestor.tag in {"section", "article", "figure", "li"} or _is_card(ancestor):
                if pattern.search(_fold(_first_heading(ancestor))):
                    return True
        if ancestor.tag in {"body", "html", "document"}:
            break
    return False


def _reference_area(node: _Node, role: str) -> bool:
    """Client/project content must not silently become a publisher qualification."""
    if _in_chrome(node):
        return False
    return (role == "project" or _section_marker(node, _PORTFOLIO)
            or (role == "portfolio" and any(_is_card(ancestor) for ancestor in node.ancestors())))


def _link(node: _Node, page_url: str):
    href = node.attrs.get("href", "")
    if not href or href.startswith("#") or re.match(r"\s*(?:mailto|tel|javascript|data|ftp):", href, re.I):
        return None
    try:
        resolved = urljoin(page_url, href)
        fetch_url = normalize_url(resolved)
    except (ValueError, UnicodeError):
        return None
    return {"href": href, "url": resolved, "fetch_url": fetch_url,
            "anchor": _clean(node.text, 300), "locator": node.locator}


def _same_navigation_host(left: str, right: str) -> bool:
    # This is a navigation boundary, not a persistent identity merge.
    return (urlsplit(left).hostname or "").removeprefix("www.") == (urlsplit(right).hostname or "").removeprefix("www.")


def _resource_path_reason(url: str, anchor: str = "", link_node: _Node | None = None):
    """Recognize specific review/share endpoints, never blacklist a company."""
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.lower()
    if host == "waze.com" and parsed.path in {"/ul", "/ul/"}:
        try:
            navigation = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=100)
        except ValueError:
            navigation = {}
        words = _fold(anchor)
        directions = re.search(r"\bitineraire\b|\bnous\s+(?:rejoindre|retrouver)\b|\bs['’]y\s+rendre\b", words)
        postal_address = (re.search(r"\b[0-9]{1,4}\s+(?:rue|avenue|av\.?|boulevard|bd\.?|route|place|chemin|impasse)\s+", words)
                          and re.search(r"\b[0-9]{5}\b", words))
        if (len(navigation.get("q", [])) == 1 and navigation["q"][0].strip()
                and navigation.get("navigate") == ["yes"] and (directions or postal_address)):
            return "navigation_map_resource"
    # This exact BFF endpoint displays an EcoIndex score for the case study.
    # Its url query remains opaque evidence, never a new discovery or fetch
    # permission. Roots, other routes and an ordinary client CTA stay eligible.
    badge = _fold(anchor)
    if ((parsed.hostname or "").lower() == "bff.ecoindex.fr"
            and parsed.path == "/redirect/" and re.search(r"(?:^|&)url=", parsed.query)
            and re.search(r"\becoindex\b", badge) and re.search(r"\b(?:score|badge)\b", badge)):
        return "ecoindex_score_badge_resource"
    if (host == "websitecarbon.com" and re.fullmatch(r"/website/[a-z0-9][a-z0-9-]*/", parsed.path)
            and link_node is not None and link_node.parent is not None
            and "carbon-badge-official" in link_node.attrs.get("class", "").split()
            and "eco-score-card" in link_node.parent.attrs.get("class", "").split()
            and re.fullmatch(r"(?:a\+?|b|e)\s+[0-9]+(?:[.,][0-9]+)?\s*g\s*co2\s+par\s+visite", badge)):
        return "websitecarbon_score_badge_resource"
    # A published Cloudflare Stream watch/embed URL is a video resource, even
    # when its card has a client name or a misleading "visit" anchor. Preserve
    # it as ignored evidence; do not blacklist roots or similar company names.
    if (host.endswith(".cloudflarestream.com")
            and re.fullmatch(r"/[0-9a-f]{32}/(?:watch|iframe)/?", path)):
        return "video_player_resource"
    if ((host == "vimeo.com" and re.fullmatch(r"/[1-9][0-9]{0,11}/?", path))
            or (host == "player.vimeo.com" and re.fullmatch(r"/video/[1-9][0-9]{0,11}/?", path))):
        return "video_player_resource"
    if host in {"google.com", "google.fr"} and path.rstrip("/") == "/search":
        keys = set()
        for value in (parsed.query, parsed.fragment):
            try:
                keys.update(key.lower() for key in parse_qs(value, keep_blank_values=True, max_num_fields=100))
            except ValueError:
                continue
        if "lrd" in keys:
            return "review_search_resource"
    if host in {"sortlist.fr", "sortlist.com"} and re.match(r"^/(?:[a-z]{2}/)?agency/[^/]+", path):
        return "review_profile_resource"
    if (host in {"trustpilot.com", "trustpilot.fr"} or host.endswith(".trustpilot.com")) and re.match(r"^/review/[^/]+", path):
        return "review_profile_resource"
    if host == "addtoany.com" and path.startswith("/add_to/"):
        return "sharing_resource"
    if host == "php.net" and re.match(r"^/releases/[0-9]+(?:\.[0-9]+){0,2}/[a-z]{2}\.php$", path):
        return "technical_release_resource"
    if host == "francenum.gouv.fr" and re.match(r"^/activateurs/[^/]+", path):
        return "professional_profile_resource"
    return None


def _linked_card_name(context: _Node, link: _Node | None = None) -> str:
    """A short card-name corroborated by its own visible logo, within one card.

    A generic image alt or a long clickable description is not an identity. If a
    link is supplied it must contain both labels; another link in that card does
    not borrow the visual card's attribution.
    """
    if not _CARD.search(context.semantic):
        return ""
    area = link or context
    children = list(area.descendants())
    names = [child.text for child in children if not child.hidden
             and re.search(r"(?:^|[\s])card-name(?:$|[\s])", child.semantic)
             and 0 < len(child.text) <= 160]
    unique = {_fold(_clean(name)): _clean(name) for name in names}
    if len(unique) != 1:
        return ""
    folded, name = next(iter(unique.items()))
    if folded in _GENERIC_NAMES:
        return ""
    for child in children:
        if child.tag != "img" or child.hidden:
            continue
        alt = re.sub(r"^logo\s+(?:de\s+)?", "", _clean(child.attrs.get("alt", "")), flags=re.I).strip()
        logo = bool(re.match(r"^logo\b", _fold(child.attrs.get("alt", ""))))
        for ancestor in child.ancestors():
            if ancestor is context:
                break
            logo |= bool(re.search(r"(?:^|[\s_-])logo(?:$|[\s_-])", ancestor.semantic))
        if logo and _fold(alt) == folded:
            return name
    return ""


def _name(context: _Node, anchor: str = "", fallback: str = "") -> str:
    heading = _first_heading(context)
    local_labels = []
    if context.tag == "a" and _is_card(context):
        local_labels = [context.attrs.get("aria-label", "")]
        local_labels.extend(child.text for child in context.descendants()
                            if child.tag in {"b", "strong"} and not child.hidden)
    choices = [heading, *local_labels, _linked_card_name(context), anchor, fallback]
    for choice in choices:
        choice = re.sub(r"^logo\s+(?:de\s+)?", "", _clean(choice, 160), flags=re.I).strip()
        # Decorative arrows/punctuation must not turn a plain CTA into a name.
        # This normalizes only comparison; retained names keep their exact text.
        folded = re.sub(r"^[\W_]+|[\W_]+$", "", _fold(choice))
        if folded in _GENERIC_NAMES or re.fullmatch(r"(?:voir|visiter|decouvrir|visit|view)\s+(?:(?:le|la|les|notre|ce|the)\s+)?(?:site(?:\s+(?:web|internet|officiel))?|boutique|configurateur|projet|en ligne)", folded):
            continue
        if _CTA_HEADING.search(folded) or re.search(r"^(?:nos|mes|notre|our)\s+(?:portfolio|realisations|references|projets|clients)\b", folded):
            continue
        if re.search(r"^(?:\d+[.)]\s*)?(?:verifiez\b|demandez\b|examinez\b|consultez\b|comment\b|conseils?\b|portfolio et realisations)", folded):
            continue
        if choice and not _PORTFOLIO.fullmatch(folded) and not re.fullmatch(r"(?:nos|mes|our)\s+(?:realisations|references|projets|clients)|(?:decouvrir|voir|visiter|visit|view|en savoir plus|site|site web|site internet)(?:\s+(?:le|la|les|notre|ce|the|web|site|internet|projet|realisation|projets|realisations|website|project|client))*", folded):
            return re.sub(r"^logo\s+(?:de\s+)?", "", choice, flags=re.I).strip()
    return ""


def _relation(context: _Node):
    text = _fold(context.text)
    kinds, creations, designs = [], set(), set()
    scope_names = {"intranet": "intranet", "configurator": "configurator", "online_store": "ecommerce", "website": "site"}

    def scope(target):
        if "intranet" in target:
            return "intranet"
        if "configurateur" in target:
            return "configurator"
        if re.search(r"boutique|e[- ]?commerce|marchand", target):
            return "online_store"
        return "website"

    # Design of an internal tool is a precise scoped claim. A nearby "refonte"
    # must not inflate UX work into creation of the public corporate website.
    clauses = re.split(r"[.!?;]+", text)
    for clause in clauses:
        for target in re.finditer(_RELATION_TARGET, clause, re.I):
            target_scope = scope(target.group())
            nearby = clause[max(0, target.start() - 90):target.end() + 70]
            if target_scope in {"intranet", "configurator"} and _DESIGN.search(nearby):
                designs.add(target_scope)
    for clause in clauses:
        for expression in (_ACTION_TARGET, _TARGET_ACTION):
            for match in expression.finditer(clause):
                target_scope = scope(match["target"])
                # Conception/refonte can describe UX alone when this same tool
                # explicitly has a design scope. Strong creation/development
                # verbs retain their separate claim alongside that design.
                if target_scope in designs and match["action"] in {"conception", "refonte"}:
                    continue
                creations.add(target_scope)
    for target_scope in ("intranet", "configurator"):
        if target_scope in designs:
            kinds.append(scope_names[target_scope] + "_design_claim")
    for target_scope in ("intranet", "configurator", "online_store", "website"):
        if target_scope in creations:
            kinds.append(scope_names[target_scope] + "_creation_claim")
    # An explicit case label or scoped visit CTA states what is being shown,
    # without claiming that the agency developed it or the whole public site.
    labels = [context] + list(context.descendants())
    for target_scope, word in (("intranet", "intranet"), ("configurator", "configurateur")):
        if target_scope in creations or target_scope in designs:
            continue
        if any(node.tag in {"a", "h1", "h2", "h3", "h4"} and not node.hidden
               and re.fullmatch(r"(?:(?:voir|visiter|decouvrir)\s+(?:le |l['’])?)?" + word + r"(?:\s+(?:de\s+)?produit)?[\W_]*", _fold(node.text))
               for node in labels):
            kinds.append(scope_names[target_scope] + "_claim")
    if _web_maintenance(text):
        kinds.append("maintenance_claim")
    if _SEO.search(text):
        kinds.append("seo_claim")
    return kinds or ["portfolio_claim"]


def _third_party_profile_mismatch(context: _Node, url: str):
    """Keep a profile link without equating it to a declared project website.

    This observed profile endpoint needs both local project metadata and a
    different Online host. Neither a provider's root nor a neighbouring case
    supplies that evidence; no theme/demo attribution is inferred.
    """
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if (host != "naapo.net" or not re.fullmatch(r"/user/[^/]+/?", parsed.path)
            or len(context.text) > 1800):
        return None
    fields = [field for field in [context, *context.descendants()]
              if not field.hidden and field.tag in {"p", "div", "li", "dd"}
              and len(field.text) <= 300 and _context_node(field) is context]
    client = min((field for field in fields if re.fullmatch(r"client\s*:\s*\S.*", _fold(field.text))),
                 key=lambda field: len(field.text), default=None)
    if client is None:
        return None
    for field in fields:
        online = re.fullmatch(r"online\s*:\s*((?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s]*)?)",
                              _fold(field.text))
        if online:
            value = online.group(1)
            declared_host = (urlsplit(value if "://" in value else "https://" + value).hostname or "").removeprefix("www.")
            if declared_host and declared_host != host:
                return {"kind": "third_party_profile", "declared_online": field.text,
                        "declared_host": declared_host, "linked_profile_host": host,
                        "locator": field.locator, "client_label": client.text}
    return None


def _narrative_citation(node: _Node, anchor: str, url: str = ""):
    """Recognize narrow inline resources without excluding a client's brand.

    A technology article names an artifact. A biography can name the person's
    other company without claiming any work on that company's site. Their real
    project CTA and explicit local creation/maintenance claims remain eligible.
    """
    paragraph = next((ancestor for ancestor in node.ancestors() if ancestor.tag == "p"), None)
    if paragraph is None:
        return None
    paragraph_text = _fold(paragraph.text)
    parsed = urlsplit(url)
    # A dated WordPress.tv talk cited inside the case narrative documents the
    # project. The platform's corporate root and unrelated routes remain valid
    # targets of an explicit client case; neither the host nor "conference"
    # alone excludes a link.
    if ((parsed.hostname or "").lower().removeprefix("www.") == "wordpress.tv"
            and re.fullmatch(r"/[0-9]{4}/[0-9]{2}/[0-9]{2}/[^/]+/?", parsed.path)
            and re.search(r"\b(?:conference|video|talk)\b", paragraph_text)):
        return "conference_video_citation"
    if _VISIT.search(_fold(anchor)):
        return None
    if _TECHNICAL_CITATION.search(_fold(anchor)):
        return "technical_resource_citation"
    preceding = []
    pending = list(reversed(paragraph.children))
    while pending:
        child = pending.pop()
        if child is node:
            break
        if isinstance(child, str):
            preceding.append(child)
        else:
            pending.extend(reversed(child.children))
    prefix = _fold(" ".join(preceding))
    # The paragraph can describe work on the client's site while an inline
    # link names the SEO tool used for that work. Do not attribute the whole
    # paragraph's creation claim to the tool publisher. A separate visit CTA
    # and ordinary client/brand links remain eligible.
    if ((parsed.hostname or "").lower().removeprefix("www.") == "yoast.com"
            and parsed.path.rstrip("/") in {"", "/get-yoast-seo-premium"}
            and re.fullmatch(r"yoast(?:\s+seo)?", _fold(anchor))
            and re.search(r"\b(?:parametrage|optimisation)[^.!?;]{0,140}\b(?:seo|referencement(?:\s+naturel)?)[^.!?;]{0,60}\b(?:via|avec)\s*$", prefix)):
        return "seo_tool_citation"
    # A label's criteria page explains the client's certification context,
    # not a project for the institution publishing those criteria. Require
    # both the local label prefix and that documentary route.
    if (re.search(r"\blabel\s*[«“\"'‘]?\s*$", prefix)
            and re.search(r"(?:^|/)criteres-du-label(?:[-/]|$)", _fold(parsed.path))):
        return "label_criteria_citation"
    if (re.search(r"\bplateforme\b", paragraph_text)
            and re.search(r"\bconsultez\s+(?:leurs|l\s+eurs)\s+services\s+pour\s+votre\b", paragraph_text)
            and not set(_relation(paragraph)) & {"site_creation_claim", "ecommerce_creation_claim", "maintenance_claim"}):
        return "platform_recommendation_citation"
    if (_BIOGRAPHICAL_PREFIX.search(prefix)
            and not set(_relation(paragraph)) & {"site_creation_claim", "maintenance_claim"}):
        return "biographical_third_party_citation"
    return None


def _web_maintenance(text: str) -> bool:
    # An industrial client can describe maintenance of machines or fleets while
    # the agency separately discusses its website. Require the same phrase to
    # connect maintenance to the web service, not merely both words on the page.
    for word in _MAINTENANCE.finditer(text):
        nearby = text[max(0, word.start() - 55):word.end() + 70]
        industrial = re.search(r"chaines? de maintenance|maintenance (?:lourde|industrielle|mecanique)|equipes? de maintenance|maintenance.{0,20}(?:engins|machines|flotte|equipements)", nearby)
        explicit_web = re.search(r"maintenance\s+(?:(?:technique|corrective|preventive|evolutive)\s+)?(?:de |du |des |d['’]un |d['’]une |de notre |de leur |notre |leur |sur |pour )?(?:sites?|wordpress|woocommerce|application web)\b|(?:sites?|wordpress|woocommerce|application web).{0,30}(?:contrat de |en |sous )maintenance", nearby)
        contract = re.search(r"contrat de maintenance.{0,35}(?:web|site|wordpress|woocommerce)|maintenance.{0,35}(?:wordpress|woocommerce)", nearby)
        if (explicit_web and not industrial) or contract:
            return True
    return False


def _useful_resource_area(node: _Node) -> bool:
    """A locally labelled resource block is separate from its sibling cases.

    Some publishers use a paragraph instead of a heading for this label. Only
    direct labels in the local block count, so a heading nested in another card
    cannot exclude a genuine adjacent client reference.
    """
    for ancestor in node.ancestors():
        if ancestor.tag in {"main", "body", "html", "document"}:
            break
        if ancestor.tag in {"article", "section", "div", "li"}:
            if any(isinstance(child, _Node) and not child.hidden
                   and child.tag in {"h1", "h2", "h3", "h4", "p", "strong"}
                   and _USEFUL_RESOURCES.fullmatch(_fold(child.text))
                   for child in ancestor.children):
                return True
            if _is_card(ancestor):
                break
    return False


def _non_reference_area(node: _Node) -> bool:
    if _useful_resource_area(node):
        return True
    for ancestor in node.ancestors():
        if ancestor.tag == "form" or ancestor.attrs.get("role") == "dialog" or _TEAM.search(ancestor.semantic):
            return True
        if ancestor.tag in {"article", "section", "div", "aside"} and _CTA_HEADING.search(_fold(_first_heading(ancestor))):
            return True
        if ancestor.tag in {"main", "body", "html", "document"}:
            break
    return False


def _showcase_area(node: _Node):
    for ancestor in node.ancestors():
        if ancestor.tag in {"section", "article", "div"}:
            # Restrict the evidence to the beginning of this local area. Reading
            # all page text would also downgrade an unrelated client case.
            introductory = _clean(ancestor.text, 650)
            if _SHOWCASE.search(_fold(introductory)):
                return introductory
            if ancestor.tag == "section":
                # A sibling section's presentation does not qualify this one.
                return None
        if ancestor.tag in {"main", "body", "html", "document"}:
            break
    return None


def _fictional_demo_area(node: _Node):
    """A publisher's explicit local disclosure, not a demo word or a domain.

    The introductory paragraph can precede several cards in one section. A
    disclosure inside another card, a quote or a nested section cannot qualify
    this link. Keep the statement and its locator as a publisher claim.
    """
    for ancestor in node.ancestors():
        if ancestor.tag in {"main", "body", "html", "document"}:
            break
        if ancestor.tag in {"section", "article", "div"}:
            introductory = _fold(_clean(ancestor.text, 650))
            if (re.search(r"\bsites? de demonstration\b", introductory)
                    and re.search(r"\bentreprises? fictives?\b", introductory)):
                for paragraph in ancestor.descendants():
                    if (paragraph.tag != "p" or paragraph.hidden or len(paragraph.text) > 500
                            or not _FICTIONAL_DEMO.search(_fold(paragraph.text))):
                        continue
                    local = True
                    for parent in list(paragraph.ancestors())[1:]:
                        if parent is ancestor:
                            break
                        if (parent.tag in {"section", "article", "figure", "li", "blockquote", "q", "pre", "code"}
                                or _is_card(parent)):
                            local = False
                            break
                    if local:
                        return {"excerpt": paragraph.text, "locator": paragraph.locator}
            if ancestor.tag == "section":
                return None
    return None


def _presentation(ref: dict, node: _Node):
    fictional_demo = _fictional_demo_area(node)
    evidence = fictional_demo["excerpt"] if fictional_demo else _showcase_area(node)
    if evidence:
        service_kinds = [kind for kind in ref.get("relationship_kinds", []) if kind != "portfolio_claim"]
        ref.update(state="ambiguous", relationship_kind="showcase_claim", relationship_kinds=["showcase_claim", *service_kinds],
                   commercial_relationship="unknown", presentation_evidence=evidence)
        if fictional_demo:
            ref.update(presentation_reason="explicit_fictional_demo",
                       presentation_locator=fictional_demo["locator"])
    return ref


def _service_date(context: _Node):
    for child in context.descendants():
        if child.tag == "time":
            candidate = child.attrs.get("datetime", "") or child.text
            if re.match(r"(?:19|20)\d{2}(?:-\d{2}(?:-\d{2})?)?$", candidate.strip()):
                return candidate.strip()
    match = re.search(r"(?:annee\s*:?|livr[e\w ]{0,20}|realise[\w ]{0,20}|mis en ligne[\w ]{0,20}|date\s*:)\s*((?:19|20)\d{2})\b", _fold(context.text))
    return match.group(1) if match else None


def _offer_evidence(document: _Document, page_url: str, role: str):
    if role == "client" or _editorial_path(urlsplit(page_url).path):
        return []
    evidence, seen = [], set()
    for node in document.nodes:
        if node.hidden or node.tag not in {"p", "li", "h1", "h2", "h3", "h4", "div"} or _in_chrome(node):
            continue
        if node.tag == "div" and any(isinstance(child, _Node) and child.tag in _BOUNDARIES for child in node.children):
            continue
        text = _fold(node.text)
        project_content = _reference_area(node, role)
        for word in re.finditer(r"\bwordpress\b", text):
            nearby = text[max(0, word.start() - 110):word.end() + 110]
            if not _OFFER.search(nearby) or re.search(r"\b(?:guide|tutoriel|article|comment|definition|qu.est.ce)\b", nearby):
                continue
            if project_content and (not _PROJECT_SERVICE.search(nearby) or re.search(r"(?:notre|le|ce) client.{0,80}(?:propose|offre|assure|realise|specialis)", nearby)):
                continue
            excerpt = _clean(node.text, 550)
            if excerpt and excerpt not in seen:
                kind = "project_service_claim" if project_content else "service_offer_claim"
                evidence.append({"excerpt": excerpt, "locator": node.locator, "kind": kind})
                seen.add(excerpt)
            break
    return evidence[:30]


def _location_evidence(document: _Document, city: str, role: str):
    if role in {"client", "project"}:
        return []
    evidence, seen = [], set()
    city_pattern = re.compile(r"(?<!\w)" + re.escape(_fold(city)) + r"(?!\w)")
    for node in document.nodes:
        if node.hidden or node.tag not in {"p", "li", "address", "h1", "h2", "div", "span"}:
            continue
        if _reference_area(node, role):
            # A client's address in a project card is not the agency's address.
            continue
        if node.tag in {"div", "span"} and any(isinstance(child, _Node) and child.tag in _BOUNDARIES for child in node.children):
            continue
        text = _fold(node.text)
        if not city_pattern.search(text):
            continue
        address = node.tag == "address" or re.search(r"\b\d{5}\s+" + re.escape(_fold(city)) + r"\b", text) or re.search(r"\b\d{1,4}\s+(?:rue|avenue|boulevard|place|quai|allee|impasse|cours|chemin)\b", text)
        service = re.search(r"interven|desserv|partout|zone|nos clients|vos clients|accompagn|couvr|rayonn", text)
        kind = "address" if address else "service_area" if service else "ambiguous"
        excerpt = _clean(node.text, 550)
        if (excerpt, kind) not in seen:
            evidence.append({"excerpt": excerpt, "locator": node.locator, "kind": kind})
            seen.add((excerpt, kind))
    return evidence[:30]


def extract_page(url: str, html: str, city: str = "Lyon", role: str = "agency", cities=None) -> dict:
    """Return bounded observations and attribution proposals for one HTML page.

    ``url`` is the observed final URL. ``role`` is a crawl hint, not evidence of a
    client relationship. The caller persists observation dates and source chains.
    Neither a WordPress asset nor an agency's own CMS qualifies its service offer.
    """
    if role not in {"agency", "portfolio", "project", "client"}:
        raise ValueError("Rôle de page inconnu")
    if cities is not None and (not isinstance(cities, (list, tuple)) or not 1 <= len(cities) <= 3
                               or any(not isinstance(value, str) or not value.strip() or len(value) > 100 for value in cities)):
        raise ValueError("Indiquer de une à trois villes de recherche")
    searched_cities = list(dict.fromkeys(value.strip() for value in cities)) if cities is not None else [city]
    normalize_url(url)
    document = _Document()
    if len(html) > MAX_HTML_CHARS:
        html = html[:MAX_HTML_CHARS]
        document.limits.append("html")
    try:
        document.feed(html)
        document.close()
    except _ParsingLimit:
        pass
    document.finish()
    title = _clean(" ".join(document.title_parts), 300)
    h1 = next((node.text for node in document.nodes if node.tag == "h1" and not node.hidden), "")
    path = _fold(urlsplit(url).path)
    inferred_role = role
    portfolio_path, project_path = _portfolio_path(path)
    editorial = _editorial_path(path) or bool(_EDITORIAL_HEADING.search(_fold(h1)) or _EDITORIAL_HEADING.search(_fold(title)))
    portfolio_heading = _portfolio_heading(h1)
    # A crawl role is a hint. Re-evaluating old observations must not preserve a
    # mistaken portfolio label on an advice article or contact page.
    if role == "portfolio" and not (portfolio_path or portfolio_heading):
        inferred_role = "agency"
    if role == "project" and re.search(r"(?:^|/)(?:(?:contact|mentions-legales|politique-de-confidentialite)(?:/|$)|audit(?:-|/))", path):
        inferred_role = "agency"
    if role == "project" and portfolio_path and not project_path:
        inferred_role = "portfolio"
    if role == "agency" and (portfolio_path or portfolio_heading) and not editorial:
        inferred_role = "portfolio"
    page_is_portfolio = inferred_role in {"portfolio", "project"} and not editorial
    internal, references, ignored = [], [], []
    referenced_contexts = set()
    score_badge_contexts = set()
    unresolved_keys = set()
    challenge = bool(re.fullmatch(r"just a moment[.!…]*|verify (?:that )?you are human[.!…]*|checking your browser[.!…]*|security verification|captcha|attention required!?\s*\|\s*cloudflare", title.strip(), re.I))
    javascript_suspected = len(document.root.text) < 150 and (document.script_count >= 3 or bool(re.search(r"javascript.{0,35}(?:enable|activ)|(?:enable|activ).{0,35}javascript", " ".join(document.noscript_parts), re.I)))
    for node in document.anchors:
        link = _link(node, url)
        if link is None:
            continue
        context = _context_node(node)
        if inferred_role == "project" and not _is_card(context):
            main = next((ancestor for ancestor in node.ancestors() if ancestor.tag == "main"), None)
            if main is not None and not any(_is_card(child) for child in main.descendants()):
                context = main
        context_text = _clean(context.text, 1000)
        link["context"] = context_text
        if node.hidden:
            ignored.append(dict(link, reason="hidden_link"))
            continue
        chrome = _in_chrome(node)
        target_path = _fold(urlsplit(link["url"]).path)
        if _same_navigation_host(url, link["url"]):
            if link["fetch_url"] == normalize_url(url) or _editorial_path(target_path):
                continue
            portfolio_target, project_target = _portfolio_path(target_path)
            if re.search(r"(?:^|/)(?:contact|mentions-legales|politique-de-confidentialite|a-propos|about)(?:/|$)", target_path):
                link["role"] = "qualification"
            elif portfolio_target or _portfolio_heading(link["anchor"]):
                link["role"] = "project" if project_target else "portfolio"
            elif _qualification_link(target_path, link["anchor"]):
                link["role"] = "qualification"
            elif (not editorial and not chrome and (page_is_portfolio or _section_marker(node, _PORTFOLIO))
                  and _is_card(context) and (_VISIT.search(_fold(link["anchor"])) or context is node
                                            or _fold(link["anchor"]) == _fold(_name(context)))):
                link["role"] = "project"
            else:
                continue
            internal.append(link)
            continue
        host = (urlsplit(link["url"]).hostname or "").lower().removeprefix("www.")
        resource = _resource_path_reason(link["url"], link["anchor"], node)
        if resource:
            ignored.append(dict(link, reason=resource))
            if (resource in {"ecoindex_score_badge_resource", "websitecarbon_score_badge_resource"}
                    and node.parent is not None and "eco-score-card" in node.parent.attrs.get("class", "").split()):
                score_badge_contexts.add(node.parent)
            continue
        if host == "web.archive.org":
            ignored.append(dict(link, reason="archive_resource"))
            continue
        if host in {"play.google.com", "apps.apple.com"}:
            ignored.append(dict(link, reason="app_store_resource"))
            continue
        if host == "calendly.com" and target_path not in {"", "/"}:
            # A publisher's scheduling profile is not its client's website.
            # The corporate root remains attributable in a genuine case study.
            ignored.append(dict(link, reason="booking_profile_resource"))
            continue
        if (host == "cssdesignawards.com" or host.endswith(".cssdesignawards.com")) and target_path.startswith("/sites/"):
            ignored.append(dict(link, reason="award_resource"))
            continue
        if host in {"malt.fr", "malt.com"} and target_path.startswith("/profile/"):
            ignored.append(dict(link, reason="professional_profile_resource"))
            continue
        if _useful_resource_area(node):
            ignored.append(dict(link, reason="useful_resource_section"))
            continue
        if _non_reference_area(node):
            ignored.append(dict(link, reason="team_or_contact_resource"))
            continue
        if host in _SOCIAL or any(host.endswith("." + item) for item in _SOCIAL):
            ignored.append(dict(link, reason="social_or_platform_resource"))
            continue
        if host in {"google.com", "google.fr"} and urlsplit(link["url"]).path.startswith("/maps"):
            ignored.append(dict(link, reason="map_resource"))
            continue
        if editorial:
            ignored.append(dict(link, reason="editorial_citation"))
            continue
        if chrome:
            ignored.append(dict(link, reason="navigation_or_footer"))
            continue
        if _section_marker(node, _VENDOR) or _VENDOR.search(_fold(link["anchor"])) or re.search(r"notre (?:hebergeur|partenaire|fournisseur)|powered by|heberge par", _fold(context_text)):
            ignored.append(dict(link, reason="vendor_or_partner"))
            continue
        if _DEMO.search(_fold(link["anchor"] + " " + urlsplit(link["url"]).hostname + " " + urlsplit(link["url"]).path)):
            ignored.append(dict(link, reason="demo_or_preview"))
            continue
        citation = _narrative_citation(node, link["anchor"], link["url"])
        if citation in {"technical_resource_citation", "platform_recommendation_citation", "conference_video_citation",
                        "seo_tool_citation", "label_criteria_citation"}:
            ignored.append(dict(link, reason=citation))
            continue
        attribution_context = page_is_portfolio or _section_marker(node, _PORTFOLIO) or bool(re.search(r"notre client|pour le client|projet client", _fold(context_text)))
        if not attribution_context or inferred_role == "client" or challenge:
            ignored.append(dict(link, reason="unattributed_external_link"))
            continue
        name = _name(context, link["anchor"], h1 if inferred_role == "project" else "")
        kinds = _relation(context)
        named_link = bool(link["anchor"] and _fold(link["anchor"]) == _fold(name))
        domain_link = bool(_is_card(context) and _first_heading(context)
                           and link["anchor"].strip().lower().removeprefix("www.") == host)
        local_card_link = context is node and _is_card(node)
        corroborated_card_link = bool(name and _fold(_linked_card_name(context, node)) == _fold(name))
        visit = bool(_VISIT.search(_fold(link["anchor"])))
        # An explicitly linked case keeps its attribution even if its only
        # heading was a generic label. Unknown organisation name stays unknown.
        attributed_case = visit and (inferred_role == "project" or (_is_card(context) and kinds != ["portfolio_claim"]))
        state = "candidate" if (name and (visit or named_link or domain_link or local_card_link or corroborated_card_link)) or attributed_case else "ambiguous"
        if citation == "biographical_third_party_citation":
            state = "ambiguous"
            link["attribution_limit"] = citation
        profile_mismatch = _third_party_profile_mismatch(context, link["url"])
        if profile_mismatch:
            state = "ambiguous"
            link.update(attribution_limit="third_party_profile_online_mismatch",
                        target_kind="third_party_profile", attribution_evidence=profile_mismatch)
        references.append(_presentation(dict(link, client_name=name or None,
                               project_title=(title or h1) if inferred_role == "project" else None,
                               relationship_kind=kinds[0], relationship_kinds=kinds,
                               service_date=_service_date(context), state=state), node))
        referenced_contexts.add(context)
        referenced_contexts.update(ancestor for ancestor in context.ancestors() if _is_card(ancestor))

    if inferred_role != "client" and not challenge and not editorial:
        for node in document.nodes:
            if node.hidden or _in_chrome(node) or _section_marker(node, _VENDOR) or _non_reference_area(node):
                continue
            if _is_card(node) and (page_is_portfolio or _section_marker(node, _PORTFOLIO)):
                # A larger wrapper must not duplicate its individual cards.
                nested = [child for child in node.descendants() if _is_card(child)]
                if nested or node in referenced_contexts or node in score_badge_contexts:
                    continue
                labelled_intro = (h1 and portfolio_path and not project_path and node.tag == "article"
                                  and re.match(r"^//\s*(?:realisations?|references?|portfolio)\s*[·|:—-]\s*"
                                               + re.escape(_fold(h1)) + r"(?:\s|$)", _fold(node.text)))
                if inferred_role == "portfolio" and (labelled_intro or any(child.tag == "h1" and child.text == h1 for child in node.descendants())):
                    # A portfolio's introductory article describes the agency's
                    # selection/service, not another client in that selection.
                    continue
                if re.match(r"^//\s*(?:contexte?|solution|index|resultats?|methode|objectifs?)\b", _fold(node.text)):
                    # Narrative blocks within one case are not extra clients.
                    continue
                name = _name(node)
                if not name:
                    # Alt text describes screenshots, diagrams and portraits as
                    # well as logos. Require a logo/client-section cue before
                    # treating an image description as an unresolved identity.
                    image_names = [child.attrs.get("alt", "") for child in node.descendants() if child.tag == "img"
                                   and (re.match(r"^logo\b", _fold(child.attrs.get("alt", "")))
                                        or "logo" in child.semantic or _section_marker(child, _CLIENT_SECTION))]
                    name = _name(node, next((item for item in image_names if item), ""))
                if name:
                    key = (name, node.locator)
                    if key not in unresolved_keys:
                        project = next((link["url"] for link in internal if (node.locator == link["locator"] or any(child.locator == link["locator"] for child in node.descendants())) and link["role"] == "project"), None)
                        kinds = _relation(node)
                        references.append(_presentation({"url": None, "href": "", "anchor": name, "client_name": name,
                                           "context": _clean(node.text, 1000), "locator": node.locator,
                                           "relationship_kind": kinds[0], "relationship_kinds": kinds,
                                           "service_date": _service_date(node), "state": "unresolved", "project_url": project}, node))
                        unresolved_keys.add(key)
            elif node.tag == "img" and node.attrs.get("alt") and not any(_is_card(ancestor) for ancestor in list(node.ancestors())[1:]) and _section_marker(node, _PORTFOLIO):
                if any(ancestor.tag == "a" for ancestor in node.ancestors()):
                    continue
                if not (re.match(r"^logo\b", _fold(node.attrs["alt"])) or "logo" in node.semantic or _section_marker(node, _CLIENT_SECTION)):
                    continue
                name = _name(node, node.attrs["alt"])
                if name:
                    references.append(_presentation({"url": None, "href": "", "anchor": name, "client_name": name,
                                       "context": _clean(_context_node(node).text, 1000), "locator": node.locator,
                                       "relationship_kind": "portfolio_claim", "relationship_kinds": ["portfolio_claim"],
                                       "service_date": None, "state": "unresolved"}, node))
        if inferred_role == "project" and not references and h1:
            main = next((node for node in document.nodes if node.tag == "main"), document.root)
            kinds = _relation(main)
            name = _name(main, fallback=h1)
            if name:
                references.append({"url": None, "href": "", "anchor": h1, "client_name": name,
                                   "project_title": title or h1,
                                   "context": _clean(main.text, 1000), "locator": main.locator,
                                   "relationship_kind": kinds[0], "relationship_kinds": kinds,
                                   "service_date": _service_date(main), "state": "unresolved"})

    locations = []
    if not challenge and not editorial:
        for searched_city in searched_cities:
            locations.extend({**evidence, "search_city": searched_city}
                             for evidence in _location_evidence(document, searched_city, inferred_role))
    return {"title": title, "text": document.root.text, "inferred_role": inferred_role,
            "wordpress_evidence": [] if challenge or editorial else _offer_evidence(document, url, inferred_role),
            "location_evidence": locations,
            "internal_links": internal if not challenge else [], "references": references,
            "ignored_links": ignored, "extractor_version": EXTRACTOR_VERSION,
            "coverage": {"limits_reached": sorted(set(document.limits)), "links_examined": len(document.anchors),
                         "nodes_examined": len(document.nodes), "javascript_suspected": javascript_suspected,
                         "challenge": challenge, "editorial_context": editorial, "rendered": False}}
