"""Shared offline test environment. No live provider data is used."""
from __future__ import annotations

import os
from pathlib import Path

_REPO = Path(__file__).resolve().parent
_CATALOG = _REPO / "fixtures" / "zcode-builtin.json"
assert _CATALOG.is_file()
os.environ.setdefault("LIGHTEYE_ZCODE_BUILTIN", str(_CATALOG))
