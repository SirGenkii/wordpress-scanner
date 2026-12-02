"use strict";

// Only the paginated commercial catalogue is read. Source strings remain inert.
const $ = id => document.getElementById(id);
const numberFormat = new Intl.NumberFormat("fr-FR");
const channelLabels = {business: "Recherche d’entreprises", agency_references: "Références d’agences",
  mixed: "Entreprises et agences"};
const decisionLabels = {not_reviewed: "Non revu", accepted: "Accepté en revue", rejected: "Exclu en revue",
  ambiguous: "Revue ambiguë", mixed: "Revues divergentes"};
const qualificationLabels = {identity_observed: "Identité commerciale observée",
  candidate: "Candidat · identité à confirmer", unknown: "Qualification non renseignée"};
const nameLabels = {observed: "Nom observé", claimed: "Nom revendiqué par une source"};
const channelValues = ["all", "business", "agency_references"];
const decisionValues = ["all", "not_reviewed", "accepted", "rejected", "ambiguous", "mixed"];
const orderValues = ["recent", "alphabetical"];
const state = {filters: null, total: null, next: null, request: 0, controller: null, loading: false};

function node(tag, value, className) {
  const item = document.createElement(tag);
  if (value !== null && value !== undefined) item.textContent = String(value);
  if (className) item.className = className;
  return item;
}
function text(id, value) { $(id).textContent = String(value ?? ""); }
function clean(value, limit = 180) { return typeof value === "string" ? value.trim().slice(0, limit) : ""; }
function count(value) { return Number.isSafeInteger(value) && value >= 0 ? value : null; }
function fmt(value) { return count(value) === null ? "—" : numberFormat.format(value); }
function knownLabel(labels, key) { return typeof key === "string" && Object.hasOwn(labels, key) ? labels[key] : null; }
function formattedDate(value) {
  if (typeof value !== "string" || !Number.isFinite(Date.parse(value))) return "Date non renseignée";
  return new Intl.DateTimeFormat("fr-FR", {day: "numeric", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit", timeZoneName: "short"}).format(new Date(value));
}
function safePublicURL(value) {
  if (typeof value !== "string" || value.length > 2048 || /[\s\u0000-\u001f\u007f]/u.test(value)) return null;
  try {
    const url = new URL(value), host = url.hostname.toLowerCase().replace(/\.$/, "");
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password
        || !host.includes(".") || /^[0-9.]+$/.test(host) || /(?:^|\.)(?:localhost|local|internal|lan|home|onion|invalid)$/.test(host)) return null;
    return url;
  } catch { return null; }
}
function externalLink(value, label) {
  const parsed = safePublicURL(value);
  if (!parsed) return node("span", clean(label) || "Lien non disponible");
  const anchor = node("a", clean(label) || parsed.hostname.replace(/^www\./, ""));
  anchor.href = parsed.href; anchor.target = "_blank"; anchor.rel = "noopener noreferrer";
  anchor.referrerPolicy = "no-referrer"; return anchor;
}
function enumValue(value, options, fallback) { return options.includes(value) ? value : fallback; }
function normalizeFilters(input = {}) {
  const limit = Number(input.limit), offset = Number(input.offset);
  return {
    channel: enumValue(input.channel, channelValues, "all"),
    decision: enumValue(input.decision, decisionValues, "all"),
    search: clean(input.search, 120),
    order: enumValue(input.order, orderValues, "recent"),
    limit: limit === 50 ? 50 : 25,
    offset: Number.isSafeInteger(offset) && offset >= 0 && offset <= 100000 ? offset : 0
  };
}
function query(filters) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(normalizeFilters(filters))) params.set(key, String(value));
  return params.toString();
}
function locationFilters() { return normalizeFilters(Object.fromEntries(new URLSearchParams(location.search))); }
function hydrateFilters(filters) {
  for (const key of ["channel", "decision", "search", "order", "limit"]) $("prospect-" + key).value = String(filters[key]);
}
function currentFilters() {
  return normalizeFilters(Object.fromEntries(["channel", "decision", "search", "order", "limit"].map(key => [key, $("prospect-" + key).value])));
}
function setFilters(filters, {push = false} = {}) {
  state.filters = normalizeFilters(filters); hydrateFilters(state.filters);
  if (push) history.pushState(null, "", "/prospects?" + query(state.filters));
  loadProspects();
}

