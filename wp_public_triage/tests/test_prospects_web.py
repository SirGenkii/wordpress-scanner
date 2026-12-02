"""Synthetic local tests of the independent commercial catalogue view."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


WEB = Path(__file__).resolve().parents[1] / "web"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node.js unavailable")
class ProspectsWebTests(unittest.TestCase):
    def test_server_filters_commercial_projection_and_unavailable_state(self):
        html = (WEB / "prospects.html").read_text(encoding="utf-8")
        ids = re.findall(r'\bid="([^"]+)"', html)
        script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; }
  get textContent() { return this.children.map(child => typeof child === "string" ? child : child.textContent).join(""); }
  set textContent(value) { this.children = [String(value)]; }
  replaceChildren(...children) { this.children = children; }
  append(...children) { this.children.push(...children); }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener() {}
}
const ids = JSON.parse(process.argv[2]);
const elements = new Map(ids.map(id => [id, new Element("fixture")]));
const document = {
  getElementById(id) {
    assert.ok(elements.has(id), "Missing HTML element: " + id);
    return elements.get(id);
  },
  createElement(tag) { return new Element(tag); }
};
const requests = [];
const context = vm.createContext({document, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
  fetch: async path => {
    requests.push(path);
    return {ok: true, json: async () => context.response};
  }});
const source = fs.readFileSync(process.argv[1], "utf8");
assert.match(source, /\binitProspects\(\);\s*$/);
vm.runInContext(source.replace(/\binitProspects\(\);\s*$/, ""), context);
const text = id => elements.get(id).textContent;
const date = "2026-12-02T10:00:00+00:00";
context.response = {
  available: true, generated_at: date, total: 80, offset: 25, limit: 25, next_offset: 50,
  prospects: [{
    site_id: 9, site: "https://company.example/", name: "<img src=x> Exemple", name_kind: "claimed",
    channel: "mixed", decision: "not_reviewed", qualification: "candidate", observed_at: date,
    provenance_count: 6, ignored_technical_data: "NOT_A_COMMERCIAL_FIELD",
    provenance: [
      {channel: "agency_references", agency_name: "Agence Exemple", observed_at: date, source_url: "https://agency.example/references", context: "DO_NOT_RENDER"},
      {channel: "business", observed_at: date, source_url: "https://company.example/"},
      {channel: "business", source_url: "javascript:alert('unsafe')"},
      {channel: "business", source_url: "https://extra.example/", context: "NOT_A_DISPLAYED_PROOF"}
    ]
  }]
};
const descendants = item => [item, ...(item.children || []).filter(x => typeof x !== "string").flatMap(descendants)];
vm.runInContext("state.filters = normalizeFilters({channel: 'agency_references', decision: 'not_reviewed', search: 'Ébéniste & Co', order: 'alphabetical', limit: 25, offset: 25})", context);
(async () => {
  await vm.runInContext("loadProspects()", context);
  assert.equal(requests.length, 1);
  const request = new URL(requests[0], "http://localhost");
  assert.equal(request.pathname, "/api/manage/prospects");
  assert.equal(request.searchParams.get("search"), "Ébéniste & Co");
  assert.equal(request.searchParams.get("offset"), "25");
  assert.equal(request.searchParams.get("limit"), "25");
  assert.equal(request.searchParams.get("channel"), "agency_references");
  assert.equal(request.searchParams.get("decision"), "not_reviewed");
  assert.equal(request.searchParams.get("order"), "alphabetical");
  assert.equal(text("prospects-total"), "80 identités");
  assert.match(text("prospects-range"), /26–26 sur 80/);
  assert.equal(elements.get("prospects-next").disabled, false);
  assert.equal(elements.get("prospects-previous").disabled, false);
  const rows = elements.get("prospects-results");
  assert.match(rows.textContent, /<img src=x> Exemple/); // Inert text.
  assert.match(rows.textContent, /Nom revendiqué par une source/);
  assert.match(rows.textContent, /Entreprises et agences/);
  assert.match(rows.textContent, /Non revu/);
  assert.match(rows.textContent, /Candidat · identité à confirmer/);
  assert.match(rows.textContent, /6 preuves conservées/);
  assert.match(rows.textContent, /3 preuves affichées sur 6/);
  assert.doesNotMatch(rows.textContent, /NOT_A_COMMERCIAL_FIELD|DO_NOT_RENDER|NOT_A_DISPLAYED_PROOF/);
  const links = descendants(rows).filter(item => item.tag === "a");
  assert.equal(links.length, 3);
  assert.ok(links.every(link => link.href.startsWith("https://") && link.rel === "noopener noreferrer"));
  assert.ok(!descendants(rows).some(item => item.tag === "img"));
  for (const value of ["javascript:alert(1)", "https://user:secret@company.example/", "http://localhost/",
      "http://127.0.0.1/", "http://[::1]/", "https://host.internal/"]) {
    context.url = value;
    assert.equal(vm.runInContext("safePublicURL(url)", context), null);
  }
  context.response = {available: false, total: 0, prospects: []};
  await vm.runInContext("loadProspects()", context);
  assert.equal(text("prospects-total"), "—");
  assert.match(text("prospects-status"), /indisponible/);
  assert.equal(elements.get("prospects-next").disabled, true);
  assert.equal(elements.get("prospects-previous").disabled, true);
  context.response = {available: true, total: 0, limit: 25, offset: 0, prospects: []};
  await vm.runInContext("loadProspects()", context);
  assert.equal(text("prospects-total"), "0 identités");
  assert.match(text("prospects-status"), /Aucune identité/);
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
        result = subprocess.run(
            [NODE, "-e", script, str(WEB / "prospects.js"), json.dumps(ids)],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
