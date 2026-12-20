"""Offline payload checks for the interactive analysis workbench."""
from __future__ import annotations

import json

import pytest

from app.project_data import ProjectDataAdapter, _field_axis, _version_index, _version_payload


@pytest.fixture
def version(tmp_path):
    folder = tmp_path / "analyses" / "20261217_214928_test"
    folder.mkdir(parents=True)
    system = {
        "fields": [{"index": 1, "type": "ObjectHeight", "y": 0.0}],
        "wavelengths": [{"index": 1, "nm": 486.1327},
                        {"index": 2, "nm": 546.074, "primary": True}],
    }
    surfaces = [{"index": 0, "thickness": float("inf")},
                {"index": 1, "material": "BK7", "semi_diameter": 1},
                {"index": 2, "is_stop": True, "semi_diameter": 1},
                {"index": 3, "semi_diameter": 0}]
    (folder / "metrics.json").write_text('{"sha256":"abc"}', encoding="utf-8")
    (folder / "osd.json").write_text(json.dumps({"system": system, "surfaces": surfaces}),
                                     encoding="utf-8")
    return folder


def load(version, analyses, layout=None):
    (version / "analyses.json").write_text(json.dumps(analyses), encoding="utf-8")
    if layout is not None:
        (version / "layout3d.json").write_text(json.dumps(layout), encoding="utf-8")
    payload = _version_payload(version)
    assert payload is not None
    json.dumps(payload, allow_nan=False)
    return payload


def test_mtf_keeps_full_frequency_grid_and_does_not_extrapolate(version):
    measured = [0, 20, 80, 120, 570]
    data = {"mtf": {"fields": [
        {"description": "axis", "freq_lpmm": measured, "T": [1, .9, .7, .3, 0],
         "S": [1, .9, .8, .5, 0]},
        {"description": "short", "freq_lpmm": [0, 30], "T": [1, .7]},
        {"description": "gap", "freq_lpmm": [0, 25, 60], "T": [1, None, .3]},
    ]}}
    payload = load(version, data)
    mtf = payload["mtf"]
    assert mtf["x_range_lpmm"] == [0, 570]
    assert mtf["fields"][0]["freq"] == measured
    assert mtf["max_freq_lpmm"] == 570
    assert mtf["at50"][0]["T"] == .8 and mtf["at50"][0]["S"] == .85
    assert all(q["T"] is None for q in mtf["at50"][1:])
    assert _version_index(version)["mtf50_worst_T"] == .8
    assert payload["created_at"] == "2026-12-17T21:49:28"
    assert payload["surfaces"][0]["thickness"] is None


@pytest.mark.parametrize("kind,label,unit", [
    ("Angle", "视场角", "°"), ("ObjectHeight", "物高", "mm"),
    ("ParaxialImageHeight", "近轴像高", "mm"), ("RealImageHeight", "实际像高", "mm"),
    ("unknown", "视场", "")])
def test_axis_uses_actual_field_definition(kind, label, unit):
    assert _field_axis({"fields": [{"type": kind}]}) == {"label": label, "unit": unit}


def test_fcd_primary_selection_by_physical_wavelength(version):
    doc = {"fcd": {"series": [
        {"description": "486.13 nm", "height_mm": [0, 35], "distortion_pct": [0, 2]},
        {"description": "0.546074 µm", "height_mm": [0, 35], "distortion_pct": [0, 3]},
    ]}}
    fcd = load(version, doc)["fcd"]
    assert [s["wavelength_nm"] for s in fcd["series"]] == [486.13, 546.07]
    assert fcd["wavelength_nm"] == 546.07 and fcd["is_primary"]
    assert fcd["distortion_pct"] == [0, 3]


