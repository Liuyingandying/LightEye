"""Save workbench analysis exports in the dedicated ODA export directory."""
from __future__ import annotations

import base64
import ntpath
import re
from pathlib import Path, PureWindowsPath

from PySide6.QtGui import QImage
from . import config


def _contents(ext: str, data: str) -> bytes:
    if not data:
        raise ValueError("没有可导出的数据")
    if ext == ".csv":
        return data.removeprefix("\ufeff").encode("utf-8-sig")
    if ext == ".md":
        return data.encode("utf-8")
    if ext != ".png":
        raise ValueError("仅支持 PNG、CSV 和 Markdown 文件")
    prefix = "data:image/png;base64,"
    if not data.startswith(prefix):
        raise ValueError("缺少 PNG 图像数据")
    try:
        image = base64.b64decode(data[len(prefix):], validate=True)
    except ValueError as exc:
        raise ValueError("PNG 编码无效") from exc
    if not image.startswith(b"\x89PNG\r\n\x1a\n") or QImage.fromData(image, "PNG").isNull():
        raise ValueError("PNG 图像无效")
    return image


def export_analysis_file(filename: str, data: str) -> Path:
    """Accept a leaf name only and create a fresh file, even on concurrent exports."""
    name = PureWindowsPath(filename)
    if (not filename or name.name != filename or filename.startswith(".")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)
            or (ntpath.isreserved(filename) if hasattr(ntpath, "isreserved") else name.is_reserved())):
        raise ValueError("导出文件名无效")
    content = _contents(name.suffix.lower(), data)
    folder = config.EXPORT_DIR
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OSError(f"无法创建导出目录 {folder}") from exc
    if folder.resolve() != folder:
        raise OSError("导出目录不能是重定向链接")
    for i in range(10000):
        target = folder / (filename if not i else f"{name.stem} ({i}){name.suffix}")
        try:
            stream = target.open("xb")
        except FileExistsError:
            continue
        try:
            with stream:
                stream.write(content)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return target
    raise OSError("同名文件过多，请整理导出目录")
