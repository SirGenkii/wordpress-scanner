"use strict";

// Public source text is inert. No response HTML is inserted or executed here.
const monitor = {data: null, etag: null, timer: null, loading: false, controller: null,
  lastSuccess: null, failed: false, renderKeys: new Map(), detailRequest: 0};
const byId = (id) => document.getElementById(id);
const numberFormat = new Intl.NumberFormat("fr-FR");
const stateLabels = {running: "En cours", complete: "Terminée", paused: "Entre deux étapes",
  pending: "À venir", interrupted: "Interrompue", stopped: "Arrêtée", error: "Erreur",
  provider_error: "Erreur de source", limited: "Limite atteinte", waiting: "En attente",
  exporting: "Exports en cours", unknown: "À confirmer", not_observed: "Non observé"};
const kindLabels = {paths: "Contrôle des parcours publics", public_paths: "Vérification prioritaire",
  candidates: "Observation des références clientes", expansion: "Découverte et qualification",
  search: "Recherche d’agences", grow: "Exploration des références", business: "Recherche d’entreprises",
  public_business_links: "Qualification des sites publiés", errors: "Recherche de signaux publics",
  client: "Observation d’un site client", agency: "Observation d’une agence", project: "Lecture d’une référence",
  portfolio: "Exploration d’un portfolio", qualification: "Qualification d’une source"};

function element(tag, value, className) {
  const result = document.createElement(tag);
  if (value !== undefined && value !== null) result.textContent = String(value);
  if (className) result.className = className;
  return result;
}
function setText(id, value) {
  const target = byId(id), text = String(value ?? "");
  if (target.textContent !== text) target.textContent = text;
}
function clean(value, max = 500) { return typeof value === "string" ? value.slice(0, max) : ""; }
function count(value) { return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null; }
function fmt(value) { return count(value) === null ? "—" : numberFormat.format(value); }
function stateLabel(value) { return stateLabels[value] || "État non renseigné"; }
function stateTone(value) {
  return ["running", "exporting"].includes(value) ? "running" : value === "complete" ? "complete"
    : ["error", "provider_error"].includes(value) ? "error"
    : ["stopped", "interrupted", "waiting", "limited"].includes(value) ? "warning" : "neutral";
}
function tag(value) { return element("span", stateLabel(value), `tag ${stateTone(value)}`); }
function date(value, exact = false) {
  if (!value) return "Non renseignée";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "Date non interprétable";
  return new Intl.DateTimeFormat("fr-FR", {day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
    ...(exact ? {second: "2-digit", timeZoneName: "short"} : {})}).format(parsed);
}
function relative(value) {
  const parsed = new Date(value).getTime();
  if (!value || !Number.isFinite(parsed)) return "Non renseignée";
  const seconds = Math.max(0, Math.floor((Date.now() - parsed) / 1000));
  if (seconds < 10) return "À l’instant";
  if (seconds < 60) return `Il y a ${seconds} s`;
  if (seconds < 3600) return `Il y a ${Math.floor(seconds / 60)} min`;
  if (seconds < 86400) return `Il y a ${Math.floor(seconds / 3600)} h ${Math.floor(seconds % 3600 / 60)} min`;
  return date(value);
}
function externalLink(value, label) {
  try {
    const url = new URL(value);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) throw new Error();
    const result = element("a", label || url.hostname.replace(/^www\./, ""));
    result.href = url.href; result.target = "_blank"; result.rel = "noopener noreferrer";
    result.referrerPolicy = "no-referrer";
    return result;
  } catch { return element("span", label || clean(value, 400) || "Adresse non renseignée"); }
}
function domain(value) {
  try { return new URL(value).hostname.replace(/^www\./, ""); } catch { return "Site non renseigné"; }
}
function ratio(id, done, total) {
  const target = byId(id); target.replaceChildren(document.createTextNode(fmt(done)));
  if (count(total) !== null) target.append(element("span", ` / ${fmt(total)}`, "denominator"));
}
function progress(id, done, total, label) {
  const target = byId(id), valid = count(done) !== null && count(total) !== null && total > 0;
  target.hidden = !valid;
  if (valid) {
    target.firstElementChild.style.width = `${Math.min(100, Math.max(0, done / total * 100))}%`;
    target.setAttribute("role", "progressbar"); target.setAttribute("aria-label", label);
    target.setAttribute("aria-valuemin", "0"); target.setAttribute("aria-valuemax", String(total));
    target.setAttribute("aria-valuenow", String(Math.min(done, total)));
  }
}
function empty(target, text) { target.replaceChildren(element("p", text, "empty-state")); }
function renderOnce(key, value, action) {
  const encoded = JSON.stringify(value);
  if (monitor.renderKeys.get(key) === encoded) return;
  monitor.renderKeys.set(key, encoded); action();
}

