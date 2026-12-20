"""Offline checks for desktop scientific chart downloads."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from app import chart_exports
from app.bridge import DesktopBridge


@pytest.fixture
def export(tmp_path, monkeypatch):
    monkeypatch.setattr(chart_exports.config, "EXPORT_DIR", tmp_path / "Exports")
    bridge = DesktopBridge()
    assert bridge.metaObject().indexOfSlot("exportAnalysisFile(QString,QString)") >= 0
    return lambda name, data: json.loads(bridge.exportAnalysisFile(name, data))


def test_export_csv_and_summary(export, tmp_path):
    result = export("MTF 曲线.csv", "视场,T,S\n0,0.75,0.9")
    assert result["ok"]
    folder = tmp_path / "Exports"
    target = folder / "MTF 曲线.csv"
    assert Path(result["path"]) == target
    second = export("MTF 曲线.csv", "\ufeff第二份")
    assert Path(second["path"]) == folder / "MTF 曲线 (1).csv"
    assert target.read_bytes() == "视场,T,S\n0,0.75,0.9".encode("utf-8-sig")
    assert Path(second["path"]).read_bytes() == "第二份".encode("utf-8-sig")
    md = export("成像分析.md", "# 分析摘要\n")
    assert Path(md["path"]).read_bytes() == "# 分析摘要\n".encode("utf-8")


def test_export_png_data_url(export):
    png = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAACXBIWXMAAA9hAAAPYQGoP6dp"
           "AAAADElEQVQImWNgYGAAAAAEAAGjChXjAAAAAElFTkSuQmCC")
    result = export("wavefront.png", "data:image/png;base64," + png)
    assert result["ok"]
    assert Path(result["path"]).read_bytes() == base64.b64decode(png)


@pytest.mark.parametrize("filename,data", [
    ("../test.csv", "x"), (r"..\test.md", "x"), (r"C:\test.csv", "x"),
    ("name:stream.csv", "x"), ("NUL.csv", "x"), ("a.exe", "x"), ("a.csv", ""),
    ("x.png", "x"), ("x.png", "data:image/png;base64,not-base64"),
    ("x.png", "data:image/png;base64,dGV4dA=="),
])
def test_rejected_export_writes_nothing(export, tmp_path, filename, data):
    result = export(filename, data)
    assert not result["ok"] and result["error"]
    assert not list(tmp_path.iterdir())


def test_export_unavailable_folder(export):
    chart_exports.config.EXPORT_DIR.write_bytes(b"occupied")
    result = export("wavefront.csv", "ix,iy")
    assert not result["ok"] and "导出目录" in result["error"]
    assert chart_exports.config.EXPORT_DIR.read_bytes() == b"occupied"