function cell(label) {
  const item = node("div", null, "prospect-cell");
  item.setAttribute("aria-label", label);
  item.append(node("span", label, "cell-label"));
  return item;
}
function provenanceLabel(value) {
  const base = knownLabel(channelLabels, value?.channel) || "Source commerciale";
  const agency = clean(value?.agency_name, 120);
  return agency ? base + " · " + agency : base;
}
function renderProvenance(value) {
  const item = node("li", null, "provenance-item"), parsed = safePublicURL(value?.source_url);
  item.append(node("div", provenanceLabel(value)));
  if (parsed) item.append(externalLink(value.source_url, "Source : " + parsed.hostname.replace(/^www\./, "")));
  else item.append(node("span", "URL de source non disponible"));
  item.append(node("span", formattedDate(value?.observed_at)));
  return item;
}
function renderProspect(value) {
  const row = node("article", null, "prospect-row");
  const identity = cell("Identité"), source = cell("Provenance commerciale"), review = cell("État de revue"),
    when = cell("Dernière preuve conservée");
  const parsed = safePublicURL(value?.site), name = clean(value?.name);
  const bareHost = clean(value?.site, 160);
  const host = parsed?.hostname.replace(/^www\./, "") || (/^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/i.test(bareHost) ? bareHost : "");
  identity.append(node("h3", name || host || "Identité à confirmer"));
  const website = node("p", null, "prospect-site");
  website.append(externalLink(value?.site, host || "Site non renseigné")); identity.append(website);
  const observedName = name ? knownLabel(nameLabels, value?.name_kind) : null;
  if (observedName) identity.append(node("p", observedName, "prospect-metatext"));
  const channel = knownLabel(channelLabels, value?.channel) || "Provenance à confirmer";
  source.append(node("span", channel, "source-pill"));
  const retained = Array.isArray(value?.provenance)
    ? value.provenance.filter(item => item && typeof item === "object" && !Array.isArray(item)).slice(0, 3) : [];
  const number = count(value?.provenance_count);
  if (number !== null) source.append(node("p", fmt(number) + (number === 1 ? " preuve conservée" : " preuves conservées"), "prospect-metatext"));
  if (retained.length) {
    const first = node("ul", null, "provenance-list"); first.append(renderProvenance(retained[0])); source.append(first);
    if (retained.length > 1) {
      const extra = node("details", null, "provenance-more");
      extra.append(node("summary", "Autres preuves affichées (" + fmt(retained.length - 1) + ")"));
      const list = node("ul", null, "provenance-list");
      for (const proof of retained.slice(1)) list.append(renderProvenance(proof));
      extra.append(list); source.append(extra);
    }
    if (number !== null && number > retained.length)
      source.append(node("p", fmt(retained.length) + " preuves affichées sur " + fmt(number), "prospect-metatext"));
  } else source.append(node("p", "Preuve détaillée non renseignée.", "prospect-metatext"));
  const decision = knownLabel(decisionLabels, value?.decision) ? value.decision : "unknown";
  review.append(node("span", knownLabel(decisionLabels, decision) || "Revue non renseignée", "decision-pill " + decision),
    node("p", knownLabel(qualificationLabels, value?.qualification) || "Qualification non renseignée", "prospect-metatext"));
  when.append(node("p", formattedDate(value?.observed_at), "prospect-date"));
  row.append(identity, source, review, when);
  return row;
}
function emptyResult(message) {
  $("prospects-results").replaceChildren(node("p", message, "empty-state"));
}
function refreshPagination(packet, length) {
  const total = packet?.available === true ? count(packet.total) : null;
  const offset = count(packet?.offset) ?? state.filters.offset;
  const limit = [25, 50].includes(packet?.limit) ? packet.limit : state.filters.limit;
  state.total = total;
  state.next = packet?.available === true && count(packet.next_offset) !== null
    && packet.next_offset > offset && packet.next_offset <= 100000 ? packet.next_offset : null;
  text("prospects-total", total === null ? "—" : fmt(total) + (total === 1 ? " identité" : " identités"));
  text("prospects-range", packet?.available !== true ? "Total indisponible"
    : length ? fmt(offset + 1) + "–" + fmt(offset + length) + (total !== null ? " sur " + fmt(total) : " · total non renseigné")
    : total === 0 ? "0 identité" : "Aucune entrée sur cette page");
  $("prospects-previous").disabled = packet?.available !== true || offset <= 0;
  $("prospects-next").disabled = state.next === null;
  // The response scope, not the number of rendered rows, defines pagination.
  state.filters = {...state.filters, offset, limit};
}
function renderCatalog(packet) {
  const target = $("prospects-results");
  target.setAttribute("aria-busy", "false");
  $("prospects-error").hidden = true;
  if (packet?.available !== true || !Array.isArray(packet.prospects)) {
    text("prospects-date", "Date de lecture non renseignée.");
    text("prospects-status", "Répertoire indisponible.");
    emptyResult("La liste n’a pas pu être établie. Son absence ne signifie pas qu’aucune identité n’est conservée.");
    refreshPagination(null, 0); return;
  }
  const items = packet.prospects.slice(0, state.filters.limit).filter(value => value && typeof value === "object" && !Array.isArray(value));
  text("prospects-date", typeof packet.generated_at === "string" && Number.isFinite(Date.parse(packet.generated_at))
    ? "Lecture du " + formattedDate(packet.generated_at) : "Date de lecture non renseignée.");
  text("prospects-status", items.length ? "Identités et preuves commerciales conservées · " + fmt(items.length) + " sur cette page."
    : "Aucune identité correspondant à cette sélection.");
  if (!items.length) emptyResult("Essayez d’élargir les filtres ou de modifier le terme recherché.");
  else {
    const header = node("div", null, "prospect-table-head"); header.setAttribute("aria-hidden", "true");
    for (const label of ["IDENTITÉ", "PROVENANCE COMMERCIALE", "ÉTAT DE REVUE", "DERNIÈRE PREUVE"]) header.append(node("span", label));
    target.replaceChildren(header, ...items.map(renderProspect));
  }
  refreshPagination(packet, items.length);
}
function renderFailure() {
  $("prospects-results").setAttribute("aria-busy", "false");
  text("prospects-status", "Lecture momentanément indisponible.");
  text("prospects-date", "Date de lecture non renseignée.");
  text("prospects-error", "Impossible de lire ce répertoire. Actualisez pour réessayer.");
  $("prospects-error").hidden = false;
  emptyResult("Aucune donnée n’est affichée pour cette lecture.");
  refreshPagination(null, 0);
}
async function loadProspects() {
  const token = ++state.request;
  state.controller?.abort();
  const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 20000);
  state.controller = controller; state.loading = true; state.next = null;
  $("refresh-prospects").disabled = true; $("prospects-previous").disabled = true; $("prospects-next").disabled = true;
  $("prospects-results").setAttribute("aria-busy", "true");
  $("prospects-error").hidden = true;
  text("prospects-status", "Lecture du répertoire…"); text("prospects-total", "—"); text("prospects-range", "—");
  text("prospects-date", "Lecture en cours."); emptyResult("Chargement des identités et de leurs provenances…");
  try {
    const response = await fetch("/api/manage/prospects?" + query(state.filters),
      {headers: {Accept: "application/json"}, credentials: "same-origin", cache: "no-store", signal: controller.signal});
    if (!response.ok) throw new Error("Catalogue indisponible");
    const packet = await response.json();
    if (token === state.request) renderCatalog(packet);
  } catch {
    if (token === state.request) renderFailure();
  } finally {
    clearTimeout(timeout);
    if (token === state.request) {
      state.controller = null; state.loading = false; $("refresh-prospects").disabled = false;
    }
  }
}
function initProspects() {
  $("prospects-filters").addEventListener("submit", event => { event.preventDefault(); setFilters(currentFilters(), {push: true}); });
  $("reset-prospects").addEventListener("click", () => setFilters({}, {push: true}));
  $("refresh-prospects").addEventListener("click", loadProspects);
  $("prospects-previous").addEventListener("click", () => {
    if (!state.loading && state.filters.offset > 0)
      setFilters({...state.filters, offset: Math.max(0, state.filters.offset - state.filters.limit)}, {push: true});
  });
  $("prospects-next").addEventListener("click", () => {
    if (!state.loading && state.next !== null) setFilters({...state.filters, offset: state.next}, {push: true});
  });
  window.addEventListener("popstate", () => setFilters(locationFilters()));
  window.addEventListener("pagehide", () => state.controller?.abort());
  setFilters(locationFilters());
}
initProspects();