function renderAges() {
  const data = monitor.data;
  setText("sync-time", monitor.lastSuccess ? `Dernière lecture : ${date(monitor.lastSuccess, true)}` : "");
  if (!data || monitor.failed) return;
  const last = data.freshness?.last_activity_at;
  setText("last-activity", relative(last));
  byId("last-activity").title = last ? date(last, true) : "Date non renseignée";
  const checkpoint = data.plan?.updated_at;
  setText("checkpoint-time", checkpoint ? `Point de reprise : ${date(checkpoint)}` : "Point de reprise non renseigné");
}

function renderBanner(data) {
  const state = data.state || "unknown", available = data.available !== false;
  const queueEmpty = state === "stopped" && data.effective_source === "managed";
  byId("run-banner").className = `run-banner tone-${queueEmpty ? "neutral" : stateTone(state)}`;
  byId("run-banner").setAttribute("aria-busy", "false");
  const titles = {running: "Collecte et analyse en cours", complete: "Traitement terminé", interrupted: "Traitement interrompu",
    error: "Le traitement a rencontré une erreur", stopped: "Traitement arrêté", waiting: "Traitement en attente",
    exporting: "Production des exports en cours", paused: "Traitement en pause", pending: "Campagne planifiée",
    unknown: "Exécution à confirmer"};
  const title = queueEmpty ? "File de traitement vide"
    : available ? titles[state] || clean(data.state_label, 120) || titles.unknown : "Aucune campagne suivie";
  setText("run-title", title);
  setText("run-description", clean(data.reason, 600) || (available
    ? "L’état du traitement est lu depuis la base locale."
    : "Aucune campagne de recherche n’est enregistrée dans cette base."));
  setText("run-kicker", state === "complete" ? "FIN CONFIRMÉE" : "ÉTAT DU TRAITEMENT");
  document.title = `${title} · WP Public Triage`;
  const activity = byId("run-activity"); activity.replaceChildren();
  const current = data.current || {}, phaseLabels = {prepare_cache: "Analyse du cache", cache: "Analyse du cache",
    cache_analysis: "Analyse du cache", analysis_cache: "Analyse du cache", starting: "Préparation du traitement",
    search_submission: "Soumission des recherches", checking_paths: "Contrôle des parcours publics",
    collecting_candidates: "Observation des références clientes", expanding_sources: "Exploration des sources et références",
    publishing_reports: "Mise à jour des rapports", collection: "Collecte publique", collect: "Collecte publique",
    checkpoint: "Mise à jour du suivi", export: "Production des exports", exporting: "Production des exports"};
  const phase = phaseLabels[data.worker?.phase] || kindLabels[current.kind];
  if (phase) activity.append(document.createTextNode(phase));
  if (current.url) {
    if (phase) activity.append(document.createTextNode(" · "));
    activity.append(externalLink(current.url));
  }
  if (state === "complete" && data.plan?.finished_at) activity.append(document.createTextNode(`Fin : ${date(data.plan.finished_at, true)}`));
  activity.hidden = !activity.childNodes.length;
  const freshness = byId("freshness-notice");
  freshness.hidden = queueEmpty || !data.freshness?.stale;
  if (!freshness.hidden) freshness.textContent = data.worker?.confirmed_running === true
    ? "Le collecteur est actif. Le dernier point de reprise est ancien ; un traitement long peut encore être en cours."
    : "Le dernier point de reprise est ancien. L’état du processus est distingué de la date des observations.";
  renderAges();
}

