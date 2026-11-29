"""Conservative business declarations extracted from one inert public page.

The result describes what this page declares, not a verified legal identity or
establishment. A service area, search heading or customer's address cannot prove
the publisher's address. No URL is requested and no JSON-LD context is resolved.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlsplit

from .collection import normalize_url
from .references import _Document, _ParsingLimit, _clean, _fold, MAX_HTML_CHARS


IDENTITY_VERSION = "business-3"
MAX_JSON_CHARS = 200000
MAX_JSON_NODES = 3000
MAX_JSON_SCRIPTS = 20
MAX_EVIDENCE = 25
_TYPES = {"Organization", "LocalBusiness", "Corporation", "ProfessionalService", "Plumber"}
_EXCLUDED = re.compile(r"(?:^|[\s_-])(?:clients?|references?|realisations?|portfolio|projets?|projects?|examples?|exemples?|testimonials?|reviews?|avis|temoignages?|case-study|team|equipe|employees?|comment|jobs?|recrutement|credits?|webagency|webmaster|fournisseurs?|partenaires?)(?:$|[\s_-])")
_EXCLUDED_HEADING = re.compile(r"^(?:nos?|notre|leurs?|les)\s+(?:clients?|references?|realisations?|projets?|exemples?|avis|temoignages?|collaborateurs?|employes?|equipes?)\b|^temoignages?\b")
_EDITORIAL = re.compile(r"^(?:comment|pourquoi|quand|quel(?:le)?s?|conseils?|guide|choisir)\b")
_DIRECTORY = re.compile(r"\b(?:annuaire|comparateur|offres? d['’]emploi|offres? emploi|recrutement|job board)\b|^(?:top\s+\d+|les?\s+\d+|les meilleurs)\b.*\b(?:plombiers?|entreprises?|artisans?)\b")
_STREET = re.compile(r"\b\d{1,5}\s*(?:bis\s+|ter\s+)?(?:[a-zà-ÿ][\w'-]*\s+){0,2}(?:rue|avenue|av\.?|boulevard|bd\.?|chemin|route|place|impasse|allee|quai|cours|montee|passage)\b|\b(?:rue|avenue|boulevard|chemin|route|place|impasse|allee|quai|cours|montee|passage)\b.{0,90}\b\d{1,5}\b")
_SERVICE_AREA = re.compile(r"\b(?:intervenons|intervention|interventions|desservons|dessert|deplacons|deplacement|zone de service|zone desservie|secteur|agglomeration|a domicile|rayon de)\b")
_DIGITAL_SERVICE = re.compile(r"\b(?:creation|developpement|refonte|maintenance|referencement)\b.{0,55}\b(?:sites?|web|wordpress)\b|\b(?:agence web|agence wordpress|expert wordpress|marketing|communication digitale)\b")
_ADDRESS_THIRD_PARTY_ROLE = r"(?:client(?:e)?s?|fournisseurs?|partenaires?|intervenants?|sous-traitants?|prestataires?|webmasters?|hebergeurs?|agence\s+(?:web|creatrice|de\s+communication))"


class _BusinessDocument(_Document):
    """Reuse the existing bounded DOM parser; keep JSON-LD as inert text only."""
    def __init__(self):
        super().__init__()
        self.json_scripts = {}
        self.json_chars = 0

    def handle_data(self, data):
        node = self.stack[-1]
        if node.tag == "script" and node.attrs.get("type", "").lower().split(";", 1)[0].strip() == "application/ld+json":
            if any(ancestor.tag in {"template", "pre", "code", "noscript"} for ancestor in node.ancestors() if ancestor is not node):
                return
            if node not in self.json_scripts and len(self.json_scripts) >= MAX_JSON_SCRIPTS:
                self.limits.append("json_scripts")
                return
            room = MAX_JSON_CHARS - self.json_chars
            self.json_scripts.setdefault(node, []).append(data[:max(0, room)])
            self.json_chars += min(len(data), max(0, room))
            if len(data) > room:
                self.limits.append("json_size")
            return
        super().handle_data(data)


def _heading(node):
    return next((child.text for child in node.children if hasattr(child, "tag") and child.tag in {"h1", "h2", "h3", "h4"} and not child.hidden), "")


def _excluded(node):
    for ancestor in node.ancestors():
        if ancestor.tag in {"blockquote", "pre", "code", "template", "form", "noscript"}:
            return True
        if _EXCLUDED.search(ancestor.semantic):
            return True
        if ancestor.tag in {"section", "article", "aside", "div"} and _EXCLUDED_HEADING.search(_fold(_heading(ancestor))):
            return True
        if ancestor.tag in {"section", "article", "aside", "div"} and re.match(r"^(?:site\s+(?:internet\s+)?(?:cree|realise|concu)|creation du site)\b.{0,35}\bpar\b", _fold(ancestor.text)):
            return True
        if ancestor.tag in {"section", "article", "div"} and any(
                hasattr(child, "tag") and child.tag == "p"
                and re.search(r"\b(?:site\s+(?:de|pour)\s+notre\s+client|pour\s+notre\s+client)\b", _fold(child.text))
                for child in ancestor.children):
            return True
    return False


def _explicitly_hidden(node):
    return any("hidden" in ancestor.attrs or ancestor.attrs.get("aria-hidden") == "true"
               or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", ancestor.attrs.get("style", ""), re.I)
               for ancestor in node.ancestors())


def _address_city(text, city):
    """Do not turn Villeurbanne (Grand Lyon) into a Lyon establishment."""
    folded, city_name = _fold(text), re.escape(_fold(city.strip()))
    if re.search(r"\b\d{5}\b", folded):
        return bool(re.search(r"\b\d{5}\s+" + city_name + r"(?![\w-])", folded))
    return bool(re.search(r"(?:,\s*|\ba\s+)" + city_name + r"(?![\w-])(?:\s*[.,;)]|\s*$)", folded))


def _foreign_address_subject(text):
    """Leaf text can attribute an address to a third party without CSS scope."""
    folded = _fold(text)
    return bool(
        re.search(r"\b(?:notre|nos|votre|vos|leur|leurs)\s+" + _ADDRESS_THIRD_PARTY_ROLE + r"\b", folded)
        or re.search(r"\b(?:adresse|coordonnees|siege|locaux|bureau|etablissement)\s*(?::\s*)?(?:(?:de|du|des|chez|pour)\s+|d['’]\s*)?(?:(?:le|la|les|un|une|ce|cet|cette)\s+|l['’]\s*)?" + _ADDRESS_THIRD_PARTY_ROLE + r"\b", folded)
    )


def _self_intermediary(text):
    """Require a publisher's own role, not a bare intermediary keyword."""
    folded = _fold(text)
    subject = r"(?:notre\s+(?:service|plateforme|site|societe|entreprise)|nous)"
    direct_role = re.search(r"\b" + subject + r"\s+(?:est|sommes|agit|agissons)\s+(?:(?:uniquement|seulement|simplement)\s+)?(?:(?:un|une|comme|en tant que)\s+)?(?:intermediaire|plateforme de mise en relation)\b", folded)
    relation_service = re.search(r"\b" + subject + r"\b.{0,110}\b(?:mise en relation|mettre en relation|mettons en relation|met en relation)\b", folded)
    denied_performance = re.search(r"\bnous ne (?:realisons|effectuons|executons|fournissons|assurons) pas\b.{0,40}\b(?:prestations?|interventions?|travaux)\b", folded)
    independent_providers = re.search(r"\b(?:prestataires?|artisans?|entreprises?|professionnels?)\b", folded)
    return bool(direct_role or (relation_service and (denied_performance or independent_providers)))


