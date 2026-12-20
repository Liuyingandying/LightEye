"""Replay delayed desktop bridge initialization with an isolated JavaScript runtime."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_late_bridge_restores_active_task_and_ignores_old_project():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    app = Path(__file__).resolve().parents[1] / "resources/ui/assets/app.js"
    script = r"""
const fs = require("node:fs"), assert = require("node:assert/strict");
const ready = {}, pending = [], applied = [];
global.window = {
  ODA_PAYLOAD: {project:{id:"P1"}, lite:true},
  matchMedia: () => ({matches:false}),
  addEventListener: (key, handler) => { ready[key] = handler; },
};
global.document = {querySelector:()=>null,querySelectorAll:()=>[]};
const code = fs.readFileSync(process.argv[1], "utf8");
// Run the production ready listener + sync logic without mounting a DOM.
eval(code.replace(/\n  init\(\);\s*\}\)\(\);\s*$/, `
  state.chat.providerState = {};
  applyChatState = row => applied.push(row.task_id);
  chatSetInputDraft = () => {};
  window.switchProject = id => { P.project.id = id; chatSyncActiveState(id); };
  chatSyncActiveState(currentProjectId());
})();`));
assert.equal(pending.length,0);
window.odaDesktop = {getActiveHarnessState: cb => pending.push(cb)};
ready["oda-desktop-ready"]();
assert.equal(pending.length,1);
const response = id => JSON.stringify({ok:true,state:{project_id:id,task_id:"task-"+id,status:"SUCCEEDED"}});
pending.shift()(response("P1"));
assert.deepEqual(applied,["task-P1"]);
window.switchProject("P2");
window.switchProject("P3");
pending[1](response("P3"));
pending[0](response("P2"));
assert.deepEqual(applied,["task-P1","task-P3"]);
"""
    subprocess.run([node, "-e", script, str(app)], check=True, timeout=15)