function renderMetrics(data) {
  const searches = data.progress?.search || {}, analysis = data.progress?.analysis || {};
  ratio("search-value", searches.retrieved, searches.planned);
  progress("search-progress", searches.retrieved, searches.planned, "Recherches récupérées");
  setText("search-note", count(searches.results) !== null ? `${fmt(searches.results)} résultats de recherche.` : "Recherches reçues pour la vague régionale.");
  const waves = Array.isArray(data.waves) ? data.waves.slice(0, 20) : [];
  const stepsKnown = waves.length && waves.every((w) => count(w.steps_finished) !== null && count(w.steps_total) !== null);
  const stepsDone = stepsKnown ? waves.reduce((sum, w) => sum + w.steps_finished, 0) : null;
  const stepsTotal = stepsKnown ? waves.reduce((sum, w) => sum + w.steps_total, 0) : null;
  ratio("steps-value", stepsDone, stepsTotal); progress("steps-progress", stepsDone, stepsTotal, "Étapes de la vague historique");
  setText("steps-note", "Étapes traitées, y compris celles bornées par une limite.");
  const age = count(analysis.max_age_hours);
  const windowLabel = age > 0 ? `${fmt(age)} h` : null;
  ratio("checked-value", analysis.checked_sites_total, analysis.wordpress_sites);
  progress("checked-progress", analysis.checked_sites_total, analysis.wordpress_sites, "Parcours WordPress contrôlés, cumul");
  setText("checked-note", count(analysis.checked_sites) !== null
    ? `Dont ${fmt(analysis.checked_sites)} contrôlés récemment${windowLabel ? ` (${windowLabel})` : " (durée non renseignée)"}.`
    : "Contrôles récents non renseignés.");
  const historicalPaths = [];
  if (count(analysis.stale_checked_sites) !== null) historicalPaths.push(`${fmt(analysis.stale_checked_sites)} avec contrôle ancien`);
  if (count(analysis.never_checked_sites) !== null) historicalPaths.push(`${fmt(analysis.never_checked_sites)} jamais contrôlés`);
  setText("checked-history-note", count(analysis.checked_sites_total) === null
    ? "Cumul non calculé pour cet inventaire."
    : historicalPaths.length ? historicalPaths.join(" · ") + "." : "Répartition historique non renseignée.");
  setText("anomaly-label", windowLabel ? `Anomalies récentes à vérifier (${windowLabel})` : "Anomalies récentes à vérifier");
  setText("anomaly-value", fmt(analysis.anomaly_sites));
  setText("anomaly-note", windowLabel ? "Constats datés dans la fenêtre de fraîcheur." : "Constats récents · durée non renseignée.");
  setText("anomaly-history-note", count(analysis.stale_anomaly_sites) !== null
    ? `${fmt(analysis.stale_anomaly_sites)} sites avec constat ancien sans constat récent. État actuel à confirmer.`
    : "Historique des constats non calculé.");
  setText("inventory-date", analysis.counted_at ? `Inventaire calculé le ${date(analysis.counted_at, true)}. Un contrôle sans signal ne certifie pas le fonctionnement complet.` : "La date du dernier calcul d’inventaire n’est pas renseignée.");
}