@pytest.mark.parametrize("available", [True, False])
def test_wavefront_and_illumination_require_real_values(version, available):
    grid = [[None, 0.0 if available else None], [None, None]]
    ri = [1, .905] if available else [1]
    doc = {"wavefront": {"grids": [{"values": grid, "data_available": not available}]},
           "relative_illumination": {"series": [{"height_mm": [0, 35],
                                                  "relative_illumination": ri}]}}
    payload = load(version, doc)
    assert payload["wavefront"]["grids"][0]["values"] == grid
    assert payload["wavefront"]["grid_values_available"] is available
    assert payload["relative_illumination"]["available"] is available
    if available:
        assert payload["relative_illumination"]["series"][0]["relative_illumination"] == ri
    flags = ProjectDataAdapter(None)._availability([version])
    assert flags["wavefront"] is flags["relative_illumination"] is available


def test_legacy_missing_data_is_not_synthesized(version):
    payload = load(version, {"wavefront": {"grids": [{"Nx": 64, "Ny": 64}]}})
    assert not payload["wavefront"]["grid_values_available"]
    assert not payload["relative_illumination"]["available"]
    assert not payload["spot_meta"]["points_available"]
    assert payload["view3d"] == {} and not payload["rays"]
    assert not ProjectDataAdapter(None)._availability([version])["layout3d"]


def test_layout_uses_primary_wave_and_preserves_lateral_color(version):
    def plane(z):
        return {"center": [0, 0, z], "rings": [[[0, 0, z]],
                [[1, 0, z], [0, 1, z], [-1, 0, z], [0, -1, z]]]}

    def group(wave, height):
        return {"field": 1, "wave": wave, "pupil_rays": [
            {"valid": True, "points": [[0, 0, 1], [0, height, 3]]}]}

    layout = {"surfaces": [plane(z) for z in range(4)],
              "solids": [{"first_surface": 1, "last_surface": 2,
                          "front": plane(1), "rear": plane(2), "material": "BK7"}],
              "rays": [group(0, .1), group(1, .2), group(2, .1)]}
    payload = load(version, {}, layout)
    scene = payload["view3d"]
    assert [g["wave"] for g in scene["rays"]] == [1, 2]
    assert scene["stop_surface"]["index"] == 2
    assert scene["image_surface"]["semi_diameter"] == pytest.approx(.224)
    assert scene["image_surface"]["estimated_aperture"]
    assert scene["solids"][0]["rear"]["rings"][1][0] == [1, 0, 2]
    assert payload["rays"] == [{"field": 1, "wave": 2, "points": [[0, 1], [.1, 3]]}]
    assert not payload["spot_meta"]["points_available"]
    assert payload["spot_meta"]["point_sampling"]["pattern"] == "layout_rays"
    assert [p["y_um"] for p in payload["spot_points"]] == [50, -50]


@pytest.mark.parametrize("index_base", [1, None])
def test_rejects_stale_batch_sampling(version, index_base):
    spot = {"point_sampling": {"engine": "ZOS-API batch ray trace",
                               "wave_index_base": index_base},
            "fields": [{"field": 1, "per_wavelength": [{"wave": 2, "points": [[1, -2]]}]}]}
    payload = load(version, {"spot": spot})
    if index_base == 1:
        assert payload["spot_points"] == [{"field": 1, "wave": 2, "x_um": 1, "y_um": -2}]
    else:
        assert not payload["spot_points"]
        assert payload["spot_meta"]["points_error"]


