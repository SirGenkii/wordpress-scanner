"use strict";

// Source pages and provider responses are data. Render text and links, never HTML.
const consoleState = {csrf: null, monitor: null, settings: null, jobs: [], campaigns: [], exports: [],
  incidents: null, page: "incidents", group: "priority", offset: 0, limit: 20,
  incidentRequest: 0, proofRequest: 0, polling: false, timer: null, lastSuccess: null,
  intents: new Map(), ready: false, case: null, providerSaving: false,
  discoveryProfiles: [], profilesReady: false, profilePreviewRequest: 0,
  profilePreviewTimer: null, profilePreviewController: null,
  databaseSources: [], databaseCategories: [], databaseTechnologies: [], databaseReady: false,
  databaseMaxResults: 100, campaignFilter: "all", campaignVisible: 12, campaignDetails: new Set(),
  campaignForm: null, campaignsTruncated: false,
  inventoryHistory: {loading: false, lastAttempt: 0, inventoryAt: null, data: null}};
const INVENTORY_HISTORY_TTL_MS = 120000;
const $ = (id) => document.getElementById(id);
const numberFormat = new Intl.NumberFormat("fr-FR");
const pageNames = {incidents: "Incidents", campaigns: "Campagnes", exports: "Exports", settings: "Fournisseurs et limites"};
const groupNames = {priority: "Incident sérieux", review: "À vérifier", minor_404: "404 mineure", maintenance: "Maintenance", unknown: "À qualifier"};
const groupDescriptions = {
  priority: "Erreurs PHP visibles ou réponses serveur en erreur. Confirmez leur contexte et leur impact avant une prise de contact.",
  review: "Redirections et autres signaux à examiner. La cause et leur caractère problématique restent à établir.",
  minor_404: "Des liens répondent 404, sans incident d’exécution retenu dans ce dossier. Ces cas sont séparés de la priorité de contact.",
  maintenance: "Une indisponibilité peut être déclarée comme maintenance. Sa durée et son état actuel sont à recontrôler.",
  all: "Tous les dossiers récents recensés dans cette vue, avec leur catégorie de revue. Les constats anciens restent hors de cette liste. Un état inconnu reste distinct d’un problème confirmé."};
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

async function request(path, {method = "GET", body, sensitive = false, signal} = {}) {
  const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 20000);
  const cancel = () => controller.abort();
  if (signal?.aborted) controller.abort(); else signal?.addEventListener("abort", cancel, {once: true});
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
    if (error.name === "AbortError" && signal?.aborted) throw error;
    if (error.name === "AbortError") throw new Error("La réponse prend trop de temps. L’état de la tâche sera vérifié à la prochaine lecture.");
    if (error instanceof TypeError) throw new Error("Connexion au serveur impossible. Les données affichées peuvent être anciennes.");
    throw error;
  } finally { clearTimeout(timeout); signal?.removeEventListener("abort", cancel); }
}

function renderMonitor(data) {
  consoleState.monitor = data;
  const worker = data?.worker || {}, managed = data?.managed || {}, queued = integer(managed.queued) ?? 0;
  const kind = managed.kind || managed.job_kind || data?.current?.kind;
  const activeManaged = (integer(managed.running) ?? 0) > 0 && worker.confirmed_running === true;
  const queueEmpty = data?.state === "stopped" && data.effective_source === "managed";
  const state = queueEmpty ? "idle" : data?.state === "complete" && activeManaged ? "running" : queued > 0 && data?.state === "complete" ? "queued" : data?.state || "unknown";
  const titles = {running: "Collecte et analyse en cours", complete: "Traitement terminé", error: "Un traitement a rencontré une erreur",
    interrupted: "Collecte interrompue", stopped: "Collecte arrêtée", idle: "File de traitement vide", waiting: "Collecte en attente", exporting: "Préparation des exports",
    paused: "Traitements en pause", pending: "Traitements planifiés", queued: "Traitements en attente", unknown: "Activité à confirmer"};
  const runningTitle = kind === "export" ? "Génération d’une archive en cours" : kind === "recheck" ? "Vérification d’un site en cours"
    : kind === "campaign" ? "Campagne en cours" : titles.running;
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
  text("metric-corpus-total", fmt(analysis.corpus_sites_total));
  text("metric-wordpress", fmt(analysis.wordpress_sites));
  text("global-inventory-date", Number.isFinite(Date.parse(analysis.counted_at))
    ? "Inventaire du " + date(analysis.counted_at, true) : "Date d’inventaire non renseignée.");
  const hours = integer(analysis.max_age_hours), recent = integer(analysis.checked_sites),
    total = integer(analysis.checked_sites_total), eligible = integer(analysis.wordpress_sites);
  const recentLabel = hours > 0 ? " sur " + fmt(hours) + " h" : " récents (fenêtre inconnue)";
  text("metric-checked-total", fmt(total));
  text("metric-checked", [
    total !== null && eligible !== null ? "Sur " + fmt(eligible) + " éligibles" : total === null ? "Cumul non calculé" : "",
    recent !== null ? (total !== null ? "dont " : "") + fmt(recent) + recentLabel : "Contrôles récents non renseignés"
  ].filter(Boolean).join(" · "));
  const coverage = $("metric-coverage-track");
  coverage.hidden = total === null || eligible === null || eligible <= 0 || total > eligible;
  if (!coverage.hidden) {
    coverage.firstElementChild.style.width = (100 * total / eligible) + "%";
    coverage.setAttribute("role", "progressbar"); coverage.setAttribute("aria-label", "Couverture historique des contrôles");
    coverage.setAttribute("aria-valuemin", "0"); coverage.setAttribute("aria-valuemax", String(eligible)); coverage.setAttribute("aria-valuenow", String(total));
  }
  text("metric-stale-checked", fmt(analysis.stale_checked_sites));
  text("metric-stale-checked-note", hours > 0 ? "Contrôles conservés, hors des " + fmt(hours) + " dernières heures" : "Contrôles conservés hors fenêtre récente");
  text("metric-never-checked", fmt(analysis.never_checked_sites));
  const oldFindings = integer(analysis.stale_anomaly_sites), recentFindings = integer(analysis.anomaly_sites);
  text("metric-findings-total", fmt(oldFindings !== null && recentFindings !== null ? integer(oldFindings + recentFindings) : null));
  text("metric-inventory-recent-findings", fmt(recentFindings));
  text("metric-historical-total", fmt(oldFindings));
  text("historical-incident-note", oldFindings !== null
    ? (Number.isFinite(Date.parse(analysis.counted_at)) ? "Inventaire du " + date(analysis.counted_at, true) : "Date de l’inventaire non renseignée") +
      (hours > 0 ? " · constat hors fenêtre de " + fmt(hours) + " h." : " · fenêtre non renseignée.") +
      " Ni persistance ni résolution confirmées."
    : "Historique non calculé. L’absence de la liste ne prouve pas une résolution.");
  if (consoleState.page === "campaigns" && consoleState.campaigns.length) renderCampaignList();
}

