"use strict";

// Collected text is always rendered as text. No response HTML is inserted or run.
const $ = (id) => document.getElementById(id);
const model = {data: null, selected: new Set(), page: 0, detailId: null, detail: null, detailRequest: 0, timer: null, loading: Promise.resolve(), pendingStateReads: 0, noteDrafts: new Map(), reviewDrafts: new Map()};
const PAGE_SIZE = 100;
const labels = {
  detected: "Détecté", probable: "Probable", unknown: "Indéterminé", ambiguous: "Ambigu",
  not_observed: "Non observé", not_analyzed: "À analyser", observable: "Page observée",
  partial: "Partielle", blocked: "Accès bloqué", http_error: "Erreur HTTP",
  collection_error: "Erreur de collecte", redirected: "Redirection", unsupported: "Format non analysé",
  accepted: "Retenue", rejected: "Écartée", not_reviewed: "À examiner", mixed: "Décisions différentes",
  pending: "En attente", running: "En cours", complete: "Terminée", paused: "En pause",
  interrupted: "Interrompue", limited: "Limite atteinte", provider_error: "Erreur de source",
  candidate: "À vérifier", active: "Active", excluded: "Exclue", superseded: "Remplacée",
  complete_coverage: "Complète", none: "Aucune", local: "Local", external: "Externe", declared: "Déclaré",
  observed: "Observé", address_observed: "Adresse observée",
  needs_review: "Anomalie à vérifier", no_signal: "Aucun signal relevé",
  service_area_only: "Zone desservie seulement",
};
const relationshipLabels = {
  portfolio_claim: "Référence publiée", site_creation_claim: "Création revendiquée",
  maintenance_claim: "Maintenance revendiquée", seo_claim: "Référencement revendiqué",
  ecommerce_creation_claim: "Création de boutique revendiquée", intranet_design_claim: "Conception d’intranet revendiquée",
  configurator_claim: "Configurateur mentionné", configurator_creation_claim: "Création de configurateur revendiquée",
};
const businessSourceLabels = {
  business_candidate: "Site à identifier", directory_candidate: "Annuaire",
  platform_candidate: "Plateforme", editorial_candidate: "Article, guide ou agenda",
  job_candidate: "Offre d’emploi", invalid_url: "Adresse inutilisable",
  unresolved_redirect: "Adresse à résoudre",
};
const businessSourceReasons = {
  excluded_directory: "Ce résultat renvoie vers un annuaire ; l’organisation citée reste à identifier séparément.",
  excluded_platform: "Ce résultat est hébergé sur une plateforme ; il ne désigne pas nécessairement le site propre de l’organisation.",
  excluded_editorial: "Ce résultat présente un article, un guide ou un agenda plutôt que le site de l’organisation recherchée.",
  excluded_job_board: "Ce résultat provient d’un site d’offres d’emploi.",
  excluded_job_listing: "Ce résultat présente une offre d’emploi.",
  candidate_requires_identity_activity_address: "L’identité, l’activité et l’implantation de ce candidat restent à examiner.",
};

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined && text !== null) element.textContent = String(text);
  if (className) element.className = className;
  return element;
}
function replace(element, ...children) { element.replaceChildren(...children); }
function badge(text, tone = "neutral") { return node("span", text, `tag ${tone}`); }
function caption(value) { return labels[value] || value || "Non renseigné"; }
function date(value, time = false) {
  if (!value) return "Non observé";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  return new Intl.DateTimeFormat("fr-FR", {day: "2-digit", month: "short", year: "numeric", ...(time ? {hour: "2-digit", minute: "2-digit", timeZoneName: "short"} : {})}).format(parsed);
}
function host(value) {
  try { return new URL(value).hostname.replace(/^www\./, ""); } catch { return String(value || "Site sans adresse"); }
}
function externalLink(value, text) {
  try {
    const url = new URL(value);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) throw new Error();
    const link = node("a", text || host(value));
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.referrerPolicy = "no-referrer";
    return link;
  } catch { return node("span", text || value || "Adresse non renseignée"); }
}
function button(text, action, className = "button secondary") {
  const result = node("button", text, className);
  result.type = "button";
  result.addEventListener("click", action);
  return result;
}
function message(text, error = false) {
  const element = $(error ? "error" : "notice");
  element.textContent = text;
  element.hidden = !text;
  if (error) element.scrollIntoView({block: "nearest"});
}
function notifyError(error) { message(error.message || "L’action n’a pas pu être effectuée.", true); }
async function request(path, body) {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...(body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json", "X-CSRF-Token": model.data?.csrf_token || ""}, body: JSON.stringify(body)}),
  });
  let data;
  try { data = await response.json(); } catch { throw new Error("Le serveur local a renvoyé une réponse illisible."); }
  if (!response.ok) throw new Error(data.error || "Le serveur local n’a pas pu traiter cette action.");
  return data;
}
function batchQuery() { return model.data?.batch?.id ? `batch=${encodeURIComponent(model.data.batch.id)}` : ""; }
function currentLists(site) { return Array.isArray(site.lists) ? site.lists : []; }
function siteDecision(site) { return site.human_decision || "not_reviewed"; }
function hasWordPressHistory(site) { return (site.wordpress_history?.observation_count ?? site.wordpress_history?.observations?.length ?? 0) > 0; }
function isBusy() { return Boolean(model.data?.busy); }
function discoveryRunning() { return (model.data?.batches || []).some((batch) => batch.state === "running"); }

function loadState(batchId, quiet = false) {
  // Serialize refreshes: a background read must not swallow a post-action reload.
  clearTimeout(model.timer);
  model.pendingStateReads += 1;
  model.loading = model.loading.then(async () => {
    try {
      const previousBusy = isBusy() || (model.data?.refreshes || []).some((item) => ["pending", "running"].includes(item.state));
      const query = batchId || model.data?.batch?.id;
      const data = await request(`/api/state?view=compact${query ? `&batch=${encodeURIComponent(query)}` : ""}`);
      model.data = data;
      const ids = new Set((data.sites || []).map((site) => Number(site.site_id)));
      model.selected = new Set([...model.selected].filter((id) => ids.has(id)));
      renderState();
      if (previousBusy && !data.busy && !(data.refreshes || []).some((item) => ["pending", "running"].includes(item.state)) && model.detailId !== null && $("site-dialog").open) await loadDetail(model.detailId);
      if (!quiet) message("", true);
    } catch (error) { notifyError(error); }
    finally { model.pendingStateReads -= 1; if (!model.pendingStateReads) schedulePoll(); }
  });
  return model.loading;
}

