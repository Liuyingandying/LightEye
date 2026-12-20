"""Exercise the shipped JS using Node's VM and a minimal event/canvas surface."""
from pathlib import Path
import shutil
import subprocess

import pytest


ASSETS = Path(__file__).resolve().parents[1] / "resources" / "ui" / "assets"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node is required for JS regression tests")


HARNESS = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const noop = () => {};
const near = (a,b) => assert.ok(Math.abs(a-b) < 1e-7, a+" != "+b);
let width = 800, height = 400, pixels, saved;
const context = new Proxy({
  createImageData: (w,h) => ({data:new Uint8ClampedArray(w*h*4)}),
  putImageData: img => { pixels = img.data; },
  createLinearGradient: () => ({addColorStop:noop}),
  measureText: text => ({width: text.length*6})
}, {get:(obj, key) => obj[key] ?? noop});
class Element {
  constructor() {
    this.nodeType = 1;
    this.children = [];
    this.style = {};
    this.dataset = {};
    this.listeners = {};
    this.classList = {add:noop, remove:noop, toggle:noop};
  }
  appendChild(child) { child.parent = this; this.children.push(child); }
  contains(node) { return this === node || this.children.some(c => c.contains(node)); }
  remove() { this.parent.children = this.parent.children.filter(c => c !== this); }
  getContext() { return context; }
  getBoundingClientRect() { return {left:0, top:0, width, height}; }
  setAttribute() {}
  querySelectorAll() { return []; }
  focus() {}
  addEventListener(key, fn) { (this.listeners[key] ??= []).push(fn); }
  fire(key, args={}) {
    assert.ok(this.listeners[key]?.length, "Missing event handler: "+key);
    for (const fn of [...this.listeners[key]])
      fn({target:this, preventDefault:noop, stopPropagation:noop, button:0, ...args});
  }
}
class ResizeObserver {
  constructor(cb) { this.resize = cb; }
  observe(el) { el.observer = this; }
  disconnect() { this.closed = true; }
}
const document = new Element();
document.body = new Element();
document.createElement = () => new Element();
const win = new Element();
const env = vm.createContext(Object.assign(win, {
  window:win, document, ResizeObserver, devicePixelRatio:2, matchMedia:()=>({matches:false}),
  location:{hash:"#/analysis"}, scrollTo:noop, console,
  odaDesktop:{exportAnalysisFile(name, content) { saved = {name,content}; }}
}));
function load(file) {
  vm.runInContext(fs.readFileSync(file, "utf8"), env, {filename:file, timeout:3000});
}
load("charts.js");
const viz = win.ODAViz;
const host = new Element();
const button = (chart, id) => chart.toolbar.children.find(b=>b.dataset.act===id).fire("click");
"""


def run_js(script):
    result = subprocess.run(
        [NODE, "-"], input=HARNESS + script, cwd=ASSETS, encoding="utf-8",
        capture_output=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr


def test_layout_uses_isotropic_scales_after_zoom_pan_box_resize_and_reset():
    run_js(r"""
const layout = {
  surfaces:[{index:0,z:-30}, {index:1,z:0}, {index:2,z:12}],
  lenses:[{front:[[0,0],[2,0.2]], rear:[[0,2],[2,1.8]]}],
  rays:[{field:1,wave:2,points:[[35,-30],[1,0],[0,12]]}]
};
const c = viz.createLayout2D(host, layout);
const isotropic = () => near(c.api().scaleX, c.api().scaleY);
isotropic();
assert.ok(c.view.xMin > -30 && c.view.xMin <= 0 && c.view.xMax >= 12);
const anchor = c.toWorld(234,198);
const start = c.api().scaleX;
c.canvas.fire("wheel", {clientX:234,clientY:198,deltaY:-160});
assert.ok(c.api().scaleX > start);
near(anchor.x, c.toWorld(234,198).x);
near(anchor.y, c.toWorld(234,198).y);
isotropic();
function drag(shiftKey) {
  c.canvas.fire("pointerdown", {clientX:200,clientY:100,shiftKey});
  c.canvas.fire("pointermove", {clientX:400,clientY:225});
  c.canvas.fire("pointerup");
}
const old = c.api();
drag(false);
near(c.view.xMin, old.view.xMin - 200/old.scaleX);
near(c.view.yMin, old.view.yMin + 125/old.scaleY);
const boxCenter = c.toWorld(300,162.5);
drag(true);
assert.ok(c.api().scaleX > old.scaleX);
near((c.view.xMin+c.view.xMax)/2,boxCenter.x);
near((c.view.yMin+c.view.yMax)/2,boxCenter.y);
isotropic();
width = 480; height = 650;
c.stage.observer.resize();
assert.equal(c.canvas.width, width*2);
isotropic();
c.canvas.fire("dblclick");
isotropic();
assert.ok(c.view.xMin <= 0 && c.view.xMax >= 12 && c.view.yMin <= -2 && c.view.yMax >= 2);
button(c,"csv");
assert.match(saved.content, /1,1,2,0,-30,35/);
""")


def test_null_samples_not_zeroed_and_preview_events_and_cleanup_are_scoped():
    run_js(r"""
