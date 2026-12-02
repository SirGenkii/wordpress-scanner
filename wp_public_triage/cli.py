"""Interface du premier parcours ; aucune opération réseau lors d'un export/revue."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import sys

from .dataforseo import DataForSEOClient, ProviderError, load_credentials
from .exporting import export_batch
from .pipeline import EXTENSION_LIMITS, configuration, extend_batch, import_sources, run_batch
from .storage import Store


@contextmanager
def runner_lock(path):
    """Un seul exécuteur par base ; les compteurs SQLite restent atomiques."""
    lock = Path(str(path) + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Cette base est déjà utilisée par un autre exécuteur") from None
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def parser():
    result = argparse.ArgumentParser(description="Découverte d'agences et références avec preuves, budgets et reprise")
    result.add_argument("--db", type=Path, default=Path("data/triage.sqlite3"))
    sub = result.add_subparsers(dest="command", required=True)
    pilot = sub.add_parser("pilot", help="Lot réel ; reprend le dernier lot de la ville par défaut")
    pilot.add_argument("--city", default="Lyon")
    pilot.add_argument("--max-cost-usd", default="0.10")
    pilot.add_argument("--search-mode", choices=["standard", "live"], default="standard",
                       help="Standard résout les URL moteur en différé ; Live peut laisser des relais non résolus")
    pilot.add_argument("--credentials", type=Path, default=Path(".env.local"))
    pilot.add_argument("--new", action="store_true", help="Créer explicitement un nouveau lot ; budget global conservé")
    campaign = sub.add_parser("discover-wp", help="Découvrir des agences et leurs sites clients sur une à trois villes")
    campaign.add_argument("--cities", nargs="+", default=["Grenoble", "Saint-Étienne", "Annecy"])
    campaign.add_argument("--max-cost-usd", default="0.10")
    campaign.add_argument("--credentials", type=Path, default=Path(".env.local"))
    campaign.add_argument("--new", action="store_true", help="Nouvelle campagne explicite ; défaut reprise du même périmètre")
    growth = sub.add_parser("grow", help="Approfondir les portfolios connus sans recherche API")
    growth.add_argument("batch", help="Lot parent de découverte")
    growth.add_argument("--new", action="store_true", help="Nouveau lot borné explicite ; défaut reprise")
    growth.add_argument("--entry-policy", choices=["inherited_agency_depth", "proven_reference_urls"],
                        help="Avec --new seulement : fiches prouvées comme entrées, ou profondeur historique conservée")
    growth.add_argument("--completion-policy", choices=["collect_backlog", "stop_at_client_quota"],
                        help="Avec --new seulement : arrêter les GET au quota de nouveaux sites observés, ou continuer les fiches pour le prochain lot")
    growth.add_argument("--client-quota", type=int,
                        help="Avec --new seulement : quota abaissé de 1 à 40 nouveaux sites observés ; défaut 40")
    business = sub.add_parser("business", help="Découverte directe d'entreprises par activité et ville, budget partagé")
    business.add_argument("--city", default="Lyon")
    business.add_argument("--activity", default="plombier")
    business.add_argument("--max-cost-usd", default="0.10")
    business.add_argument("--credentials", type=Path, default=Path(".env.local"))
    business.add_argument("--new", action="store_true", help="Nouvelle recherche explicite ; défaut reprise du même périmètre")
    business.add_argument("--max-api-calls", type=int, help="Limite technique sur le total de la base, jusqu'à 1000 ; aucun changement de budget financier")
    imp = sub.add_parser("import", help="Lot à partir d'URL fournies, sans recherche API")
    imp.add_argument("--input", required=True, type=Path)
    imp.add_argument("--city", default="Lyon")
    resume = sub.add_parser("resume", help="Reprendre les tâches en attente sans refaire les tâches terminées")
    resume.add_argument("batch")
    resume.add_argument("--credentials", type=Path, default=Path(".env.local"))
    extension = sub.add_parser("extend", help="Explorer plus de références depuis un lot existant, sans nouvelle recherche API")
    extension.add_argument("batch", help="Lot parent contenant les découvertes conservées")
    for key, upper in EXTENSION_LIMITS.items():
        extension.add_argument("--" + key.replace("_", "-"), type=int, default=upper,
                               help=f"Entier de 1 à {upper} ; défaut %(default)s")
    status = sub.add_parser("status")
    status.add_argument("batch", nargs="?")
    export = sub.add_parser("export")
    export.add_argument("batch")
    export.add_argument("--out", type=Path)
    reextract = sub.add_parser("reextract", help="Réévaluer le cache avec historique, sans nouvelle requête")
    reextract.add_argument("batch")
    qualify = sub.add_parser("qualify", help="Identifier passivement CMS, technologies et état public depuis le cache, sans réseau")
    qualify.add_argument("batch")
    qualify.add_argument("--out", type=Path, help="Dossier d'export ; défaut data/exports/<lot>")
    front = sub.add_parser("front", help="Relever les anomalies de façade depuis le cache, sans réseau")
    front.add_argument("batch", nargs="?", default="all")
    inspect = sub.add_parser("inspect", help="Contrôler une page cliente connue et deux ressources CSS/JS déclarées")
    inspect.add_argument("batch", help="Lot de découverte parent ou all")
    inspect.add_argument("--sites", type=int, nargs="+", required=True)
    render = sub.add_parser("render", help="Observer le rendu JavaScript de sites connus dans un navigateur isolé")
    render.add_argument("batch", help="Lot de découverte parent ou all")
    render.add_argument("--sites", type=int, nargs="+", required=True, help="De 1 à 5 sites connus ; aucune URL libre")
    paths = sub.add_parser("check-paths", help="Contrôler les liens internes publiés de sites connus, sans URL devinée ni API")
    paths.add_argument("batch", help="Lot parent ou all")
    paths.add_argument("--sites", type=int, nargs="+", required=True)
    paths.add_argument("--pages-per-site", type=int, default=5)
    paths.add_argument("--out", type=Path)
    paths_report = sub.add_parser("paths-report", help="Exporter les preuves du contrôle des liens, sans réseau")
    paths_report.add_argument("batch")
    paths_report.add_argument("--out", type=Path)
    briefing = sub.add_parser("shortlist", help="Exporter les dossiers avec signal public ou note attribuée, sans réseau")
    briefing.add_argument("--out", type=Path, default=Path("data/exports/shortlist"))
    anomalies = sub.add_parser("anomalies", help="Exporter le compteur strict des WordPress avec anomalie sourcée, sans réseau")
    anomalies.add_argument("--out", type=Path, default=Path("data/exports/anomalies"))
    browser = sub.add_parser("browser", help="Relire ou réanalyser les observations navigateur, sans réseau")
    browser.add_argument("batch", nargs="?", default="all")
    browser.add_argument("--reanalyze", action="store_true")
    serve = sub.add_parser("serve", help="Ouvrir le tableau de revue sur l'interface locale uniquement")
    serve.add_argument("--port", type=int, default=8765)
    refresh = sub.add_parser("refresh", help="Actualiser explicitement des sites déjà découverts, sans recherche API")
    refresh.add_argument("batch", help="Lot de découverte parent")
    refresh.add_argument("--sites", type=int, nargs="+", required=True, help="Identifiants de 1 à 10 sites du lot")
    review = sub.add_parser("review")
    review.add_argument("relation", type=int)
    review.add_argument("--decision", choices=["accepted", "rejected", "ambiguous"], required=True)
    review.add_argument("--reason", required=True)
    note = sub.add_parser("note", help="Conserver une note datée sur un site existant, sans décider d'une relation")
    note.add_argument("site", type=int)
    note.add_argument("--body-file", type=Path, required=True)
    note.add_argument("--actor", default="owner", help="Auteur explicite ; ex. codex pour une analyse automatique")
    note.add_argument("--once", action="store_true", help="Réutiliser une note identique du même auteur")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "serve":
            from .server import serve
            serve(args.db, args.port)
            return 0
        if args.command == "anomalies":
            from .target_reporting import export_anomaly_target
            with Store(args.db, readonly=True) as store:
                print(json.dumps(export_anomaly_target(store, args.out), ensure_ascii=False, indent=2))
            return 0
        with runner_lock(args.db), Store(args.db) as store:
            if args.command == "status":
                value = store.summary(args.batch) if args.batch else store.rows("SELECT id,created_at,city,source,state,elapsed_seconds FROM batches ORDER BY created_at,id")
                print(json.dumps(value, ensure_ascii=False, indent=2))
                return 0
            if args.command == "shortlist":
                from .briefing import export_briefing
                print(json.dumps(export_briefing(store, args.out), ensure_ascii=False, indent=2))
                return 0
            if args.command == "review":
                store.review(args.relation, args.decision, args.reason)
                print("Décision humaine enregistrée ; relancer export pour actualiser les fichiers.")
                return 0
            if args.command == "note":
                from .review import add_note, add_note_once
                result = (add_note_once if args.once else add_note)(store, args.site, args.body_file.read_text(encoding="utf-8"), args.actor)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "export":
                if args.batch == "all":
                    from .exporting import export_corpus
                    summary = export_corpus(store, args.out or Path("data/exports/all"))
                else:
                    summary = export_batch(store, args.batch, args.out or Path("data/exports") / args.batch)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0
            if args.command in {"check-paths", "paths-report"}:
                from .paths import create_path_check, run_path_check, export_path_report
                batch_id = args.batch
                if args.command == "check-paths":
                    batch_id = create_path_check(store, args.batch, args.sites, args.pages_per_site)
                    print("Contrôle des liens : " + batch_id, flush=True)
                    try:
                        run_path_check(store, batch_id, progress=lambda message: print(message, flush=True))
                    finally:
                        export_path_report(store, batch_id, args.out or Path("data/exports") / batch_id)
                summary = export_path_report(store, batch_id, args.out or Path("data/exports") / batch_id)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0 if summary["state"] == "complete" or args.command == "paths-report" else 2
            if args.command == "front":
                from .front import analyze_front_batch, front_report
                batch_id = None if args.batch == "all" else args.batch
                result = {"run": analyze_front_batch(store, batch_id), "report": front_report(store, batch_id)}
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "browser":
                from .browsing import analyze_browser_batch, browser_report
                batch_id = None if args.batch == "all" else args.batch
                result = browser_report(store, batch_id)
                if args.reanalyze:
                    result = {"run": analyze_browser_batch(store, batch_id), "report": browser_report(store, batch_id)}
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "render":
                from .dashboard import collection_parent
                from .browsing import create_browser_check, run_browser_check
                parent = collection_parent(store, args.batch, args.sites)
                batch_id = create_browser_check(store, parent, args.sites)
                print("Rendu navigateur : " + batch_id, flush=True)
                try:
                    summary = run_browser_check(store, batch_id)
                finally:
                    export_batch(store, batch_id, Path("data/exports") / batch_id)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0 if store.batch(batch_id)["state"] == "complete" else 2
            if args.command == "inspect":
                from .dashboard import collection_parent
                from .front import create_front_check, run_front_check
                parent = collection_parent(store, args.batch, args.sites)
                batch_id = create_front_check(store, parent, args.sites)
                print("Contrôle de façade : " + batch_id, flush=True)
                summary = run_front_check(store, batch_id)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0 if store.batch(batch_id)["state"] == "complete" else 2
            if args.command == "reextract":
                if store.batch(args.batch)["source"] == "business":
                    from .business import reextract_business
                    result = reextract_business(store, args.batch)
                else:
                    from .reanalysis import reextract_batch
                    result = reextract_batch(store, args.batch)
                export_batch(store, args.batch, Path("data/exports") / args.batch)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "qualify":
                from .qualification import qualify_batch
                result = qualify_batch(store, args.batch)
                export_batch(store, args.batch, args.out or Path("data/exports") / args.batch)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "refresh":
                from .refresh import create_refresh, run_refresh
                from .dashboard import collection_parent
                from .front import analyze_front_batch
                batch_id = create_refresh(store, collection_parent(store, args.batch, args.sites), args.sites)
                print("Lot d'actualisation : " + batch_id, flush=True)
                summary = run_refresh(store, batch_id)
                summary["front_run"] = analyze_front_batch(store, batch_id)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0 if store.batch(batch_id)["state"] == "complete" else 2
            if args.command == "discover-wp":
                from .campaigns import campaign_configuration
                config = campaign_configuration(args.cities, args.max_cost_usd)
                existing = None if args.new else store.one("SELECT id FROM batches WHERE source='dataforseo' AND json_extract(config_json,'$.campaign_kind')='wp_discovery' AND json_extract(config_json,'$.cities')=? ORDER BY rowid DESC LIMIT 1", (json.dumps(config["cities"], ensure_ascii=False, separators=(",", ":")),))
                if existing and Decimal(store.batch(existing["id"])["config"]["max_cost_usd"]) != Decimal(config["max_cost_usd"]):
                    raise ValueError("Le lot existant possède un autre plafond ; utiliser resume")
                batch_id = existing["id"] if existing else store.create_batch(config)
            elif args.command == "grow":
                from .growth import create_growth, latest_growth
                if args.entry_policy is not None and not args.new:
                    raise ValueError("--entry-policy exige --new ; une reprise conserve sa politique et ses compteurs")
                if args.completion_policy is not None and not args.new:
                    raise ValueError("--completion-policy exige --new ; une reprise conserve sa politique et ses compteurs")
                if args.client_quota is not None and not args.new:
                    raise ValueError("--client-quota exige --new ; une reprise conserve sa politique et ses compteurs")
                existing = None if args.new else latest_growth(store, args.batch)
                options = {"entry_policy": args.entry_policy} if args.entry_policy is not None else {}
                if args.completion_policy is not None:
                    options["completion_policy"] = args.completion_policy
                if args.client_quota is not None:
                    options["client_quota"] = args.client_quota
                batch_id = existing or create_growth(store, args.batch, **options)
            elif args.command == "business":
                from .business import business_configuration, is_standard_business_search
                config = business_configuration(args.city, args.activity, args.max_cost_usd, max_api_calls=args.max_api_calls)
                existing = None
                if not args.new:
                    for candidate in store.rows("SELECT id,config_json FROM batches WHERE source='business' AND city=? AND json_extract(config_json,'$.activity')=? ORDER BY rowid DESC", (config["city"], config["activity"])):
                        old = json.loads(candidate["config_json"])
                        if (old.get("direct_discovery_kind") or old.get("search_provider") == "firecrawl"
                                or old.get("search_mode") != "standard" or old.get("channel") != "business"):
                            continue
                        from .pipeline import _validate_search_config
                        _validate_search_config(store.batch(candidate["id"]))
                        if not is_standard_business_search(old):
                            raise ValueError("Validation locale de la recherche : configuration Standard existante non reconnue")
                        existing = candidate
                        break
                if existing and Decimal(store.batch(existing["id"])["config"]["max_cost_usd"]) != Decimal(config["max_cost_usd"]):
                    raise ValueError("Le lot existant possède un autre plafond ; utiliser resume")
                if existing and args.max_api_calls is not None and store.api_call_limit(existing["id"]) != args.max_api_calls:
                    raise ValueError("La reprise conserve la limite technique du lot ; utiliser resume ou --new pour un autre périmètre explicite")
                batch_id = existing["id"] if existing else store.create_batch(config, source="business")
            elif args.command == "pilot":
                config = configuration(args.city, args.max_cost_usd, args.search_mode)
                existing = None if args.new else store.one("SELECT id FROM batches WHERE city=? AND source='dataforseo' ORDER BY rowid DESC LIMIT 1", (args.city,))
                if existing and Decimal(store.batch(existing["id"])["config"]["max_cost_usd"]) != Decimal(config["max_cost_usd"]):
                    raise ValueError("Le lot existant possède un autre plafond ; utiliser resume pour conserver sa configuration ou --new pour un nouveau lot explicite")
                batch_id = existing["id"] if existing else store.create_batch(config)
            elif args.command == "import":
                batch_id = store.create_batch(configuration(args.city), source="import")
                import_sources(store, batch_id, args.input)
            elif args.command == "extend":
                batch_id = extend_batch(store, args.batch, **{key: getattr(args, key) for key in EXTENSION_LIMITS})
            else:
                batch_id = args.batch
            batch = store.batch(batch_id)
            if batch["source"] == "path_check":
                from .paths import run_path_check, export_path_report
                try:
                    run_path_check(store, batch_id, progress=lambda message: print(message, flush=True))
                finally:
                    summary = export_path_report(store, batch_id, Path("data/exports") / batch_id)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0 if summary["state"] == "complete" else 2
            if batch["source"] == "browser":
                from .browsing import run_browser_check
                try:
                    summary = run_browser_check(store, batch_id)
                finally:
                    export_batch(store, batch_id, Path("data/exports") / batch_id)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0 if store.batch(batch_id)["state"] == "complete" else 2
            if batch["source"] == "front_check":
                from .front import run_front_check
                summary = run_front_check(store, batch_id)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0 if store.batch(batch_id)["state"] == "complete" else 2
            if batch["source"] == "business":
                from .business import run_business
                from .error_search import run_error_search, VERSION as ERROR_SEARCH_VERSION
                from .public_business_links import run_public_business_child, VERSION as PUBLIC_LINKS_VERSION
                public_import = batch["config"].get("direct_discovery_kind") == PUBLIC_LINKS_VERSION
                client = None if public_import else DataForSEOClient(load_credentials(args.credentials))
                print("Lot entreprises : " + batch_id, flush=True)
                try:
                    if public_import:
                        summary = run_public_business_child(store, batch_id, progress=lambda message: print(message, flush=True))
                    else:
                        run = run_error_search if batch["config"].get("direct_discovery_kind") == ERROR_SEARCH_VERSION else run_business
                        summary = run(store, batch_id, client=client, progress=lambda message: print(message, flush=True))
                finally:
                    export_batch(store, batch_id, Path("data/exports") / batch_id)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0 if store.batch(batch_id)["state"] == "complete" else 2
            if batch["source"] == "refresh":
                from .refresh import run_refresh
                from .front import analyze_front_batch
                summary = run_refresh(store, batch_id)
                summary["front_run"] = analyze_front_batch(store, batch_id)
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0 if store.batch(batch_id)["state"] == "complete" else 2
            client = None
            if batch["source"] == "dataforseo":
                client = DataForSEOClient(load_credentials(args.credentials))
            print("Lot : " + batch_id, flush=True)
            try:
                progress = lambda message: print(message, flush=True)
                if batch["config"].get("growth_policy"):
                    from .growth import run_growth
                    summary = run_growth(store, batch_id, progress=progress)
                elif batch["config"].get("campaign_kind") == "wp_discovery":
                    from .campaigns import run_campaign
                    summary = run_campaign(store, batch_id, client=client, progress=progress)
                else:
                    summary = run_batch(store, batch_id, client=client, progress=progress)
            finally:
                export_batch(store, batch_id, Path("data/exports") / batch_id)
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0 if summary["batch"]["state"] == "complete" else 2
    except KeyboardInterrupt:
        print("Interruption enregistrée. Reprendre avec la commande resume.", file=sys.stderr)
        return 130
    except sqlite3.Error:
        print("Erreur SQLite ; vérifier le chemin, les droits et la version de la base.", file=sys.stderr)
        return 2
    except (ValueError, OSError, ProviderError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