function schedulePoll() {
  clearTimeout(model.timer);
  const hasPending = (model.data?.refreshes || []).some((item) => ["pending", "running"].includes(item.state)
    && !(model.data?.job?.error && model.data.job.batch_id === item.id));
  // A running collector does not require rebuilding the entire corpus every
  // three seconds. Keep the dated view and check a small revision first.
  if (!model.pendingStateReads) {
    const interval = isBusy() || hasPending || discoveryRunning() ? 15000 : 10000;
    model.timer = setTimeout(checkRevision, interval);
  }
}

async function checkRevision() {
  if (model.pendingStateReads) return;
  if (!model.data) return loadState(undefined, true);
  const displayed = model.data;
  try {
    const status = await request("/api/revision");
    if (model.pendingStateReads || model.data !== displayed) return;
    if (Boolean(status.busy) !== Boolean(displayed.busy) || status.revision !== displayed.revision) return loadState(undefined, true);
  } catch { /* Keep the current dated view while the local server restarts. */ }
  if (!model.pendingStateReads && model.data === displayed) schedulePoll();
}

function renderState() {
  const data = model.data;
  $("list-form").querySelector('button[type="submit"]').disabled = !data?.csrf_token;
  const sites = data.sites || [];
  const batches = data.batches || [];
  const lists = data.lists || [];
  const hunt = data.hunt;
  $("hunt-progress").hidden = !hunt;
  if (hunt) {
    const count = hunt.summary?.count;
    const progress = count === undefined ? `Objectif : ${hunt.target} sites WordPress avec anomalie sourcée` : `${count} / ${hunt.target} sites WordPress avec anomalie sourcée`;
    const states = {running: "recherche en cours", pending: "recherche préparée", paused: "checkpoint conservé", interrupted: "reprise nécessaire", target_reached: "objectif atteint", api_unavailable: "recherche API indisponible", api_call_limit: "limite technique API atteinte", budget_limited: "plafond financier atteint", plan_exhausted: "plan borné terminé", duration_limited: "durée du plan atteinte", access_missing: "accès API manquant"};
    const decomposition = hunt.summary?.agency_anomaly_sites === undefined ? "" : ` · ${hunt.summary.client_anomaly_sites} clients et ${hunt.summary.agency_anomaly_sites} agences`;
    const prefix = ["running", "pending"].includes(hunt.state) ? "" : "Campagne historique · ";
    $("hunt-progress").textContent = `${prefix}${progress}${decomposition} · ${states[hunt.state] || hunt.state}${hunt.counted_at ? ` · point du ${date(hunt.counted_at, true)}` : ""}. ${hunt.stop_reason || "Les refus et les anciennes références cassées seules restent hors compteur."} `;
    const report = node("a", "Ouvrir les incidents à examiner");
    report.href = "/#incidents";
    $("hunt-progress").append(report);
  }
  $("metric-total").textContent = sites.length;
  const wpSites = sites.filter((site) => site.cms?.name === "WordPress" && ["detected", "probable"].includes(site.cms.state));
  $("metric-wp").textContent = wpSites.filter((site) => site.reference_state === "candidate").length;
  const ambiguousWP = wpSites.filter((site) => site.reference_state !== "candidate").length;
  $("metric-wp-detail").textContent = `Détectés ou probables${ambiguousWP ? ` · ${ambiguousWP} références ambiguës à part` : ""}`;
  $("metric-review").textContent = sites.filter((site) => site.front?.triage?.state === "needs_review" || site.browser?.result?.triage?.state === "needs_review" || site.paths?.triage?.state === "needs_review").length;
  $("metric-lists").textContent = lists.length;
  $("metric-candidates").textContent = `${sites.filter((site) => site.reference_state === "candidate").length} candidats · ${sites.filter((site) => site.reference_state !== "candidate").length} ambigus`;
  $("nav-count").textContent = sites.length;
  const globalOption = node("option", "Tous les sites · corpus dédupliqué"); globalOption.value = "all";
  replace($("batch-select"), globalOption, ...batches.map((batch) => {
    const option = node("option", `${batch.activity ? `${batch.activity} · ` : "Agences · "}${batch.city || "Lot"} · ${date(batch.created_at)} · ${batch.id}`);
    option.value = batch.id;
    return option;
  }));
  if (!batches.length) {
    const option = node("option", "Aucun lot disponible");
    option.value = "";
    $("batch-select").append(option);
  }
  $("batch-select").value = data.batch?.id || "";
  $("batch-select").disabled = isBusy() || !batches.length;
  $("view-description").textContent = data.batch?.id === "all" ? "Tous les lots réunis · une fiche par site · provenances et historique conservés" : data.batch ? data.batch.source === "business"
    ? `Entreprises · ${data.batch.config.activity} · ${data.batch.city} · identité et implantation à vérifier`
    : `${data.batch.city || "Recherche"} · références et actualisations associées à ce lot` : "Le corpus apparaîtra ici après la première découverte.";
  $("export-link").href = `/api/sites.csv?${batchQuery()}`;
  $("export-link").hidden = !data.batch;
  renderLists(lists);
  renderTable();
  renderRefreshes();
}

function renderLists(lists) {
  const previousFilter = $("list-filter").value;
  const all = node("option", "Toutes les listes"); all.value = "all";
  const unlisted = node("option", "Sans liste"); unlisted.value = "unlisted";
  replace($("list-filter"), all, unlisted, ...lists.map((list) => {
    const option = node("option", list.name); option.value = String(list.id); return option;
  }));
  $("list-filter").value = [...$("list-filter").options].some((option) => option.value === previousFilter) ? previousFilter : "all";
  replace($("sidebar-lists"));
  replace($("lists-content"));
  if (!lists.length) {
    $("sidebar-lists").append(node("p", "Créez une liste pour organiser votre revue.", "sidebar-hint"));
    $("lists-content").append(node("p", "Aucune liste pour le moment. Ajoutez ensuite des sites depuis leur fiche.", "muted"));
  }
  for (const list of lists) {
    const select = () => { $("list-filter").value = String(list.id); model.page = 0; renderTable(); $("corpus").scrollIntoView({block: "start"}); };
    const side = button("", select, "sidebar-list");
    side.append(node("span", list.name), node("span", list.site_count || 0));
    $("sidebar-lists").append(side);
    const item = node("div", undefined, "list-item");
    item.append(button(list.name, select, ""), node("span", `${list.site_count || 0} site${list.site_count === 1 ? "" : "s"}`));
    $("lists-content").append(item);
  }
}

