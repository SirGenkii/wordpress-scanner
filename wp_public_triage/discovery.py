"""Sélection de candidats, distincte de leur identité et de leur qualification."""
import re
from urllib.parse import urlsplit


SELECTOR_VERSION = "agency-selection-3"
# Publisher roles, not keywords in an agency's name. Their raw search results
# remain discoveries, eligible for a future profile → organisation resolver.
_DIRECTORY_HOSTS = {"pagesjaunes.fr", "sortlist.fr", "sortlist.com", "starofservice.com",
                    "agences-comm.fr", "clutch.co", "designrush.com"}
_PLATFORM_HOSTS = {"facebook.com", "instagram.com", "linkedin.com", "youtube.com", "tiktok.com",
                   "twitter.com", "x.com", "pinterest.com", "malt.fr", "malt.com"}
# Verified publisher contexts, deliberately scoped to the observed routes.
# Roots, unobserved subdomains and neighbouring agency names remain unknown.
_PUBLISHER_ROUTES = {
    "codeur.com": ("platform_candidate", re.compile(r"^/(?:projects(?:/|$)|developpeur/[^/]+/[^/]+/?$)")),
    "lesbonsfreelances.com": ("directory_candidate", re.compile(r"^/freelances/[^/]+/[^/]+/?$")),
    "jesuisnumerique.fr": ("directory_candidate", re.compile(r"^/[^/]+/cat/[^/]+/?$")),
}
_DIRECTORY_TITLE = re.compile(
    r"^\s*(?:(?:le|un|notre)\s+)?(?:annuaire|comparatif|classement)"
    r"(?:\s+(?:(?:des?|du|pour|en)\b|d['’]|(?:agences|professionnels|prestataires)\b|\d{4}\b)|\s*:)"
    r"|^\s*(?:top\s+\d+|(?:les?\s+)?\d+\s+meilleur(?:e)?s?|(?:les?\s+)?meilleur(?:e)?s?(?:\s+\d+)?)"
    r"\s+(?:agences|prestataires|professionnels|r[ée]dacteurs|webmasters|d[ée]veloppeurs|infog[ée]rants)\b", re.I)
_EDITORIAL_ROUTE = re.compile(r"(?:^|/)(?:blog|actualites|actualit[ée]s|news|articles?|guides?|tutoriels?)(?:/|$)", re.I)
_EXPLICIT_CASE_ROUTE = re.compile(r"(?:^|/)(?:case-stud(?:y|ies)|etudes?-de-cas|[ée]tudes?-de-cas)/[^/]+", re.I)
_EDITORIAL_TITLE = re.compile(r"^\s*(?:comment\b|pourquoi\b|guide\b|tutoriel\b|actualit[ée]s?\b|conseils?\b)", re.I)


def _publisher_host(host, domains):
    return next((domain for domain in sorted(domains) if host == domain or host.endswith("." + domain)), None)


def discovery_assessment(item):
    """Explain the automatic publisher selection without changing source data."""
    def assessed(selection, reason, kind, value):
        return {"selector_version": SELECTOR_VERSION, "selection": selection,
                "reason": reason, "evidence": {"kind": kind, "value": value}}

    if not isinstance(item, dict):
        return assessed("invalid_url", "invalid_url", "url", None)
    try:
        parsed = urlsplit(item["url"])
        host = (parsed.hostname or "").lower().removeprefix("www.")
    except (KeyError, TypeError, ValueError):
        return assessed("invalid_url", "invalid_url", "url", item.get("url"))
    if parsed.scheme not in {"http", "https"} or not host or parsed.username is not None or parsed.password is not None:
        return assessed("invalid_url", "invalid_url", "url", item.get("url"))
    engine_redirect = re.fullmatch(r"google\.[a-z.]+", host) and parsed.path.rstrip("/") in {"/goto", "/url"}
    if item.get("resolution_state") == "unresolved_redirect" or engine_redirect:
        return assessed("unresolved_redirect", "unresolved_redirect", "url", item["url"])
    publisher_route = _PUBLISHER_ROUTES.get(host)
    if publisher_route and publisher_route[1].search(parsed.path):
        selection = publisher_route[0]
        return assessed(selection, "excluded_platform" if selection == "platform_candidate" else "excluded_directory",
                        "known_publisher_route", {"host": host, "path": parsed.path})
    directory = _publisher_host(host, _DIRECTORY_HOSTS)
    if directory:
        return assessed("directory_candidate", "excluded_directory", "known_directory_host", directory)
    platform = _publisher_host(host, _PLATFORM_HOSTS)
    if platform:
        return assessed("platform_candidate", "excluded_platform", "known_platform_host", platform)
    title = str(item.get("title") or "")
    if _DIRECTORY_TITLE.search(title):
        return assessed("directory_candidate", "excluded_directory", "listing_title", title)
    # A /creation-blog-wordpress/ service and a domain named Blog Studio are
    # different from a blog route. Explicit case-study routes stay eligible.
    if (not _EXPLICIT_CASE_ROUTE.search(parsed.path)
            and (_EDITORIAL_ROUTE.search(parsed.path) or _EDITORIAL_TITLE.search(title))):
        return assessed("editorial_candidate", "excluded_editorial", "editorial_route_or_title", {"path": parsed.path, "title": title})
    return assessed("agency_candidate", "candidate_requires_offering_evidence", "search_result", {"host": host, "title": title})


def discovery_selection(item):
    """Compatibility label; offering, agency identity and CMS remain separate."""
    return discovery_assessment(item)["selection"]