function renderCurrent(data) {
  const current = data.current || {};
  const state = current.state || (data.state === "running" ? "running" : "unknown");
  const phase = clean(data.worker?.phase, 80).toLowerCase();
  const postProcessing = /(cache|analys|checkpoint|publish|export)/.test(phase) || ["starting", "search_submission"].includes(phase);
  const active = ["running", "exporting"].includes(data.state);
  const childFinished = ["complete", "limited", "not_observed"].includes(state);
  const resumedPrevious = active && postProcessing && ["interrupted", "stopped", "error", "provider_error", "paused"].includes(state);
  const lastRecorded = childFinished && data.state !== "complete" || resumedPrevious;
  byId("current-state").className = `tag ${lastRecorded ? "neutral" : stateTone(state)}`;
  setText("current-state", lastRecorded ? childFinished && postProcessing && active ? "Dernier lot terminé" : "Dernier lot enregistré" : stateLabel(state));
  renderOnce("current", [current, data.state, phase], () => {
    const content = byId("current-content"); content.replaceChildren();
    if (!current.kind && !current.batch_id && !current.url) {
      empty(content, data.state === "complete" ? "Aucun travail restant pour cette campagne." : "Aucun lot courant n’est renseigné."); return;
    }
    content.append(element("h3", kindLabels[current.kind] || "Traitement de la campagne"));
    if (lastRecorded) {
      const message = active ? /export/.test(phase) ? "Le collecteur prépare les exports de la campagne."
        : /(cache|analys)/.test(phase) ? "Le collecteur recalcule les analyses avant de poursuivre."
        : /(checkpoint|publish)/.test(phase) ? "Le collecteur met à jour le suivi et les dossiers avant de poursuivre."
        : "Le processus reste actif ; les informations ci-dessous décrivent le dernier lot enregistré."
        : "Les informations ci-dessous décrivent le dernier lot enregistré. L’état global figure en haut de la page.";
      content.append(element("p", message));
      content.append(element("p", `Dernier état du lot : ${stateLabel(state).toLowerCase()}.`, "detail-meta"));
    }
    if (Array.isArray(current.active_tasks)) {
      const tasks = current.active_tasks.slice(0, 4), limit = count(current.concurrency_limit);
      const overview = element("div", null, "current-concurrency");
      const unknownActivity = ["unknown", "interrupted"].includes(data.state) && data.worker?.confirmed_running !== true;
      overview.append(element("strong", unknownActivity ? "Activité des pages non confirmée" : `${tasks.length} page${tasks.length > 1 ? "s" : ""} en cours de traitement`));
      if (limit !== null) overview.append(element("span", `Limite configurée : ${fmt(limit)} site${limit > 1 ? "s" : ""} simultané${limit > 1 ? "s" : ""}.`, "detail-meta"));
      content.append(overview);
      if (tasks.length) {
        const list = element("ul", null, "active-task-list");
        for (const task of tasks) {
          const row = element("li");
          row.append(task.url ? externalLink(task.url, task.url) : element("span", "URL non renseignée"));
          row.append(element("span", `${kindLabels[task.task_kind] || "Page publique"}${task.updated_at ? ` · démarrée le ${date(task.updated_at, true)}` : ""}`, "detail-meta"));
          list.append(row);
        }
        content.append(list);
      } else content.append(element("p", "Aucune page n’est actuellement signalée en cours. Le collecteur peut analyser les réponses ou préparer le prochain lot.", "detail-meta"));
      if (limit !== null && tasks.length < limit && active) content.append(element("p", "Les visites d’un même site restent successives ; le nombre en cours peut être inférieur à la limite.", "detail-meta"));
      const last = current.last_observation;
      if (last?.url) {
        const p = element("p", null, "last-observation"); p.append(document.createTextNode("Dernière observation reçue : "), externalLink(last.url, last.url));
        content.append(p);
        if (last.observed_at) content.append(element("p", `Observation datée du ${date(last.observed_at, true)}.`, "detail-meta"));
      } else if (current.url && !tasks.length) {
        const p = element("p", "Adresse du dernier événement de tâche : ");
        p.append(externalLink(current.url, current.url)); content.append(p);
      }
    } else if (current.url) {
      const p = element("p");
      if (lastRecorded) p.append(document.createTextNode("Dernière URL traitée : "));
      p.append(externalLink(current.url, current.url)); content.append(p);
    } else content.append(element("p", "Le lot peut traiter le cache ou préparer sa prochaine observation."));
    const counts = current.counts || {}, pieces = [];
    for (const [key, label] of [["done", "terminées"], ["pending", "en attente"], ["running", "en cours"], ["blocked", "bloquées"], ["skipped", "écartées du traitement"]]) {
      if (count(counts[key]) !== null && counts[key] > 0) pieces.push(`${fmt(counts[key])} ${label}`);
    }
    if (pieces.length) content.append(element("p", `Tâches enregistrées : ${pieces.join(" · ")}.`, "detail-meta"));
    if (current.updated_at) content.append(element("p", `Dernier événement du lot : ${date(current.updated_at, true)}.`, "detail-meta"));
  });
}