function visibleSites() {
  const search = $("search").value.trim().toLocaleLowerCase("fr");
  const cmsFilter = $("cms-filter").value;
  const reviewFilter = $("review-filter").value;
  const listFilter = $("list-filter").value;
  const frontFilter = $("front-filter").value;
  const browserFilter = $("browser-filter").value;
  return (model.data?.sites || []).filter((site) => {
    const agencies = (model.data?.agencies || []).filter((agency) => (site.agency_ids || []).includes(agency.id));
    const haystack = [site.site, site.title, ...(site.sources || []), ...(site.agency_names || []), ...agencies.flatMap((agency) => [agency.name, agency.site])].join(" ").toLocaleLowerCase("fr");
    if (search && !haystack.includes(search)) return false;
    if (cmsFilter === "wordpress" && !(site.cms?.name === "WordPress" && ["detected", "probable"].includes(site.cms.state))) return false;
    if (cmsFilter === "wordpress_history" && !hasWordPressHistory(site)) return false;
    if (!["all", "wordpress", "wordpress_history"].includes(cmsFilter) && (site.cms?.state || "unknown") !== cmsFilter) return false;
    if (reviewFilter !== "all" && siteDecision(site) !== reviewFilter) return false;
    if (frontFilter === "hunt_qualified" && !site.hunt_qualified) return false;
    if (!["all", "hunt_qualified"].includes(frontFilter) && (site.front?.triage?.state || "not_analyzed") !== frontFilter) return false;
    if ($("paths-filter").value !== "all" && (site.paths?.triage?.state || "not_observed") !== $("paths-filter").value) return false;
    if (browserFilter !== "all" && (site.browser?.result?.triage?.state || "not_observed") !== browserFilter) return false;
    if (listFilter === "unlisted" && currentLists(site).length) return false;
    if (!["all", "unlisted"].includes(listFilter) && !currentLists(site).some((list) => String(list.id) === listFilter)) return false;
    return true;
  });
}

function displayedSites(filtered = visibleSites()) {
  model.page = Math.min(Math.max(0, model.page), Math.max(0, Math.ceil(filtered.length / PAGE_SIZE) - 1));
  return filtered.slice(model.page * PAGE_SIZE, (model.page + 1) * PAGE_SIZE);
}

function renderTable() {
  const filtered = visibleSites();
  const sites = displayedSites(filtered);
  $("result-count").textContent = filtered.length;
  $("corpus-page-range").textContent = filtered.length
    ? `${model.page * PAGE_SIZE + 1}–${model.page * PAGE_SIZE + sites.length} sur ${filtered.length}` : "0 résultat";
  $("corpus-page-previous").disabled = model.page === 0;
  $("corpus-page-next").disabled = (model.page + 1) * PAGE_SIZE >= filtered.length;
  replace($("sites-body"));
  if (!sites.length) {
    const row = node("tr"); const cell = node("td", undefined, "empty-state"); cell.colSpan = 7;
    cell.append(node("strong", model.data?.sites?.length ? "Aucun site ne correspond à ces filtres" : "Votre corpus est prêt à accueillir des sites"), node("span", model.data?.sites?.length ? "Modifiez la recherche ou réinitialisez les filtres." : "Les références des lots de découverte apparaîtront ici."));
    row.append(cell); $("sites-body").append(row);
  }
  for (const site of sites) {
    const id = Number(site.site_id);
    const row = node("tr", undefined, model.selected.has(id) ? "selected" : "");
    const checkCell = node("td", undefined, "selection-cell");
    const checkbox = node("input"); checkbox.type = "checkbox"; checkbox.checked = model.selected.has(id);
    checkbox.setAttribute("aria-label", `Sélectionner ${host(site.site)}`);
    checkbox.disabled = isBusy() || (!checkbox.checked && model.selected.size >= 10);
    checkbox.addEventListener("change", () => { checkbox.checked ? model.selected.add(id) : model.selected.delete(id); renderTable(); });
    checkCell.append(checkbox);
    const siteCell = node("td");
    const siteLayout = node("div", undefined, "site-cell");
    const symbol = node("span", host(site.site).slice(0, 1).toUpperCase(), "site-symbol"); symbol.setAttribute("aria-hidden", "true");
    const siteText = node("div");
    siteText.append(button(host(site.site), () => openDetail(id), "site-name"), node("span", site.title || site.site, "site-meta"));
    if (site.business) siteText.append(node("span", `Entreprise · ${site.business.qualification?.name || "Identité à vérifier"} · ${caption(site.business.qualification?.location_state)}`, "site-meta"));
    siteLayout.append(symbol, siteText); siteCell.append(siteLayout);
    const cmsCell = node("td");
    const cms = site.cms || {};
    cmsCell.append(badge(cms.name || (cms.state === "not_observed" ? "Sans marqueur" : "Indéterminé"), cms.state === "detected" ? "positive" : cms.state === "probable" ? "warning" : "neutral"));
    cmsCell.append(node("span", caption(cms.state || "unknown"), "state-secondary"));
    if (hasWordPressHistory(site) && !site.wordpress_history.current) cmsCell.append(node("span", `WordPress observé le ${date(site.wordpress_history.observed_at)}`, "state-secondary"));
    const publicCell = node("td");
    const publicState = site.public_state || {};
    publicCell.append(badge(caption(publicState.state || "not_observed"), publicState.state === "observable" ? "teal" : publicState.state === "partial" ? "warning" : ["blocked", "http_error", "collection_error"].includes(publicState.state) ? "danger" : "neutral"));
    const frontState = site.front?.triage?.state || "not_analyzed";
    publicCell.append(node("span", caption(frontState), `state-secondary${frontState === "needs_review" ? " front-warning" : ""}`));
    if (site.browser) publicCell.append(node("span", `Navigateur : ${caption(site.browser.result?.triage?.state || "unknown")}`, "state-secondary"));
    if (site.paths) publicCell.append(node("span", `Liens internes : ${caption(site.paths.triage?.state || "unknown")}`, `state-secondary${site.paths.triage?.state === "needs_review" ? " front-warning" : ""}`));
    if (site.reference_state !== "candidate") publicCell.append(node("span", "Référence ambiguë", "state-secondary"));
    const listsCell = node("td");
    const membership = currentLists(site);
    if (!membership.length) listsCell.append(node("span", "—", "muted"));
    membership.slice(0, 2).forEach((list) => listsCell.append(badge(list.name, "outline")));
    if (membership.length > 2) listsCell.append(node("span", ` +${membership.length - 2}`, "muted"));
    const observedCell = node("td", date(site.observed_at), "date-cell");
    observedCell.append(node("small", caption(siteDecision(site))));
    const openCell = node("td");
    const openButton = button("Examiner", () => openDetail(id), "row-open");
    openButton.setAttribute("aria-label", `Examiner ${host(site.site)}`); openCell.append(openButton);
    row.append(checkCell, siteCell, cmsCell, publicCell, listsCell, observedCell, openCell);
    $("sites-body").append(row);
  }
  const count = model.selected.size;
  $("selection-count").textContent = count ? `${count} site${count > 1 ? "s" : ""} sélectionné${count > 1 ? "s" : ""}` : "Aucun site sélectionné";
  $("refresh-selected").textContent = count ? `Actualiser ${count} site${count > 1 ? "s" : ""}` : "Actualiser la sélection";
  $("refresh-selected").disabled = !count || isBusy() || !model.data?.batch;
  $("inspect-selected").disabled = !count || isBusy() || !model.data?.batch;
  $("render-selected").disabled = !count || count > 5 || isBusy() || !model.data?.batch;
  $("select-visible").disabled = !sites.length || isBusy();
  $("select-visible").checked = sites.length > 0 && sites.every((site) => model.selected.has(Number(site.site_id)));
  $("select-visible").indeterminate = sites.some((site) => model.selected.has(Number(site.site_id))) && !$("select-visible").checked;
}