const inventorySeries = {
  wordpress: {key: "eligible_wordpress_sites", label: "WordPress éligibles", tone: "wordpress"},
  total: {key: "checked_wordpress_sites_total", label: "Parcours cumulés", tone: "total"},
  recent: {key: "checked_wordpress_sites", label: "Contrôles récents", tone: "recent"}
};
function inventoryPoints(data) {
  if (data?.available !== true || !Array.isArray(data.points)) return [];
  return data.points.filter(point => point && typeof point.generated_at === "string"
    && Number.isFinite(Date.parse(point.generated_at)) && point.summary && typeof point.summary === "object"
    && !Array.isArray(point.summary)).sort((a, b) => Date.parse(a.generated_at) - Date.parse(b.generated_at));
}
function inventoryDate(point) {
  return date(point.generated_at, true) + (point.date_basis === "last_checkpoint_at" ? " · point de reprise" : " · inventaire");
}
function chartSVG(tag, attributes = {}) {
  const item = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attributes)) item.setAttribute(key, String(value));
  return item;
}
function renderInventoryChart(id, points, series) {
  const target = $(id); target.replaceChildren();
  const values = points.flatMap(point => series.map(item => integer(point.summary[item.key])).filter(value => value !== null));
  if (!values.length) {
    target.append(node("p", "Aucune valeur datée disponible pour ces indicateurs.", "inventory-history-empty")); return;
  }
  const max = Math.max(1, ...values), first = Date.parse(points[0].generated_at), last = Date.parse(points.at(-1).generated_at);
  const x = point => first === last ? 300 : 8 + (Date.parse(point.generated_at) - first) / (last - first) * 584;
  const y = value => 172 - value / max * 164;
  const plot = node("div", null, "inventory-chart-plot"), scale = node("div", null, "inventory-chart-scale");
  scale.append(node("span", fmt(max)), node("span", "0"));
  const svg = chartSVG("svg", {viewBox: "0 0 600 180", preserveAspectRatio: "none", role: "img",
    "aria-label": series.map(value => value.label).join(", ") + " : évolution des valeurs datées. Tableau des valeurs disponible ci-dessous."});
  for (let i = 0; i <= 4; i++) svg.append(chartSVG("line", {x1: 8, x2: 592, y1: 8 + i * 41, y2: 8 + i * 41, class: "inventory-chart-gridline", "aria-hidden": "true"}));
  for (const item of series) {
    let commands = [], started = false;
    const markers = [];
    for (const point of points) {
      const value = integer(point.summary[item.key]);
      // Never connect across an inventory whose value is unknown.
      if (value === null) { started = false; continue; }
      const positionX = x(point), positionY = y(value);
      commands.push((started ? "L" : "M") + positionX.toFixed(2) + " " + positionY.toFixed(2));
      started = true;
      const marker = chartSVG("circle", {cx: positionX.toFixed(2), cy: positionY.toFixed(2), r: 2.8,
        class: "inventory-chart-dot inventory-series-" + item.tone});
      const tooltip = chartSVG("title");
      tooltip.textContent = item.label + " : " + fmt(value) + " · " + inventoryDate(point);
      marker.append(tooltip); markers.push(marker);
    }
    if (commands.length) svg.append(chartSVG("path", {d: commands.join(" "), class: "inventory-chart-series inventory-series-" + item.tone}));
    svg.append(...markers);
  }
  plot.append(scale, svg); target.append(plot);
  const dates = node("div", null, "inventory-chart-dates");
  dates.append(node("span", date(points[0].generated_at)), node("span", date(points.at(-1).generated_at)));
  target.append(dates);
  const legend = node("ul", null, "inventory-chart-legend");
  for (const item of series) {
    const li = node("li"), key = node("span", null, "inventory-legend-key inventory-series-" + item.tone);
    key.setAttribute("aria-hidden", "true");
    li.append(key, node("span", item.label + " · dernier point : " + fmt(points.at(-1).summary[item.key])));
    legend.append(li);
  }
  target.append(legend);
}
function renderInventoryHistory(data) {
  const points = inventoryPoints(data);
  $("inventory-history-content").hidden = !points.length;
  $("inventory-history-rows").replaceChildren();
  if (!points.length) {
    $("wordpress-history-chart").replaceChildren(); $("paths-history-chart").replaceChildren();
    text("inventory-history-status", data?.available === false
      ? "Historique indisponible : aucun instantané agrégé n’a été publié."
      : "Aucun instantané daté exploitable pour les graphiques.");
    return;
  }
  const total = integer(data.total);
  text("inventory-history-status", fmt(points.length) + (points.length === 1 ? " instantané affiché" : " instantanés affichés")
    + (data.sampled === true && total !== null ? " sur " + fmt(total) + " conservés (échantillon)" : data.sampled === true ? " (échantillon)" : "")
    + " · dernier : " + inventoryDate(points.at(-1)) + ". Les ruptures de courbe correspondent aux valeurs non renseignées.");
  renderInventoryChart("wordpress-history-chart", points, [inventorySeries.wordpress]);
  renderInventoryChart("paths-history-chart", points, [inventorySeries.total, inventorySeries.recent]);
  const tableRows = points.map(point => {
    const tr = node("tr");
    tr.append(node("th", inventoryDate(point))); tr.firstElementChild.setAttribute("scope", "row");
    for (const item of [inventorySeries.wordpress, inventorySeries.total, inventorySeries.recent])
      tr.append(node("td", fmt(point.summary[item.key])));
    const hours = integer(point.summary.max_age_hours);
    tr.append(node("td", hours > 0 ? fmt(hours) + " h" : "—"));
    return tr;
  });
  $("inventory-history-rows").replaceChildren(...tableRows);
}
async function loadInventoryHistory({force = false} = {}) {
  const state = consoleState.inventoryHistory;
  if (state.loading || !force && state.lastAttempt && Date.now() - state.lastAttempt < INVENTORY_HISTORY_TTL_MS) return;
  state.loading = true; state.lastAttempt = Date.now();
  const inventoryAt = consoleState.monitor?.progress?.analysis?.counted_at || null;
  const button = $("refresh-inventory-history"); button.disabled = true;
  text("inventory-history-status", "Lecture de l’historique agrégé…");
  try {
    const data = await request("/api/manage/inventory-history?limit=120");
    state.data = data; state.inventoryAt = inventoryAt; renderInventoryHistory(data);
  } catch {
    text("inventory-history-status", state.data && inventoryPoints(state.data).length
      ? "Actualisation momentanément indisponible. Les graphiques conservent les derniers instantanés lus."
      : "Historique momentanément indisponible. Réessayez avec Actualiser.");
  } finally { state.loading = false; button.disabled = false; }
}