function renderPriority(data) {
  const item = data.progress?.priority || {};
  renderOnce("priority", item, () => {
    const content = byId("priority-content"); content.replaceChildren();
    if (!item.campaign_id) { empty(content, "Aucune sélection prioritaire renseignée."); return; }
    const p = element("p", `${fmt(item.sites)} sites `, "priority-numbers");
    p.append(element("small", "déjà identifiés")); content.append(p);
    content.append(element("p", "Vérification des parcours publiés : contact, devis, réservation et prestations."));
    if (count(item.groups_finished) !== null && count(item.groups_total) !== null) {
      content.append(element("p", `${fmt(item.groups_finished)} / ${fmt(item.groups_total)} groupes traités. Les groupes limités restent distingués d’une couverture complète.`, "detail-meta"));
    }
    content.append(element("p", "Les contrôles alternent avec la découverte des nouvelles régions.", "detail-meta"));
  });
}

function renderWaves(data) {
  const waves = Array.isArray(data.waves) ? data.waves.slice(0, 20) : [];
  setText("waves-count", `${fmt(waves.length)} groupe${waves.length > 1 ? "s" : ""}`);
  renderOnce("waves", waves, () => {
    const content = byId("waves-content"); content.replaceChildren();
    if (!waves.length) { empty(content, "Aucune vague régionale historique enregistrée."); return; }
    for (const wave of waves) {
      const card = element("article", null, "wave-card"), top = element("div", null, "wave-top");
      top.append(element("h3", clean(wave.label, 180) || "Campagne de recherche"), tag(wave.state)); card.append(top);
      const bar = element("div", null, "progress-track"), fill = element("span"); bar.append(fill);
      const complete = count(wave.steps_finished), total = count(wave.steps_total);
      bar.hidden = complete === null || total === null || total <= 0;
      if (!bar.hidden) { fill.style.width = `${Math.min(100, complete / total * 100)}%`; bar.setAttribute("role", "progressbar"); bar.setAttribute("aria-label", clean(wave.label, 180) || "Étapes de campagne"); bar.setAttribute("aria-valuemin", "0"); bar.setAttribute("aria-valuemax", String(total)); bar.setAttribute("aria-valuenow", String(Math.min(complete, total))); }
      card.append(bar);
      const details = element("div", null, "wave-details");
      for (const [label, value] of [["Étapes traitées", `${fmt(complete)} / ${fmt(total)}`], ["Recherches reçues", `${fmt(wave.retrieved_queries)} / ${fmt(wave.planned_queries)}`], ["Recherches soumises", fmt(wave.submitted_queries)], ["Résultats moteurs", fmt(wave.search_results)]]) {
        const row = element("div"); row.append(element("span", label), element("strong", value)); details.append(row);
      }
      card.append(details);
      if (wave.state === "paused") card.append(element("p", "Le collecteur peut poursuivre un autre lot avant de revenir à cette campagne.", "wave-note"));
      else if (wave.state === "limited") card.append(element("p", "Une borne de collecte a été atteinte ; cela ne prouve pas une panne fournisseur.", "wave-note"));
      content.append(card);
    }
  });
}