function renderRefreshes() {
  const refreshes = model.data?.refreshes || [];
  replace($("refreshes-content"));
  $("busy-label").hidden = !isBusy() && !discoveryRunning();
  $("busy-label").textContent = discoveryRunning() ? "Collecte en cours" : "En cours";
  const job = model.data?.job;
  if (job && refreshes.some((item) => item.id === job.batch_id)) {
    $("refreshes-content").append(node("p", job.error || job.message, job.error ? "error" : "muted"));
  }
  if (!refreshes.length) $("refreshes-content").append(node("p", "Aucune actualisation de ce lot.", "muted"));
  for (const refresh of refreshes.slice(0, 8)) {
    const item = node("div", undefined, "refresh-item");
    const text = node("div");
    text.append(badge(caption(refresh.state), refresh.state === "complete" ? "positive" : ["pending", "running"].includes(refresh.state) ? "teal" : "warning"));
    text.append(node("p", date(refresh.created_at, true)), node("span", refresh.id, "refresh-id"));
    item.append(text);
    if (["paused", "interrupted", "pending"].includes(refresh.state)) {
      const resume = button("Reprendre", () => resumeRefresh(refresh.id), "button secondary");
      resume.disabled = isBusy(); item.append(resume);
    }
    $("refreshes-content").append(item);
  }
}

async function perform(path, body, success, trigger, afterSuccess) {
  if (trigger) trigger.disabled = true;
  try {
    message("", true);
    const result = await request(path, body);
    if (afterSuccess) afterSuccess();
    await loadState();
    message(success);
    if (model.detailId !== null && $("site-dialog").open) await loadDetail(model.detailId);
    return result;
  } catch (error) { notifyError(error); return null; }
  finally { if (trigger?.isConnected) trigger.disabled = false; }
}

async function refreshSelection(trigger, inspect = false, render = false) {
  if (!model.selected.size || isBusy() || !model.data?.batch) return;
  if (trigger) trigger.disabled = true;
  try {
    message("", true);
    await request(render ? "/api/render" : inspect ? "/api/inspect" : "/api/refresh", {batch_id: model.data.batch.id, site_ids: [...model.selected]});
    model.selected.clear();
    await loadState();
    if (model.detailId !== null && $("site-dialog").open) await loadDetail(model.detailId);
    message(render ? "Rendu navigateur lancé. La page et ses ressources passent par le collecteur protégé ; les autres observations restent conservées." : inspect ? "Contrôle de façade lancé : page et jusqu’à deux ressources déclarées. Les preuves précédentes restent conservées." : "Actualisation lancée. Les observations précédentes sont conservées.");
  } catch (error) { notifyError(error); renderTable(); }
}

async function resumeRefresh(batchId) {
  await perform("/api/refresh/resume", {batch_id: batchId}, "Actualisation reprise.");
}

async function openDetail(id) {
  model.detailId = id;
  $("site-title").textContent = "Chargement de la fiche…";
  replace($("detail-content"), node("p", "Lecture des sources et observations…", "muted"));
  if (!$("site-dialog").open) $("site-dialog").showModal();
  await loadDetail(id);
}
async function loadDetail(id) {
  const sequence = ++model.detailRequest;
  try {
    const data = await request(`/api/site?${batchQuery()}&id=${encodeURIComponent(id)}`);
    if (model.detailId !== id || !$("site-dialog").open || sequence !== model.detailRequest) return;
    model.detail = data;
    renderDetail(data);
  } catch (error) {
    if (model.detailId === id) replace($("detail-content"), node("p", error.message, "error"));
  }
}

function section(title, help) {
  const result = node("section", undefined, "detail-section");
  result.append(node("h3", title, "section-label"));
  if (help) result.append(node("p", help, "detail-help"));
  return result;
}

