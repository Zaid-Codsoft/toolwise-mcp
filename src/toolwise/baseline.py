"""Baselines: accept today's findings so CI only fails on new ones (SRS FR-SC-4)."""

from __future__ import annotations

import json
from pathlib import Path

from toolwise.engine import CheckResult
from toolwise.model import Finding
from toolwise.report import fingerprint

BASELINE_VERSION = 1


class BaselineError(Exception):
    """The baseline file is missing or invalid."""


def write_baseline(result: CheckResult, path: Path) -> int:
    entries = sorted(
        {(fingerprint(f), f.rule_id, f.tool or "") for f in result.findings}, key=lambda e: e[1:]
    )
    payload = {
        "version": BASELINE_VERSION,
        "findings": [{"fingerprint": fp, "rule_id": r, "tool": t} for fp, r, t in entries],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return len(entries)


def read_baseline(path: Path) -> set[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise BaselineError(f"Could not read baseline {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise BaselineError(f"Baseline {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != BASELINE_VERSION:
        raise BaselineError(f"Baseline {path} has an unknown format")
    return {str(e["fingerprint"]) for e in data.get("findings", []) if "fingerprint" in e}


def filter_new(findings: list[Finding], known: set[str]) -> list[Finding]:
    return [f for f in findings if fingerprint(f) not in known]