function renderQueue(data) {
  const queue = data.queue || {}, items = Array.isArray(queue.items) ? queue.items
    .filter((item) => item.id !== data.current?.id && item.id !== data.current?.batch_id).slice(0, 20) : [];
  renderOnce("queue", [queue, data.current?.id, data.state], () => {
    const foreground = items.filter((item) => !item.background), background = items.filter((item) => item.background);
    const visible = foreground.slice(0, 6), extra = foreground.slice(6);
    const row = (item) => {
      const li = element("li"), type = kindLabels[item.kind] || "Traitement planifié";
      li.append(element("span", item.kind === "expansion" ? "⌕" : "▤", "queue-icon"));
      const label = clean(item.label, 180), conciseLabel = item.kind === "expansion" && Boolean(label) && label !== item.kind
        && label.length <= 95 && label.split(/\s+/).length <= 10 && !/[.!?;]/.test(label);
      const title = conciseLabel ? label : type;
      const copy = element("div"); copy.append(element("h3", title));
      const scope = count(item.site_count) !== null && item.site_count > 0 ? `${fmt(item.site_count)} sites` : "";
      const note = [scope, item.background ? "Arrière-plan" : "Premier plan"];
      copy.append(element("p", note.filter(Boolean).join(" · ")));
      li.append(copy, tag(item.state)); return li;
    };
    const list = byId("queue-content"); list.replaceChildren();
    if (!visible.length) list.append(element("li", data.state === "complete" ? "Le traitement de la campagne est terminé."
      : background.length ? "Les autres lots sont conservés en arrière-plan." : "Aucune étape au premier plan dans cet extrait.", "empty-state"));
    else list.append(...visible.map(row));
    const more = byId("queue-more"), moreList = byId("queue-more-content");
    more.hidden = !extra.length; moreList.replaceChildren(...extra.map(row));
    setText("queue-more-title", `Afficher ${fmt(extra.length)} autres lots de l’extrait`);
    const backgroundPanel = byId("queue-background"), backgroundList = byId("queue-background-content");
    const backgroundCount = count(queue.background) ?? background.length;
    backgroundPanel.hidden = backgroundCount === 0;
    setText("queue-background-title", `Arrière-plan · ${fmt(backgroundCount)} lot${backgroundCount > 1 ? "s" : ""}`);
    backgroundList.replaceChildren(...background.map(row));
    if (!background.length && backgroundCount > 0) backgroundList.append(element("li", "Ces lots ne font pas partie de l’extrait actuel.", "empty-state"));
    const pieces = [];
    if (count(queue.foreground) !== null) pieces.push(`${fmt(queue.foreground)} au premier plan`);
    if (count(queue.background) !== null) pieces.push(`${fmt(queue.background)} en arrière-plan`);
    if (count(queue.finished) !== null) pieces.push(`${fmt(queue.finished)} traitées`);
    setText("queue-note", `${pieces.join(" · ")}${pieces.length ? ". " : ""}${count(queue.total) !== null && queue.total > items.length ? "Extrait de la file planifiée ; l’ordre d’exécution alterne selon le travail en cours." : ""}`);
  });
}

function renderFindings(data) {
  const hasFindings = Array.isArray(data.recent_findings);
  const rows = (hasFindings ? data.recent_findings : Array.isArray(data.recent_activity) ? data.recent_activity : []).slice(0, 8);
  setText("findings-heading", hasFindings ? "Signaux récents à qualifier" : "Activité récente");
  renderOnce("findings", [hasFindings, rows], () => {
    const content = byId("findings-content"); content.replaceChildren();
    if (!rows.length) { empty(content, hasFindings ? "Aucun nouveau signal dans l’activité récente. Les dossiers déjà constitués restent accessibles." : "Aucune observation récente renseignée."); return; }
    for (const row of rows) {
      const item = element("article", null, "finding-item"), top = element("div", null, "finding-top"), info = element("div");
      info.append(element("h3", clean(row.summary || row.title, 220) || (hasFindings ? "Constat à examiner" : domain(row.url)), "finding-title"));
      if (row.url) { const site = element("div", null, "finding-site"); site.append(externalLink(row.url, row.url)); info.append(site); }
      top.append(info);
      const http = count(row.http_status ?? row.status);
      if (http !== null) top.append(element("span", `HTTP ${http}`, `tag ${http >= 500 ? "error" : http >= 400 ? "warning" : "neutral"}`));
      item.append(top);
      const qualification = clean(row.qualification, 240);
      const qualifications = qualification ? [qualification] : [];
      if (row.wordpress_detected === false) qualifications.push("WordPress non établi sur cette réponse.");
      if (qualifications.length) item.append(element("p", qualifications.join(" · "), "finding-summary"));
      if (row.code && !row.summary) item.append(element("p", clean(row.code, 160), "finding-summary"));
      const foot = element("div", null, "finding-foot"); foot.append(element("span", date(row.observed_at, true)));
      const observation = row.observation_id;
      if (Number.isSafeInteger(observation) && observation > 0) {
        const button = element("button", "Voir la preuve", "plain-button"); button.type = "button";
        button.addEventListener("click", () => openEvidence(observation)); foot.append(button);
      }
      item.append(foot); content.append(item);
    }
  });
}