function renderDetail(data) {
  const site = data.site;
  $("site-title").textContent = host(site.site);
  const content = $("detail-content"); replace(content);
  const actions = node("div", undefined, "detail-actions");
  const visit = externalLink(site.site, "Ouvrir le site"); visit.className = "button secondary";
  actions.append(visit, button("Recharger la fiche", () => loadDetail(Number(site.site_id)), "button secondary"));
  content.append(actions);
  const summary = node("div", undefined, "detail-summary");
  const tags = node("div", undefined, "tags");
  tags.append(badge(`${site.cms?.name || "CMS indéterminé"} · ${caption(site.cms?.state || "unknown")}`, site.cms?.state === "detected" ? "positive" : "neutral"), badge(caption(site.public_state?.state || "not_observed"), site.public_state?.state === "observable" ? "teal" : "warning"));
  summary.append(tags, node("p", `Observation publique : ${date(site.observed_at, true)}`), node("p", `Analyse locale : ${date(site.analyzed_at, true)}`));
  summary.append(node("p", site.business ? "Découverte directe : identité, activité et implantation sont examinées séparément du CMS."
    : "Une référence publiée décrit une revendication de l’agence ; elle ne certifie pas une maintenance actuelle."));
  if (site.wordpress_history?.observations?.length && !site.wordpress_history.current) summary.append(node("p", `WordPress observé le ${date(site.wordpress_history.observed_at, true)}. Le CMS de la dernière réponse reste distinct de cette preuve antérieure.`));
  content.append(summary);
  renderFront(site.front, content);
  renderPaths(site.paths, content);
  renderBrowser(site.browser, content);
  renderMembership(data, content);
  renderNotes(data, content);
  if (site.business_contexts?.length) site.business_contexts.forEach((business) => renderBusiness(business, content));
  else if (site.business) renderBusiness(site.business, content);
  renderRelations(data, content);
  renderTechnical(data, content);
  const refresh = node("div", undefined, "refresh-detail");
  const refreshButton = button("Actualiser ce site", () => {
    model.selected.clear(); model.selected.add(Number(site.site_id));
    refreshSelection(refreshButton);
  }, "button primary");
  refreshButton.disabled = isBusy();
  const inspectButton = button("Contrôler la façade", () => {
    model.selected.clear(); model.selected.add(Number(site.site_id));
    refreshSelection(inspectButton, true);
  }, "button secondary");
  inspectButton.disabled = isBusy();
  const renderButton = button("Observer le rendu JS", () => {
    model.selected.clear(); model.selected.add(Number(site.site_id));
    refreshSelection(renderButton, false, true);
  }, "button secondary");
  renderButton.disabled = isBusy();
  refresh.append(refreshButton, inspectButton, renderButton, node("p", "Visite publique bornée. Les refus récents restent respectés ; les dates et l’historique sont conservés."));
  content.append(refresh);
}

function renderMembership(data, content) {
  const block = section("Dans vos listes");
  const chips = node("div", undefined, "chips");
  for (const list of data.lists || []) {
    const chip = node("span", list.name, "membership-chip");
    const remove = button("×", () => perform("/api/membership", {site_id: Number(data.site.site_id), list_id: Number(list.id), action: "remove"}, "Site retiré de la liste.", remove), "");
    remove.setAttribute("aria-label", `Retirer de ${list.name}`); chip.append(remove); chips.append(chip);
  }
  if (!(data.lists || []).length) chips.append(node("p", "Ce site n’est encore dans aucune liste.", "muted"));
  block.append(chips);
  const available = (model.data?.lists || []).filter((list) => !(data.lists || []).some((member) => Number(member.id) === Number(list.id)));
  if (available.length) {
    const form = node("form", undefined, "membership-line");
    const select = node("select"); select.setAttribute("aria-label", "Ajouter ce site à une liste");
    available.forEach((list) => { const option = node("option", list.name); option.value = String(list.id); select.append(option); });
    const add = node("button", "Ajouter", "button secondary"); add.type = "submit";
    form.append(select, add);
    form.addEventListener("submit", (event) => { event.preventDefault(); perform("/api/membership", {site_id: Number(data.site.site_id), list_id: Number(select.value), action: "add"}, "Site ajouté à la liste.", add); });
    block.append(form);
  } else if (!(model.data?.lists || []).length) block.append(node("p", "Créez une liste depuis le tableau pour y ranger ce site.", "detail-help"));
  content.append(block);
}

function renderNotes(data, content) {
  const block = section("Vos notes", "Repères et remarques de revue, conservés pour ce site.");
  const form = node("form", undefined, "note-form");
  const textarea = node("textarea"); textarea.maxLength = 4000; textarea.required = true;
  textarea.placeholder = "Ce que vous souhaitez retenir de ce site…"; textarea.setAttribute("aria-label", "Nouvelle note pour ce site");
  const siteId = Number(data.site.site_id);
  textarea.value = model.noteDrafts.get(siteId) || "";
  textarea.addEventListener("input", () => model.noteDrafts.set(siteId, textarea.value));
  const submit = node("button", "Enregistrer la note", "button secondary"); submit.type = "submit";
  form.append(textarea, submit);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const body = textarea.value;
    perform("/api/notes", {site_id: siteId, body}, "Note enregistrée.", submit, () => {
      if (model.noteDrafts.get(siteId) === body) model.noteDrafts.delete(siteId);
    });
  });
  block.append(form);
  for (const note of [...(data.notes || [])].reverse()) {
    const item = node("div", undefined, "note-item"); item.append(node("p", note.body), node("small", `${date(note.created_at, true)} · ${note.actor === "owner" ? "Vous" : note.actor || "Auteur inconnu"}`)); block.append(item);
  }
  content.append(block);
}

