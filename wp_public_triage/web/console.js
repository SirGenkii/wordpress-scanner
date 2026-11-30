"use strict";

// Source pages and provider responses are data. Render text and links, never HTML.
const consoleState = {csrf: null, monitor: null, settings: null, jobs: [], campaigns: [], exports: [],
  incidents: null, page: "incidents", group: "priority", offset: 0, limit: 20,
  incidentRequest: 0, proofRequest: 0, polling: false, timer: null, lastSuccess: null,
  intents: new Map(), ready: false, case: null, providerSaving: false};
const $ = (id) => document.getElementById(id);
const numberFormat = new Intl.NumberFormat("fr-FR");
const pageNames = {incidents: "Incidents", campaigns: "Campagnes", exports: "Exports", settings: "Fournisseurs et limites"};
const groupNames = {priority: "Incident sérieux", review: "À vérifier", minor_404: "404 mineure", maintenance: "Maintenance", unknown: "À qualifier"};
const groupDescriptions = {
  priority: "Erreurs PHP visibles ou réponses serveur en erreur. Confirmez leur contexte et leur impact avant une prise de contact.",
  review: "Redirections et autres signaux à examiner. La cause et leur caractère problématique restent à établir.",
  minor_404: "Des liens répondent 404, sans incident d’exécution retenu dans ce dossier. Ces cas sont séparés de la priorité de contact.",
  maintenance: "Une indisponibilité peut être déclarée comme maintenance. Sa durée et son état actuel sont à recontrôler.",
  all: "Tous les dossiers conservés, avec leur catégorie de revue. Un état inconnu reste distinct d’un problème confirmé."};
const stateNames = {pending: "Planifiée", queued: "En file", running: "En cours", pausing: "Pause demandée",
  paused: "En pause", cancelling: "Annulation demandée", cancelled: "Annulée", canceled: "Annulée",
  complete: "Terminée", completed: "Terminée", ready: "Disponible", interrupted: "Interrompue", limited: "Limite atteinte",
  stopped: "Arrêtée", error: "Erreur", provider_error: "Erreur fournisseur", access_missing: "Accès fournisseur manquant",
  waiting: "En attente", waiting_lock: "En attente du collecteur", exporting: "Export en cours", unknown: "État à confirmer"};
const terminalStates = new Set(["complete", "completed", "cancelled", "canceled"]);
const finishedSteps = new Set(["complete", "limited", "not_observed"]);
const phaseNames = {starting: "Préparation du traitement", analysis_cache: "Analyse des observations conservées",
  checking_paths: "Vérification des parcours publics", collecting_candidates: "Observation des références clientes",
  expanding_sources: "Exploration des sources et références", search_submission: "Soumission des recherches",
  publishing_reports: "Mise à jour des dossiers", exporting: "Préparation des exports",
  campaign: "Découverte et qualification des sites", recheck: "Revérification d’un site connu", export: "Génération d’une archive d’analyse"};
const managedKindNames = {campaign: "Découverte et qualification des sites", expansion: "Découverte et qualification des sites",
  recheck: "Revérification d’un site connu", export: "Génération d’une archive d’analyse", research: "Collecte et vérification du corpus"};

function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text !== undefined && text !== null) result.textContent = String(text);
  if (className) result.className = className;
  return result;
}
function icon(name) {
  const result = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  result.classList.add("icon"); result.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-" + name); result.append(use); return result;
}
function text(id, value) { $(id).textContent = String(value ?? ""); }
function clean(value, length = 400) { return typeof value === "string" ? value.slice(0, length) : ""; }
function integer(value) { return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null; }
function fmt(value) { return integer(value) === null ? "—" : numberFormat.format(value); }
function date(value, full = false) {
  if (typeof value !== "string" || !Number.isFinite(Date.parse(value))) return "Date non renseignée";
  return new Intl.DateTimeFormat("fr-FR", {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
    ...(full ? {year: "numeric", second: "2-digit", timeZoneName: "short"} : {})}).format(new Date(value));
}
function rows(value, key) {
  if (Array.isArray(value)) return value;
  if (value && Array.isArray(value[key])) return value[key];
  if (value && Array.isArray(value.items)) return value.items;
  return [];
}
function safeURL(value) {
  if (typeof value !== "string" || value.length > 3000 || /[\s\u0000-\u001f]/.test(value)) return null;
  try { const parsed = new URL(value); return ["https:", "http:"].includes(parsed.protocol) && !parsed.username && !parsed.password ? parsed : null; }
  catch { return null; }
}
function link(url, label) {
  const parsed = safeURL(url);
  if (!parsed) return node("span", clean(label) || "URL non disponible");
  const result = node("a", label || parsed.hostname.replace(/^www\./, ""));
  result.href = parsed.href; result.target = "_blank"; result.rel = "noopener noreferrer"; return result;
}
function tone(state) {
  if (["running", "queued", "complete", "priority", "review", "minor_404", "maintenance", "paused", "pausing", "warning"].includes(state)) return state;
  if (["error", "provider_error"].includes(state)) return "error";
  if (["limited", "interrupted", "cancelling", "stopped", "access_missing"].includes(state)) return "warning";
  return "neutral";
}
function tag(label, state = "neutral") { return node("span", label, "tag " + tone(state)); }
function stateTag(state) { return tag(stateNames[state] || "État non renseigné", state); }
function empty(target, title, explanation = "", symbol = "layers") {
  target.replaceChildren(); const result = node("div", null, "empty-state");
  const image = node("span", null, "empty-icon"); image.append(icon(symbol));
  result.append(image, node("strong", title)); if (explanation) result.append(node("p", explanation)); target.append(result);
}
function formMessage(id, message, error = false) { const e = $(id); e.textContent = message; e.classList.toggle("error", error); }
function announce(message, error = false) {
  const e = $(error ? "global-error" : "action-message"); e.textContent = message; e.hidden = false;
  if (!error) $("global-error").hidden = true;
}
function touchSync() {
  consoleState.lastSuccess = new Date().toISOString(); text("connection-label", "Synchronisé");
  $("connection-label").classList.remove("offline"); text("last-sync", "Dernière lecture : " + date(consoleState.lastSuccess));
}
function intent(id, payload) {
  const signature = JSON.stringify(payload), prior = consoleState.intents.get(id);
  if (prior?.signature === signature) return prior.key;
  const key = crypto.randomUUID ? crypto.randomUUID() : [...crypto.getRandomValues(new Uint8Array(16))].map((v) => v.toString(16).padStart(2, "0")).join("");
  consoleState.intents.set(id, {signature, key}); return key;
}