function render(data) {
  monitor.data = data; monitor.failed = false;
  byId("monitor-error").hidden = true;
  setText("sync-label", document.hidden ? "Suivi suspendu pendant que cet onglet est masqué." : "Suivi automatique · lecture toutes les 10 secondes");
  renderBanner(data); renderMetrics(data); renderCurrent(data); renderPriority(data); renderWaves(data); renderQueue(data); renderFindings(data);
}

function schedule() {
  clearTimeout(monitor.timer);
  if (!document.hidden) monitor.timer = setTimeout(loadMonitor, 10000);
}

async function loadMonitor(force = false) {
  if (monitor.loading || document.hidden && !force) return;
  monitor.loading = true; byId("refresh-monitor").disabled = true;
  monitor.controller = new AbortController();
  const timeout = setTimeout(() => monitor.controller?.abort(), 15000);
  try {
    const response = await fetch("/api/monitor", {credentials: "same-origin", cache: "no-store",
      headers: monitor.etag && !force ? {"If-None-Match": monitor.etag} : {}, signal: monitor.controller.signal});
    if (response.status === 304 && monitor.data) {
      monitor.lastSuccess = new Date().toISOString(); monitor.failed = false;
      byId("monitor-error").hidden = true; render(monitor.data);
    } else {
      let data;
      try { data = await response.json(); } catch { throw new Error("Le suivi local a renvoyé une réponse illisible."); }
      if (!response.ok) throw new Error(clean(data.error, 250) || "Lecture du suivi impossible.");
      if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("Le format du suivi local est invalide.");
      monitor.etag = response.headers.get("ETag"); monitor.lastSuccess = new Date().toISOString(); render(data);
    }
  } catch (error) {
    monitor.failed = true;
    const notice = byId("monitor-error"); notice.hidden = false;
    notice.textContent = error.name === "AbortError" ? "La lecture du suivi prend trop de temps. Un nouvel essai aura lieu automatiquement." : clean(error.message, 300) || "Connexion au suivi local impossible.";
    byId("run-banner").className = "run-banner tone-warning";
    byId("run-banner").setAttribute("aria-busy", "false");
    setText("run-title", "Suivi momentanément indisponible");
    setText("run-description", monitor.data ? "Les compteurs affichés proviennent de la dernière lecture réussie ; l’activité actuelle du collecteur reste à confirmer." : "L’état du collecteur n’a pas pu être lu. Cela ne signifie pas qu’il s’est arrêté.");
    setText("sync-label", "Connexion indisponible · nouvel essai automatique"); renderAges();
  } finally {
    clearTimeout(timeout); monitor.controller = null; monitor.loading = false;
    byId("refresh-monitor").disabled = false; schedule();
  }
}

function definition(list, label, value) {
  list.append(element("dt", label), element("dd", value));
}
async function openEvidence(observationId) {
  const token = ++monitor.detailRequest, dialog = byId("evidence-dialog"), content = byId("evidence-content");
  setText("evidence-title", `Observation ${observationId}`); empty(content, "Lecture de la preuve…");
  if (!dialog.open) dialog.showModal();
  try {
    const response = await fetch(`/api/monitor/observation?id=${encodeURIComponent(observationId)}`, {credentials: "same-origin", cache: "no-store"});
    const data = await response.json();
    if (token !== monitor.detailRequest) return;
    if (!response.ok) throw new Error(clean(data.error, 250) || "Cette preuve n’est pas disponible.");
    renderEvidence(data, observationId);
  } catch (error) { if (token === monitor.detailRequest) empty(content, clean(error.message, 300) || "La preuve n’a pas pu être lue."); }
}