function renderRelations(data, content) {
  if (data.site.business && !(data.relations || []).length) return;
  const block = section("Relations et preuves", "Votre décision porte sur chaque relation agence–site. Elle reste distincte des indices automatiques.");
  if (!(data.relations || []).length) block.append(node("p", "Aucune relation publiée à afficher pour ce site.", "muted"));
  for (const relation of data.relations || []) {
    const card = node("article", undefined, "relation-card");
    const head = node("div", undefined, "relation-head");
    head.append(node("h3", relation.agency_name || host(relation.agency_site)), badge(caption(relation.review?.decision || "not_reviewed"), relation.review?.decision === "accepted" ? "positive" : relation.review?.decision === "rejected" ? "danger" : "neutral"));
    card.append(head);
    if (relation.agency_site) { const source = node("p", undefined, "source"); source.append(externalLink(relation.agency_site, host(relation.agency_site))); card.append(source); }
    const claims = (relation.claims || []).filter((claim) => !claim.automatic_assessment || claim.automatic_assessment.state === "active");
    // Collapse identical visible proofs from cache reuse while keeping their dates.
    const proofGroups = new Map();
    for (const claim of claims) {
      const proof = claim.data || {};
      const key = JSON.stringify([proof.source_url, proof.url, proof.context, proof.relationship_kind, proof.relationship_kinds || []]);
      if (!proofGroups.has(key)) proofGroups.set(key, {claim, dates: new Set(), count: 0});
      const group = proofGroups.get(key);
      group.count += 1;
      const observed = claim.observed_at || proof.source_observed_at;
      if (observed) group.dates.add(observed);
    }
    for (const group of proofGroups.values()) {
      const claim = group.claim;
      const proof = claim.data || {};
      const item = node("div", undefined, "claim");
      const kinds = proof.relationship_kinds?.length ? proof.relationship_kinds : [proof.relationship_kind];
      item.append(node("p", kinds.map((kind) => relationshipLabels[kind] || "Revendication publiée").join(" ; "), "claim-kind"));
      if (proof.context) item.append(node("p", proof.context));
      if (proof.source_url) { const link = node("p", undefined, "source"); link.append(externalLink(proof.source_url, proof.source_url)); item.append(link); }
      item.append(node("small", `Observations : ${[...group.dates].sort().map((value) => date(value, true)).join(" ; ") || "date non renseignée"}${group.count > 1 ? ` · ${group.count} preuves conservées` : ""}`));
      card.append(item);
    }
    if (!claims.length) card.append(node("p", "Les propositions de cette relation ont été exclues ou remplacées par une réanalyse. L’historique reste conservé.", "detail-help"));
    const form = node("form", undefined, "review-form");
    const label = node("label", "Votre décision et son motif");
    const reason = node("textarea"); reason.required = true; reason.maxLength = 4000;
    reason.placeholder = "Expliquez ce que vous avez vérifié ou ce qui reste incertain.";
    reason.setAttribute("aria-label", `Motif de revue pour ${relation.agency_name || host(relation.agency_site)}`);
    const controls = node("div", undefined, "review-controls");
    const decision = node("select"); decision.required = true; decision.setAttribute("aria-label", `Décision pour ${relation.agency_name || host(relation.agency_site)}`);
    const blank = node("option", "Choisir une décision"); blank.value = ""; decision.append(blank);
    for (const [value, text] of [["accepted", "Retenir la relation"], ["rejected", "Écarter la relation"], ["ambiguous", "Laisser ambiguë"]]) {
      const option = node("option", text); option.value = value; decision.append(option);
    }
    const draft = model.reviewDrafts.get(relation.id);
    if (draft) { reason.value = draft.reason; decision.value = draft.decision; }
    const saveDraft = () => model.reviewDrafts.set(relation.id, {reason: reason.value, decision: decision.value});
    reason.addEventListener("input", saveDraft);
    decision.addEventListener("change", saveDraft);
    const submit = node("button", "Enregistrer", "button secondary"); submit.type = "submit";
    controls.append(decision, submit); form.append(label, reason, controls);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const body = {relation_id: Number(relation.id), decision: decision.value, reason: reason.value};
      perform("/api/reviews", body, "Décision de revue enregistrée.", submit, () => {
        const current = model.reviewDrafts.get(relation.id);
        if (current?.reason === body.reason && current?.decision === body.decision) model.reviewDrafts.delete(relation.id);
      });
    });
    card.append(form);
    if ((relation.reviews || []).length) {
      const history = node("details", undefined, "relation-history"); history.append(node("summary", `Historique des décisions (${relation.reviews.length})`));
      for (const review of relation.reviews) history.append(node("p", `${date(review.reviewed_at, true)} · ${caption(review.decision)} : ${review.reason || ""}`));
      card.append(history);
    }
    block.append(card);
  }
  content.append(block);
}

function renderBusiness(business, content) {
  const info = business.qualification || business;
  const block = section("Entreprise et implantation", "Les déclarations observées sur le site ne certifient pas une identité juridique ni un besoin de réparation.");
  if (business.human_selection_override) {
    const classes = [...new Set((business.discoveries || []).map((source) => businessSourceLabels[source.automatic_selection]).filter(Boolean))];
    block.append(node("p", `Conservé selon votre revue ; la source reste classée comme ${classes.join(", ").toLocaleLowerCase("fr-FR") || "source à examiner"}.`, "detail-help"));
  }
  block.append(node("p", `Identité déclarée : ${info.name || "non établie"} · ${caption(info.identity_state)}`),
    node("p", `Activité recherchée : ${caption(info.activity_state)}`),
    node("p", `Implantation dans la zone : ${caption(info.location_state)}`));
  for (const [key, title] of [["identity_evidence", "Identité"], ["activity_evidence", "Activité"],
    ["address_evidence", "Adresse dans la zone"], ["other_address_evidence", "Autre adresse déclarée"], ["service_area_evidence", "Zone desservie"]]) {
    for (const evidence of (info[key] || []).slice(0, 10)) {
      const item = node("div", undefined, "proof-item");
      item.append(node("strong", title), node("p", evidence.excerpt || evidence.value || ""));
      if (evidence.source_url) item.append(externalLink(evidence.source_url, evidence.source_url));
      if (evidence.observed_at) item.append(node("small", date(evidence.observed_at, true)));
      if (evidence.partial_source) item.append(badge("Source partielle", "warning"));
      block.append(item);
    }
  }
  for (const limitation of info.limitations || []) block.append(node("p", limitation, "detail-help"));
  const discovery = section("Origine de la découverte", "Un résultat de recherche est un candidat, pas une preuve d’implantation.");
  for (const source of business.discoveries || []) {
    const item = node("div", undefined, "proof-item");
    item.append(node("p", `Requête : ${source.query || "non renseignée"}`),
      node("p", `Source : ${source.source || "non renseignée"} · ${date(source.observed_at, true)}`));
    if (businessSourceLabels[source.automatic_selection]) item.append(node("p", `Classement automatique : ${businessSourceLabels[source.automatic_selection]}`));
    if (businessSourceReasons[source.automatic_selection_reason]) item.append(node("p", businessSourceReasons[source.automatic_selection_reason], "detail-help"));
    if (source.data?.title) item.append(node("p", `Titre du résultat : ${source.data.title}`));
    if (source.url) item.append(externalLink(source.url, source.url));
    discovery.append(item);
  }
  block.append(discovery);
  if (business.review) block.append(badge(caption(business.review.decision), business.review.decision === "accepted" ? "positive" : "neutral"));
  const form = node("form", undefined, "review-form");
  const reason = node("textarea"); reason.required = true; reason.maxLength = 4000;
  reason.setAttribute("aria-label", "Motif de revue de l’entreprise"); reason.placeholder = "Ce qui établit l’identité, l’activité et la localisation, ou ce qui reste incertain.";
  const decision = node("select"); decision.required = true; decision.setAttribute("aria-label", "Décision sur l’entreprise");
  for (const [value, text] of [["", "Choisir une décision"], ["accepted", "Retenir cette identification"], ["rejected", "Écarter cette identification"], ["ambiguous", "Laisser ambiguë"]]) {
    const option = node("option", text); option.value = value; decision.append(option);
  }
  const key = `business:${business.target_id}`;
  const draft = model.reviewDrafts.get(key);
  if (draft) { reason.value = draft.reason; decision.value = draft.decision; }
  const save = () => model.reviewDrafts.set(key, {reason: reason.value, decision: decision.value});
  reason.addEventListener("input", save); decision.addEventListener("change", save);
  const submit = node("button", "Enregistrer l’identification", "button secondary"); submit.type = "submit";
  const controls = node("div", undefined, "review-controls"); controls.append(decision, submit);
  form.append(node("label", "Votre décision sur l’identification"), reason, controls);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const body = {target_id: business.target_id, decision: decision.value, reason: reason.value};
    perform("/api/business-reviews", body, "Revue de l’entreprise enregistrée.", submit, () => model.reviewDrafts.delete(key));
  });
  block.append(form);
  if ((business.reviews || []).length) {
    const history = node("details", undefined, "relation-history"); history.append(node("summary", `Historique des décisions (${business.reviews.length})`));
    for (const review of business.reviews) history.append(node("p", `${date(review.reviewed_at, true)} · ${caption(review.decision)} : ${review.reason}`));
    block.append(history);
  }
  content.append(block);
}