function normalizedCounts(data) {
  const source = data?.counts || data?.groups || {}, result = {};
  for (const group of ["priority", "review", "minor_404", "maintenance", "unknown"]) {
    const value = source[group]; result[group] = data?.available === false ? null : integer(value) ?? integer(value?.count) ?? null;
  }
  const values = Object.values(result);
  result.all = values.every(value => value !== null) ? integer(values.reduce((sum, value) => sum + value, 0)) : null;
  return result;
}
function renderCounts(data) {
  const counts = normalizedCounts(data);
  const hours = integer(data?.max_age_hours);
  const windowLabel = hours > 0 ? fmt(hours) + " h" : null;
  text("metric-recent-total", fmt(counts.all));
  text("metric-recent-label", windowLabel ? "Tous les dossiers récents (" + windowLabel + ")" : "Tous les dossiers récents");
  const dateParts = [];
  if (counts.all === null) dateParts.push(data?.available === false ? "Rapport indisponible." : "Total récent non renseigné.");
  else {
    if (data?.report_generated_at) dateParts.push("Rapport du " + date(data.report_generated_at, true));
    if (data?.generated_at) dateParts.push("Liste calculée le " + date(data.generated_at, true));
    if (!dateParts.length) dateParts.push("Date de calcul non renseignée");
    if (!windowLabel) dateParts.push("Fenêtre non renseignée");
    if (data?.review_scan_truncated) dateParts.push("Revue complémentaire bornée");
  }
  if (data?.report_stale) dateParts.push("Rapport ancien à recontrôler");
  text("metric-recent-date", dateParts.join(" · "));
  text("metric-priority", fmt(counts.priority)); text("metric-review", fmt(counts.review)); text("metric-minor", fmt(counts.minor_404));
  for (const e of document.querySelectorAll("[data-group-count]")) e.textContent = fmt(counts[e.dataset.groupCount]);
  const badge = $("nav-priority-count");
  badge.hidden = counts.priority === null; text("nav-priority-count", fmt(counts.priority));
  const badgeLabel = counts.priority === null ? "Nombre d’incidents prioritaires récents non renseigné"
    : fmt(counts.priority) + (counts.priority === 1 ? " incident prioritaire récent" : " incidents prioritaires récents")
       + (windowLabel ? " (" + windowLabel + ")" : "");
  badge.title = badgeLabel;
  badge.setAttribute("aria-hidden", "true");
  if (badge.parentElement) {
    badge.parentElement.title = badgeLabel;
    badge.parentElement.setAttribute("aria-label", "Incidents à examiner — " + badgeLabel);
  }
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
  const cases = rows(data, "cases"), total = data.available === false ? null : integer(data.total), target = $("incident-results");
  target.setAttribute("aria-busy", "false"); target.setAttribute("aria-labelledby", "filter-" + consoleState.group);
  text("incident-total", total === null ? "Total non renseigné" : fmt(total) + (total === 1 ? " dossier" : " dossiers"));
  const reportedAt = data.report_generated_at;
  const hours = integer(data.max_age_hours);
  text("incident-datestamp", (reportedAt ? "Rapport du " + date(reportedAt, true) : "Date du rapport non renseignée") + (hours !== null ? " · constats des " + fmt(hours) + " dernières heures" : " · constats récents") + (data.report_stale ? " · rapport ancien à recontrôler" : ""));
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
  $("incident-next").disabled = data.next_offset === null || (data.next_offset === undefined && (total === null || consoleState.offset + cases.length >= total));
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
    const choosePages = node("button", "Choisir le nombre de pages", "button secondary"); choosePages.type = "button";
    choosePages.addEventListener("click", () => {
      $("case-dialog").close(); $("recheck-site-id").value = id; $("recheck-mode").value = "paths";
      $("recheck-pages").value = Math.min(5, publicPageCeiling(consoleState.settings?.limits || {}));
      toggleRecheckFields(); openCampaignForm("recheck", "recheck-pages");
    });
    actions.append(mode, refresh, choosePages, exportButton, message);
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
  const candidates = Array.isArray(value.cities) && value.cities.length ? value.cities : Array.isArray(value.steps) ? value.steps.flatMap((s) => Array.isArray(s.cities) ? s.cities : s.city ? [s.city] : []) : value.city ? [value.city] : [];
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
function campaignDiscoveryLabel(campaign) {
  if (["business_listings", "technology"].includes(campaign.channel)) {
    const source = consoleState.databaseSources.find((item) => item.id === campaign.channel);
    return clean(source?.label, 100) || (campaign.channel === "technology" ? "Domaines par technologie" : "Fiches d’entreprises");
  }
  if (campaign.channel === "business") return "Entreprises";
  if (campaign.channel === "agency") return "Références d’agences";
  if (campaign.channel === "profile" || campaign.profile) {
    const profile = consoleState.discoveryProfiles.find((item) => item.id === campaign.profile);
    return clean(campaign.profile_label, 100) || clean(profile?.label, 100) || "Recherche spécialisée";
  }
  return "Campagne de découverte";
}
function pathProgress(job) {
  if (!job || !Array.isArray(job.path_campaigns)) return null;
  return {total: job.path_campaigns.length,
    done: job.path_campaigns.filter((item) => finishedSteps.has(item.state)).length,
    sites: Array.isArray(job.path_site_ids) ? job.path_site_ids.length : integer(job.result?.path_sites)};
}
function limitedPathContinuation(job, state = job?.state) {
  return state === "limited" && job?.kind === "campaign" && Array.isArray(job.path_campaigns)
    && job.path_campaigns.some((item) => item?.state === "limited");
}
function limitedPathsFinished(job, state = job?.state) {
  return state === "limited" && job?.kind === "campaign" && Array.isArray(job.path_campaigns)
    && job.path_campaigns.every((item) => item?.state === "complete")
    && (job.result?.discovery_limited === true || job.discovery_summary?.discovery_limited === true);
}
function limitedPathsClosed(job, state, tracking) {
  return state === "limited" && job?.kind === "campaign" && tracking?.pages_pending === 0
    && Array.isArray(job.path_campaigns) && job.path_campaigns.length > 0
    && job.path_campaigns.every(item => ["complete", "limited", "not_observed"].includes(item?.state));
}
function pathResumeUnavailable(job, state = job?.state) {
  return state === "limited" && job?.kind === "campaign" && Array.isArray(job.path_campaigns)
    && !limitedPathContinuation(job, state);
}
function campaignStateTag(job, state) {
  if (limitedPathContinuation(job, state)) return tag("Limite des visites publiques", "warning");
  if (!limitedPathsFinished(job, state)) return stateTag(state);
  const result = tag("Parcours terminés · collecte limitée", "warning");
  result.classList.add("collection-limited-status"); return result;
}
function providerLaneSummary(job) {
  const lane = job?.provider_lane;
  if (!lane || typeof lane !== "object" || Array.isArray(lane)) return null;
  const labels = {
    waiting: "Résultats en attente du fournisseur.",
    ready: "Résultats reçus ; les visites gardent leur place dans la file.",
    limited: "Limite atteinte pendant la préparation ; vérifier les bornes.",
    error: "Préparation interrompue ; une vérification est nécessaire.",
    deferred: "Préparation différée."
  };
  let label = labels[lane.phase];
  if (["preparing", "submitting", "polling"].includes(lane.phase)) {
    const updated = typeof lane.updated_at === "string" ? Date.parse(lane.updated_at) : NaN;
    const recent = Number.isFinite(updated) && Math.abs(Date.now() - updated) <= 90000;
    const active = recent && lane.worker?.confirmed_running === true
      && ["queued", "pending", "running", "waiting", "waiting_lock", "pausing", "cancelling"].includes(job.state);
    label = active ? {preparing: "Préparation des recherches en cours.",
      submitting: "Envoi de la recherche au fournisseur en cours.",
      polling: "Vérification des résultats fournisseur en cours."}[lane.phase]
      : "Préparation à confirmer ou à reprendre.";
  }
  if (!label) return null;
  if (lane.phase === "ready" && !["queued", "pending", "running", "waiting", "waiting_lock"].includes(job.state)) label = "Résultats reçus.";
  if (["waiting", "deferred"].includes(lane.phase) && typeof lane.not_before === "string"
      && Number.isFinite(Date.parse(lane.not_before)) && Date.parse(lane.not_before) > Date.now()) {
    label += " Prochaine vérification à partir du " + date(lane.not_before) + ".";
  }
  if (lane.provider === "firecrawl" && lane.reason) label = clean(lane.reason, 300);
  return (lane.provider === "firecrawl" ? "Firecrawl · " : "Recherche fournisseur : ") + label;
}
const waitingCampaignStates = new Set(["queued", "pending", "waiting", "waiting_lock"]);
const activeCampaignStates = new Set(["running", "pausing", "cancelling"]);
const campaignGroupOrder = ["active", "attention", "waiting", "finished"];

function campaignScope(campaign) {
  const cities = campaignCities(campaign), database = ["business_listings", "technology"].includes(campaign.channel);
  const target = campaign.channel === "business_listings"
    ? consoleState.databaseCategories.find((entry) => entry.id === campaign.category)?.label || campaign.category
    : campaign.channel === "technology" ? consoleState.databaseTechnologies.find((entry) => entry.id === campaign.technology)?.label || campaign.technology : "";
  if (campaign.kind === "research") return "Collecte historique du corpus";
  return [campaignDiscoveryLabel(campaign), campaign.provider === "firecrawl" ? "Firecrawl" : campaign.provider === "dataforseo" ? "DataForSEO" : "",
    clean(target || campaign.activity, 100), cities.length ? cities.slice(0, 4).map((city) => clean(city, 60)).join(", ") + (cities.length > 4 ? "…" : "")
      : database || campaign.channel === "profile" ? "France" : ""].filter(Boolean).join(" · ");
}

function campaignPresentation(campaign, job) {
  const monitor = consoleState.monitor, id = campaignID(campaign);
  const state = job?.state || campaign.job_state || campaign.state || "unknown";
  const workerActive = monitor?.worker?.confirmed_running === true && ["running", "exporting"].includes(monitor?.state);
  const researchActive = monitor?.effective_source === "research" || monitor?.managed?.kind === "research";
  const wave = !campaign.job_id && workerActive && researchActive && monitor.waves?.some((entry) => entry.id === id);
  const managedActive = monitor?.effective_source === "managed" && campaign.job_id && monitor.managed?.job_id === campaign.job_id;
  const current = workerActive && (managedActive || wave && monitor.current?.id === id);
  const lane = job?.provider_lane;
  const laneActive = waitingCampaignStates.has(state) && ["preparing", "submitting", "polling"].includes(lane?.phase)
    && lane?.worker?.confirmed_running === true && Math.abs(Date.now() - Date.parse(lane.updated_at)) <= 90000;
  const closed = limitedPathsClosed(job, state, campaign.tracking);
  const finished = terminalStates.has(state) || limitedPathsFinished(job, state) || closed;
  const group = finished ? "finished" : current || laneActive || (activeCampaignStates.has(state) && state !== "running") ? "active"
    : wave || waitingCampaignStates.has(state) ? "waiting" : "attention";
  const status = (state === "running" && !current) ? tag("Activité à confirmer", "warning")
    : laneActive ? tag("Recherche en cours", "running")
    : waitingCampaignStates.has(state) && lane?.phase === "ready" ? tag("Visites en file", "queued")
    : wave && state === "paused" ? tag(current ? "En cours" : "Attend son tour", current ? "running" : "neutral")
    : closed && !limitedPathsFinished(job, state) ? tag("Visites closes · limite atteinte", "warning")
    : campaignStateTag(job, state);
  return {state, group, status, current, wave, laneActive};
}

function campaignLanes(campaign, job, presentation, tracking) {
  const lanes = node("div", null, "campaign-lanes");
  const steps = rows(campaign.steps).filter((step) => !["paths", "public_paths", "candidates"].includes(step.kind));
  const discovered = integer(tracking.discovery_results);
  const distinctHosts = integer(tracking.discovery_unique_hosts), repeatedHosts = integer(tracking.discovery_repeated_host_results);
  const unusableResults = integer(tracking.discovery_unusable_results);
  const selected = integer(tracking.selected_sites) ?? pathProgress(job)?.sites;
  const checked = integer(tracking.pages_checked), missing = integer(tracking.pages_unobserved), pending = integer(tracking.pages_pending);
  const restricted = steps.some((step) => ["limited", "not_observed"].includes(step.state)) || job?.discovery_summary?.discovery_limited === true;
  const inPaths = (job?.phase || tracking.phase) === "checking_paths";
  const phase = presentation.current ? consoleState.monitor?.worker?.phase : null;
  const nextAt = tracking.next_at || job?.not_before || job?.provider_lane?.not_before;
  const due = Date.parse(nextAt) > Date.now() ? "Prochaine vérification après le " + date(nextAt) : "";
  const provider = ["ready", "waiting", "deferred", "error", "limited"].includes(job?.provider_lane?.phase) || presentation.laneActive
    ? providerLaneSummary(job) : null;

  function add(label, value, note) {
    const lane = node("section", null, "campaign-lane");
    lane.append(node("h4", label, "campaign-lane-label"), node("p", value, "campaign-lane-value"));
    if (note) lane.append(node("p", note, "campaign-lane-meta"));
    lanes.append(lane);
  }

  const discoveryNote = restricted ? "Collecte initiale limitée" : selected !== undefined && selected !== null
    ? fmt(selected) + (selected === 1 ? " site WordPress retenu" : " sites WordPress retenus")
    : provider || (presentation.group === "waiting" ? due : "");
  const discoveryValue = discovered !== null ? fmt(discovered) + (discovered === 1 ? " résultat de recherche" : " résultats de recherche")
    : inPaths ? "Collecte terminée" : presentation.current || presentation.laneActive ? "Recherche en cours"
    : presentation.group === "finished" ? "Bilan de recherche indisponible" : "Recherche à démarrer";
  add("Découverte", discoveryValue, [
    distinctHosts !== null ? fmt(distinctHosts) + (distinctHosts === 1 ? " hôte distinct" : " hôtes distincts") : "",
    repeatedHosts !== null ? fmt(repeatedHosts) + (repeatedHosts === 1 ? " résultat sur hôte déjà présent" : " résultats sur hôte déjà présent") : "",
    unusableResults > 0 ? fmt(unusableResults) + (unusableResults === 1 ? " résultat sans hôte exploitable" : " résultats sans hôte exploitable") : "",
    discoveryNote, restricted && integer(selected) !== null
      ? fmt(selected) + (selected === 1 ? " site WordPress retenu" : " sites WordPress retenus") : ""
  ].filter(Boolean).join(" · "));

  const pathValue = selected === 0 ? "Aucune page à vérifier"
    : checked !== null ? fmt(checked) + (checked === 1 ? " page avec réponse HTTP" : " pages avec réponse HTTP")
    : inPaths ? phase === "publishing_reports" ? "Mise à jour des résultats" : presentation.current ? "Visites en cours" : "Vérifications planifiées"
    : presentation.group === "finished" ? "Bilan des pages indisponible" : "Après la sélection des sites";
  const localErrors = integer(tracking.pages_local_error);
  const pathNote = [
    missing > 0 ? fmt(missing) + (missing === 1 ? " page sans réponse" : " pages sans réponse") +
      (localErrors > 0 ? " (" + fmt(localErrors) + (localErrors === 1 ? " erreur locale)" : " erreurs locales)") : "") : "",
    pending > 0 ? fmt(pending) + (pending === 1 ? " page restante" : " pages restantes") : "",
    phase === "publishing_reports" && checked !== null ? "Mise à jour des résultats" : ""
  ].filter(Boolean).join(" · ");
  add("Pages publiques", pathValue, pathNote);
  return lanes;
}

function renderCampaignCard(campaign, job, presentation) {
  const tracking = campaign.tracking || {}, id = campaignID(campaign), jobID = campaign.job_id || job?.id, key = jobID || id;
  const {state, group, status, current, wave} = presentation;
  const card = node("article", null, "campaign-card");
  card.dataset.campaignKey = key;
  const head = node("div", null, "campaign-card-head"), title = node("div");
  title.append(node("h3", campaignName(campaign), "campaign-card-title"),
    node("p", campaignScope(campaign), "campaign-card-description"));
  head.append(title, status);
  card.append(head, campaignLanes(campaign, job, presentation, tracking));

  const footer = node("div", null, "campaign-card-footer"), actions = node("div", null, "campaign-card-actions");
  const when = tracking.finished_at || job?.finished_at;
  const last = tracking.last_activity_at || job?.last_activity_at || campaign.updated_at;
  const next = tracking.next_at || job?.not_before || job?.provider_lane?.not_before;
  const phase = current ? phaseNames[consoleState.monitor?.worker?.phase] : "";
  const timeLabel = group === "finished" && Number.isFinite(Date.parse(when)) ? (state === "cancelled" ? "Annulée le " : "Fin le ") + date(when)
    : group === "waiting" && Date.parse(next) > Date.now() ? "Prochaine vérification après le " + date(next)
    : Number.isFinite(Date.parse(last)) ? "Dernière activité le " + date(last) : "Pas encore d’activité";
  footer.append(node("p", [phase, timeLabel].filter(Boolean).join(" · "), "campaign-lane-meta"));
  const continuePaths = limitedPathContinuation(job, state) && tracking.pages_pending !== 0;
  const deferred = state === "waiting" && (job?.provider_lane?.phase === "deferred" || Boolean(job?.waiting_reason));
  if (jobID && (state === "running" || waitingCampaignStates.has(state) && !deferred)) {
    const pause = node("button", "Mettre en pause", "button secondary small");
    pause.type = "button"; pause.dataset.campaignControl = "pause";
    pause.addEventListener("click", () => changeJob(jobID, "pause", pause));
    actions.append(pause);
  } else if (deferred || group === "attention" && !wave && (continuePaths ||
      ["paused", "stopped", "interrupted", "error", "access_missing", "provider_error"].includes(state))) {
    const resume = node("button", continuePaths ? "Continuer les pages restantes" : deferred ? "Relancer maintenant" : "Reprendre", "button secondary small");
    resume.type = "button"; resume.dataset.campaignControl = "resume";
    resume.addEventListener("click", async () => {
      if (jobID) { await changeJob(jobID, "resume", resume); return; }
      resume.disabled = true;
      try {
        await request("/api/manage/campaigns/resume", {method: "POST", body: {campaign_id: id}});
        announce("Campagne remise en file.");
        await reloadCampaignActivity();
      } catch (error) { announce(error.message, true); } finally { resume.disabled = false; }
    });
    actions.append(resume);
  }
  footer.append(actions); card.append(footer);

  const details = node("details", null, "campaign-card-detail");
  details.open = consoleState.campaignDetails.has(key);
  details.addEventListener("toggle", () => {
    if (!details.isConnected) return;
    if (details.open) consoleState.campaignDetails.add(key); else consoleState.campaignDetails.delete(key);
  });
  const summary = node("summary", "Détails et actions"); summary.dataset.campaignControl = "details"; details.append(summary);
  const total = integer(campaign.steps_total), done = integer(campaign.steps_finished);
  if (total > 0 && done !== null) details.append(node("p", fmt(done) + " sur " + fmt(total) + " étapes clôturées"));
  const resultLimit = integer(campaign.result_limit);
  if (resultLimit > 0) details.append(node("p", "Jusqu’à " + fmt(resultLimit) + " résultats demandés" +
    (campaign.provider === "firecrawl" ? " par ville." : ".")));
  if (job?.error || job?.stop_reason) details.append(node("p", clean(job.error || job.stop_reason, 350), "job-error"));
  const provider = providerLaneSummary(job);
  if (provider) details.append(node("p", provider, "provider-lane-note"));
  if (deferred && job.waiting_reason) details.append(node("p", clean(job.waiting_reason, 300)));
  if (limitedPathsFinished(job, state)) details.append(node("p", "Les parcours prévus sont terminés. Pour élargir la recherche initiale, créez une nouvelle campagne."));
  if (continuePaths) details.append(node("p", "Les visites publiques ont atteint le temps ou le nombre de requêtes autorisé par lot. La reprise utilise les résultats de recherche déjà reçus."));
  if (state === "limited" && !continuePaths && !limitedPathsFinished(job, state)) {
    details.append(node("p", limitedPathsClosed(job, state, tracking)
      ? "Les limites et les constats sont conservés. Aucune page restante dans les lots actuels ; pas de reprise nécessaire."
      : "Ce traitement a atteint sa limite. Les travaux restants sont à vérifier."));
  }
  const credits = campaign.firecrawl_credits;
  if (credits?.confirmed || credits?.reserved) details.append(node("p", [
    credits.confirmed ? fmt(credits.confirmed) + " crédits confirmés" : "", credits.reserved ? fmt(credits.reserved) + " crédits réservés" : ""
  ].filter(Boolean).join(" · ")));
  const extra = node("div", null, "campaign-card-actions");
  if (id) {
    const exportLink = node("a", "Exporter la campagne", "button secondary small");
    exportLink.href = "#exports"; exportLink.dataset.campaignControl = "export";
    exportLink.addEventListener("click", () => {
      $("export-scope").value = "campaign"; $("export-campaign-id").value = id; toggleExportFields();
    });
    extra.append(exportLink);
  }
  if (jobID && !terminalStates.has(state) && !["limited", "pausing", "cancelling", "unknown"].includes(state)) {
    const cancel = node("button", "Annuler la campagne", "plain-button");
    cancel.type = "button"; cancel.dataset.campaignControl = "cancel";
    cancel.addEventListener("click", () => changeJob(jobID, "cancel", cancel));
    extra.append(cancel);
  }
  if (extra.childElementCount) details.append(extra);
  if (details.childElementCount > 1) card.append(details);
  return card;
}

function renderCampaignList() {
  const target = $("campaign-list"), filter = consoleState.campaignFilter;
  const focused = target.contains(document.activeElement) ? document.activeElement : null;
  const focusKey = focused?.closest(".campaign-card")?.dataset.campaignKey, focusControl = focused?.dataset.campaignControl;
  const jobs = new Map(consoleState.jobs.map((job) => [job.id, job]));
  const entries = consoleState.campaigns.map((campaign) => {
    const job = jobs.get(campaign.job_id);
    return {campaign, job, presentation: campaignPresentation(campaign, job)};
  });
  for (const button of document.querySelectorAll("[data-campaign-filter]")) {
    const group = button.dataset.campaignFilter;
    button.setAttribute("aria-pressed", String(filter === group));
    button.querySelector("[data-count]").textContent = fmt(entries.filter((entry) => entry.presentation.group === group).length);
  }
  $("campaign-filter-reset").setAttribute("aria-pressed", String(filter === "all"));
  const shown = entries.filter((entry) => filter === "all" || entry.presentation.group === filter)
    .sort((a, b) => campaignGroupOrder.indexOf(a.presentation.group) - campaignGroupOrder.indexOf(b.presentation.group));
  const visible = shown.slice(0, consoleState.campaignVisible);
  const more = $("campaign-more");
  more.hidden = visible.length === shown.length;
  text("campaign-count", fmt(shown.length) + (shown.length === 1 ? " campagne" : " campagnes") +
    (consoleState.campaignsTruncated ? " dans la liste récente" : ""));
  if (!visible.length) {
    empty(target, entries.length ? "Aucune campagne dans cet état" : "Les campagnes apparaîtront ici",
      entries.length ? "" : "Choisissez Nouvelle campagne pour lancer une recherche.", "grid");
    return;
  }
  target.replaceChildren(...visible.map(({campaign, job, presentation}) => renderCampaignCard(campaign, job, presentation)));
  if (focusKey && focusControl) {
    const replacement = [...target.querySelectorAll("[data-campaign-key]")].find((item) => item.dataset.campaignKey === focusKey);
    const control = replacement?.querySelector('[data-campaign-control="' + focusControl + '"]');
    (control || replacement?.querySelector("summary") || $("campaign-filter-reset")).focus({preventScroll: true});
  }
}

function renderCampaigns(value) {
  consoleState.campaigns = rows(value, "campaigns");
  if (!Array.isArray(value)) consoleState.campaignsTruncated = value?.truncated === true;
  const selection = $("export-campaign-id"), selected = selection.value;
  const placeholder = node("option", "Choisir une campagne"); placeholder.value = "";
  selection.replaceChildren(placeholder);
  for (const campaign of consoleState.campaigns) {
    const id = campaignID(campaign);
    if (!id) continue;
    const option = node("option", campaignName(campaign)); option.value = id; selection.append(option);
  }
  selection.value = selected;
  renderCampaignList();
}

async function reloadCampaignActivity() {
  await Promise.allSettled([reloadJobs(), request("/api/manage/campaigns").then(renderCampaigns)]);
}
function jobName(job) {
  return clean(job.name || job.title || job.label || job.payload?.name, 160) || ({campaign: "Campagne de découverte", recheck: "Revérification du site", export: "Préparation d’un export", research: "Collecte historique"})[job.kind || job.type] || "Traitement enregistré";
}
function renderJobs(value) {
  consoleState.jobs = rows(value, "jobs");
  if (consoleState.campaigns.length) renderCampaignList();
  const jobs = consoleState.jobs.filter((job) => !["campaign", "research", "expansion"].includes(job.kind));
  text("job-count", fmt(jobs.length) + (jobs.length === 1 ? " tâche" : " tâches"));
  const target = $("job-list"); if (!jobs.length) { empty(target, "Aucune autre tâche", "Les revérifications de sites et les exports apparaissent ici.", "clock"); return; }
  target.replaceChildren();
  for (const job of jobs.slice(0, 60)) {
    const row = node("article", null, "job-row"), main = node("div"); main.append(node("div", jobName(job), "job-name"));
    const targetID = job.site_id || job.payload?.site_id, id = clean(job.id || job.job_id, 100);
    main.append(node("p", (targetID ? "Site " + targetID + " · " : "") + "Tâche " + id.slice(0, 12), "job-meta"));
    const status = node("div", null, "job-status"); status.append(campaignStateTag(job, job.state || "unknown"));
    if (job.message || job.phase) status.append(node("p", clean(job.message || phaseNames[job.phase], 130)));
    const paths = pathProgress(job);
    if (paths) status.append(node("p", paths.total ? fmt(paths.done) + " / " + fmt(paths.total) + " lots de parcours · " + fmt(paths.sites) + " sites" : "Aucun WordPress éligible à contrôler"));
    const providerSummary = providerLaneSummary(job);
    if (providerSummary) status.append(node("p", providerSummary, "job-detail provider-lane-note"));
    if (job.continuation_requested) status.append(node("p", "Pages restantes en file pour un nouveau lot borné ; les résultats déjà reçus restent conservés.", "job-detail"));
    else if (limitedPathContinuation(job)) status.append(node("p", "Un nouveau lot borné peut poursuivre les pages restantes sans racheter les résultats API déjà reçus.", "job-detail"));
    else if (limitedPathsFinished(job)) status.append(node("p", "Les parcours disponibles sont terminés. Créez une nouvelle campagne pour élargir la collecte initiale restée limitée.", "job-detail"));
    const when = node("div", date(job.updated_at || job.created_at), "job-time"), actions = node("div", null, "job-actions");
    const state = job.state || "unknown";
    if (!terminalStates.has(state) && !["pausing", "cancelling"].includes(state)) {
      const action = ["running", "queued", "pending", "waiting", "waiting_lock"].includes(state) ? "pause" : "resume";
      const continuePaths = action === "resume" && limitedPathContinuation(job);
      if (action !== "resume" || !pathResumeUnavailable(job)) {
        const button = node("button", action === "pause" ? "Pause" : continuePaths ? "Continuer les pages restantes" : "Reprendre", "button secondary small" + (continuePaths ? " continuation-button" : "")); button.type = "button";
        button.addEventListener("click", () => changeJob(id, action, button)); actions.append(button);
      }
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
  const continuePaths = action === "resume" && limitedPathContinuation(consoleState.jobs.find((job) => job.id === id));
  try { await request("/api/manage/jobs/action", {method: "POST", body: {id, action}}); announce(action === "pause" ? "Pause demandée. Elle prendra effet au prochain point de reprise." : action === "cancel" ? "Annulation demandée. Les preuves déjà conservées restent disponibles." : continuePaths ? "Pages restantes mises en file avec un nouveau budget de travail borné. Les résultats API déjà reçus sont conservés." : "Reprise mise en file."); await reloadCampaignActivity(); }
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
  const current = providers().find((item) => item.id === id), basicAuth = id === "dataforseo";
  const uncertain = !!all.error || current?.usable === false || current?.credentials_available === false;
  const notice = $("vault-notice"); notice.className = "vault-notice " + (ready ? "ready" : "locked");
  notice.textContent = ready ? "Le coffre sécurisé est disponible. Les accès sont conservés côté serveur et ne sont jamais réaffichés."
    : "Le coffre sécurisé est indisponible. " + (clean(all.error, 300) || "Vérifiez la clé maître configurée dans Coolify.") + " Les accès ne peuvent pas être modifiés tant que le coffre reste verrouillé.";
  $("provider-save").disabled = !ready || !consoleState.csrf || consoleState.providerSaving;
  $("provider-disable").hidden = !current?.configured; $("provider-disable").disabled = !ready || !current?.configured || !consoleState.csrf || consoleState.providerSaving;
  $("provider-id").disabled = consoleState.providerSaving;
  $("provider-dataforseo-fields").hidden = !basicAuth; $("provider-other-fields").hidden = basicAuth;
  $("provider-login").required = basicAuth; $("provider-password").required = basicAuth; $("provider-api-key").required = !basicAuth;
  $("provider-connector-notice").hidden = current?.connector_supported === true;
  const state = $("provider-current"); state.replaceChildren();
  state.append(tag(current?.configured ? uncertain ? "Accès à confirmer" : "Accès enregistré" : current?.disabled || current?.source === "disabled" ? "Accès désactivé" : "Aucun accès enregistré", current?.configured ? uncertain ? "warning" : "running" : "neutral"));
  if (current?.source === "environment") state.append(node("span", uncertain ? "Accès historique présent dans l’environnement" : "Configuré dans l’environnement du serveur"));
  if (current?.updated_at) state.append(node("span", "Mis à jour le " + date(current.updated_at)));
  const provider = campaignSearchProvider(), selected = providers().find((item) => item.id === provider);
  const label = provider === "firecrawl" ? "Firecrawl" : "DataForSEO", warning = $("campaign-provider-notice");
  const accessUncertain = !!all.error || selected?.usable === false || selected?.credentials_available === false;
  warning.hidden = !!selected?.configured && !accessUncertain;
  warning.textContent = selected?.configured && accessUncertain
    ? `Vérifiez la disponibilité de l’accès ${label} dans Fournisseurs et limites avant le lancement.`
    : `Enregistrez un accès ${label} dans Fournisseurs et limites pour exécuter ces recherches.`;
}
function publicPageCeiling(limits) {
  const value = integer(limits.max_pages_per_site);
  return value !== null && value >= 1 ? Math.min(20, value) : 20;
}
function hydrateLimits(limits = {}) {
  for (const [id, key, fallback] of [["limit-daily-usd", "daily_api_usd", ""], ["limit-daily-calls", "daily_api_calls", ""],
    ["limit-api-campaign", "max_api_calls_per_campaign", 1000], ["limit-gets", "max_gets_per_campaign", 300],
    ["limit-seconds", "max_seconds_per_campaign", 600], ["limit-pages", "max_pages_per_site", 20],
    ["limit-public-concurrency", "public_http_concurrency", 1]]) $(id).value = limits[key] ?? fallback;
  $("limit-paused").checked = limits.paused === true;
  for (const [id, key, fallback] of [["campaign-api-limit", "max_api_calls_per_campaign", 1000], ["campaign-gets", "max_gets_per_campaign", 300],
    ["campaign-seconds", "max_seconds_per_campaign", 600]]) $(id).value = limits[key] ?? fallback;
  const pages = publicPageCeiling(limits);
  for (const id of ["campaign-pages", "recheck-pages"]) { $(id).max = pages; $(id).value = Math.min(5, pages); }
  toggleRecheckFields();
}
function renderSettings(value, {hydrate = false} = {}) {
  consoleState.settings = value.settings || value; renderProvider();
  const limits = consoleState.settings?.limits || {}; if (hydrate) hydrateLimits(limits);
  const usage = consoleState.settings?.usage || limits.usage;
  if (usage) { const pieces = []; if (integer(usage.api_calls ?? usage.calls) !== null) pieces.push(fmt(usage.api_calls ?? usage.calls) + " appels API aujourd’hui"); if (usage.committed_usd || usage.cost_usd) pieces.push(String(usage.committed_usd || usage.cost_usd) + " USD engagés"); text("limits-usage", pieces.join(" · ")); $("limits-usage").hidden = !pieces.length; }
}

function campaignProfileID() {
  const value = $("campaign-channel").value;
  return value.startsWith("profile:") ? value.slice(8) : null;
}
function campaignProfile() {
  const id = campaignProfileID();
  return id === null ? null : consoleState.discoveryProfiles.find((profile) => profile.id === id) || null;
}
function campaignDatabaseID() {
  const channel = $("campaign-channel").value;
  return ["business_listings", "technology"].includes(channel) ? channel : null;
}
function campaignDatabase() {
  return consoleState.databaseSources.find((source) => source.id === campaignDatabaseID()) || null;
}
function campaignCityValues() { return $("campaign-cities").value.split(/[,;\n]+/).map((value) => value.trim()).filter(Boolean); }
function campaignSearchProvider() {
  return ["agency", "business"].includes($("campaign-channel").value) ? $("campaign-search-provider").value : "dataforseo";
}
function campaignSelection() {
  const databaseID = campaignDatabaseID();
  if (databaseID !== null) {
    if (!consoleState.databaseReady || !campaignDatabase()) throw new Error("Cette source DataForSEO n’est pas disponible. Actualisez la page avant de lancer une campagne.");
    const result = {channel: databaseID, result_limit: numeric("campaign-result-limit")};
    if (result.result_limit > consoleState.databaseMaxResults) throw new Error("Choisissez au maximum " + fmt(consoleState.databaseMaxResults) + " résultats.");
    if (databaseID === "business_listings") {
      result.category = $("campaign-category").value;
      if (!consoleState.databaseCategories.some((category) => category.id === result.category)) throw new Error("Choisissez une catégorie d’activité disponible.");
    } else {
      result.technology = $("campaign-technology").value;
      if (!consoleState.databaseTechnologies.some((technology) => technology.id === result.technology)) throw new Error("Choisissez une technologie disponible.");
    }
    return result;
  }
  const profileID = campaignProfileID(), profile = campaignProfile();
  if (profileID !== null) {
    if (!consoleState.profilesReady || !profile) throw new Error("Les profils de recherche ne sont pas disponibles. Actualisez la page avant de lancer cette campagne.");
    const result = {channel: "profile", profile: profile.id,
      cities: profile.supports_cities === false ? [] : campaignCityValues()};
    if (profile.supports_activity !== false && $("campaign-activity").value.trim()) result.activity = $("campaign-activity").value.trim();
    return result;
  }
  const channel = $("campaign-channel").value;
  if (!["agency", "business"].includes(channel)) throw new Error("Choisissez un type de campagne disponible.");
  const result = {channel, cities: campaignCityValues()};
  if (channel === "business") result.activity = $("campaign-activity").value.trim();
  if (campaignSearchProvider() === "firecrawl") {
    result.provider = "firecrawl";
    result.result_limit = numeric("campaign-firecrawl-limit");
  }
  return result;
}
function cancelCampaignPreview() {
  ++consoleState.profilePreviewRequest;
  clearTimeout(consoleState.profilePreviewTimer);
  consoleState.profilePreviewController?.abort();
  consoleState.profilePreviewController = null;
  $("campaign-query-preview").setAttribute("aria-busy", "false");
}
async function loadDiscoveryProfiles() {
  if (consoleState.profilesReady) return;
  const target = $("campaign-profile-options");
  try {
    const data = await request("/api/manage/discovery-profiles");
    const profiles = rows(data, "profiles").filter((profile) => profile && typeof profile.id === "string"
      && /^[a-z][a-z0-9_]{0,40}$/.test(profile.id) && typeof profile.label === "string"
      && !(profile.requires_activity === true && profile.supports_activity === false));
    if (!profiles.length) throw new Error("Aucun profil spécialisé n’est disponible sur ce serveur.");
    consoleState.discoveryProfiles = profiles; consoleState.profilesReady = true;
    const selected = $("campaign-channel").value;
    target.replaceChildren();
    for (const profile of profiles) { const option = node("option", clean(profile.label, 100)); option.value = "profile:" + profile.id; target.append(option); }
    if ([...$("campaign-channel").options].some((option) => option.value === selected)) $("campaign-channel").value = selected;
  } catch (error) {
    target.replaceChildren(node("option", "Profils spécialisés indisponibles")); target.firstChild.disabled = true;
    consoleState.discoveryProfiles = []; consoleState.profilesReady = false;
    if (campaignProfileID() !== null) formMessage("campaign-form-message", error.message, true);
  }
  toggleCampaignFields();
}
async function loadDatabaseDiscovery() {
  if (consoleState.databaseReady) return;
  const target = $("campaign-database-options");
  try {
    const data = await request("/api/manage/database-discovery");
    const validEntries = (value) => rows(value, "items").filter((entry) => entry && typeof entry.id === "string"
      && /^[a-z][a-z0-9_]{0,80}$/.test(entry.id) && typeof entry.label === "string");
    const categories = validEntries(data.categories), technologies = validEntries(data.technologies);
    const sources = validEntries(data.sources).filter((entry) => entry.id === "business_listings" && categories.length
      || entry.id === "technology" && technologies.length);
    if (!sources.length) throw new Error("Les bases DataForSEO ne sont pas disponibles sur ce serveur.");
    consoleState.databaseSources = sources; consoleState.databaseCategories = categories;
    consoleState.databaseTechnologies = technologies;
    consoleState.databaseMaxResults = Math.min(100, integer(data.max_results) || 100);
    const selected = $("campaign-channel").value;
    target.replaceChildren();
    for (const id of ["business_listings", "technology"]) {
      const source = sources.find((entry) => entry.id === id);
      const option = node("option", clean(source?.label, 100) || (id === "technology" ? "Domaines par technologie — indisponible" : "Fiches d’entreprises — indisponibles"));
      option.value = id; option.disabled = !source; target.append(option);
    }
    for (const [id, entries] of [["campaign-category", categories], ["campaign-technology", technologies]]) {
      const select = $(id), previous = select.value;
      select.replaceChildren(...entries.map((entry) => { const option = node("option", clean(entry.label, 150)); option.value = entry.id; return option; }));
      if (entries.some((entry) => entry.id === previous)) select.value = previous;
    }
    $("campaign-result-limit").max = consoleState.databaseMaxResults;
    $("campaign-result-limit").value = Math.min(consoleState.databaseMaxResults, integer(data.default_limit) || 50);
    text("campaign-result-limit-help", "Jusqu’à " + fmt(consoleState.databaseMaxResults) + " résultats dans une requête. Le fournisseur peut en retourner moins.");
    if ([...$("campaign-channel").options].some((option) => option.value === selected && !option.disabled)) $("campaign-channel").value = selected;
    consoleState.databaseReady = true;
  } catch (error) {
    consoleState.databaseReady = false;
    consoleState.databaseSources = []; consoleState.databaseCategories = []; consoleState.databaseTechnologies = [];
    for (const option of target.children) { option.disabled = true; option.textContent = option.value === "technology" ? "Domaines par technologie — indisponible" : "Fiches d’entreprises — indisponibles"; }
    if (campaignDatabaseID() !== null) formMessage("campaign-form-message", error.message, true);
  }
  toggleCampaignFields();
  if (consoleState.campaigns.length) renderCampaigns(consoleState.campaigns);
}
function queueCampaignPreview() {
  cancelCampaignPreview();
  if (consoleState.page !== "campaigns" || consoleState.campaignForm !== "new") return;
  if (campaignSearchProvider() === "firecrawl") {
    const limit = integer(Number($("campaign-firecrawl-limit").value));
    const count = new Set(campaignCityValues().map((city) => city.toLowerCase())).size;
    const credits = limit >= 1 && limit <= 100 ? 2 * Math.ceil(limit / 10) : 0;
    text("campaign-firecrawl-help", credits && count > 0 && count <= 12
      ? `Au plus ${fmt(credits * count)} crédits pour ${fmt(count)} recherche(s). Les visites publiques suivent les limites de campagne.`
      : "Une recherche par ville. Firecrawl facture 2 crédits par tranche de 10 résultats.");
  }
  const profile = campaignProfile(), databaseID = campaignDatabaseID(), database = campaignDatabase();
  $("campaign-query-preview").hidden = campaignProfileID() === null && databaseID === null;
  text("campaign-query-heading", databaseID ? "Sélection prévue" : "Recherches prévues");
  text("campaign-query-context", databaseID
    ? "Pays ciblé : France. Les indications du fournisseur seront confrontées aux pages publiques du site."
    : "Marché de recherche : France · français. La localisation d’une entreprise reste à vérifier.");
  $("campaign-query-list").replaceChildren(); $("campaign-query-cost").hidden = true;
  if ((!profile && !database) || consoleState.page !== "campaigns" || document.hidden) {
    if (databaseID) text("campaign-query-summary", "L’aperçu sera disponible lorsque le catalogue de cette source aura été chargé.");
    return;
  }
  text("campaign-query-notice", "L’aperçu ne lance aucune recherche fournisseur. L’identité et le CMS des sites trouvés resteront à vérifier.");
  if (profile?.requires_activity === true && !$("campaign-activity").value.trim()) {
    text("campaign-query-summary", "Indiquez un secteur d’activité pour voir les recherches prévues."); return;
  }
  let selection;
  try { selection = campaignSelection(); } catch (error) { text("campaign-query-summary", error.message); return; }
  if (selection.cities?.length > 12) { text("campaign-query-summary", "Indiquez douze villes au maximum, ou laissez la zone vide pour la France entière."); return; }
  text("campaign-query-summary", "Préparation de l’aperçu…");
  $("campaign-query-preview").setAttribute("aria-busy", "true");
  const token = consoleState.profilePreviewRequest;
  consoleState.profilePreviewTimer = setTimeout(async () => {
    const controller = new AbortController(); consoleState.profilePreviewController = controller;
    const params = new URLSearchParams(databaseID ? {source: selection.channel, limit: selection.result_limit} : {profile: selection.profile});
    if (selection.activity) params.set("activity", selection.activity);
    for (const city of selection.cities || []) params.append("city", city);
    if (selection.category) params.set("category", selection.category);
    if (selection.technology) params.set("technology", selection.technology);
    try {
      const data = await request((databaseID ? "/api/manage/database-discovery?" : "/api/manage/discovery-profiles?") + params, {signal: controller.signal});
      if (token !== consoleState.profilePreviewRequest) return;
      const preview = data.preview;
      if (!preview || !databaseID && !Array.isArray(preview.queries)) throw new Error("L’aperçu des recherches n’est pas disponible.");
      const queries = Array.isArray(preview.queries) ? preview.queries.filter((query) => typeof query === "string")
        : typeof preview.description === "string" ? [preview.description] : [];
      text("campaign-query-summary", [clean(preview.scope_label, 200), databaseID
        ? "Une requête · jusqu’à " + fmt(selection.result_limit) + " résultats"
        : fmt(integer(preview.query_count) ?? queries.length) + " recherche(s) prévue(s)"].filter(Boolean).join(" · "));
      $("campaign-query-list").replaceChildren(...queries.slice(0, 60).map((query) => node("li", clean(query, 2000))));
      const cost = typeof preview.nominal_cost_usd === "string" && /^\d+(?:\.\d{1,8})?$/.test(preview.nominal_cost_usd) ? preview.nominal_cost_usd : null;
      $("campaign-query-cost").hidden = cost === null;
      if (cost !== null) text("campaign-query-cost", (databaseID ? "Coût estimé pour ce maximum : " : "Coût nominal des soumissions : ") + cost.replace(".", ",") + " USD.");
      text("campaign-query-notice", [clean(preview.cost_notice, 600), "L’aperçu ne lance aucune recherche fournisseur. L’identité et le CMS des sites trouvés restent à vérifier."].filter(Boolean).join(" "));
    } catch (error) {
      if (token === consoleState.profilePreviewRequest && error.name !== "AbortError") text("campaign-query-summary", error.message);
    } finally {
      if (token === consoleState.profilePreviewRequest) $("campaign-query-preview").setAttribute("aria-busy", "false");
      if (consoleState.profilePreviewController === controller) consoleState.profilePreviewController = null;
    }
  }, 250);
}
function toggleCampaignFields() {
  const profileID = campaignProfileID(), profile = campaignProfile(), specialized = profileID !== null;
  const databaseID = campaignDatabaseID(), database = campaignDatabase();
  const business = $("campaign-channel").value === "business";
  const supportsProvider = ["agency", "business"].includes($("campaign-channel").value);
  const firecrawl = campaignSearchProvider() === "firecrawl";
  $("campaign-search-provider-field").hidden = !supportsProvider;
  $("campaign-search-provider").disabled = !supportsProvider;
  $("campaign-firecrawl-field").hidden = !firecrawl;
  $("campaign-firecrawl-limit").disabled = !firecrawl;
  $("campaign-firecrawl-limit").required = firecrawl;
  const activityAllowed = business || specialized && profile?.supports_activity !== false;
  const activityRequired = business || profile?.requires_activity === true;
  $("campaign-activity-field").hidden = !activityAllowed; $("campaign-activity").disabled = !activityAllowed;
  $("campaign-activity").required = activityRequired;
  text("campaign-activity-label", specialized && !activityRequired ? "Secteur d’activité (facultatif)" : "Activité recherchée");
  const citiesAllowed = !databaseID && (!specialized || profile?.supports_cities !== false);
  $("campaign-cities-field").hidden = !citiesAllowed; $("campaign-cities").disabled = !citiesAllowed;
  $("campaign-cities").required = !specialized && !databaseID;
  text("campaign-cities-label", specialized ? "Villes à cibler (facultatif)" : "Villes à explorer");
  $("campaign-cities").placeholder = specialized ? "Laissez vide pour toute la France, ou indiquez des villes" : "Saint-Malo, Dinan, Vitré";
  text("campaign-cities-help", specialized ? "Vide : recherche nationale. Séparez les villes éventuelles par une virgule ou un retour à la ligne." : "Séparez les villes par une virgule ou un retour à la ligne.");
  for (const [field, input, active] of [["campaign-category-field", "campaign-category", databaseID === "business_listings"],
    ["campaign-technology-field", "campaign-technology", databaseID === "technology"],
    ["campaign-result-limit-field", "campaign-result-limit", databaseID !== null]]) {
    $(field).hidden = !active; $(input).disabled = !active; $(input).required = active;
  }
  text("campaign-type-help", databaseID ? clean(database?.description, 600) || "Cette source DataForSEO est momentanément indisponible."
    : specialized ? clean(profile?.description, 600) || "Choisissez un profil disponible pour préparer une recherche."
    : business ? "Découvrir les sites d’entreprises pour une activité et des villes données." : "Découvrir des agences et explorer leurs références publiées.");
  renderProvider();
  queueCampaignPreview();
}
function toggleRecheckFields() { const paths = $("recheck-mode").value === "paths"; $("recheck-pages-field").hidden = !paths; $("recheck-pages").required = paths; $("recheck-pages").disabled = !paths; }
function toggleExportFields() { const scope = $("export-scope").value; $("export-site-field").hidden = scope !== "site"; $("export-site-id").required = scope === "site"; $("export-campaign-field").hidden = scope !== "campaign"; $("export-campaign-id").required = scope === "campaign"; }
function setCampaignForm(form) {
  consoleState.campaignForm = form;
  $("campaign-workbench").hidden = form === null;
  $("campaign-create-panel").hidden = form !== "new";
  $("campaign-recheck-panel").hidden = form !== "recheck";
  for (const button of document.querySelectorAll("[data-campaign-form]")) {
    button.setAttribute("aria-expanded", String(button.dataset.campaignForm === form));
  }
  queueCampaignPreview();
}
function openCampaignForm(form, field = form === "new" ? "campaign-name" : "recheck-site-id") {
  if (consoleState.page !== "campaigns") {
    history.pushState(null, "", "#campaigns");
    setPage();
  }
  setCampaignForm(form);
  $(field).focus();
}
function chooseCampaignFilter(filter) {
  consoleState.campaignFilter = filter;
  consoleState.campaignVisible = 12;
  renderCampaignList();
}
function numeric(id) { const value = Number($(id).value); if (!Number.isSafeInteger(value) || value < 1) throw new Error("Un entier positif est requis pour les limites et les identifiants."); return value; }
function maybeNumber(id, decimal = false) { if (!$(id).value.trim()) return null; if (decimal) return $(id).value.trim(); return numeric(id); }
function lockForm(form, locked) { for (const button of form.querySelectorAll("button[type=submit]")) button.disabled = locked; form.setAttribute("aria-busy", String(locked)); }

$("campaign-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const form = event.currentTarget; if (form.getAttribute("aria-busy") === "true" || !form.reportValidity()) return;
  lockForm(form, true); formMessage("campaign-form-message", "Préparation de la campagne…");
  try {
    const payload = {name: $("campaign-name").value.trim(), ...campaignSelection(),
      limits: {max_api_calls: numeric("campaign-api-limit"), max_gets: numeric("campaign-gets"), max_seconds: numeric("campaign-seconds"), pages_per_site: numeric("campaign-pages")}};
    payload.idempotency_key = intent("campaign-form", payload);
    await request("/api/manage/campaigns", {method: "POST", body: payload}); consoleState.intents.delete("campaign-form");
    formMessage("campaign-form-message", "Campagne créée et mise en file. Son démarrage respecte les limites et la disponibilité du collecteur.");
    chooseCampaignFilter("all");
    await reloadCampaignActivity();
  } catch (error) { formMessage("campaign-form-message", error.message, true); }
  finally { lockForm(form, false); }
});
$("recheck-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const form = event.currentTarget; if (form.getAttribute("aria-busy") === "true" || !form.reportValidity()) return; lockForm(form, true); formMessage("recheck-form-message", "Mise en file…");
  try { const payload = {site_id: numeric("recheck-site-id"), mode: $("recheck-mode").value};
    if (payload.mode === "paths") payload.limits = {pages_per_site: numeric("recheck-pages")};
    payload.idempotency_key = intent("recheck-form", payload);
    await request("/api/manage/recheck", {method: "POST", body: payload}); consoleState.intents.delete("recheck-form"); formMessage("recheck-form-message", "Vérification mise en file ; l’historique est conservé."); await reloadJobs();
  } catch (error) { formMessage("recheck-form-message", error.message, true); } finally { lockForm(form, false); toggleRecheckFields(); }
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
    max_pages_per_site: numeric("limit-pages"), public_http_concurrency: numeric("limit-public-concurrency"), paused: $("limit-paused").checked};
    await request("/api/manage/settings/limits", {method: "POST", body: payload}); formMessage("limits-form-message", "Réglages enregistrés. La vitesse s’applique au prochain lot ; les compteurs et les limites du fournisseur sont conservés.");
    renderSettings(await request("/api/manage/settings"), {hydrate: true});
  } catch (error) { formMessage("limits-form-message", error.message, true); } finally { lockForm(form, false); }
});

