"use strict";

const $ = id => document.getElementById(id);
const fmt = new Intl.NumberFormat("fr-FR");
const dateFormat = new Intl.DateTimeFormat("fr-FR", {dateStyle:"medium",timeStyle:"short"});
const labels = Object.freeze({server:"Erreur serveur 5xx",temporary:"HTTP 503",missing:"404 / 410 seules"});
const state = {filters:{category:"server",period:"all",search:"",offset:0,limit:25},next:null,request:0,controller:null};
const count = value => Number.isSafeInteger(value) && value >= 0 ? value : null;
const countText = value => count(value) === null ? "—" : fmt.format(value);
const dateText = value => typeof value === "string" && Number.isFinite(Date.parse(value)) ? dateFormat.format(new Date(value)) : "Date inconnue";

function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== null) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function setText(id, value) { $(id).textContent = value; }
function empty(message) { $("availability-results").replaceChildren(node("p",message,"empty-state")); }
function readFilters() {
  return {category:$("availability-category").value,period:$("availability-period").value,
    search:$("availability-search").value.trim(),offset:0,limit:25};
}
function updatePagination(packet, length) {
  const total = count(packet?.total), offset = count(packet?.offset) ?? state.filters.offset;
  state.next = count(packet?.next_offset) > offset ? packet.next_offset : null;
  setText("availability-total", total === null ? "—" : fmt.format(total) + (total === 1 ? " site" : " sites"));
  setText("availability-range", total === null ? "Total indisponible" : length
    ? fmt.format(offset+1) + "–" + fmt.format(offset+length) + " sur " + fmt.format(total)
    : total === 0 ? "0 site" : "Aucun site sur cette page");
  $("availability-previous").disabled = total === null || offset === 0;
  $("availability-next").disabled = state.next === null;
}
function cell(label) {
  const result = node("div",null);
  result.append(node("span",label,"cell-label")); return result;
}
function renderSite(item) {
  const row = node("article",null,"availability-row");
  const identity = cell("Site"), status = cell("Constat"), observed = cell("Dernier constat"), wordpress = cell("Preuve WordPress");
  identity.append(node("strong",typeof item.site === "string" ? item.site : "Identité non renseignée"));
  const kind = Object.hasOwn(labels,item.category) ? item.category : "unknown";
  status.append(node("span",labels[kind] || "État inconnu","http-tag "+kind));
  if (kind === "temporary") status.append(node("p","Maintenance possible","prospect-metatext"));
  observed.append(node("p",dateText(item.observed_at),"prospect-date"));
  if (["recent","historical"].includes(item.freshness)) observed.append(node("span",item.freshness === "recent" ? "Récent · ≤ 48 h" : "Ancien · à confirmer","date-tag "+item.freshness));
  wordpress.append(node("p",dateText(item.wordpress_observed_at),"prospect-date"));
  row.append(identity,status,observed,wordpress); return row;
}
function render(packet) {
  if (packet?.available !== true || !Array.isArray(packet.sites) || count(packet.total) === null) throw new Error("Lecture incomplète");
  for (const key of Object.keys(labels)) setText("count-"+key,countText(packet.counts?.[key]));
  const sites = packet.sites.slice(0, state.filters.limit).filter(item => item && typeof item === "object");
  setText("availability-date","Lecture du "+dateText(packet.generated_at));
  setText("availability-status",sites.length ? "Derniers constats retenus · ordre chronologique" : "Aucun site dans cette sélection.");
  if (!sites.length) empty("Aucun constat ne correspond à ces filtres. Vous pouvez inclure les 404 ou changer la période.");
  else {
    const header = node("div",null,"availability-table-head");header.setAttribute("aria-hidden","true");
    for (const name of ["SITE","CONSTAT HTTP","DERNIER CONSTAT","PREUVE WORDPRESS DATÉE"]) header.append(node("span",name));
    $("availability-results").replaceChildren(header,...sites.map(renderSite));
  }
  updatePagination(packet,sites.length);
}
async function loadAvailability() {
  const request = ++state.request;
  state.controller?.abort();
  const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 60000);
  state.controller = controller;
  state.next = null;
  for (const id of ["refresh-availability","availability-previous","availability-next"]) $(id).disabled=true;
  $("availability-results").setAttribute("aria-busy","true");
  $("availability-error").hidden=true;
  setText("availability-status","Lecture des observations…");
  setText("availability-total","—");setText("availability-range","—");setText("availability-date","Lecture en cours.");
  for (const key of Object.keys(labels)) setText("count-"+key,"—");
  empty("Chargement des analyses conservées…");
  try {
    const response = await fetch("/api/manage/availability?" + new URLSearchParams(state.filters),
      {headers:{Accept:"application/json"},credentials:"same-origin",cache:"no-store",signal:controller.signal});
    if (!response.ok) throw new Error("Lecture indisponible");
    const packet = await response.json();
    if (request === state.request) render(packet);
  } catch {
    if (request === state.request) {
      $("availability-error").hidden=false;
      setText("availability-status","Lecture indisponible.");
      setText("availability-date","Date de lecture non renseignée.");
      for (const key of Object.keys(labels)) setText("count-"+key,"—");
      empty("Aucune donnée affichée. Une lecture échouée ne signifie pas qu’il n’existe aucun constat.");
      updatePagination(null,0);
    }
  } finally {
    clearTimeout(timeout);
    if (request === state.request) {
      $("availability-results").setAttribute("aria-busy","false");
      $("refresh-availability").disabled=false;state.controller=null;
    }
  }
}
function initAvailability() {
  $("availability-filters").addEventListener("submit",event=>{event.preventDefault();state.filters=readFilters();loadAvailability();});
  $("reset-availability").addEventListener("click",()=>{
    $("availability-category").value="server";$("availability-period").value="all";$("availability-search").value="";
    state.filters=readFilters();loadAvailability();
  });
  $("refresh-availability").addEventListener("click",loadAvailability);
  $("availability-previous").addEventListener("click",()=>{
    state.filters.offset=Math.max(0,state.filters.offset-state.filters.limit);loadAvailability();
  });
  $("availability-next").addEventListener("click",()=>{
    if (state.next !== null) {state.filters.offset=state.next;loadAvailability();}
  });
  window.addEventListener("pagehide",()=>state.controller?.abort());
  loadAvailability();
}
initAvailability();