function renderPaths(paths, content) {
  if (!paths) return;
  const block = section("Liens internes publiés", "Contrôle borné de pages liées : les preuves concernent chaque URL. Le rendu, les formulaires et la cause d’une panne restent non vérifiés.");
  block.append(badge(caption(paths.triage?.state || "unknown"), paths.triage?.state === "needs_review" ? "warning" : "neutral"));
  block.append(node("p", `Lot ${paths.batch_id} · ${caption(paths.state)} · au plus ${paths.limits.pages_per_site} pages par site`));
  for (const page of paths.pages || []) {
    const item = node("div", undefined, "proof-item");
    item.append(externalLink(page.url, page.url), node("p", `HTTP ${page.status ?? "non observé"} · ${caption(page.triage.state)} · ${date(page.observed_at, true)}`));
    for (const finding of page.result?.front?.findings || []) item.append(node("p", finding.summary));
    const sources = new Map();
    for (const edge of page.edges || []) {
      const proof = edge.evidence;
      if (proof?.kind !== "published_internal_link") continue;
      const key = `${proof.source_observation_id} ${proof.source_url}`;
      if (!sources.has(key)) sources.set(key, {proof, anchors: new Set()});
      sources.get(key).anchors.add(proof.anchor || "Lien sans texte");
    }
    if (sources.size) {
      const details = node("details");
      details.append(node("summary", `Sources des liens (${sources.size})`));
      for (const {proof, anchors} of sources.values()) details.append(node("p", `${proof.source_url}\n${[...anchors].join(" · ")}\n${date(proof.source_observed_at, true)} · observation ${proof.source_observation_id}`));
      item.append(details);
    }
    if (page.error) item.append(node("p", page.error, "muted"));
    block.append(item);
  }
  content.append(block);
}

function renderTechnical(data, content) {
  const block = section("Indices techniques", "Des marqueurs de la réponse observée, pas une certification de l’installation actuelle.");
  const cms = data.site.cms || {};
  if (!(cms.evidence || []).length) block.append(node("p", "Aucune preuve CMS concluante dans la réponse analysée.", "muted"));
  for (const evidence of cms.evidence || []) {
    const item = node("div", undefined, "proof-item");
    item.append(node("strong", evidence.kind || "Marqueur CMS"), node("p", evidence.value || ""), node("small", `${caption(evidence.scope)} · ${evidence.locator || ""}`)); block.append(item);
  }
  if ((data.site.technologies || []).length) block.append(node("p", `Indices locaux : ${data.site.technologies.join(", ")}`, "detail-help"));
  if ((data.site.external_technology_hints || []).length) block.append(node("p", `Indices de ressources externes : ${data.site.external_technology_hints.join(", ")}`, "detail-help"));
  content.append(block);
  const history = section("Historique des observations", "La date de visite et la date d’analyse locale sont conservées séparément.");
  const observations = data.technical_observations || data.site.technical_observations || [];
  if (!observations.length) history.append(node("p", "Aucune observation cliente disponible pour cette fiche.", "muted"));
  for (const observation of [...observations].reverse()) {
    const result = observation.result || {};
    const item = node("details", undefined, "observation-item");
    item.append(node("summary", `${date(observation.observed_at, true)} · ${caption(result.public_state?.state || "not_observed")}`));
    item.append(node("p", result.source_url || observation.url || "Adresse non renseignée"), node("p", `Analyse locale : ${date(observation.analyzed_at, true)}`));
    item.append(node("p", `CMS : ${result.cms?.name || "indéterminé"} · ${caption(result.cms?.state || "unknown")}`));
    if (result.public_state?.reason) item.append(node("p", result.public_state.reason));
    if ((observation.history || []).length > 1) item.append(node("p", `${observation.history.length} analyses conservées pour cette observation.`));
    history.append(item);
  }
  content.append(history);
}