async function setPage() {
  const requested = location.hash.replace(/^#/, ""), directCreation = requested === "new-campaign";
  const page = directCreation ? "campaigns" : requested in pageNames ? requested : "incidents";
  const changed = consoleState.page !== page;
  consoleState.page = page;
  for (const id of Object.keys(pageNames)) $("view-" + id).hidden = id !== page;
  for (const element of document.querySelectorAll("[data-page]")) { const current = element.dataset.page === page; element.classList.toggle("active", current); if (current) element.setAttribute("aria-current", "page"); else element.removeAttribute("aria-current"); }
  text("breadcrumb-page", pageNames[page]); document.title = pageNames[page] + " · WP Public Triage";
  if (changed) window.scrollTo(0, 0);
  $("action-message").hidden = true;
  if (directCreation) {
    history.replaceState(null, "", "#campaigns");
    openCampaignForm("new");
  }
  if (page !== "campaigns") cancelCampaignPreview();
  if (!consoleState.ready) return;
  try {
    if (page === "incidents") await Promise.all([loadIncidents(), loadInventoryHistory()]);
    if (page === "campaigns") {
      await Promise.allSettled([request("/api/manage/campaigns").then(renderCampaigns), reloadJobs(), loadDiscoveryProfiles(), loadDatabaseDiscovery()]);
      queueCampaignPreview();
    }
    if (page === "exports") await request("/api/manage/exports").then(renderExports);
    if (page === "settings") renderSettings(await request("/api/manage/settings"));
    touchSync();
  } catch (error) { announce(error.message, true); }
}
async function bootstrap({forceHistory = false} = {}) {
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
    if (consoleState.page === "incidents") await loadInventoryHistory({force: forceHistory});
    else await setPage();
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
  const tasks = [request("/api/monitor").then(data => {
    renderMonitor(data);
    if (consoleState.page === "incidents"
        && consoleState.inventoryHistory.inventoryAt !== (data?.progress?.analysis?.counted_at || null))
      return loadInventoryHistory();
  }), reloadJobs()];
  if (consoleState.page === "incidents") tasks.push(loadIncidents({quiet: true}));
  if (consoleState.page === "campaigns") tasks.push(request("/api/manage/campaigns").then(renderCampaigns));
  if (consoleState.page === "exports") tasks.push(request("/api/manage/exports").then(renderExports));
  try { const results = await Promise.allSettled(tasks); const errors = results.filter((result) => result.status === "rejected");
    if (errors.length === results.length) { text("connection-label", "Connexion indisponible"); $("connection-label").classList.add("offline"); }
    else touchSync();
  } finally { consoleState.polling = false; schedule(); }
}

$("campaign-channel").addEventListener("change", toggleCampaignFields);
$("campaign-search-provider").addEventListener("change", toggleCampaignFields);
$("campaign-firecrawl-limit").addEventListener("input", queueCampaignPreview);
$("campaign-activity").addEventListener("input", queueCampaignPreview);
$("campaign-cities").addEventListener("input", queueCampaignPreview);
$("campaign-category").addEventListener("change", queueCampaignPreview);
$("campaign-technology").addEventListener("change", queueCampaignPreview);
$("campaign-result-limit").addEventListener("input", queueCampaignPreview);
$("recheck-mode").addEventListener("change", toggleRecheckFields);
$("export-scope").addEventListener("change", toggleExportFields);
$("provider-id").addEventListener("change", () => { for (const id of ["provider-login", "provider-password", "provider-api-key"]) $(id).value = ""; formMessage("provider-form-message", ""); renderProvider(); });
for (const button of document.querySelectorAll("[data-group]")) button.addEventListener("click", () => chooseGroup(button.dataset.group));
for (const button of document.querySelectorAll("[data-campaign-filter]")) button.addEventListener("click", () => {
  const value = button.dataset.campaignFilter;
  chooseCampaignFilter(consoleState.campaignFilter === value ? "all" : value);
});
$("campaign-filter-reset").addEventListener("click", () => chooseCampaignFilter("all"));
$("campaign-more").addEventListener("click", () => {
  const next = consoleState.campaignVisible;
  consoleState.campaignVisible += 12;
  renderCampaignList();
  $("campaign-list").children[next]?.querySelector("summary, button, a")?.focus({preventScroll: true});
});
for (const button of document.querySelectorAll("[data-campaign-form]")) button.addEventListener("click", () => {
  const form = button.dataset.campaignForm;
  if (consoleState.campaignForm === form) setCampaignForm(null);
  else openCampaignForm(form);
});
for (const button of document.querySelectorAll(".filter-tab")) button.addEventListener("keydown", (event) => {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  const buttons = [...document.querySelectorAll(".filter-tab")], index = buttons.indexOf(event.currentTarget);
  const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 : (index + (event.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length;
  event.preventDefault(); buttons[next].focus(); chooseGroup(buttons[next].dataset.group);
});
$("incident-previous").addEventListener("click", () => { consoleState.offset = Math.max(0, consoleState.offset - consoleState.limit); loadIncidents().catch(() => {}); });
$("incident-next").addEventListener("click", () => { consoleState.offset = integer(consoleState.incidents?.next_offset) ?? consoleState.offset + consoleState.limit; loadIncidents().catch(() => {}); });
$("refresh-console").addEventListener("click", () => { clearTimeout(consoleState.timer); bootstrap({forceHistory: true}); });
$("refresh-inventory-history").addEventListener("click", () => loadInventoryHistory({force: true}));
for (const button of document.querySelectorAll(".close-dialog")) button.addEventListener("click", () => button.closest("dialog").close());
$("proof-dialog").addEventListener("close", () => { ++consoleState.proofRequest; });
for (const item of document.querySelectorAll("[data-new-campaign]")) item.addEventListener("click", (event) => {
  event.preventDefault();
  openCampaignForm("new");
});
window.addEventListener("hashchange", setPage);
document.addEventListener("visibilitychange", () => { clearTimeout(consoleState.timer); if (document.hidden) { text("connection-label", "Suivi en veille"); cancelCampaignPreview(); } else { poll(); if (consoleState.page === "campaigns") queueCampaignPreview(); } });
window.addEventListener("pagehide", () => { clearTimeout(consoleState.timer); cancelCampaignPreview(); for (const id of ["provider-login", "provider-password", "provider-api-key"]) $(id).value = ""; });
toggleCampaignFields(); toggleRecheckFields(); toggleExportFields(); setPage(); bootstrap();
