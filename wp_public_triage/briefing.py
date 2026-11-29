"""Evidence dossiers for public anomalies and explicitly attributed notes.

This is a read-only projection, not a new detector, review or prospect score.
Historical HTML, browser and current path checks remain separate observations.
"""
from __future__ import annotations

from collections import Counter
from html import escape
import csv
import io
import json
from pathlib import Path

from .dashboard import snapshot
from .exporting import atomic_write, safe_cell
from .review import site_review_data
from .storage import now


def briefing_report(store):
    state = snapshot(store, "all")
    dossiers = []
    for site in state["sites"]:
        signals = []
        front, browser, paths = site.get("front") or {}, site.get("browser") or {}, site.get("paths") or {}
        for channel, observation, analysis in (("html", front, front), ("browser", browser, browser.get("result") or {})):
            for finding in analysis.get("findings", []):
                signals.append({"channel": channel, "observation_id": observation.get("observation_id"),
                                "url": observation.get("url") or analysis.get("source_url"),
                                "observed_at": observation.get("observed_at") or analysis.get("observed_at"),
                                "finding": finding})
        for page in paths.get("pages", []):
            for finding in page.get("result", {}).get("front", {}).get("findings", []):
                signals.append({"channel": "path_check", "observation_id": page["observation_id"],
                                "url": page["url"], "observed_at": page["observed_at"], "finding": finding,
                                "link_proofs": page["edges"]})
        notes = site_review_data(store, site["site_id"])["notes"]
        if not signals and not notes:
            continue
        sources = []
        for row in store.rows("SELECT c.id claim_id,c.observation_id,c.data_json,o.observed_at,r.id relation_id,r.agency_id FROM claims c JOIN relations r ON r.id=c.relation_id JOIN observations o ON o.id=c.observation_id WHERE r.site_id=? AND COALESCE((SELECT state FROM claim_assessments WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),'active')='active' ORDER BY c.id", (site["site_id"],)):
            data = json.loads(row.pop("data_json"))
            sources.append({**row, "source_url": data.get("source_url"), "target_url": data.get("url"),
                            "client_name": data.get("client_name"), "context": data.get("context"),
                            "relationship": data.get("relationship"), "locator": data.get("locator")})
        dossiers.append({"site_id": site["site_id"], "site": site["site"], "title": site.get("title"),
                         "reference_state": site["reference_state"], "cms": site["cms"],
                         "wordpress_history": site.get("wordpress_history"), "signals": signals,
                         "notes": notes, "agency_claims": sources, "source_urls": site["sources"],
                         "latest_path_check": paths or None})
    dossiers.sort(key=lambda row: (not bool(row["signals"]), row["site"]))
    return {"generated_at": now(), "network_calls": 0, "api_global": state.get("api_global"),
            "corpus_sites": len(state["sites"]), "dossiers": dossiers,
            "summary": {"dossiers": len(dossiers), "with_signal": sum(bool(d["signals"]) for d in dossiers),
                        "with_notes": sum(bool(d["notes"]) for d in dossiers),
                        "signals_by_channel": dict(Counter(s["channel"] for d in dossiers for s in d["signals"]))},
            "limitations": ["Dossiers sélectionnés par les règles existantes ou la présence d'une note ; ni score commercial ni diagnostic de piratage.",
                            "Les dates et URL de chaque contrôle restent distinctes : un succès sur une autre page ne lève pas un ancien échec.",
                            "Une référence d'agence est une revendication publiée ; la relation, la cause et le besoin de réparation restent à confirmer."]}


def export_briefing(store, output):
    report = briefing_report(store)
    output = Path(output)
    atomic_write(output / "dossiers.json", json.dumps(report, ensure_ascii=False, indent=2))
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["site_id", "site", "cms", "cms_state", "signal_channels", "signal_urls", "notes", "agency_sources"])
    cards = []
    channel_labels = {"html": "HTML conservé", "browser": "Navigateur", "path_check": "Contrôle actuel des URL"}
    cms_labels = {"detected": "détecté", "probable": "probable", "unknown": "indéterminé", "not_observed": "sans marqueur", "ambiguous": "ambigu"}
    for dossier in report["dossiers"]:
        writer.writerow([safe_cell(v) for v in (dossier["site_id"], dossier["site"], dossier["cms"].get("name"), dossier["cms"]["state"],
                         " | ".join(sorted({s["channel"] for s in dossier["signals"]})),
                         " | ".join(dict.fromkeys(s["url"] or "URL non consignée" for s in dossier["signals"])),
                         len(dossier["notes"]), " | ".join(dossier["source_urls"]))])
        card = '<article><h2>' + escape(dossier["site"]) + '</h2><p>Site ' + str(dossier["site_id"]) + ' · CMS dernière page : ' + escape(str(dossier["cms"].get("name") or "inconnu")) + ' / ' + escape(cms_labels.get(dossier["cms"]["state"], dossier["cms"]["state"])) + '</p>'
        for signal in dossier["signals"]:
            card += '<section><strong>' + escape(channel_labels[signal["channel"]]) + '</strong><p>' + escape(signal["finding"]["summary"]) + '</p><small>' + escape(str(signal["url"])) + '<br>' + escape(str(signal["observed_at"])) + ' · observation ' + str(signal["observation_id"]) + '</small></section>'
        check = dossier["latest_path_check"]
        if check:
            card += '<p>Contrôle des liens publiés : ' + escape(check["triage"]["state"]) + ' · ' + str(len(check["pages"])) + ' pages prévues · lot ' + escape(check["batch_id"]) + ' (' + escape(check["state"]) + '). Détails et dates dans dossiers.json.</p>'
        for note in dossier["notes"]:
            card += '<details open><summary>Note ' + escape(note["actor"]) + ' · ' + escape(note["created_at"]) + '</summary><pre>' + escape(note["body"]) + '</pre></details>'
        card += '<details><summary>Références publiées et preuves</summary>'
        for claim in dossier["agency_claims"]:
            card += '<p>' + escape(str(claim["client_name"] or "Nom non établi")) + ' · ' + escape(str(claim["source_url"])) + '<br>' + escape(str(claim["context"] or "")) + '<br><small>Observation ' + str(claim["observation_id"]) + ' · ' + escape(claim["observed_at"]) + '</small></p>'
        cards.append(card + '</details></article>')
    html = '<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'"><title>Dossiers à examiner</title><style>body{font:16px system-ui;max-width:1050px;margin:32px auto;padding:0 18px;color:#193347;background:#f4f7f9}article{background:#fff;border-left:5px solid #d87829;padding:22px;margin:22px 0;overflow-wrap:anywhere}h2{font-size:21px}section{padding:12px;background:#fff6e9;margin:12px 0}pre{white-space:pre-wrap;font:14px system-ui}p{line-height:1.5}summary{cursor:pointer}</style><h1>Dossiers à examiner</h1><p>'
    html += escape(report["generated_at"]) + ' · ' + str(report["corpus_sites"]) + ' identités · ' + str(len(report["dossiers"])) + ' dossiers</p><p>' + ' '.join(escape(s) for s in report["limitations"]) + '</p>' + ''.join(cards) + '</html>'
    atomic_write(output / "index.html", html)
    atomic_write(output / "dossiers.csv", stream.getvalue())
    return {"output": str(output), "summary": report["summary"], "corpus_sites": report["corpus_sites"], "network_calls": 0}