function renderEvidence(data, observationId) {
  const content = byId("evidence-content"); content.replaceChildren();
  const observation = data.observation || data;
  const details = element("dl"); definition(details, "Observation", fmt(observation.observation_id ?? observation.id ?? observationId));
  definition(details, "Date", date(observation.observed_at, true));
  definition(details, "Réponse", count(observation.http_status ?? observation.status) !== null ? `HTTP ${observation.http_status ?? observation.status}` : "Non renseignée");
  if (observation.url || observation.requested_url) {
    details.append(element("dt", "URL")); const dd = element("dd"); dd.append(externalLink(observation.url || observation.requested_url, observation.url || observation.requested_url)); details.append(dd);
  }
  const cms = observation.cms || data.cms;
  const cmsLabels = {detected: "détecté", probable: "probable", not_observed: "sans marqueur reconnu", unknown: "indéterminé", ambiguous: "ambigu"};
  if (cms && typeof cms === "object") definition(details, "CMS observé", `${clean(cms.name, 70) || "Non établi"}${cms.state ? ` · ${cmsLabels[cms.state] || "à qualifier"}` : ""}`);
  content.append(details);
  const candidates = Array.isArray(data.findings) ? data.findings : Array.isArray(observation.findings) ? observation.findings
    : Array.isArray(data.analyses) ? data.analyses.slice(0, 8).flatMap((analysis) => Array.isArray(analysis.findings) ? analysis.findings : []) : [];
  const seen = new Set(), findings = candidates.filter((finding) => {
    const key = `${finding.code || ""}:${finding.summary || ""}`;
    if (seen.has(key)) return false; seen.add(key); return true;
  });
  if (findings.length) {
    content.append(element("h3", "Constats conservés"));
    for (const finding of findings.slice(0, 12)) {
      content.append(element("p", clean(finding.summary || finding.code, 600) || "Constat sans résumé."));
      const evidence = Array.isArray(finding.evidence) ? finding.evidence : [];
      for (const item of evidence.slice(0, 3)) if (typeof item.value === "string") content.append(element("blockquote", clean(item.value, 1000)));
    }
  } else content.append(element("p", "Aucun signal pris en charge n’est renseigné pour cette observation."));
  const proofs = Array.isArray(data.publication_proofs) ? data.publication_proofs : Array.isArray(data.link_proofs) ? data.link_proofs : Array.isArray(data.proofs) ? data.proofs : [];
  if (proofs.length) {
    content.append(element("h3", "Parcours publié"));
    for (const raw of proofs.slice(0, 8)) {
      const proof = raw.evidence || raw, p = element("p");
      if (proof.anchor) p.append(document.createTextNode(`« ${clean(proof.anchor, 180)} » · `));
      if (proof.source_url) p.append(externalLink(proof.source_url, proof.source_url));
      if (proof.source_observed_at) p.append(document.createTextNode(` · ${date(proof.source_observed_at)}`));
      if (p.childNodes.length) content.append(p);
    }
  }
  if (observation.sha256) {
    const more = element("details"); more.append(element("summary", "Empreinte du corps conservé"), element("code", clean(observation.sha256, 128))); content.append(more);
  }
  const limits = Array.isArray(data.limitations) ? data.limitations : [];
  if (limits.length) {
    content.append(element("h3", "Limites de cette observation")); const list = element("ul");
    for (const value of limits.slice(0, 8)) if (typeof value === "string") list.append(element("li", clean(value, 600)));
    content.append(list);
  }
}

byId("refresh-monitor").addEventListener("click", () => loadMonitor(true));
byId("close-evidence").addEventListener("click", () => { ++monitor.detailRequest; byId("evidence-dialog").close(); });
byId("evidence-dialog").addEventListener("close", () => { ++monitor.detailRequest; });
async function copyCommand(inputId) {
  const input = byId(inputId);
  try {
    if (!navigator.clipboard?.writeText) throw new Error();
    await navigator.clipboard.writeText(input.value); setText("copy-message", "Commande copiée.");
  } catch { input.focus(); input.select(); setText("copy-message", "Commande sélectionnée : utilisez le raccourci de copie de votre clavier."); }
}
byId("copy-command").addEventListener("click", () => copyCommand("agent-command"));
byId("copy-queue-command").addEventListener("click", () => copyCommand("agent-queue-command"));
document.addEventListener("visibilitychange", () => {
  clearTimeout(monitor.timer);
  if (document.hidden) setText("sync-label", "Suivi suspendu pendant que cet onglet est masqué.");
  else loadMonitor(true);
});
window.addEventListener("pagehide", () => { clearTimeout(monitor.timer); monitor.controller?.abort(); });
loadMonitor();