function renderFront(front, content) {
  const block = section("Façade et anomalies", "Une erreur ou un contenu suspect demande une vérification. Ces observations ne prouvent pas un piratage.");
  const state = front?.triage?.state || "not_analyzed";
  block.append(badge(caption(state), state === "needs_review" ? "warning" : "neutral"));
  if (front?.observed_at) block.append(node("p", `Page observée : ${date(front.observed_at, true)}`));
  for (const finding of front?.findings || []) {
    const item = node("div", undefined, "proof-item");
    item.append(node("strong", finding.summary || finding.code));
    if (finding.source_url) item.append(externalLink(finding.source_url, finding.source_url));
    if (finding.asset_url) item.append(externalLink(finding.asset_url, finding.asset_url));
    if (finding.observed_at) item.append(node("small", date(finding.observed_at, true)));
    for (const evidence of finding.evidence || []) {
      item.append(node("p", evidence.value || evidence.excerpt || evidence.url || ""));
      if (evidence.source_url) item.append(externalLink(evidence.source_url, evidence.source_url));
      if (evidence.observed_at) item.append(node("small", date(evidence.observed_at, true)));
    }
    block.append(item);
  }
  if (front?.assets?.length) {
    const resources = node("details"); resources.append(node("summary", `Ressources déclarées contrôlées (${front.assets.length})`));
    for (const asset of front.assets) {
      const item = node("p"); item.append(externalLink(asset.url, asset.url), node("span", ` · ${asset.facts?.status || caption(asset.result?.public_state?.state || "unknown")} · ${date(asset.observed_at || asset.result?.observed_at, true)}`));
      resources.append(item);
    }
    block.append(resources);
  }
  for (const limit of front?.limitations || []) block.append(node("p", limit, "detail-help"));
  content.append(block);
}

function renderBrowser(observation, content) {
  const block = section("Rendu navigateur", "Observation distincte du HTML : aucun formulaire soumis, aucune interaction automatique. Une capture partielle ne permet pas de conclure au bon fonctionnement.");
  if (!observation) {
    block.append(node("p", "Ce site n’a pas encore d’observation navigateur.", "muted"));
    content.append(block); return;
  }
  const capture = observation.capture || {};
  const result = observation.result || {};
  block.append(badge(caption(result.triage?.state || "unknown"), result.triage?.state === "needs_review" ? "warning" : "neutral"), node("p", `Observation : ${date(observation.observed_at, true)}`));
  const coverage = capture.coverage || {};
  if (!coverage.complete) {
    const details = [];
    if (coverage.refused) details.push(`${coverage.refused} ressources non observées ou refusées`);
    if (coverage.policy_blocked) details.push(`${coverage.policy_blocked} fonctions limitées par le profil`);
    if (coverage.budget_blocked || (coverage.reasons || []).includes("deadline")) details.push("limite de collecte atteinte");
    block.append(node("p", `Couverture partielle${details.length ? ` : ${details.join(" ; ")}` : ""}. Ces limites ne prouvent pas une panne.`, "detail-help"));
  }
  if (capture.dom?.title) block.append(node("p", `Titre rendu : ${capture.dom.title}`));
  if (capture.dom?.document_url) block.append(node("p", `Document affiché : ${capture.dom.document_url}`, "detail-help"));
  for (const finding of result.findings || []) {
    const item = node("div", undefined, "proof-item"); item.append(node("strong", finding.summary || finding.code));
    for (const proof of finding.evidence || []) item.append(node("p", proof.value || proof.excerpt || proof.url || ""));
    block.append(item);
  }
  const mainReceived = (capture.resources || []).some((resource) => resource.resource_type === "document" && resource.is_main_frame !== false && resource.decision === "fetched" && resource.status != null);
  if (observation.screenshot_url && mainReceived) {
    const link = node("a", "Ouvrir la capture PNG"); link.href = observation.screenshot_url; link.target = "_blank"; link.rel = "noopener";
    const image = node("img"); image.src = observation.screenshot_url; image.alt = `Capture datée de ${host(observation.url)}`; image.loading = "lazy"; image.className = "browser-shot";
    block.append(link, image);
  }
  if (observation.screenshot_url && !mainReceived) block.append(node("p", "Le document principal n’a pas été reçu ; la capture du navigateur ne représente pas le site.", "detail-help"));
  if (capture.error) block.append(node("p", capture.error, "detail-help"));
  const details = node("details"); details.append(node("summary", `Ressources et couverture (${(capture.resources || []).length})`));
  for (const resource of capture.resources || []) {
    const item = node("p"); item.append(node("span", `${resource.resource_type || "Ressource"} · ${resource.status || resource.decision || "inconnu"} · `), externalLink(resource.url, resource.url));
    if (resource.external_redirect) item.append(node("span", " · Destination extérieure non suivie : "), externalLink(resource.external_redirect, resource.external_redirect));
    details.append(item);
  }
  for (const error of capture.page_errors || []) details.append(node("p", `Exception JavaScript observée : ${error.message || "sans détail"}`, "detail-help"));
  for (const limitation of result.limitations || capture.limitations || []) details.append(node("p", limitation, "detail-help"));
  block.append(details); content.append(block);
}

function resetPageAndRender() { model.page = 0; renderTable(); }
$("search").addEventListener("input", resetPageAndRender);
for (const id of ["cms-filter", "review-filter", "list-filter", "front-filter", "browser-filter", "paths-filter"]) $(id).addEventListener("change", resetPageAndRender);
$("reset-filters").addEventListener("click", () => { $("search").value = ""; for (const id of ["cms-filter", "review-filter", "list-filter", "front-filter", "browser-filter", "paths-filter"]) $(id).value = "all"; resetPageAndRender(); });
$("batch-select").addEventListener("change", () => { model.selected.clear(); model.page = 0; loadState($("batch-select").value); });
$("corpus-page-previous").addEventListener("click", () => { model.page -= 1; renderTable(); });
$("corpus-page-next").addEventListener("click", () => { model.page += 1; renderTable(); });
$("select-visible").addEventListener("change", () => {
  const visible = displayedSites();
  const targets = visible.slice(0, 10).map((site) => Number(site.site_id));
  if (targets.length && targets.every((id) => model.selected.has(id))) visible.forEach((site) => model.selected.delete(Number(site.site_id)));
  else for (const id of targets) { if (model.selected.size >= 10) break; model.selected.add(id); }
  renderTable();
});
$("refresh-selected").addEventListener("click", () => refreshSelection($("refresh-selected")));
$("inspect-selected").addEventListener("click", () => refreshSelection($("inspect-selected"), true));
$("render-selected").addEventListener("click", () => refreshSelection($("render-selected"), false, true));
$("list-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!model.data?.csrf_token) { message("Attendez le chargement du corpus avant de créer une liste."); return; }
  const result = await perform("/api/lists", {name: $("list-name").value}, "Liste créée.", event.submitter);
  if (result) $("list-name").value = "";
});
$("close-detail").addEventListener("click", () => $("site-dialog").close());
$("site-dialog").addEventListener("close", () => { model.detailId = null; model.detail = null; });
$("list-form").querySelector('button[type="submit"]').disabled = true;
loadState();
