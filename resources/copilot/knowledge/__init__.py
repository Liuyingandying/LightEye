# -*- coding: utf-8 -*-
"""Optical Design Copilot — knowledge layer.

Public API (the four functions the rest of the system calls)::

    from knowledge import review, diagnose, next_round_prompt, parse_requirements

    rv  = review.review(osd, analyses, metrics)
    dg  = diagnose.diagnose(osd, analyses, metrics)
    pr  = promptgen.next_round_prompt(osd, analyses, metrics, rv, dg)
    spec = requirements.parse_requirements("100×/NA0.9 干式显微物镜，WD 1.2 mm ...")

Everything here is **rule-based and evidence-linked**: every finding carries
(a) a measured number taken from the data and (b) a knowledge source whose
``kind`` distinguishes a standard / textbook / engineering inference.

The module never talks to Zemax.  It consumes the four JSON artefacts written
by ``core.pipeline.ingest`` (osd / analyses / metrics / layout3d).
"""
from __future__ import annotations

__version__ = "1.0.0"

# Submodules are imported lazily (PEP 562) so that ``knowledge.measure`` can be
# imported on its own without dragging in the whole engine, and so that the
# package never forms an import cycle with ``knowledge.kb``.
_SUBMODULES = ("review", "diagnose", "promptgen", "requirements", "measure", "checks")


def __getattr__(name):
    if name in _SUBMODULES:
        import importlib
        return importlib.import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(list(globals()) + list(_SUBMODULES))


__all__ = list(_SUBMODULES) + ["__version__"]
