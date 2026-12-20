# -*- coding: utf-8 -*-
"""Optical Design Copilot -- core library.

Public entry points::

    from core import pipeline
    result = pipeline.ingest(zmx_path, project_dir)

    from core import zos_session
    with zos_session.ModelWorkspace(zmx) as ws:
        ...
"""
__version__ = "0.1.0"
