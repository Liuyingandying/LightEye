# -*- coding: utf-8 -*-
"""Knowledge-base loader and validator.

The KB is authored as YAML in ``knowledge/kb/``.  This module is the single
place that reads it, so every consumer (review / diagnose / promptgen) sees
exactly the same rules and the same ``source.kind`` semantics.

Design rule: a rule whose ``check`` key is not registered in
``knowledge.checks.CHECKS`` is loaded but marked ``implemented: False``.  The
review engine then reports it in ``skipped_rules`` instead of silently
pretending it was evaluated.  Honesty over completeness.
"""
from __future__ import annotations

import os
from functools import lru_cache

import yaml

KB_DIR = os.path.dirname(os.path.abspath(__file__))

#: allowed source kinds, ordered from strongest to weakest evidence
SOURCE_KINDS = ("standard", "handbook", "textbook", "paper", "practice", "inference")

#: source kinds that count as "外部出处" (citable).  ``practice`` is shop-floor
#: convention: citable as a convention but NOT as a standard.
CITABLE_KINDS = ("standard", "handbook", "textbook", "paper")

REQUIRED_RULE_FIELDS = (
    "id", "title", "category", "applies_to", "predicate", "check",
    "threshold", "severity", "rationale", "source",
)

SEVERITIES = ("critical", "major", "minor", "info")
CATEGORIES = ("geometric", "chromatic", "manufacturability", "spec", "convention", "performance")


class KBError(RuntimeError):
    """Raised when the knowledge base is structurally invalid."""


def _load_yaml(name: str) -> dict:
    path = os.path.join(KB_DIR, name)
    if not os.path.exists(path):
        raise KBError(f"knowledge base file missing: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _validate_rule(rule: dict, seen: set) -> dict:
    missing = [f for f in REQUIRED_RULE_FIELDS if f not in rule]
    if missing:
        raise KBError(f"rule {rule.get('id', '<no id>')} missing fields: {missing}")
    if rule["id"] in seen:
        raise KBError(f"duplicate rule id: {rule['id']}")
    seen.add(rule["id"])
    if rule["severity"] not in SEVERITIES:
        raise KBError(f"rule {rule['id']}: bad severity {rule['severity']!r}")
    if rule["category"] not in CATEGORIES:
        raise KBError(f"rule {rule['id']}: bad category {rule['category']!r}")
    src = rule["source"]
    if not isinstance(src, dict) or "kind" not in src:
        raise KBError(f"rule {rule['id']}: source must be a dict with 'kind'")
    if src["kind"] not in SOURCE_KINDS:
        raise KBError(f"rule {rule['id']}: bad source.kind {src['kind']!r}")
    # confidence discipline: inference must never claim high confidence
    conf = src.get("confidence", "medium")
    if src["kind"] == "inference" and conf == "high":
        raise KBError(f"rule {rule['id']}: inference source cannot claim confidence=high")
    if src["kind"] in CITABLE_KINDS and not src.get("ref"):
        raise KBError(f"rule {rule['id']}: citable source needs a 'ref'")
    if src["kind"] == "inference" and not src.get("ref"):
        src["ref"] = "工程经验推断（本项目）"
    return rule


@lru_cache(maxsize=1)
def load_rules() -> tuple:
    """Return the validated rule list (tuple so the cache stays immutable)."""
    from ..checks import CHECKS  # local import: checks imports kb for thresholds

    doc = _load_yaml("design_rules.yaml")
    if doc.get("kind") != "design_rules":
        raise KBError("design_rules.yaml: kind must be 'design_rules'")
    seen: set = set()
    rules = []
    for raw in doc.get("rules", []):
        rule = _validate_rule(dict(raw), seen)
        rule["implemented"] = rule["check"] in CHECKS
        rules.append(rule)
    return tuple(rules)


@lru_cache(maxsize=1)
def load_aberrations() -> tuple:
    doc = _load_yaml("aberrations.yaml")
    if doc.get("kind") != "aberrations":
        raise KBError("aberrations.yaml: kind must be 'aberrations'")
    items = []
    for raw in doc.get("aberrations", []):
        item = dict(raw)
        for field in ("id", "name_cn", "signatures", "causes", "remedies"):
            if field not in item:
                raise KBError(f"aberration {item.get('id', '?')} missing {field}")
        items.append(item)
    return tuple(items)


def rules_for(system_class: str) -> list:
    """Rules that apply to a system class ('any' always applies)."""
    out = []
    for r in load_rules():
        applies = r["applies_to"]
        if "any" in applies or system_class in applies:
            out.append(r)
    return out


def rule_by_id(rule_id: str) -> dict | None:
    for r in load_rules():
        if r["id"] == rule_id:
            return r
    return None


def aberration_by_id(ab_id: str) -> dict | None:
    for a in load_aberrations():
        if a["id"] == ab_id:
            return a
    return None


def stats() -> dict:
    rules = load_rules()
    return {
        "n_rules": len(rules),
        "n_implemented": sum(1 for r in rules if r["implemented"]),
        "n_aberrations": len(load_aberrations()),
        "by_category": _count(rules, "category"),
        "by_source_kind": _count([r["source"] for r in rules], "kind"),
    }


def _count(items, key) -> dict:
    out: dict = {}
    for it in items:
        out[it[key]] = out.get(it[key], 0) + 1
    return dict(sorted(out.items()))
