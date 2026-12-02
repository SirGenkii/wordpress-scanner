"use strict";

// Shared navigation only. Each view keeps its own controller and data requests.
(() => {
  const page = document.body.dataset.workspace;
  if (!["console", "corpus", "monitor", "prospects", "availability"].includes(page)) return;
  const standalone = ["corpus", "monitor", "prospects", "availability"];
  const make = (tag, className, label) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (label) element.textContent = label;
    return element;
  };
  const paths = {
    incidents: "M5 21V4m0 0c5-4 9 4 14 0v10c-5 4-9-4-14 0",
    availability: "M3 4h18v13H3Zm6 17h6m-3-4v4M5 11h4l2-4 3 7 2-3h3",
    corpus: "m12 3 10 5-10 5L2 8l10-5ZM3 12l9 5 9-5M3 17l9 5 9-5",
    prospects: "M5 21v-2a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v2M14 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM17 5a3 3 0 0 1 0 6m2 4a4 4 0 0 1 2 4v2",
    campaigns: "M3 3h7v7H3ZM14 3h7v7h-7ZM3 14h7v7H3ZM14 14h7v7h-7Z",
    monitor: "M2 12h5l3-8 4 16 3-8h5",
    exports: "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
    settings: "M4 6h16M4 12h16M4 18h16M8 4v4M16 10v4M10 16v4"
  };
  const icon = (name) => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.classList.add("workspace-icon");
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", paths[name]); svg.append(path); return svg;
  };
  const items = [
    ["incidents", "Incidents à examiner", "/#incidents"],
    ["availability", "Anomalies HTTP", "/anomalies"],
    ["corpus", "Corpus de sites", "/corpus"],
    ["prospects", "Prospects", "/prospects"],
    ["campaigns", "Campagnes", "/#campaigns"],
    ["monitor", "Suivi de la collecte", "/monitor"],
    ["exports", "Exports pour les agents", "/#exports"],
    ["settings", "Fournisseurs et limites", "/#settings"]
  ];
  const sidebar = document.querySelector(".sidebar");
  if (sidebar) {
    const brand = make("a", "brand"); brand.href = "/#incidents";
    brand.setAttribute("aria-label", "WP Public Triage, accueil");
    const name = make("span", "", "Public Triage");
    name.append(make("span", "brand-sub", "VOTRE ESPACE"));
    brand.append(make("span", "brand-mark", "wp."), name);
    const primary = make("nav", "primary-nav"); primary.setAttribute("aria-label", "Espace de travail");
    const settings = make("nav", "configuration-nav"); settings.setAttribute("aria-label", "Configuration");
    for (const [key, label, url] of items) {
      const link = make("a", "nav-link");
      link.href = page === "console" && !standalone.includes(key) ? url.slice(1) : url;
      link.dataset.workspacePage = key;
      if (page === "console" && !standalone.includes(key)) link.dataset.page = key;
      link.append(icon(key), make("span", "nav-label", label));
      if (page === "console" && key === "incidents") {
        const count = make("span", "nav-count"); count.id = "nav-priority-count"; count.hidden = true; link.append(count);
      }
      if (page === "corpus" && key === "corpus") {
        const count = make("span", "nav-count", "—"); count.id = "nav-count"; link.append(count);
      }
      (key === "settings" ? settings : primary).append(link);
    }
    sidebar.setAttribute("aria-label", "Navigation principale");
    sidebar.replaceChildren(brand, make("div", "nav-heading", "VOTRE ACTIVITÉ"), primary,
      make("div", "nav-heading secondary-heading", "CONFIGURATION"), settings);
    if (page === "corpus") {
      const context = make("section", "workspace-local-nav"); context.setAttribute("aria-label", "Organisation du corpus");
      for (const [label, hash] of [["Vos listes", "listes"], ["Actualisations", "actualisations"]]) {
        const link = make("a", "", label); link.href = "#" + hash; context.append(link);
      }
      const lists = make("div", ""); lists.id = "sidebar-lists";
      lists.append(make("p", "sidebar-hint", "Retrouvez vos listes dans le corpus."));
      context.append(lists); sidebar.append(context);
    }
    const bottom = make("div", "sidebar-bottom"); const copy = make("div", "");
    copy.append(make("strong", "", "Collecte et analyse"), make("span", "", "Vos preuves, votre revue"));
    bottom.append(make("span", "workspace-avatar", "WP"), copy); sidebar.append(bottom);
  }
  const header = document.querySelector(".topbar");
  if (header) {
    const breadcrumb = make("div", "breadcrumb", "WordPress");
    const separator = make("span", "", "/"); separator.setAttribute("aria-hidden", "true");
    const title = make("strong", "", page === "corpus" ? "Corpus de sites" : page === "monitor" ? "Suivi de la collecte" : page === "prospects" ? "Prospects" : page === "availability" ? "Anomalies HTTP" : "Incidents");
    title.id = "breadcrumb-page"; breadcrumb.append(separator, title);
    const actions = make("div", "topbar-right");
    if (page === "console") {
      for (const id of ["connection-label", "refresh-console"]) {
        const control = document.getElementById(id); if (control) actions.append(control);
      }
    } else actions.append(make("span", "workspace-context", page === "prospects" ? "Répertoire commercial" : page === "availability" ? "Observations de disponibilité" : "Collecte et analyse"));
    header.replaceChildren(breadcrumb, actions);
  }
  const setActive = () => {
    const requested = location.hash.slice(1);
    const selected = page === "console" ? (items.some(([key]) => key === requested && !standalone.includes(key)) ? requested : "incidents") : page;
    for (const link of document.querySelectorAll("[data-workspace-page]")) {
      const active = link.dataset.workspacePage === selected;
      link.classList.toggle("active", active);
      if (active) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
    }
  };
  setActive(); window.addEventListener("hashchange", setActive);
})();
