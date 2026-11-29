"""Analyse pure de faits de rendu, sans exécuter HTML, JavaScript ou réseau.

La capture conserve son propre profil et sa date. Cette analyse ne remplace ni
l'observation HTML, ni son CMS, ni une décision humaine ou un diagnostic de cause.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

from .front_analysis import (_CRITICAL_ERROR, _DB_ERROR, _DEFACEMENT, _EDITORIAL_TITLE,
                             _MAINTENANCE, _SOFT_ERROR, _TRACKING_ASSET, corroborated_soft_404)


BROWSER_ANALYZER_VERSION = "browser-analysis-5"
MAX_FINDINGS = 12
MAX_EVIDENCE = 5
MAX_ERRORS = 30
MAX_RESOURCES = 160  # Runtime event bound; cached hops are not additional GETs.
MAX_IMAGES = 100
MAX_HEADINGS = 40
_URL_IN_STACK = re.compile(r"https?://[^\s<>\"')]+", re.I)
_TRACKING_HOST = re.compile(r"(?:^|\.)(?:doubleclick|googlesyndication|google-analytics|googletagmanager|adservice|adserver|ads|analytics|tracking)(?:\.|$)", re.I)


def _text(value, maximum=400):
    return " ".join(value.split())[:maximum] if isinstance(value, str) else ""


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 10 ** 9 and math.isfinite(value) else None


def _dated_order(row, index):
    try:
        date = datetime.fromisoformat(row.get("observed_at") or "")
        date = date if date.tzinfo else date.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        date = datetime.min.replace(tzinfo=timezone.utc)
    return date, index


def _url(value, source_url=""):
    if not isinstance(value, str) or len(value) > 4096:
        return None
    try:
        parsed = urlsplit(urljoin(source_url, value))
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return None
        return parsed._replace(fragment="").geturl()
    except (ValueError, UnicodeError):
        return None


def _tracking(url):
    try:
        parsed = urlsplit(url)
        return bool(_TRACKING_HOST.search(parsed.hostname or "") or _TRACKING_ASSET.search(parsed.path))
    except ValueError:
        return True


def _errors(values):
    if not isinstance(values, list):
        return []
    return [{"message": _text(value.get("message"), 1500), "stack": _text(value.get("stack"), 4000)}
            for value in values[:MAX_ERRORS] if isinstance(value, dict)]


def _local_exception(errors, source_url):
    try:
        host = (urlsplit(source_url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return None
    if not host:
        return None
    for index, error in enumerate(errors):
        # A console.error call or an unlocated exception is not proof of an app
        # failure. The first stack URL identifies the exception's source, rather
        # than a local caller further down a third-party stack.
        match = _URL_IN_STACK.search(error["stack"])
        if not error["message"] or not match:
            continue
        location = _url(match.group())
        if location and not _tracking(location) and (urlsplit(location).hostname or "").lower().removeprefix("www.") == host:
            return index, error, location
    return None


def _items(value, maximum):
    return [row for row in value[:maximum] if isinstance(row, dict)] if isinstance(value, list) else []


def analyze_browser(capture):
    """Décrire des corroborations étroites dans une capture de navigateur datée.

    Le rendu partiel, refusé ou sous politique restrictive reste inconnu. Une
    demande datée de navigation externe ou un statut HTTP du document principal
    sont des faits distincts à revoir.
    Les erreurs JavaScript et réseau demeurent des faits ; les règles ne produisent
    aucun verdict de piratage, de vulnérabilité ou de fonctionnement complet.
    """
    if not isinstance(capture, dict):
        raise ValueError("Une capture de navigateur structurée est requise")
    dom = capture.get("dom") if isinstance(capture.get("dom"), dict) else {}
    coverage = capture.get("coverage") if isinstance(capture.get("coverage"), dict) else {}
    source_url = _url(capture.get("final_url")) or _url(capture.get("requested_url"))
    resources = _items(capture.get("resources"), MAX_RESOURCES)
    headings = [{"tag": _text(row.get("tag"), 10).lower(), "text": _text(row.get("text")),
                 "editorial": row.get("editorial"), "hidden": row.get("hidden")}
                for row in _items(dom.get("headings"), MAX_HEADINGS)]
    page_errors, console_errors = _errors(capture.get("page_errors")), _errors(capture.get("console_errors"))
    capture_limits = capture.get("limits") if isinstance(capture.get("limits"), dict) else {}
    result = {
        "analyzer_version": BROWSER_ANALYZER_VERSION,
        "renderer_version": _text(capture.get("renderer_version"), 100),
        "source_url": source_url, "requested_url": _url(capture.get("requested_url")),
        "observed_at": _text(capture.get("observed_at"), 100), "state": _text(capture.get("state"), 40),
        "error": _text(capture.get("error"), 250) or None,
        "limits": {key: _number(capture_limits.get(key)) for key in ("seconds", "max_requests", "max_bytes")},
        "triage": {"state": "unknown", "reasons": []}, "findings": [],
        "facts": {"title": _text(dom.get("title")), "headings": headings,
                  "page_errors": page_errors, "console_errors": console_errors,
                  "resource_count": len(resources),
                  "resource_decisions": {key: sum(row.get("decision") == key for row in resources)
                                         for key in ("fetched", "policy_blocked", "budget_blocked", "refused")},
                  "coverage_complete": coverage.get("complete") is True,
                  "sampled_at": _text(dom.get("sampled_at"), 100),
                  "ready_state": _text(dom.get("ready_state"), 40),
                  **{key: _number(dom.get(key)) for key in ("element_count", "visible_element_count", "visible_image_count",
                       "canvas_count", "video_count", "background_image_count", "svg_count", "body_text_length",
                       "viewport_width", "viewport_height", "document_width", "document_height")}},
        "limitations": [
            "Capture de navigateur datée, distincte du HTML collecté et de sa qualification CMS.",
            "Une seule page et un seul profil ; interactions, authentification et parcours métier non vérifiés.",
            "Une erreur JavaScript, une image absente ou un débordement ne prouve ni piratage ni cause particulière.",
            "Absence de signal non concluante ; rendu et règles volontairement bornés, précision terrain non mesurée.",
            "Console et réseau tiers peuvent comporter des erreurs sans dégrader l'application.",
        ],
    }
    triage, facts = result["triage"], result["facts"]
    if isinstance(capture.get("limitations"), list):
        result["limitations"].extend(_text(value, 500) for value in capture["limitations"][:10] if isinstance(value, str))

    def finding(code, category, summary, evidence, confidence="observed", severity="warning"):
        if len(result["findings"]) < MAX_FINDINGS:
            result["findings"].append({"code": code, "category": category, "summary": summary,
                                       "confidence": confidence, "severity": severity, "evidence": evidence[:MAX_EVIDENCE]})

    def evidence(kind, locator, value):
        return {"kind": kind, "locator": locator, "value": _text(value)}

    # This records the page's requested navigation, not a failure inferred from
    # our blocking policy. The destination was not visited. Its cause/intent is
    # unknown (for example a legitimate domain migration remains possible).
    navigation = []
    source_host = (urlsplit(source_url).hostname or "").lower().removeprefix("www.") if source_url else None
    if source_host and capture.get("state") in {"observed", "partial"}:
        for index, resource in enumerate(resources):
            if (resource.get("resource_type") != "document" or resource.get("is_main_frame") is not True
                    or resource.get("method") != "GET" or resource.get("decision") != "policy_blocked"):
                continue
            target = _url(resource.get("url"))
            intent_at = _text(resource.get("requested_at"), 100)
            try:
                dated_intent = datetime.fromisoformat(intent_at)
            except ValueError:
                continue
            if (not target or dated_intent.tzinfo is None
                    or (urlsplit(target).hostname or "").lower().removeprefix("www.") == source_host):
                continue
            navigation.append({**evidence("blocked_main_navigation_request", f"resources[{index}]",
                                          f"GET demandé à {intent_at} vers {target} ; navigation principale bloquée avant visite"),
                               "requested_url": target, "requested_at": intent_at, "source_url": source_url})
    if navigation:
        finding("external_main_navigation_requested", "review",
                "Navigation principale vers un autre hôte demandée puis bloquée avant visite ; cause et intention à vérifier.",
                navigation, confidence="weak")

    main_requests = []
    for index, resource in enumerate(resources):
        if (resource.get("resource_type") != "document" or resource.get("is_main_frame") is not True
                or resource.get("method") != "GET"):
            continue
        url = _url(resource.get("url"))
        if not url or urlsplit(url).path.rstrip("/").lower().endswith("/robots.txt"):
            continue
        date_value = resource.get("observed_at") if resource.get("decision") == "fetched" else resource.get("requested_at") or resource.get("observed_at")
        at = _text(date_value, 100)
        try:
            date = datetime.fromisoformat(at)
        except ValueError:
            continue
        if date.tzinfo is not None:
            main_requests.append((date, index, resource, url, at))
    if main_requests:
        _, index, resource, url, at = max(main_requests, key=lambda entry: entry[:2])
        status = resource.get("status")
        if (resource.get("decision") == "fetched" and not resource.get("error")
                and isinstance(status, int) and not isinstance(status, bool)
                and (status in {404, 410} or 500 <= status <= 599)):
            finding("main_document_http_error", "availability",
                    f"Cette URL a répondu HTTP {status} ; cause et état des autres pages non établis.",
                    [{**evidence("main_document_http_status", f"resources[{index}]", f"GET {url} à {at} ; HTTP {status}"),
                      "url": url, "observed_at": at, "status": status}])
    reasons = [_text(reason, 100) for reason in coverage.get("reasons", [])[:20] if isinstance(reason, str)] if isinstance(coverage.get("reasons"), list) else []
    facts["coverage_reasons"] = reasons
    collection_limits = [(capture.get("resources", []), MAX_RESOURCES),
                         (capture.get("page_errors", []), MAX_ERRORS), (capture.get("console_errors", []), MAX_ERRORS),
                         (dom.get("headings", []), MAX_HEADINGS), (dom.get("broken_images", []), MAX_IMAGES)]
    incomplete = (capture.get("state") != "observed" or coverage.get("complete") is not True
                  or dom.get("ready_state") != "complete" or not isinstance(dom.get("visible_text"), str)
                  or not source_url or not result["observed_at"]
                  or any(_number(coverage.get(key)) not in {None, 0} for key in ("policy_blocked", "refused", "budget_blocked"))
                  or any(row.get("decision") in {"policy_blocked", "budget_blocked", "refused"} for row in resources)
                  or any(not isinstance(value, list) or len(value) > maximum for value, maximum in collection_limits)
                  or len(dom.get("visible_text", "")) > 32000)
    if incomplete:
        facts["analysis_complete"] = False
        triage.update(state="needs_review" if result["findings"] else "unknown",
                      reasons=list(dict.fromkeys([*[row["code"] for row in result["findings"]], "incomplete_browser_capture", *reasons])))
        result["limitations"].append("Couverture incomplète ou accès limité : aucune anomalie de rendu déduite des ressources bloquées.")
        if navigation:
            result["limitations"].append("La demande de navigation est observée avant blocage ; destination non visitée, rendu et intention non établis.")
        return result
    facts["analysis_complete"] = True

    visible_text = _text(dom["visible_text"], 32000)
    blank = (not visible_text and facts["visible_element_count"] is not None and facts["visible_element_count"] <= 3
             and all(facts[key] == 0 for key in ("visible_image_count", "canvas_count", "video_count", "background_image_count", "svg_count"))
             and not any(row["text"] for row in headings)
             and facts["viewport_width"] is not None and facts["viewport_width"] >= 320
             and facts["viewport_height"] is not None and facts["viewport_height"] >= 200)
    exception = _local_exception(page_errors, source_url)
    if blank and exception:
        index, error, location = exception
        finding("blank_page_with_local_js_exception", "runtime_error",
                "Contenu visible vide associé à une exception JavaScript locale ; vérifier le rendu et sa cause.",
                [evidence("dom_geometry", "dom", f"Texte visible vide ; {facts['visible_element_count']} éléments visibles, sans image, fond CSS, SVG, vidéo ou canvas comptés"),
                 evidence("page_error", f"page_errors[{index}]", error["message"] + " — " + location)], confidence="weak")

    latest_resources = {}
    for index, resource in sorted(enumerate(resources), key=lambda entry: _dated_order(entry[1], entry[0])):
        url = _url(resource.get("url"), source_url)
        if url:
            latest_resources[url] = index, resource
    broken = []
    for index, image in enumerate(_items(dom.get("broken_images"), MAX_IMAGES)):
        url = _url(image.get("src"), source_url)
        width, height = _number(image.get("width")), _number(image.get("height"))
        if (not url or _tracking(url) or image.get("in_viewport") is not True or image.get("complete") is not True
                or _number(image.get("natural_width")) != 0 or width is None or height is None or width < 32 or height < 24):
            continue
        resource_index, resource = latest_resources.get(url, (None, {}))
        status = resource.get("status")
        if (resource.get("decision") != "fetched" or resource.get("resource_type") != "image"
                or resource.get("method") != "GET" or resource.get("error") or not isinstance(status, int)
                or isinstance(status, bool) or not (status in {404, 410} or 500 <= status <= 599)):
            continue
        broken.append(evidence("rendered_image_http_error", f"dom.broken_images[{index}]/resources[{resource_index}]",
                               f"{url} ; image {width:g}×{height:g} visible, naturalWidth=0, HTTP {status}"))
    if broken:
        finding("visible_image_http_error", "availability", "Image visible non chargée avec réponse HTTP en erreur corroborée ; impact visuel à examiner.", broken)

    viewport_width, document_width = facts["viewport_width"], facts["document_width"]
    if (viewport_width is not None and viewport_width >= 320 and document_width is not None
            and document_width - viewport_width >= max(160, viewport_width * 0.25)):
        finding("large_horizontal_overflow", "layout",
                "Large débordement horizontal mesuré ; une disposition volontaire reste possible, vérifier visuellement.",
                [evidence("dom_geometry", "dom.document_width", f"Document {document_width:g}px ; viewport {viewport_width:g}px")],
                confidence="weak", severity="info")

    title = facts["title"]
    editorial = bool(_EDITORIAL_TITLE.search(title) or any(_EDITORIAL_TITLE.search(row["text"]) for row in headings))
    editorial = editorial or any(row["editorial"] is True and row["text"] == title for row in headings)
    prominent = [("page_title", "dom.title", title)]
    prominent.extend(("rendered_heading", f"dom.headings[{index}]", row["text"])
                     for index, row in enumerate(headings) if row["tag"] == "h1" and row["hidden"] is not True
                     and row["editorial"] is False)
    if not editorial and len(visible_text) <= 2500:
        declared = (
            ("rendered_declared_error_page", _SOFT_ERROR, "availability", "Le titre ou H1 rendu annonce une page d'erreur ; déclaration à vérifier."),
            ("rendered_database_error_message", _DB_ERROR, "runtime_error", "Le titre ou H1 rendu annonce une erreur de connexion à la base ; cause non établie."),
            ("rendered_critical_error_message", _CRITICAL_ERROR, "runtime_error", "Le titre ou H1 rendu annonce une erreur critique WordPress ; cause non établie."),
            ("rendered_maintenance_message", _MAINTENANCE, "availability", "Le titre ou H1 rendu annonce une maintenance, éventuellement prévue ou temporaire."),
        )
        for code, pattern, category, summary in declared:
            match = next(((kind, locator, value) for kind, locator, value in prominent if value and pattern.fullmatch(value.rstrip(" .!"))), None)
            if match:
                kind, locator, value = match
                finding(code, category, summary, [evidence(kind, locator, value)], severity="info" if code == "rendered_maintenance_message" else "warning")
        claim = next(((kind, locator, value) for kind, locator, value in prominent if value and len(value) <= 160 and _DEFACEMENT.search(value)), None)
        if claim:
            kind, locator, value = claim
            finding("rendered_defacement_claim", "review", "Le titre ou H1 rendu revendique une défiguration ; déclaration faible à vérifier manuellement.",
                    [evidence(kind, locator, value)], confidence="weak")

    if not editorial and len(visible_text) > 2500:
        corroborating = next(((kind, locator, value) for kind, locator, value in prominent
                              if kind == "rendered_heading" and corroborated_soft_404(title.rstrip(" .!"), value.rstrip(" .!"))), None)
        if corroborating:
            kind, locator, value = corroborating
            finding("rendered_declared_error_page", "availability", "Le titre et un H1 visible rendus annoncent une page introuvable ; déclaration à vérifier.",
                    [evidence("page_title", "dom.title", title), evidence(kind, locator, value)])

    triage.update(state="needs_review" if result["findings"] else "unknown" if not visible_text else "no_signal",
                  reasons=[row["code"] for row in result["findings"]] or ["minimal_visible_content" if not visible_text else "no_supported_browser_indicator"])
    return result
