"""Local, synthetic checks of the monitor's cumulative/fresh count display."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


WEB = Path(__file__).resolve().parents[1] / "web"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node.js unavailable")
class MonitorMetricsWebTests(unittest.TestCase):
    def test_cumulative_recent_and_legacy_inventories_have_distinct_labels(self):
        ids = re.findall(r'\bid="([^"]+)"', (WEB / "monitor.html").read_text(encoding="utf-8"))
        script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
class Element {
  constructor() { this.children = []; this.style = {}; this.attributes = {}; }
  get textContent() { return this.children.map(child => typeof child === "string" ? child : child.textContent).join(""); }
  set textContent(value) { this.children = [String(value)]; }
  get firstElementChild() { return this.child; }
  replaceChildren(...children) { this.children = children; }
  append(...children) { this.children.push(...children); }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener() {}
}
const ids = JSON.parse(process.argv[2]);
const elements = new Map(ids.map(id => [id, new Element()]));
for (const id of ids.filter(id => id.endsWith("-progress"))) elements.get(id).child = new Element();
const document = {
  hidden: true,  // Don't run automatic network refresh.
  getElementById(id) {
    assert.ok(elements.has(id), "Missing HTML element: " + id);
    return elements.get(id);
  },
  createElement() { return new Element(); },
  createTextNode(value) { return String(value); },
  addEventListener() {}
};
const context = vm.createContext({document, window: {addEventListener() {}},
  fetch() { throw new Error("Network access prohibited in this test"); }});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
function render(analysis) {
  context.input = {progress: {analysis}};
  vm.runInContext("renderMetrics(input)", context);
}
const text = id => elements.get(id).textContent;
const label = id => text(id).replace(/\s/g, " ");
const first = {wordpress_sites: 100, checked_sites_total: 80, checked_sites: 20,
  stale_checked_sites: 60, never_checked_sites: 20, anomaly_sites: 5,
  stale_anomaly_sites: 15, max_age_hours: 48};
render(first);
assert.equal(text("checked-value"), "80 / 100");
assert.match(label("checked-note"), /20 contrôlés récemment \(48 h\)/);
assert.match(text("checked-history-note"), /60 avec contrôle ancien/);
assert.match(text("checked-history-note"), /20 jamais contrôlés/);
assert.equal(elements.get("checked-progress").child.style.width, "80%");
assert.equal(text("anomaly-value"), "5");
assert.match(label("anomaly-label"), /48 h/);
assert.match(text("anomaly-history-note"), /15 sites avec constat ancien sans constat récent/);
render({...first, checked_sites: 10, stale_checked_sites: 70,
  anomaly_sites: 2, stale_anomaly_sites: 18});
assert.equal(text("checked-value"), "80 / 100");
assert.match(text("checked-note"), /10 contrôlés récemment/);
assert.match(text("checked-history-note"), /70 avec contrôle ancien/);
assert.equal(text("anomaly-value"), "2");
assert.match(text("anomaly-history-note"), /18 sites avec constat ancien/);
render({wordpress_sites: 100, checked_sites: 50, anomaly_sites: 3});
assert.equal(text("checked-value"), "— / 100");
assert.equal(elements.get("checked-progress").hidden, true);
assert.match(text("checked-note"), /50 contrôlés récemment/);
assert.match(text("checked-history-note"), /Cumul non calculé/);
assert.match(text("anomaly-history-note"), /Historique des constats non calculé/);
assert.doesNotMatch(text("anomaly-label"), /48 h/);
render({wordpress_sites: 100, checked_sites_total: 0, checked_sites: 0,
  stale_checked_sites: 0, never_checked_sites: 100, anomaly_sites: 0,
  stale_anomaly_sites: 0, max_age_hours: 48});
assert.equal(text("checked-value"), "0 / 100");
assert.match(text("checked-note"), /0 contrôlés récemment/);
assert.match(text("checked-history-note"), /100 jamais contrôlés/);
assert.equal(text("anomaly-value"), "0");
assert.match(text("anomaly-history-note"), /0 sites avec constat ancien/);
"""
        result = subprocess.run(
            [NODE, "-e", script, str(WEB / "monitor.js"), json.dumps(ids)],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
