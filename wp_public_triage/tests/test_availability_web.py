"""Client contract for the availability page, with synthetic fixtures only."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

WEB = Path(__file__).resolve().parents[1] / "web"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node.js unavailable")
class AvailabilityWebTests(unittest.TestCase):
    def test_default_filter_pagination_and_unavailable_state(self):
        html = (WEB / "availability.html").read_text()
        ids = re.findall(r'\bid="([^"]+)"', html)
        script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
class Element {
  constructor(tag) {this.tag=tag;this.children=[];this.events={};}
  get textContent() {return this.children.map(item=>typeof item==="string"?item:item.textContent).join("");}
  set textContent(value) {this.children=[String(value)];}
  replaceChildren(...items) {this.children=items;}
  append(...items) {this.children.push(...items);}
  setAttribute() {}
  addEventListener(type,fn) {this.events[type]=fn;}
}
const ids=JSON.parse(process.argv[2]), elements=new Map(ids.map(id=>[id,new Element("fixture")]));
const document={getElementById(id){assert.ok(elements.has(id),"Unknown id: "+id);return elements.get(id);},
  createElement(tag){return new Element(tag);}};
const requests=[];
const context=vm.createContext({document,URLSearchParams,AbortController,setTimeout,clearTimeout,
  fetch: async (path)=>{requests.push(path);return {ok:true,json:async()=>context.response};}});
const source=fs.readFileSync(process.argv[1],"utf8");
vm.runInContext(source.replace(/\binitAvailability\(\);\s*$/,""),context);
const text=id=>elements.get(id).textContent;
context.response={available:true,total:26,offset:0,next_offset:25,counts:{server:25,temporary:1,missing:3},
  generated_at:"2026-12-02T12:00:00Z",sites:[{site:"<img src=x> example",
    category:"server",freshness:"historical",observed_at:"2026-11-29T12:00:00Z",
    wordpress_observed_at:"2026-11-28T12:00:00Z",unsafe_diagnostic:"DO_NOT_RENDER"}]};
(async()=>{
  await vm.runInContext("loadAvailability()",context);
  const url=new URL(requests[0],"http://localhost");
  assert.equal(url.pathname,"/api/manage/availability");
  assert.equal(url.searchParams.get("category"),"server");
  assert.equal(url.searchParams.get("period"),"all");
  assert.equal(text("count-missing"),"3");
  assert.equal(text("availability-total"),"26 sites");
  assert.match(text("availability-results"), /<img src=x> example/);
  assert.match(text("availability-results"), /Ancien · à confirmer/);
  assert.doesNotMatch(text("availability-results"),/DO_NOT_RENDER/);
  assert.equal(elements.get("availability-next").disabled,false);
  context.response={available:true,total:0,offset:0,next_offset:null,counts:{missing:0,server:0,temporary:0},sites:[]};
  vm.runInContext("state.filters = {category:'missing',period:'recent',search:'example & test',offset:0,limit:25}",context);
  await vm.runInContext("loadAvailability()",context);
  const filtered=new URL(requests[1],"http://localhost");
  assert.equal(filtered.searchParams.get("category"),"missing");
  assert.equal(filtered.searchParams.get("period"),"recent");
  assert.equal(filtered.searchParams.get("search"),"example & test");
  assert.equal(text("availability-total"),"0 sites");
  assert.match(text("availability-status"), /Aucun site/);
  context.response={available:false,total:0,sites:[]};
  await vm.runInContext("loadAvailability()",context);
  assert.equal(text("availability-total"),"—");
  assert.equal(text("count-server"),"—");
  assert.equal(elements.get("availability-error").hidden,false);
  assert.equal(elements.get("availability-next").disabled,true);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
        result = subprocess.run([NODE, "-e", script, str(WEB / "availability.js"), json.dumps(ids)],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