def test_webgl_controls_and_disposal_without_graphics_driver():
    """Run the viewer against a tiny DOM and record its GL commands."""
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("Offline viewer check requires Node")
    probe = r"""
const assert = require("node:assert/strict");
let buffers = 0, freed = 0, mvp = null, draws = [], stacks = [];
const gl = new Proxy({
  COMPILE_STATUS: 1, LINK_STATUS: 2, LINES: 3, TRIANGLES: 4,
  getShaderParameter: () => true, getProgramParameter: () => true,
  createBuffer: () => ++buffers, deleteBuffer: () => freed++,
  uniformMatrix4fv: (_, __, m) => {mvp = [...m];},
  bufferData: (_, d) => stacks.push([...d]),
  drawArrays: (mode, _, n) => draws.push([mode, n])
}, {get: (o,k) => o[k] ?? (() => null)});
class Element {
  constructor() {
    this.style = {}; this.dataset = {}; this.events = {};
    this.classList = {toggle(){},add(){},remove(){}};
    this.clientWidth = 900; this.clientHeight = 400;
  }
  setAttribute() {}
  appendChild() {}
  append() {}
  remove() {this.removed=true;}
  addEventListener(name,fn) {this.events[name]=fn;}
  getBoundingClientRect() {return {left:0,top:0,width:900,height:400};}
  getContext() {return gl;}
  querySelector() {return new Element();}
}
const els = [];
global.document = {createElement: () => {const el = new Element();els.push(el);return el;}};
global.ODAViz = {register(){},showTip(){},hideTip(){}};
global.window = {ODAViz};
require("./resources/ui/assets/three_viewer.js");
const surf = (index,z) => ({index,center:[0,0,z],semi_diameter:1,
  rings:[[[0,0,z]],[[1,0,z],[0,1,z],[-1,0,z],[0,-1,z]]]});
const first=surf(1,0),last=surf(2,1),image=surf(3,2);
const ray={valid:true,points:[[0,0,0],[0,.2,1]]};
const data={system:{wavelengths:[{nm:486},{nm:546.074,primary:true}]},
  view3d:{solids:[{front:first,rear:last}],image_surface:image,
  surfaces:[surf(0,-100),first,last,image],rays:[
    {field:1,wave:1,rays:[ray,ray]},{field:1,wave:2,rays:[ray]}]}};
const viewer=ODAViz.createThreeViewer(new Element(), data);
const get = cls => els.find(el => el.className===cls);
const events=get("v3d-canvas").events;
const bar=get("v3d-toolbar"),info=get("v3d-info");
assert.match(bar.innerHTML,/546\.07 nm/);
assert.ok(mvp.every(Number.isFinite));
assert.ok(!els.some(el=>el.dataset.surf==="0"));
assert.deepEqual(draws.slice(-2),[[gl.LINES,2],[gl.LINES,2]]);
const imageMesh = stacks.find(arr=>arr.length===48*9 && arr[0]===2);
assert.ok(imageMesh && imageMesh.every((n,i)=>i%3!==0||n===2));
const event=(x,y)=>({clientX:x,clientY:y,button:0,preventDefault(){}});
events.pointerdown(event(450,200));events.pointerup(event(450,200));
assert.equal(info.hidden,false);
assert.match(info.innerHTML,/S2/);
const home=mvp;
const orbit=xs=>{ events.pointerdown(event(450,200));
  xs.forEach(x=>events.pointermove(event(x,200))); events.pointerup(event(480,200)); };
orbit([460,470,480]);const rotated=mvp;
assert.notDeepEqual(rotated,home);viewer.reset();assert.deepEqual(home,mvp);
orbit([480]);assert.deepEqual(rotated,mvp);
events.wheel({...event(450,200),deltaY:-100});assert.notDeepEqual(rotated,mvp);
viewer.reset();
bar.events.change({target:{closest:q=>q==="[data-wave-mode]"?{value:"all"}:null}});
assert.deepEqual(draws.slice(-2),[[gl.LINES,6],[gl.LINES,2]]);
for(const view of ["iso","axial","top","side"]) {
  bar.events.click({target:{closest:()=>({dataset:{view}})}});
  assert.ok(mvp.every(Number.isFinite));
}
const bufferCount=buffers;
for(let i=0;i<20;i++)events.pointermove(event(450+i,200));
assert.equal(buffers,bufferCount);
viewer.destroy();viewer.destroy();
assert.ok(viewer.root.removed);assert.equal(freed,buffers);
"""
    subprocess.run([node, "-e", probe], cwd=Path(__file__).resolve().parents[1],
                   check=True, timeout=20)