def _country_state(address, country):
    value = address.get("addressCountry")
    if value is None or value == "":
        return "unknown"
    if isinstance(value, dict):
        value = value.get("name")
    if not isinstance(value, str) or not value.strip():
        return "ambiguous"
    expected = _fold(country.strip())
    accepted = {"france", "fr", "fra", "republique francaise"} if expected in {"france", "fr", "fra"} else {expected}
    return "matching" if _fold(value.strip()) in accepted else "mismatch"


def _web_url(base, value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        return None
    value = value.strip()
    if value.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None
    try:
        return normalize_url(urljoin(base, value))
    except (ValueError, UnicodeError):
        return None


def _same_host(first, second):
    return (urlsplit(first).hostname or "").lower() == (urlsplit(second).hostname or "").lower()


def _type_names(value):
    types = value if isinstance(value, list) else [value]
    return {item.rsplit("/", 1)[-1].rsplit("#", 1)[-1] for item in types if isinstance(item, str)}


def _evidence(kind, url, locator, excerpt, value=None):
    result = {"kind": kind, "source_url": url, "locator": locator, "excerpt": _clean(excerpt, 650)}
    if value is not None:
        result["value"] = value
    return result


def _append(items, evidence):
    key = (evidence["kind"], evidence.get("value"), evidence["excerpt"])
    if len(items) < MAX_EVIDENCE and not any((item["kind"], item.get("value"), item["excerpt"]) == key for item in items):
        items.append(evidence)


def _activity_pattern(activity):
    value = _fold(activity.strip())
    if value in {"plombier", "plombiers", "plomberie"}:
        return re.compile(r"\bplomb(?:ier(?:e)?s?|erie)\b")
    return re.compile(r"(?<!\w)" + re.escape(value) + r"(?!\w)")


def _offer(text, activity_pattern, heading=False):
    folded = _fold(text)
    if not activity_pattern.search(folded) or _DIGITAL_SERVICE.search(folded):
        return False
    if _EDITORIAL.search(folded) or re.search(r"\b(?:notre|nos|le|un) clients?\b|\b(?:avis|temoignage|recrute|recrutons|emploi|formation)\b", folded):
        return False
    return heading or bool(re.search(r"\b(?:nous|notre entreprise|notre societe|notre artisan|nos plombiers|entreprise de|artisan|societe de|specialis(?:e|ee|es|ees)|prestations? de|services? de)\b", folded))


def extract_business(url, html, *, city, activity, country="France"):
    """Extract publisher declarations, preserving unknowns and exact source URLs.

    ``observed`` means explicitly declared on this page, not verified with a
    register. ``address_observed`` requires a publisher address in the queried
    city; a generic 'plombier Lyon' heading remains only a service-area claim.
    """
    normalize_url(url)
    if not isinstance(html, str) or not isinstance(city, str) or not isinstance(activity, str) or not isinstance(country, str) or not city.strip() or not activity.strip() or not country.strip():
        raise ValueError("HTML, ville et activité textuels requis")
    if len(city) > 100 or len(activity) > 100:
        raise ValueError("Ville ou activité trop longue")
    result = {
        "analyzer_version": IDENTITY_VERSION, "name": None, "identity_state": "candidate",
        "identity_evidence": [], "activity_state": "unknown", "activity_evidence": [],
        "location_state": "unknown", "address_evidence": [], "other_address_evidence": [], "service_area_evidence": [],
        "qualification_links": [],
        "limitations": ["Déclarations du site, pas une vérification d'identité légale ou d'établissement.",
                        "Ville recherchée, adresse et zone desservie sont distinctes ; aucune géolocalisation déduite du domaine.",
                        "JSON-LD traité comme texte inerte ; aucun contexte ou lien externe résolu."],
    }
    document = _BusinessDocument()
    if len(html) > MAX_HTML_CHARS:
        document.limits.append("html_size")
    try:
        document.feed(html[:MAX_HTML_CHARS])
        document.close()
    except (_ParsingLimit, RecursionError):
        document.limits.append("parser_limit")
    document.finish()
    title = _clean(" ".join(document.title_parts), 500)
    h1 = next((node.text for node in document.nodes if node.tag == "h1" and not node.hidden), "")
    folded_path = _fold(urlsplit(url).path)
    editorial = bool(re.search(r"(?:^|/)(?:blog|actualites?|articles?|conseils?|guides?)(?:/|$)", folded_path)
                     or _EDITORIAL.search(_fold(h1 or title)))
    digital_publisher = bool(_DIGITAL_SERVICE.search(_fold(h1)) or _DIGITAL_SERVICE.search(_fold(title)))
    directory = bool(_DIRECTORY.search(_fold(title)) or _DIRECTORY.search(_fold(h1))
                     or re.search(r"(?:^|/)(?:annuaire|offres?-emploi|recrutement|jobs?)(?:/|$)", folded_path))
    challenge = bool(re.fullmatch(r"just a moment[.!…]*|verify (?:that )?you are human[.!…]*|checking your browser[.!…]*|captcha|attention required!?\s*\|\s*cloudflare", title, re.I))
    city_pattern = re.compile(r"(?<!\w)" + re.escape(_fold(city.strip())) + r"(?!\w)")
    activity_pattern = _activity_pattern(activity)
    names = {}
    own_organizations = []
    json_nodes = 0
    country_mismatch = False
    matching_address_country = False
    unknown_address_country = False
    intermediary = False
    if not challenge and not directory:
        for script, parts in document.json_scripts.items():
            if _excluded(script) or _explicitly_hidden(script):
                continue
            try:
                data = json.loads("".join(parts))
            except (ValueError, RecursionError):
                continue
            pending = [(data, "$")]
            while pending:
                value, path = pending.pop()
                json_nodes += 1
                if json_nodes > MAX_JSON_NODES:
                    document.limits.append("json_nodes")
                    pending.clear()
                    break
                if isinstance(value, list):
                    pending.extend((item, path + f"[{index}]") for index, item in enumerate(value))
                elif isinstance(value, dict):
                    types = _type_names(value.get("@type"))
                    own_url = _web_url(url, value.get("url"))
                    name = value.get("name")
                    if types & _TYPES and own_url and _same_host(url, own_url) and isinstance(name, str) and 1 <= len(name.strip()) <= 160:
                        own_organizations.append((value, script.locator + "/json:" + path, types))
                    # Only top-level arrays and @graph are peer declarations. A
                    # review's author, Article.about or an employee is not owner.
                    if "@graph" in value:
                        pending.append((value["@graph"], path + ".@graph"))
        for organization, locator, types in own_organizations:
            name = _clean(organization["name"], 160)
            names.setdefault(_fold(name), (name, True))
            _append(result["identity_evidence"], _evidence("schema_publisher_name", url, locator + ".name", name + " — " + str(organization["url"]), name))
            description = organization.get("description", "")
            if "Plumber" in types and _fold(activity.strip()) in {"plombier", "plombiers", "plomberie"}:
                _append(result["activity_evidence"], _evidence("schema_activity_claim", url, locator + ".@type", "Type déclaré : Plumber", "Plumber"))
            elif isinstance(description, str) and not editorial and _offer(description, activity_pattern):
                _append(result["activity_evidence"], _evidence("schema_activity_description", url, locator + ".description", description))
            addresses = organization.get("address", [])
            if not isinstance(addresses, list):
                addresses = [addresses]
            for index, address in enumerate(addresses[:10]):
                if not isinstance(address, dict):
                    continue
                locality, street = address.get("addressLocality"), address.get("streetAddress")
                if isinstance(locality, str) and locality.strip() and isinstance(street, str) and street.strip():
                    excerpt = ", ".join(str(address.get(key, "")) for key in ("streetAddress", "postalCode", "addressLocality") if address.get(key))
                    if _fold(locality.strip()) != _fold(city.strip()):
                        _append(result["other_address_evidence"], _evidence("schema_other_postal_address", url, locator + f".address[{index}]", excerpt))
                        continue
                    country_state = _country_state(address, country)
                    if country_state in {"mismatch", "ambiguous"}:
                        country_mismatch = True
                        country_value = address.get("addressCountry")
                        country_text = country_value.get("name", "Pays non interprétable") if isinstance(country_value, dict) else str(country_value)
                        _append(result["other_address_evidence"], _evidence("schema_other_country_address", url, locator + f".address[{index}]", excerpt + ", " + country_text))
                        continue
                    unknown_address_country |= country_state == "unknown"
                    matching_address_country |= country_state == "matching"
                    _append(result["address_evidence"], _evidence("schema_postal_address", url, locator + f".address[{index}]", excerpt))
            service_areas = organization.get("areaServed", [])
            if not isinstance(service_areas, list):
                service_areas = [service_areas]
            for index, area in enumerate(service_areas[:20]):
                area_name = area.get("name") if isinstance(area, dict) else area
                if isinstance(area_name, str) and city_pattern.search(_fold(area_name)):
                    _append(result["service_area_evidence"], _evidence("schema_service_area", url, locator + f".areaServed[{index}]", area_name))
    for node in document.nodes:
        if challenge or directory:
            break
        if node.hidden or _excluded(node):
            continue
        if node.tag == "meta" and node.attrs.get("property", "").lower() == "og:site_name":
            # The generic parser mutes head nodes, handled separately below.
            continue
        if node.tag in {"p", "li", "div", "span", "address", "h1", "h2", "h3"}:
            if node.tag in {"div", "span", "li"} and any(hasattr(child, "tag") and child.tag in {"p", "div", "address", "li", "h1", "h2", "h3"} for child in node.children):
                continue
            text, folded = node.text, _fold(node.text)
            if not text:
                continue
            if not editorial and _self_intermediary(text):
                intermediary = True
                _append(result["activity_evidence"], _evidence("self_intermediary_claim", url, node.locator, text))
            if not editorial and not digital_publisher and _offer(text, activity_pattern, node.tag in {"h1", "h2", "h3"}):
                _append(result["activity_evidence"], _evidence("service_offer_claim", url, node.locator, text))
            own_address = not editorial and not _foreign_address_subject(text) and _STREET.search(folded) and (
                node.tag == "address" or re.search(r"\b(?:adresse|siege|locaux|bureau|etablissement|magasin|boutique)\b", folded))
            if own_address and not _address_city(text, city):
                _append(result["other_address_evidence"], _evidence("html_other_publisher_address", url, node.locator, text))
            if city_pattern.search(folded):
                if own_address and _address_city(text, city):
                    _append(result["address_evidence"], _evidence("html_publisher_address", url, node.locator, text))
                elif not editorial and (_SERVICE_AREA.search(folded) or (node.tag in {"h1", "h2", "h3"} and activity_pattern.search(folded))):
                    _append(result["service_area_evidence"], _evidence("service_area_claim", url, node.locator, text))
            legal_name = re.search(r"(?:denomination sociale|raison sociale|nom de la societe)\s*[:：]\s*([^.;\n]{2,160})", text, re.I)
            if legal_name and not editorial:
                name = _clean(legal_name[1], 160)
                names.setdefault(_fold(name), (name, True))
                _append(result["identity_evidence"], _evidence("legal_name_claim", url, node.locator, text, name))
    if not challenge and not directory:
        for node in document.nodes:
            if node.tag != "meta" or node.attrs.get("property", "").lower() != "og:site_name" or _excluded(node) or _explicitly_hidden(node):
                continue
            name = _clean(node.attrs.get("content", ""), 160)
            if name and not names:
                names.setdefault(_fold(name), (name, False))
                _append(result["identity_evidence"], _evidence("site_brand_claim", url, node.locator + "@content", name, name))
        links = []
        for node in document.anchors:
            if node.hidden or _excluded(node):
                continue
            href = node.attrs.get("href", "")
            target = _web_url(url, href)
            if not target or target == normalize_url(url) or not _same_host(url, target):
                continue
            path = _fold(urlsplit(target).path)
            if not re.search(r"(?:^|/)(?:contact(?:ez-nous)?|nous-contacter|mentions-legales|a-propos|qui-sommes-nous|about)(?:[./-]|$)", path):
                continue
            if any(link["fetch_url"] == target for link in links):
                continue
            links.append({"url": urljoin(url, href), "fetch_url": target, "href": href,
                          "locator": node.locator, "context": _clean(node.text, 300), "role": "qualification"})
        # Contact is usually the shortest path to a publisher address; keep legal
        # identity next when both appear, and preserve exact URLs and hrefs.
        links.sort(key=lambda link: (0 if re.search(r"contact", _fold(urlsplit(link["url"]).path)) else 1 if "mentions-legales" in _fold(link["url"]) else 2))
        result["qualification_links"] = links[:2]
    if len(names) == 1:
        result["name"], observed = next(iter(names.values()))
        result["identity_state"] = "observed" if observed else "candidate"
    elif len(names) > 1:
        result["identity_state"] = "ambiguous"
    if result["activity_evidence"]:
        result["activity_state"] = "ambiguous" if digital_publisher or intermediary else "observed"
    if country_mismatch and not matching_address_country:
        result["location_state"] = "ambiguous"
    elif result["address_evidence"]:
        result["location_state"] = "address_observed"
    elif result["service_area_evidence"]:
        result["location_state"] = "service_area_only"
    if document.limits:
        if result["identity_state"] == "observed":
            result["identity_state"] = "candidate"
        result["activity_state"] = "unknown"
        result["location_state"] = "unknown"
        result["limitations"].append("Analyse bornée incomplète ; indices conservés sans qualification définitive.")
    if country_mismatch:
        result["limitations"].append("Une adresse de même localité déclare un pays différent ou non interprétable ; elle n'établit pas l'implantation dans le pays recherché.")
    if digital_publisher:
        result["limitations"].append("L'offre principale de cette page porte sur des services web ; les métiers de ses clients n'établissent pas son activité propre.")
    if intermediary:
        result["limitations"].append("Le site revendique un rôle d'intermédiaire ou de mise en relation ; la réalisation des prestations par son éditeur n'est pas établie.")
    if result["other_address_evidence"]:
        result["limitations"].append("D'autres adresses publiées sont conservées séparément ; elles ne prouvent pas une implantation dans la ville recherchée.")
    if unknown_address_country or any(item["kind"] == "html_publisher_address" for item in result["address_evidence"]):
        result["limitations"].append("Pays de certaines adresses non déclaré ; la localité observée ne vérifie pas à elle seule le pays.")
    result["coverage"] = {"limits_reached": sorted(set(document.limits)), "nodes_examined": len(document.nodes),
                          "json_nodes_examined": min(json_nodes, MAX_JSON_NODES), "editorial_context": editorial,
                          "directory_or_job_context": directory, "challenge": challenge, "country_mismatch": country_mismatch, "rendered": False}
    return result