const series = [{name:"T",x:[-1,0,1,2,3,4],y:[null,9,10,null,12,NaN]}];
const c = viz.createChart(host,{series,boundsPad:0});
assert.deepEqual({...c.view}, {xMin:0,xMax:3,yMin:9,yMax:12});
button(c,"csv");
assert.equal(saved.content,'series,x,y\n"T",0,9\n"T",1,10\n"T",3,12');
const another = new Element();
const preview = viz.createChart(another,{series,preview:true});
assert.equal(preview.canvas.listeners.wheel, undefined);
assert.equal(preview.canvas.listeners.pointerdown, undefined);
viz.destroyWithin(host);
assert.equal(host.children.length,0);
assert.ok(c.stage.observer.closed);
assert.ok(!preview.stage.observer.closed && another.contains(preview.root));
viz.destroyAll();
assert.ok(preview.stage.observer.closed);
""")


def test_wavefront_preserves_zero_origin_and_invalid_samples():
    run_js(r"""
const c = viz.createWavefront2D(host,{
  MinX:0, MinY:0, Dx:0.1, Dy:0.25, values:[[null,0],[0.123,-0.0625]],valid_count:3
});
assert.equal(pixels.filter((_,i)=>i%4===3 && pixels[i]===0).length,1);
const api=c.api();
c.canvas.fire("pointermove",{clientX:api.px(0.1),clientY:api.py(0)});
assert.match(c.hoverResult.html,/0\.123000/);
c.canvas.fire("pointermove",{clientX:api.px(0),clientY:api.py(0)});
assert.equal(c.hoverResult.markers.length,0);
button(c,"csv");
assert.equal(saved.name,"wavefront_grid.csv");
assert.deepEqual(saved.content.split("\n").slice(1), [
 "0,0,0.000000,0.000000,", "0,1,0.000000,0.250000,0",
 "1,0,0.100000,0.000000,0.123", "1,1,0.100000,0.250000,-0.0625"]);
""")


def test_app_boots_and_rebinds_analysis_to_selected_version():
    run_js(r"""
const nodes = {};
for (const id of ["view","command-trigger","top-help","analysis-body","version-select","detail-chart"])
  nodes["#"+id] = new Element();
document.querySelector = sel => nodes[sel] ?? null;
const nav = new Element();
nav.dataset.analysisTab = "mtf";
document.querySelectorAll = sel => sel === ".analysis-nav [data-analysis-tab]" ? [nav] : [];
const version = (id, type, y, max, T) => ({
  version_id:id, metrics:{}, system:{fields:[{y,type}]},
  mtf:{fields:[{freq:[0,50,max],T:[1,T,0],S:[1,0.5,0]}],
       at50:[{T},{T:null}],max_freq_lpmm:max}
});
win.ODA_PAYLOAD = {project:{id:"demo"},data:{
  optimized:version("new","ObjectHeight",21.006,570,0.817),
  baseline:version("seed","Angle",9.25,120,0.531)
}};
let requested;
win.odaDesktop.ensureAnalysisBackfill = id => {requested = id;};
// Running the whole IIFE catches missing runtime definitions missed by node --check.
load("app.js");
assert.equal(nodes["#command-trigger"].listeners.click.length,1);
assert.equal(nodes["#top-help"].listeners.click.length,1);
assert.match(nodes["#view"].innerHTML,/0\.817/);
assert.doesNotMatch(nodes["#view"].innerHTML,/NaN|Infinity/);
nav.fire("click");
nav.fire("click");
assert.equal(nodes["#analysis-body"].listeners.click.length,1);
const current = () => nodes["#detail-chart"].children.slice(-1)[0].children[1].children[0].__odaVizInst;
const c = current();
assert.deepEqual({...c.view},{xMin:0,xMax:570,yMin:0,yMax:1});
c.setRange(0,50,0,1);
near(c.view.xMax,50);
button(c,"reset");
near(c.view.xMax,570);
button(c,"csv");
assert.equal(saved.name,"mtf.csv");
assert.match(saved.content,/21\.01 mm/);
assert.match(saved.content,/,570,0,0/);
const select = nodes["#version-select"];
select.value = "baseline";
select.fire("change");
assert.equal(requested,"seed");
assert.match(nodes["#view"].innerHTML,/0\.531/);
near(current().view.xMax,120);
button(current(),"csv");
assert.match(saved.content,/9\.25°/);
assert.doesNotMatch(saved.content,/21\.01 mm|570/);
""")


def test_theme_applies_before_dom_ready_and_redraws_live_charts_without_reset():
    run_js(r"""
document.documentElement = new Element();
document.head = new Element();
document.getElementById = id => document.head.children.find(e => e.id === id);
document.readyState = "loading";
win.ODA_CONTEXT = {theme:"dark"};
const chart = viz.createLayout2D(host, {
  surfaces:[{index:0,z:-30},{index:1,z:0},{index:2,z:12}], lenses:[], rays:[]
});
chart.canvas.fire("wheel", {clientX:240,clientY:190,deltaY:-150});
const before = JSON.stringify(chart.view);
const changes = [];
const draw = chart.render.bind(chart);
chart.render = () => {
  changes.push(document.getElementById("oda-theme") ? "dark" : "light");
  draw();
};
load("desktop.js");
assert.deepEqual(changes,["dark"]);
win.odaSetTheme("dark");
assert.deepEqual(changes,["dark"]);
win.odaSetTheme("light");
assert.deepEqual(changes,["dark","light"]);
assert.equal(JSON.stringify(chart.view), before);
chart.destroy();
win.odaSetTheme("dark");
assert.deepEqual(changes,["dark","light"]);
""")