async function request(path, {method = "GET", body, sensitive = false} = {}) {
  const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 20000);
  const headers = {Accept: "application/json"};
  if (method !== "GET") { headers["Content-Type"] = "application/json"; headers["X-CSRF-Token"] = consoleState.csrf || ""; }
  try {
    const response = await fetch(path, {method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin", cache: "no-store", signal: controller.signal});
    let data; try { data = await response.json(); } catch { data = {}; }
    if (!response.ok) {
      const message = [401, 403].includes(response.status)
        ? "Accès refusé ou session expirée. Actualisez la page et reconnectez-vous si nécessaire."
        : sensitive
          ? response.status === 503 ? "Le coffre sécurisé est indisponible. Vérifiez sa configuration sur le serveur."
          : "L’accès n’a pas été modifié. Vérifiez les champs et la disponibilité du coffre sécurisé."
        : clean(data.error, 350) || "L’opération n’a pas abouti (HTTP " + response.status + ").";
      const error = new Error(message); error.status = response.status; throw error;
    }
    if (!data || typeof data !== "object") throw new Error("Réponse du serveur illisible.");
    return data;
  } catch (error) {
    if (error.name === "AbortError") throw new Error("La réponse prend trop de temps. L’état de la tâche sera vérifié à la prochaine lecture.");
    if (error instanceof TypeError) throw new Error("Connexion au serveur impossible. Les données affichées peuvent être anciennes.");
    throw error;
  } finally { clearTimeout(timeout); }
}

function renderMonitor(data) {
  consoleState.monitor = data;
  const worker = data?.worker || {}, managed = data?.managed || {}, queued = integer(managed.queued) ?? 0;
  const kind = managed.kind || managed.job_kind || data?.current?.kind;
  const activeManaged = (integer(managed.running) ?? 0) > 0 && worker.confirmed_running === true;
  const state = data?.state === "complete" && activeManaged ? "running" : queued > 0 && data?.state === "complete" ? "queued" : data?.state || "unknown";
  const titles = {running: "Collecte et analyse en cours", complete: "Traitement terminé", error: "Un traitement a rencontré une erreur",
    interrupted: "Collecte interrompue", stopped: "Collecte arrêtée", waiting: "Collecte en attente", exporting: "Préparation des exports",
    paused: "Traitements en pause", pending: "Traitements planifiés", queued: "Traitements en attente", unknown: "Activité à confirmer"};
  const runningTitle = kind === "export" ? "Génération d’une archive en cours" : kind === "recheck" ? "Vérification d’un site en cours"
    : kind === "campaign" ? "Campagne de découverte en cours" : titles.running;
  text("collector-title", state === "running" ? runningTitle : titles[state] || "Activité à confirmer");
  $("collector-symbol").className = "activity-symbol " + (worker.confirmed_running === true ? "running" : state === "complete" ? "complete" : ["error", "interrupted", "stopped"].includes(state) ? "error" : "neutral");
  const pieces = [];
  if (worker.confirmed_running === true) {
    pieces.push(phaseNames[worker.phase] || managedKindNames[kind] || "Processus confirmé actif");
    const name = clean(managed.name || managed.job_name || data?.current?.name, 140); if (name) pieces.push(name);
  }
  else if (["pending", "queued", "waiting", "waiting_lock"].includes(state) || queued > 0) pieces.push(queued > 0 ? fmt(queued) + (queued === 1 ? " tâche attend le collecteur" : " tâches attendent le collecteur") : "Le traitement attend son prochain lancement");
  else if (worker.confirmed_running === false) pieces.push("Le processus suivi n’est plus actif");
  else pieces.push(clean(data?.reason, 180) || "La présence du collecteur n’est pas confirmée");
  if (worker.confirmed_running === true && queued > 0) pieces.push(fmt(queued) + " en attente");
  if ((integer(managed.errors) ?? 0) > 0) pieces.push(fmt(managed.errors) + (managed.errors === 1 ? " tâche en erreur à examiner" : " tâches en erreur à examiner"));
  if (data?.freshness?.last_activity_at) pieces.push("Activité : " + date(data.freshness.last_activity_at));
  else if (data?.plan?.updated_at) pieces.push("Point de reprise : " + date(data.plan.updated_at));
  if (state === "complete" && data?.plan?.finished_at) pieces.push("Fin : " + date(data.plan.finished_at));
  text("collector-description", pieces.join(" · "));
  const analysis = data?.progress?.analysis || {};
  text("metric-wordpress", fmt(analysis.wordpress_sites));
  text("metric-checked", integer(analysis.checked_sites) !== null ? fmt(analysis.checked_sites) + " avec un contrôle public frais" : "Couverture des contrôles à confirmer");
}

function normalizedCounts(data) {
  const source = data?.counts || data?.groups || {}, result = {};
  for (const group of ["priority", "review", "minor_404", "maintenance", "unknown"]) {
    const value = source[group]; result[group] = data?.available === false ? null : integer(value) ?? integer(value?.count) ?? null;
  }
  return result;
}
function renderCounts(data) {
  const counts = normalizedCounts(data);
  text("metric-priority", fmt(counts.priority)); text("metric-review", fmt(counts.review)); text("metric-minor", fmt(counts.minor_404));
  for (const e of document.querySelectorAll("[data-group-count]")) e.textContent = fmt(counts[e.dataset.groupCount]);
  $("nav-priority-count").hidden = counts.priority === null; text("nav-priority-count", fmt(counts.priority));
}
function caseGroup(value) { const id = value?.classification?.group || value?.group || value?.priority_group; return groupNames[id] ? id : "unknown"; }
function caseURL(value) {
  const candidates = [value?.url, value?.site, value?.canonical_site, ...(Array.isArray(value?.sites) ? value.sites : [])];
  return candidates.find((item) => safeURL(item)) || null;
}
function caseID(value) { return integer(value?.canonical_site_id) || integer(value?.site_id) || null; }
function caseDate(value) {
  return value?.latest_observed_at || value?.observed_at || (Array.isArray(value?.signals)
    ? value.signals.map((s) => s.observed_at).filter((s) => typeof s === "string").sort().at(-1) : null);
}
function reasonText(value) {
  const reasons = value?.classification?.reasons || value?.reasons || [];
  const list = Array.isArray(reasons) ? reasons.map((v) => typeof v === "string" ? v : v?.summary || v?.label || "").filter(Boolean) : [];
  return clean(value?.summary, 240) || clean(list.join(" · "), 240) || signalSummary(value?.signals?.[0]) || "Consulter le détail des observations conservées.";
}
function signalSummary(signal) {
  if (!signal || typeof signal !== "object") return "";
  return clean(signal.summary || signal.description || signal.message, 240)
    || (Array.isArray(signal.findings) ? signal.findings.map((f) => clean(f.summary || f.label || f.message || f.code, 150)).filter(Boolean).join(" · ").slice(0, 240) : "");
}
function roleLabels(value) {
  const roles = Array.isArray(value?.roles) ? value.roles : [];
  return roles.map((role) => ({client: "Référence cliente", agency: "Agence", business: "Entreprise"})[role]).filter(Boolean);
}
function cmsLabel(value) {
  if (value?.wordpress || value?.cms?.name === "WordPress") return "Preuve WordPress";
  return "CMS à confirmer";
}

function renderIncidents(data) {
  consoleState.incidents = data; renderCounts(data);
  const cases = rows(data, "cases"), total = integer(data.total) ?? cases.length, target = $("incident-results");
  target.setAttribute("aria-busy", "false"); target.setAttribute("aria-labelledby", "filter-" + consoleState.group);
  text("incident-total", fmt(total) + (total === 1 ? " dossier" : " dossiers"));
  const reportedAt = data.report_generated_at || data.generated_at;
  text("incident-datestamp", (reportedAt ? "Rapport du " + date(reportedAt, true) : "Date du rapport non renseignée") + (data.report_stale ? " · données anciennes à recontrôler" : ""));
  $("incident-error").hidden = true;
  text("group-description", groupDescriptions[consoleState.group]);
  if (data.available === false) empty(target, "Le rapport n’est pas encore disponible", clean(data.notice || data.reason, 300) || "Les dossiers apparaîtront après la publication d’un rapport. Cette absence n’établit pas qu’il n’y a aucun incident.", "file");
  else if (!cases.length) empty(target, consoleState.group === "priority" ? "Aucun incident sérieux dans cette sélection" : "Aucun dossier dans cette sélection",
    consoleState.group === "priority" ? "Les redirections à qualifier et les 404 mineures restent accessibles dans leurs vues respectives." : "Les autres catégories et le corpus restent accessibles.", "check");
  else {
    target.replaceChildren();
    const header = node("div", null, "incident-table-head");
    for (const label of ["SITE", "CONSTAT RETENU", "DERNIÈRE OBSERVATION", "DOSSIER"]) header.append(node("span", label)); target.append(header);
    for (const item of cases) {
      const row = node("article", null, "incident-row"), site = node("div", null, "incident-site"), url = caseURL(item), parsed = safeURL(url);
      const title = link(url, parsed?.hostname.replace(/^www\./, "") || clean(item.name, 100) || "Site à identifier"); title.className = "site-title";
      const meta = node("div", null, "site-metadata"); meta.append(node("span", cmsLabel(item), "cms"));
      const id = caseID(item); if (id) meta.append(node("span", "Site " + id));
      const roles = roleLabels(item); if (roles.length) meta.append(node("span", roles.join(" / ")));
      site.append(title, meta);
      const summary = node("div", null, "incident-summary"), group = caseGroup(item);
      summary.append(tag(groupNames[group], group), node("p", reasonText(item)));
      const when = node("div", date(caseDate(item)), "incident-date");
      const actions = node("div", null, "incident-actions"), button = node("button", "Examiner", "button secondary small"); button.type = "button";
      button.setAttribute("aria-label", "Examiner le dossier " + (parsed?.hostname || id || "du site")); button.addEventListener("click", () => openCase(item)); actions.append(button);
      row.append(site, summary, when, actions); target.append(row);
    }
  }
  text("incident-range", total ? (consoleState.offset + 1) + "–" + Math.min(consoleState.offset + cases.length, total) + " sur " + fmt(total) : "");
  $("incident-previous").disabled = consoleState.offset === 0;
  $("incident-next").disabled = data.next_offset === null || (data.next_offset === undefined && consoleState.offset + cases.length >= total);
}

async function loadIncidents({quiet = false} = {}) {
  const token = ++consoleState.incidentRequest, group = consoleState.group, offset = consoleState.offset;
  if (!quiet) {
    const target = $("incident-results"), loading = node("div", null, "loading-state"); loading.append(node("span", null, "loader"), document.createTextNode("Lecture de la sélection…"));
    target.replaceChildren(loading); target.setAttribute("aria-busy", "true"); text("incident-total", "Chargement…"); text("incident-range", "");
    text("group-description", groupDescriptions[group]);
  }
  try {
    const data = await request("/api/manage/incidents?group=" + encodeURIComponent(group) + "&limit=" + consoleState.limit + "&offset=" + offset);
    if (token !== consoleState.incidentRequest) return;
    renderIncidents(data); touchSync();
  } catch (error) {
    if (token !== consoleState.incidentRequest) return;
    $("incident-results").setAttribute("aria-busy", "false");
    if (!quiet) empty($("incident-results"), "Cette sélection n’a pas pu être lue", "Un nouvel essai aura lieu automatiquement.", "refresh");
    text("incident-error", "Lecture des dossiers indisponible. Les éléments affichés proviennent de la dernière lecture réussie. " + error.message); $("incident-error").hidden = false;
    if (!quiet) announce("Lecture des dossiers impossible : " + error.message, true);
    throw error;
  }
}
async function chooseGroup(group) {
  if (!(group in groupDescriptions)) return;
  consoleState.group = group; consoleState.offset = 0;
  for (const button of document.querySelectorAll(".filter-tab")) {
    const selected = button.dataset.group === group; button.classList.toggle("active", selected);
    button.setAttribute("aria-selected", String(selected)); button.tabIndex = selected ? 0 : -1;
  }
  if (consoleState.page !== "incidents") { location.hash = "incidents"; return; }
  try { await loadIncidents(); } catch { /* the visible error is already rendered */ }
}

function definition(list, label, value) { list.append(node("dt", label), node("dd", value)); }
function openCase(item) {
  consoleState.case = item; const url = caseURL(item), group = caseGroup(item), id = caseID(item);
  text("case-title", safeURL(url)?.hostname.replace(/^www\./, "") || "Dossier du site");
  const content = $("case-content"); content.replaceChildren();
  const notice = node("div", null, "notice " + (group === "priority" ? "danger" : "info"));
  notice.append(node("strong", groupNames[group] + ". "), document.createTextNode(groupDescriptions[group] || "Constat à qualifier.")); content.append(notice);
  const details = node("dl");
  if (url) { details.append(node("dt", "Site")); const value = node("dd"); value.append(link(url, url)); details.append(value); }
  if (id) definition(details, "Identifiant", fmt(id));
  definition(details, "WordPress", cmsLabel(item) + " ; consulter sa date dans les preuves");
  definition(details, "Dernier constat", date(caseDate(item), true));
  if (roleLabels(item).length) definition(details, "Provenance", roleLabels(item).join(" / "));
  content.append(details, node("h3", "Observations conservées"));
  const signals = Array.isArray(item.signals) ? item.signals.slice(0, 30) : [];
  if (!signals.length) content.append(node("p", reasonText(item), "small-copy"));
  for (const signal of signals) {
    const card = node("section", null, "signal-card");
    const status = signal.http_status ?? signal.status ?? (Array.isArray(signal.findings) ? signal.findings.flatMap((f) => Array.isArray(f.evidence) ? f.evidence : []).map((e) => e.status).find((s) => integer(s) !== null) : null);
    card.append(node("h4", clean(signal.label || signal.category_label, 160) || (integer(status) ? "Réponse HTTP " + status : "Constat public")));
    if (signal.url) card.append(link(signal.url, signal.url));
    const summary = signalSummary(signal); if (summary) card.append(node("p", summary));
    const why = signal.published_from || signal.source_url; if (why) { const p = node("p", "Lien publié depuis : "); p.append(link(why, why)); card.append(p); }
    for (const proof of (Array.isArray(signal.publication_proofs) ? signal.publication_proofs : []).slice(0, 3)) {
      const p = node("p", null, "publication-proof"); if (proof.anchor) p.append(document.createTextNode("« " + clean(proof.anchor, 120) + " » · "));
      if (proof.source_url || proof.url) p.append(link(proof.source_url || proof.url, proof.source_url || proof.url));
      if (proof.source_observed_at || proof.observed_at) p.append(document.createTextNode(" · " + date(proof.source_observed_at || proof.observed_at)));
      if (p.childNodes.length) card.append(p);
    }
    if (signal.observed_at) card.append(node("p", date(signal.observed_at, true), "signal-meta"));
    const oid = integer(signal.observation_id); if (oid) { const b = node("button", "Lire la preuve datée", "plain-button"); b.type = "button"; b.addEventListener("click", () => openProof(oid)); card.append(b); }
    content.append(card);
  }
  const limits = item.classification?.limitations || item.limitations;
  if (Array.isArray(limits) && limits.length) { content.append(node("h3", "Limites du constat")); const list = node("ul"); for (const limit of limits.slice(0, 8)) if (typeof limit === "string") list.append(node("li", clean(limit, 450))); content.append(list); }
  const actions = $("case-actions"); actions.replaceChildren();
  if (id) {
    const mode = node("select"); mode.setAttribute("aria-label", "Type de revérification");
    for (const [value, label] of [["paths", "Parcours publics"], ["refresh", "Page d’accueil"], ["front", "Façade et ressources"]]) { const o = node("option", label); o.value = value; mode.append(o); }
    const refresh = node("button", null, "button primary"); refresh.type = "button"; refresh.append(icon("refresh"), document.createTextNode("Revérifier ce site"));
    const message = node("p", null, "form-message"); message.setAttribute("role", "status");
    refresh.addEventListener("click", async () => {
      refresh.disabled = true; message.textContent = "Mise en file…"; message.classList.remove("error");
      const payload = {site_id: id, mode: mode.value}; payload.idempotency_key = intent("case-recheck-" + id, payload);
      try { await request("/api/manage/recheck", {method: "POST", body: payload}); consoleState.intents.delete("case-recheck-" + id); message.textContent = "Vérification mise en file. Son avancement est visible dans Campagnes."; await reloadJobs(); }
      catch (error) { message.textContent = error.message; message.classList.add("error"); }
      finally { refresh.disabled = false; }
    });
    const exportButton = node("button", "Exporter ce dossier", "button secondary"); exportButton.type = "button";
    exportButton.addEventListener("click", () => { $("case-dialog").close(); $("export-scope").value = "site"; $("export-site-id").value = id; toggleExportFields(); location.hash = "exports"; });
    actions.append(mode, refresh, exportButton, message);
  }
  $("case-dialog").showModal();
}

async function openProof(observationId) {
  const token = ++consoleState.proofRequest, target = $("proof-content");
  text("proof-title", "Observation " + observationId); target.replaceChildren(node("p", "Lecture de la preuve…", "small-copy"));
  if (!$("proof-dialog").open) $("proof-dialog").showModal();
  try {
    const data = await request("/api/monitor/observation?id=" + observationId);
    if (token !== consoleState.proofRequest) return;
    target.replaceChildren(); const value = data.observation || data, details = node("dl");
    definition(details, "Observation", fmt(integer(value.id) || integer(value.observation_id) || observationId));
    definition(details, "Date", date(value.observed_at, true));
    const status = value.http_status ?? value.status; definition(details, "Réponse", integer(status) !== null ? "HTTP " + status : "Non renseignée");
    const url = value.url || value.requested_url; if (url) { details.append(node("dt", "URL")); const dd = node("dd"); dd.append(link(url, url)); details.append(dd); }
    const cms = value.cms || data.cms, cmsStates = {detected: "détecté", probable: "probable", unknown: "non établi", not_detected: "non détecté"};
    if (cms) definition(details, "CMS observé", typeof cms === "string" ? cms : (cms.name || "Non établi") + (cms.state ? " · " + (cmsStates[cms.state] || "à confirmer") : ""));
    target.append(details);
    const candidates = Array.isArray(data.findings) ? data.findings : Array.isArray(value.findings) ? value.findings
      : Array.isArray(data.analyses) ? data.analyses.slice(0, 8).flatMap((analysis) => Array.isArray(analysis.findings) ? analysis.findings : []) : [];
    const seen = new Set(), findings = candidates.filter((finding) => { const key = (finding.code || "") + ":" + (finding.summary || ""); if (seen.has(key)) return false; seen.add(key); return true; });
    if (findings.length) target.append(node("h3", "Constats conservés"));
    for (const finding of findings.slice(0, 15)) {
      const card = node("section", null, "signal-card");
      card.append(node("h4", clean(finding.summary || finding.message || finding.label || finding.code, 500) || "Constat"));
      for (const proof of (Array.isArray(finding.evidence) ? finding.evidence : []).slice(0, 4)) {
        const excerpt = clean(proof.text || proof.excerpt || proof.value, 1200); if (excerpt) card.append(node("blockquote", excerpt));
        if (proof.url) card.append(link(proof.url, proof.url));
      }
      target.append(card);
    }
    const rawPublished = data.publication_proofs || data.published_links || data.publication || data.source_links || data.published_from;
    const published = Array.isArray(rawPublished) ? rawPublished.map((item) => item.evidence || item).filter((item) => item.source_url || item.url) : [];
    if (published.length) {
      target.append(node("h3", "Parcours publié"));
      for (const proof of published.slice(0, 8)) { const p = node("p", null, "small-copy"); if (proof.anchor) p.append(document.createTextNode("« " + clean(proof.anchor, 150) + " » · ")); if (proof.source_url || proof.url) p.append(link(proof.source_url || proof.url, proof.source_url || proof.url)); if (proof.source_observed_at || proof.observed_at) p.append(document.createTextNode(" · " + date(proof.source_observed_at || proof.observed_at))); target.append(p); }
    }
    const limits = data.limitations || value.limitations;
    if (Array.isArray(limits) && limits.length) { target.append(node("h3", "Limites de l’observation")); const list = node("ul"); for (const limit of limits.slice(0, 8)) if (typeof limit === "string") list.append(node("li", clean(limit, 450))); target.append(list); }
  } catch (error) { if (token === consoleState.proofRequest) target.replaceChildren(node("p", error.message, "small-copy")); }
}

function campaignID(value) { return clean(value.id || value.campaign_id || value.plan_id, 100); }
function campaignCities(value) {
  const candidates = Array.isArray(value.cities) ? value.cities : Array.isArray(value.steps) ? value.steps.flatMap((s) => Array.isArray(s.cities) ? s.cities : s.city ? [s.city] : []) : value.city ? [value.city] : [];
  return [...new Set(candidates.filter((v) => typeof v === "string"))];
}
function campaignName(value) {
  const id = campaignID(value), given = clean(value.name || value.label || value.title, 150);
  if (given && given !== id) return given;
  const wave = consoleState.monitor?.waves?.find((w) => w.id === id); if (wave?.label) return clean(wave.label, 150);
  if (value.kind === "research" || id.startsWith("research:")) return "Collecte et vérifications du corpus";
  const cities = campaignCities(value); if (cities.length) return "Découverte — " + cities.slice(0, 3).join(", ") + (cities.length > 3 ? "…" : "");
  return "Approfondissement des références";
}
function renderCampaigns(value) {
  consoleState.campaigns = rows(value, "campaigns"); text("campaign-count", fmt(consoleState.campaigns.length) + " campagnes");
  const target = $("campaign-list"), selection = $("export-campaign-id"), selected = selection.value;
  selection.replaceChildren(node("option", "Choisir une campagne")); selection.firstChild.value = "";
  for (const campaign of consoleState.campaigns) { const option = node("option", campaignName(campaign)); option.value = campaignID(campaign); selection.append(option); }
  selection.value = selected;
  if (!consoleState.campaigns.length) { empty(target, "Les campagnes apparaîtront ici", "Créez une première campagne ou retrouvez le traitement historique dans le suivi détaillé.", "grid"); return; }
  target.replaceChildren();
  for (const campaign of consoleState.campaigns.slice(0, 60)) {
    const item = node("article", null, "campaign-item"), main = node("div"); main.append(node("h3", campaignName(campaign)));
    const allCities = campaignCities(campaign), cities = allCities.slice(0, 5).map((v) => clean(v, 60)).join(", ") + (allCities.length > 5 ? "…" : "");
    main.append(node("p", [campaign.channel === "business" ? "Entreprises" : campaign.channel === "agency" ? "Références d’agences" : "Campagne de découverte", clean(campaign.activity, 100), cities].filter(Boolean).join(" · ")));
    const progress = node("div", null, "campaign-progress"), steps = Array.isArray(campaign.steps) ? campaign.steps : [];
    const total = integer(campaign.steps_total) ?? integer(campaign.progress?.steps_total) ?? (steps.length || null);
    const done = integer(campaign.steps_finished) ?? integer(campaign.progress?.steps_finished) ?? (steps.length ? steps.filter((s) => finishedSteps.has(s.state)).length : null);
    if (total !== null && done !== null) {
      progress.append(node("span", fmt(done) + " / " + fmt(total) + " étapes traitées"));
      const track = node("div", null, "progress-track"), fill = node("span"); fill.style.width = Math.max(0, Math.min(100, 100 * done / (total || 1))) + "%"; track.append(fill); progress.append(track);
    } else progress.append(node("span", campaign.updated_at ? "Mis à jour le " + date(campaign.updated_at) : "Progression dans le suivi"));
    const actions = node("div"), status = campaign.job_state || campaign.state || "unknown";
    const waveManaged = !campaign.job_id && consoleState.monitor?.worker?.confirmed_running === true
      && ["running", "exporting"].includes(consoleState.monitor?.state) && consoleState.monitor?.waves?.some((w) => w.id === campaignID(campaign));
    const isCurrent = consoleState.monitor?.current?.id === campaignID(campaign);
    actions.append(waveManaged && status === "paused" ? tag(isCurrent ? "En cours" : "Entre deux étapes", isCurrent ? "running" : "neutral") : stateTag(status));
    if (!terminalStates.has(status) && !["running", "queued", "pausing", "cancelling"].includes(status) && !waveManaged) { const button = node("button", "Reprendre", "button secondary small"); button.type = "button"; button.addEventListener("click", async () => {
      button.disabled = true;
      try { await request("/api/manage/campaigns/resume", {method: "POST", body: {campaign_id: campaignID(campaign)}}); announce("Campagne mise en file pour reprendre ses étapes restantes."); await reloadJobs(); }
      catch (error) { announce(error.message, true); } finally { button.disabled = false; }
    }); actions.append(button); }
    item.append(main, progress, actions); target.append(item);
  }
}
function jobName(job) {
  return clean(job.name || job.title || job.label || job.payload?.name, 160) || ({campaign: "Campagne de découverte", recheck: "Revérification du site", export: "Préparation d’un export", research: "Collecte historique"})[job.kind || job.type] || "Traitement enregistré";
}
function renderJobs(value) {
  consoleState.jobs = rows(value, "jobs"); text("job-count", fmt(consoleState.jobs.length) + " tâches");
  const target = $("job-list"); if (!consoleState.jobs.length) { empty(target, "La file est prête", "Les nouvelles campagnes, vérifications et exports seront suivis ici.", "clock"); return; }
  target.replaceChildren();
  for (const job of consoleState.jobs.slice(0, 60)) {
    const row = node("article", null, "job-row"), main = node("div"); main.append(node("div", jobName(job), "job-name"));
    const targetID = job.site_id || job.payload?.site_id, id = clean(job.id || job.job_id, 100);
    main.append(node("p", (targetID ? "Site " + targetID + " · " : "") + "Tâche " + id.slice(0, 12), "job-meta"));
    const status = node("div", null, "job-status"); status.append(stateTag(job.state || "unknown"));
    if (job.message || job.phase) status.append(node("p", clean(job.message || phaseNames[job.phase], 130)));
    const when = node("div", date(job.updated_at || job.created_at), "job-time"), actions = node("div", null, "job-actions");
    const state = job.state || "unknown";
    if (!terminalStates.has(state) && !["pausing", "cancelling"].includes(state)) {
      const action = ["running", "queued", "pending", "waiting", "waiting_lock"].includes(state) ? "pause" : "resume";
      const button = node("button", action === "pause" ? "Pause" : "Reprendre", "button secondary small"); button.type = "button";
      button.addEventListener("click", () => changeJob(id, action, button)); actions.append(button);
      const cancel = node("button", "Annuler", "plain-button"); cancel.type = "button"; cancel.addEventListener("click", () => changeJob(id, "cancel", cancel)); actions.append(cancel);
    }
    row.append(main, status, when, actions);
    if (job.error || job.stop_reason) row.append(node("p", clean(job.error || job.stop_reason, 500), "job-error"));
    target.append(row);
  }
}
async function reloadJobs() { const data = await request("/api/manage/jobs"); renderJobs(data); return data; }
async function changeJob(id, action, button) {
  button.disabled = true;
  try { await request("/api/manage/jobs/action", {method: "POST", body: {id, action}}); announce(action === "pause" ? "Pause demandée. Elle prendra effet au prochain point de reprise." : action === "cancel" ? "Annulation demandée. Les preuves déjà conservées restent disponibles." : "Reprise mise en file."); await reloadJobs(); }
  catch (error) { announce(error.message, true); } finally { button.disabled = false; }
}
function bytes(value) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return "Taille non renseignée";
  if (value < 1024) return fmt(Math.round(value)) + " octets";
  if (value < 1024 * 1024) return Math.round(value / 1024) + " Ko";
  if (value < 1024 ** 3) return (value / 1024 ** 2).toLocaleString("fr-FR", {maximumFractionDigits: 1}) + " Mo";
  return (value / 1024 ** 3).toLocaleString("fr-FR", {maximumFractionDigits: 2}) + " Go";
}
function renderExports(value) {
  consoleState.exports = rows(value, "exports"); text("export-count", fmt(consoleState.exports.length) + " archives");
  const target = $("export-list"); if (!consoleState.exports.length) { empty(target, "Vos archives apparaîtront ici", "Préparez un export pour transmettre les données à un agent en local.", "download"); return; }
  target.replaceChildren();
  for (const item of consoleState.exports.slice(0, 60)) {
    const row = node("article", null, "export-row"), main = node("div"), id = clean(item.id || item.export_id || item.job_id, 120);
    const scope = item.scope || item.payload?.scope;
    main.append(node("div", clean(item.name || item.filename || item.label, 170) || (scope === "site" ? "Dossier d’un site" : scope === "campaign" ? "Dossier de campagne" : "Export de la base"), "export-title"));
    main.append(node("p", date(item.created_at || item.generated_at) + " · " + (item.include_html || item.payload?.include_html ? "Avec HTML conservé" : "Preuves structurées"), "export-meta"));
    const state = item.state || (item.available ? "complete" : "unknown"), status = node("div", null, "export-state");
    status.append(stateTag(state)); const size = item.size_bytes ?? item.bytes ?? item.size; if (typeof size === "number") status.append(node("p", bytes(size)));
    row.append(main, status);
    if (["complete", "completed", "ready"].includes(state) && id && item.available !== false) { const download = node("a", null, "button secondary small"); download.href = "/api/manage/exports/download?id=" + encodeURIComponent(id); download.append(icon("download"), document.createTextNode("Télécharger")); row.append(download); }
    if (item.error) row.append(node("p", clean(item.error, 300), "job-error")); target.append(row);
  }
}

