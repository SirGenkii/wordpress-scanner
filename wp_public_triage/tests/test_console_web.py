"""Synthetic front-end tests for the recent/historical incident counters."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


WEB = Path(__file__).resolve().parents[1] / "web"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node.js unavailable")
class ConsoleWebTests(unittest.TestCase):
    def test_incident_totals_separate_inventories_and_campaign_aggregates(self):
        html = (WEB / "console.html").read_text(encoding="utf-8")
        ids = re.findall(r'\bid="([^"]+)"', html)
        groups = re.findall(r'\bdata-group-count="([^"]+)"', html)
        script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
class Element {
  constructor() { this.children = []; this.attributes = {}; this.classList = {add() {}}; this.style = {}; }
  get textContent() { return this.children.map(child => typeof child === "string" ? child : child.textContent).join(""); }
  set textContent(value) { this.children = [String(value)]; }
  get firstElementChild() { return this.children.find(child => typeof child !== "string"); }
  replaceChildren(...children) { this.children = children; }
  append(...children) { this.children.push(...children); }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener() {}
}
const ids = JSON.parse(process.argv[2]), groups = JSON.parse(process.argv[3]);
const elements = new Map(ids.map(id => [id, new Element()]));
elements.get("metric-coverage-track").append(new Element());
const groupElements = groups.map(groupCount => Object.assign(new Element(), {dataset: {groupCount}}));
const badge = elements.get("nav-priority-count");
badge.parentElement = new Element();
const document = {
  hidden: true,
  getElementById(id) {
    assert.ok(elements.has(id), "Missing HTML element: " + id);
    return elements.get(id);
  },
  querySelectorAll(selector) { return selector === "[data-group-count]" ? groupElements : []; },
  createElement() { return new Element(); },
  createElementNS() { return new Element(); },
  createTextNode(value) { return String(value); },
  addEventListener() {}
};
const context = vm.createContext({document, window: {addEventListener() {}},
  fetch() { throw new Error("Network access prohibited in this test"); }});
const source = fs.readFileSync(process.argv[1], "utf8");
// Register handlers but don't initialize the app nor run its network bootstrap.
const startup = /toggleCampaignFields\(\); toggleRecheckFields\(\); toggleExportFields\(\); setPage\(\); bootstrap\(\);\s*$/;
assert.match(source, startup);
vm.runInContext(source.replace(startup, ""), context);
const text = id => elements.get(id).textContent;
const render = (fn, payload) => { context.input = payload; vm.runInContext(fn + "(input)", context); };
const packet = {available: true, group: "priority", total: 1,
  counts: {priority: 1, review: 0, minor_404: 9, maintenance: 2, unknown: 3},
  max_age_hours: 48, report_generated_at: "2026-12-01T12:00:00+00:00",
  generated_at: "2026-12-02T10:00:00+00:00"};
render("renderCounts", packet);
assert.equal(text("metric-recent-total"), "15");
assert.match(text("metric-recent-label"), /48 h/);
assert.match(text("metric-recent-date"), /Rapport du .*Liste calculée le/);
assert.equal(groupElements.find(e => e.dataset.groupCount === "all").textContent, "15");
assert.equal(text("metric-priority"), "1");
assert.match(badge.parentElement.attributes["aria-label"], /1 incident prioritaire récent \(48 h\)/);
render("renderMonitor", {state: "complete", progress: {analysis: {
  corpus_sites_total: 150, wordpress_sites: 100, checked_sites_total: 80, checked_sites: 20,
  stale_checked_sites: 60, never_checked_sites: 20, anomaly_sites: 5,
  stale_anomaly_sites: 55, max_age_hours: 48, counted_at: "2026-12-01T13:00:00+00:00"}}});
assert.equal(text("metric-corpus-total"), "150");
assert.equal(text("metric-wordpress"), "100");
assert.equal(text("metric-checked-total"), "80");
assert.equal(text("metric-stale-checked"), "60");
assert.equal(text("metric-never-checked"), "20");
assert.equal(text("metric-findings-total"), "60");
assert.equal(text("metric-inventory-recent-findings"), "5");
assert.equal(elements.get("metric-coverage-track").firstElementChild.style.width, "80%");
assert.equal(text("metric-historical-total"), "55");
assert.match(text("historical-incident-note"), /Inventaire du .*hors fenêtre de 48 h/);
assert.match(text("historical-incident-note"), /Ni persistance ni résolution confirmées/);
assert.equal(text("metric-recent-total"), "15");  // No mixing of independent counts.
render("renderCounts", {...packet, max_age_hours: 24});
assert.match(text("metric-recent-label"), /24 h/);
assert.match(badge.title, /24 h/);
render("renderCounts", {...packet, counts: {priority: 1, review: 0, minor_404: 9}});
assert.equal(text("metric-recent-total"), "—");
assert.match(text("metric-recent-date"), /Total récent non renseigné/);
render("renderCounts", {...packet, available: false});
assert.equal(text("metric-recent-total"), "—");
assert.equal(text("metric-priority"), "—");
assert.equal(badge.hidden, true);
render("renderMonitor", {state: "complete", progress: {analysis: {wordpress_sites: 100}}});
assert.equal(text("metric-historical-total"), "—");
assert.equal(text("metric-findings-total"), "—");
assert.equal(text("metric-checked-total"), "—");
assert.equal(elements.get("metric-coverage-track").hidden, true);
assert.match(text("historical-incident-note"), /Historique non calculé/);
render("renderMonitor", {state: "complete", progress: {analysis: {stale_anomaly_sites: 5}}});
assert.equal(text("metric-findings-total"), "—");  // Never add a missing component as zero.
assert.equal(text("metric-historical-total"), "5");
render("renderCounts", {...packet, counts: {priority: 0, review: 0, minor_404: 0, maintenance: 0, unknown: 0}});
assert.equal(text("metric-recent-total"), "0");
assert.equal(badge.hidden, false);
render("renderIncidents", {...packet, available: false, total: 0, cases: []});
assert.equal(text("incident-total"), "Total non renseigné");
const lane = tracking => {
  context.tracking = tracking;
  return vm.runInContext("campaignLanes({steps: []}, null, {group: 'finished'}, tracking)", context);
};
const normal = lane({discovery_results: 17, discovery_unique_hosts: 12,
  discovery_repeated_host_results: 3, discovery_unusable_results: 2});
assert.equal(normal.children[0].children[1].textContent, "17 résultats de recherche");
const meta = normal.children[0].children[2].textContent;
assert.match(meta, /12 hôtes distincts/);
assert.match(meta, /3 résultats sur hôte déjà présent/);
assert.match(meta, /2 résultats sans hôte exploitable/);
const unknown = lane({discovery_results: 17});
assert.equal(unknown.children[0].children[1].textContent, "17 résultats de recherche");
assert.equal(unknown.children[0].children.length, 2);
const closed = vm.runInContext("campaignPresentation({state:'complete', tracking:{pages_pending:0}}, {kind:'campaign', state:'limited', path_campaigns:[{state:'limited'}]})", context);
assert.equal(closed.group, "finished");
assert.match(closed.status.textContent, /Visites closes/);
const unfinished = vm.runInContext("campaignPresentation({tracking:{pages_pending:2}}, {kind:'campaign', state:'limited', path_campaigns:[{state:'limited'}]})", context);
assert.equal(unfinished.group, "attention");
const uncounted = vm.runInContext("campaignPresentation({tracking:{}}, {kind:'campaign', state:'limited', path_campaigns:[{state:'limited'}]})", context);
assert.equal(uncounted.group, "attention");
const history = {available: true, total: 8, sampled: true, points: [
  {generated_at: "2026-11-30T10:00:00+00:00", summary: {
    eligible_wordpress_sites: 10, checked_wordpress_sites_total: 8, checked_wordpress_sites: 6, max_age_hours: 48}},
  {generated_at: "2026-12-01T10:00:00+00:00", date_basis: "last_checkpoint_at", summary: {
    eligible_wordpress_sites: 11, checked_wordpress_sites_total: null, checked_wordpress_sites: 4}},
  {generated_at: "2026-12-02T10:00:00+00:00", summary: {
    eligible_wordpress_sites: 15, checked_wordpress_sites_total: 12, checked_wordpress_sites: 3, max_age_hours: 48}},
  {generated_at: "2026-12-03T10:00:00+00:00", summary: {
    eligible_wordpress_sites: 20, checked_wordpress_sites_total: 16, checked_wordpress_sites: 0, max_age_hours: 48}}
]};
render("renderInventoryHistory", history);
assert.equal(elements.get("inventory-history-content").hidden, false);
assert.match(text("inventory-history-status"), /4 instantanés affichés sur 8 conservés/);
const dates = elements.get("inventory-history-rows").children;
assert.equal(dates.length, 4);
assert.match(dates[1].children[0].textContent, /point de reprise/);
assert.equal(dates[1].children[2].textContent, "—");
assert.equal(dates[3].children[3].textContent, "0");
const svg = elements.get("paths-history-chart").children[0].children[1];
const cumulativeCurve = svg.children.find(child => child.attributes.class === "inventory-chart-series inventory-series-total");
assert.equal((cumulativeCurve.attributes.d.match(/M/g) || []).length, 2);
assert.equal((cumulativeCurve.attributes.d.match(/L/g) || []).length, 1); // No segment over the missing value.
const recentCurve = svg.children.find(child => child.attributes.class === "inventory-chart-series inventory-series-recent");
assert.equal((recentCurve.attributes.d.match(/L/g) || []).length, 3);
assert.match(text("paths-history-chart"), /Contrôles récents · dernier point : 0/);
render("renderInventoryHistory", {available: false, points: history.points});
assert.equal(elements.get("inventory-history-content").hidden, true);
assert.match(text("inventory-history-status"), /Historique indisponible/);
assert.equal(elements.get("inventory-history-rows").children.length, 0);
context.historyPacket = history;
vm.runInContext("var historyRequests = 0; request = async path => { if (!path.startsWith('/api/manage/inventory-history?')) throw new Error('Unexpected path'); historyRequests++; return historyPacket; }", context);
(async () => {
  await vm.runInContext("loadInventoryHistory()", context);
  await vm.runInContext("loadInventoryHistory()", context);
  assert.equal(vm.runInContext("historyRequests", context), 1);
  await vm.runInContext("loadInventoryHistory({force: true})", context);
  assert.equal(vm.runInContext("historyRequests", context), 2);
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
        result = subprocess.run(
            [NODE, "-e", script, str(WEB / "console.js"), json.dumps(ids), json.dumps(groups)],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