function providers() {
  const value = consoleState.settings?.providers?.configured;
  return Array.isArray(value) ? value : value && typeof value === "object" ? Object.entries(value).map(([id, item]) => typeof item === "object" ? {id, ...item} : {id, configured: !!item}) : [];
}
function renderProvider() {
  const all = consoleState.settings?.providers || {}, ready = all.vault_ready === true, id = $("provider-id").value;
  const current = providers().find((item) => item.id === id), supported = id === "dataforseo";
  const uncertain = !!all.error || current?.usable === false || current?.credentials_available === false;
  const notice = $("vault-notice"); notice.className = "vault-notice " + (ready ? "ready" : "locked");
  notice.textContent = ready ? "Le coffre sécurisé est disponible. Les accès sont conservés côté serveur et ne sont jamais réaffichés."
    : "Le coffre sécurisé est indisponible. " + (clean(all.error, 300) || "Vérifiez la clé maître configurée dans Coolify.") + " Les accès ne peuvent pas être modifiés tant que le coffre reste verrouillé.";
  $("provider-save").disabled = !ready || !consoleState.csrf || consoleState.providerSaving;
  $("provider-disable").hidden = !current?.configured; $("provider-disable").disabled = !ready || !current?.configured || !consoleState.csrf || consoleState.providerSaving;
  $("provider-id").disabled = consoleState.providerSaving;
  $("provider-dataforseo-fields").hidden = !supported; $("provider-other-fields").hidden = supported;
  $("provider-login").required = supported; $("provider-password").required = supported; $("provider-api-key").required = !supported;
  $("provider-connector-notice").hidden = supported;
  const state = $("provider-current"); state.replaceChildren();
  state.append(tag(current?.configured ? uncertain ? "Accès à confirmer" : "Accès enregistré" : current?.disabled || current?.source === "disabled" ? "Accès désactivé" : "Aucun accès enregistré", current?.configured ? uncertain ? "warning" : "running" : "neutral"));
  if (current?.source === "environment") state.append(node("span", uncertain ? "Accès historique présent dans l’environnement" : "Configuré dans l’environnement du serveur"));
  if (current?.updated_at) state.append(node("span", "Mis à jour le " + date(current.updated_at)));
  const dataforseo = providers().find((item) => item.id === "dataforseo"), warning = $("campaign-provider-notice");
  const accessUncertain = !!all.error || dataforseo?.usable === false || dataforseo?.credentials_available === false;
  warning.hidden = !!dataforseo?.configured && !accessUncertain;
  warning.textContent = dataforseo?.configured && accessUncertain
    ? "Un accès DataForSEO est enregistré, mais sa disponibilité doit être confirmée. Vérifiez le coffre et l’état du traitement avant de lancer de nouvelles recherches."
    : "Un accès DataForSEO est nécessaire pour exécuter les recherches. Vous pouvez le renseigner dans Fournisseurs et limites.";
}
function hydrateLimits(limits = {}) {
  for (const [id, key, fallback] of [["limit-daily-usd", "daily_api_usd", ""], ["limit-daily-calls", "daily_api_calls", ""],
    ["limit-api-campaign", "max_api_calls_per_campaign", 1000], ["limit-gets", "max_gets_per_campaign", 300],
    ["limit-seconds", "max_seconds_per_campaign", 600], ["limit-pages", "max_pages_per_site", 5]]) $(id).value = limits[key] ?? fallback;
  $("limit-paused").checked = limits.paused === true;
  for (const [id, key, fallback] of [["campaign-api-limit", "max_api_calls_per_campaign", 1000], ["campaign-gets", "max_gets_per_campaign", 300],
    ["campaign-seconds", "max_seconds_per_campaign", 600], ["campaign-pages", "max_pages_per_site", 5]]) $(id).value = limits[key] ?? fallback;
}
function renderSettings(value, {hydrate = false} = {}) {
  consoleState.settings = value.settings || value; renderProvider();
  const limits = consoleState.settings?.limits || {}; if (hydrate) hydrateLimits(limits);
  const usage = consoleState.settings?.usage || limits.usage;
  if (usage) { const pieces = []; if (integer(usage.api_calls ?? usage.calls) !== null) pieces.push(fmt(usage.api_calls ?? usage.calls) + " appels API aujourd’hui"); if (usage.committed_usd || usage.cost_usd) pieces.push(String(usage.committed_usd || usage.cost_usd) + " USD engagés"); text("limits-usage", pieces.join(" · ")); $("limits-usage").hidden = !pieces.length; }
}

function toggleCampaignFields() { const business = $("campaign-channel").value === "business"; $("campaign-activity-field").hidden = !business; $("campaign-activity").required = business; }
function toggleExportFields() { const scope = $("export-scope").value; $("export-site-field").hidden = scope !== "site"; $("export-site-id").required = scope === "site"; $("export-campaign-field").hidden = scope !== "campaign"; $("export-campaign-id").required = scope === "campaign"; }
function numeric(id) { const value = Number($(id).value); if (!Number.isSafeInteger(value) || value < 1) throw new Error("Un entier positif est requis pour les limites et les identifiants."); return value; }
function maybeNumber(id, decimal = false) { if (!$(id).value.trim()) return null; if (decimal) return $(id).value.trim(); return numeric(id); }
function lockForm(form, locked) { for (const button of form.querySelectorAll("button[type=submit]")) button.disabled = locked; form.setAttribute("aria-busy", String(locked)); }

$("campaign-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const form = event.currentTarget; if (form.getAttribute("aria-busy") === "true" || !form.reportValidity()) return;
  lockForm(form, true); formMessage("campaign-form-message", "Préparation de la campagne…");
  try {
    const cities = $("campaign-cities").value.split(/[,;\n]+/).map((v) => v.trim()).filter(Boolean);
    const payload = {name: $("campaign-name").value.trim(), channel: $("campaign-channel").value, cities,
      limits: {max_api_calls: numeric("campaign-api-limit"), max_gets: numeric("campaign-gets"), max_seconds: numeric("campaign-seconds"), pages_per_site: numeric("campaign-pages")}};
    if (payload.channel === "business") payload.activity = $("campaign-activity").value.trim();
    payload.idempotency_key = intent("campaign-form", payload);
    await request("/api/manage/campaigns", {method: "POST", body: payload}); consoleState.intents.delete("campaign-form");
    formMessage("campaign-form-message", "Campagne créée et mise en file. Son démarrage respecte les limites et la disponibilité du collecteur.");
    await Promise.allSettled([reloadJobs(), request("/api/manage/campaigns").then(renderCampaigns)]);
  } catch (error) { formMessage("campaign-form-message", error.message, true); }
  finally { lockForm(form, false); }
});
$("recheck-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const form = event.currentTarget; if (form.getAttribute("aria-busy") === "true" || !form.reportValidity()) return; lockForm(form, true); formMessage("recheck-form-message", "Mise en file…");
  try { const payload = {site_id: numeric("recheck-site-id"), mode: $("recheck-mode").value}; payload.idempotency_key = intent("recheck-form", payload);
    await request("/api/manage/recheck", {method: "POST", body: payload}); consoleState.intents.delete("recheck-form"); formMessage("recheck-form-message", "Vérification mise en file ; l’historique est conservé."); await reloadJobs();
  } catch (error) { formMessage("recheck-form-message", error.message, true); } finally { lockForm(form, false); }
});
$("export-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const form = event.currentTarget; if (form.getAttribute("aria-busy") === "true" || !form.reportValidity()) return; lockForm(form, true); formMessage("export-form-message", "Préparation de la demande…");
  try { const payload = {scope: $("export-scope").value, include_html: $("export-html").checked};
    if (payload.scope === "site") payload.site_id = numeric("export-site-id");
    if (payload.scope === "campaign") payload.campaign_id = $("export-campaign-id").value;
    payload.idempotency_key = intent("export-form", payload);
    await request("/api/manage/exports", {method: "POST", body: payload}); consoleState.intents.delete("export-form");
    formMessage("export-form-message", "Génération mise en file. Le téléchargement apparaîtra quand l’archive sera prête.");
    await Promise.allSettled([request("/api/manage/exports").then(renderExports), reloadJobs()]);
  } catch (error) { formMessage("export-form-message", error.message, true); } finally { lockForm(form, false); }
});
$("provider-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const form = event.currentTarget; if (consoleState.providerSaving || !form.reportValidity()) return; consoleState.providerSaving = true; lockForm(form, true); renderProvider(); formMessage("provider-form-message", "Enregistrement dans le coffre…");
  const payload = {provider: $("provider-id").value};
  if (payload.provider === "dataforseo") { payload.login = $("provider-login").value; payload.password = $("provider-password").value; }
  else payload.api_key = $("provider-api-key").value;
  for (const id of ["provider-login", "provider-password", "provider-api-key"]) $(id).value = "";
  try { await request("/api/manage/settings/providers", {method: "POST", body: payload, sensitive: true});
    formMessage("provider-form-message", "Accès enregistré. Il sera pris en compte par les prochaines opérations ; sa valeur ne sera pas réaffichée.");
    renderSettings(await request("/api/manage/settings"));
  } catch (error) { formMessage("provider-form-message", error.message, true); }
  finally { for (const key of ["login", "password", "api_key"]) delete payload[key]; consoleState.providerSaving = false; lockForm(form, false); renderProvider(); }
});
$("provider-disable").addEventListener("click", async () => {
  if (consoleState.providerSaving) return; consoleState.providerSaving = true; renderProvider(); formMessage("provider-form-message", "Désactivation de l’accès…");
  try { await request("/api/manage/settings/providers", {method: "POST", body: {provider: $("provider-id").value, action: "disable"}, sensitive: true});
    formMessage("provider-form-message", "Accès désactivé pour les prochaines opérations. Une requête déjà en cours peut se terminer.");
    renderSettings(await request("/api/manage/settings"));
  } catch (error) { formMessage("provider-form-message", error.message, true); } finally { consoleState.providerSaving = false; renderProvider(); }
});
$("limits-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const form = event.currentTarget; if (form.getAttribute("aria-busy") === "true" || !form.reportValidity()) return; lockForm(form, true); formMessage("limits-form-message", "Enregistrement des limites…");
  try { const payload = {daily_api_usd: maybeNumber("limit-daily-usd", true), daily_api_calls: maybeNumber("limit-daily-calls"),
    max_api_calls_per_campaign: numeric("limit-api-campaign"), max_gets_per_campaign: numeric("limit-gets"), max_seconds_per_campaign: numeric("limit-seconds"),
    max_pages_per_site: numeric("limit-pages"), paused: $("limit-paused").checked};
    await request("/api/manage/settings/limits", {method: "POST", body: payload}); formMessage("limits-form-message", "Limites enregistrées. Les compteurs et les limites du fournisseur sont conservés.");
    renderSettings(await request("/api/manage/settings"), {hydrate: true});
  } catch (error) { formMessage("limits-form-message", error.message, true); } finally { lockForm(form, false); }
});

async function setPage() {
  const requested = location.hash.replace(/^#/, ""), page = requested in pageNames ? requested : "incidents";
  const changed = consoleState.page !== page;
  consoleState.page = page;
  for (const id of Object.keys(pageNames)) $("view-" + id).hidden = id !== page;
  for (const element of document.querySelectorAll("[data-page]")) { const current = element.dataset.page === page; element.classList.toggle("active", current); if (current) element.setAttribute("aria-current", "page"); else element.removeAttribute("aria-current"); }
  text("breadcrumb-page", pageNames[page]); document.title = pageNames[page] + " · WP Public Triage";
  if (changed) window.scrollTo(0, 0);
  $("action-message").hidden = true;
  if (!consoleState.ready) return;
  try {
    if (page === "incidents") await loadIncidents();
    if (page === "campaigns") await Promise.allSettled([request("/api/manage/campaigns").then(renderCampaigns), reloadJobs()]);
    if (page === "exports") await request("/api/manage/exports").then(renderExports);
    if (page === "settings") renderSettings(await request("/api/manage/settings"));
    touchSync();
  } catch (error) { announce(error.message, true); }
}
async function bootstrap() {
  $("refresh-console").disabled = true;
  try {
    const data = await request("/api/manage/bootstrap");
    if (typeof data.csrf_token !== "string" || !data.csrf_token) throw new Error("La session de gestion n’a pas pu être ouverte.");
    consoleState.csrf = data.csrf_token; consoleState.ready = true;
    renderMonitor(data.monitor || {}); renderSettings(data.settings || {}, {hydrate: true});
    renderCampaigns(data.campaigns || []); renderJobs(data.jobs || []); renderExports(data.exports || []);
    if (data.incidents) renderCounts(data.incidents);
    if (data.incidents?.group === consoleState.group && (integer(data.incidents.offset) ?? 0) === consoleState.offset) renderIncidents(data.incidents);
    else await loadIncidents();
    $("global-error").hidden = true; touchSync();
    if (consoleState.page !== "incidents") await setPage();
  } catch (error) {
    announce("L’espace de gestion est momentanément indisponible. " + error.message, true);
    text("connection-label", "Connexion indisponible"); $("connection-label").classList.add("offline");
  } finally { $("refresh-console").disabled = false; schedule(); }
}
function schedule() { clearTimeout(consoleState.timer); if (!document.hidden) consoleState.timer = setTimeout(poll, 15000); }
async function poll() {
  if (document.hidden || consoleState.polling) { schedule(); return; }
  if (!consoleState.ready) { await bootstrap(); return; }
  consoleState.polling = true;
  const tasks = [request("/api/monitor").then(renderMonitor), reloadJobs()];
  if (consoleState.page === "incidents") tasks.push(loadIncidents({quiet: true}));
  if (consoleState.page === "campaigns") tasks.push(request("/api/manage/campaigns").then(renderCampaigns));
  if (consoleState.page === "exports") tasks.push(request("/api/manage/exports").then(renderExports));
  try { const results = await Promise.allSettled(tasks); const errors = results.filter((result) => result.status === "rejected");
    if (errors.length === results.length) { text("connection-label", "Connexion indisponible"); $("connection-label").classList.add("offline"); }
    else touchSync();
  } finally { consoleState.polling = false; schedule(); }
}

$("campaign-channel").addEventListener("change", toggleCampaignFields);
$("export-scope").addEventListener("change", toggleExportFields);
$("provider-id").addEventListener("change", () => { for (const id of ["provider-login", "provider-password", "provider-api-key"]) $(id).value = ""; formMessage("provider-form-message", ""); renderProvider(); });
for (const button of document.querySelectorAll("[data-group]")) button.addEventListener("click", () => chooseGroup(button.dataset.group));
for (const button of document.querySelectorAll(".filter-tab")) button.addEventListener("keydown", (event) => {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  const buttons = [...document.querySelectorAll(".filter-tab")], index = buttons.indexOf(event.currentTarget);
  const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 : (index + (event.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length;
  event.preventDefault(); buttons[next].focus(); chooseGroup(buttons[next].dataset.group);
});
$("incident-previous").addEventListener("click", () => { consoleState.offset = Math.max(0, consoleState.offset - consoleState.limit); loadIncidents().catch(() => {}); });
$("incident-next").addEventListener("click", () => { consoleState.offset = integer(consoleState.incidents?.next_offset) ?? consoleState.offset + consoleState.limit; loadIncidents().catch(() => {}); });
$("refresh-console").addEventListener("click", () => { clearTimeout(consoleState.timer); bootstrap(); });
for (const button of document.querySelectorAll(".close-dialog")) button.addEventListener("click", () => button.closest("dialog").close());
$("proof-dialog").addEventListener("close", () => { ++consoleState.proofRequest; });
for (const item of document.querySelectorAll("[data-new-campaign]")) item.addEventListener("click", () => setTimeout(() => $("campaign-name").focus(), 0));
window.addEventListener("hashchange", setPage);
document.addEventListener("visibilitychange", () => { clearTimeout(consoleState.timer); if (document.hidden) text("connection-label", "Suivi en veille"); else poll(); });
window.addEventListener("pagehide", () => { clearTimeout(consoleState.timer); for (const id of ["provider-login", "provider-password", "provider-api-key"]) $(id).value = ""; });
toggleCampaignFields(); toggleExportFields(); setPage(); bootstrap();
