"""Comparison mode: what changed between two reports.

``toolwise diff old.json new.json`` compares two saved JSON reports, and
``toolwise check TARGET --base REF`` compares the target with the same target at a git ref.
The base is read with ``git ls-tree`` and ``git cat-file`` into a temporary folder and loaded
statically there: nothing from the base is imported or run.

Findings are matched by their fingerprint (rule id, tool and message, as in baselines), so a
finding that only moved to another line is neither new nor fixed.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from toolwise.engine import CheckResult
from toolwise.report import render_json

# Files written into the temporary copy of the base. Only these can matter to a static load.
_SOURCE_SUFFIXES = {".py", ".pyi", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}
_MARKER_FILES = {
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "package.json",
    "tsconfig.json",
    "toolwise.toml",
}
MAX_BASE_FILES = 20_000
MAX_BASE_FILE_BYTES = 1_000_000
MAX_BASE_BYTES = 200_000_000


class CompareError(Exception):
    """A report could not be read, or the base could not be taken from git."""


@dataclass
class Snapshot:
    """The parts of a JSON report a comparison needs."""

    source: str
    total: int
    per_tool: dict[str, int]
    findings: list[dict[str, Any]]
    per_resource: dict[str, int] = field(default_factory=dict)
    per_prompt: dict[str, int] = field(default_factory=dict)
    empty: bool = False
    """True when the target did not exist at the base (so every tool is new)."""

    @classmethod
    def from_report(cls, data: Any, where: str = "report") -> Snapshot:
        if not isinstance(data, dict) or not isinstance(data.get("score"), dict):
            raise CompareError(f"{where} is not a toolwise JSON report (no 'score' object)")
        score = data["score"]
        findings = data.get("findings", [])
        if not isinstance(findings, list) or not _is_int(score.get("total")):
            raise CompareError(f"{where} is not a toolwise JSON report")
        per_item: dict[str, dict[str, int]] = {}
        for key in ("per_tool", "per_resource", "per_prompt"):
            scores = score.get(key) or {}
            if not isinstance(scores, dict) or not all(_is_int(v) for v in scores.values()):
                raise CompareError(f"{where} is not a toolwise JSON report ({key})")
            per_item[key] = {str(k): v for k, v in scores.items()}
        return cls(
            source=str(data.get("source", "")),
            total=score["total"],
            per_tool=per_item["per_tool"],
            per_resource=per_item["per_resource"],
            per_prompt=per_item["per_prompt"],
            findings=[_clean_finding(f) for f in findings if isinstance(f, dict)],
        )

    @classmethod
    def from_result(cls, result: CheckResult) -> Snapshot:
        return cls.from_report(json.loads(render_json(result)))

    @classmethod
    def missing(cls, source: str) -> Snapshot:
        return cls(source=source, total=0, per_tool={}, findings=[], empty=True)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _clean_finding(finding: dict[str, Any]) -> dict[str, Any]:
    """A finding whose location is a dict with an int line and column (or none), so the
    renderers can trust it. Reports passed to ``diff`` or ``--base`` can come from anywhere."""
    location = finding.get("location")
    if not isinstance(location, dict):
        return {**finding, "location": {}}
    location = {k: v for k, v in location.items() if k not in ("line", "column") or _is_int(v)}
    return {**finding, "location": location}


def read_report(path: Path) -> Snapshot:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CompareError(f"Could not read {path}: {exc}") from exc
    except ValueError as exc:  # JSONDecodeError, or a file that is not UTF-8
        raise CompareError(f"{path} is not valid JSON: {exc}") from exc
    return Snapshot.from_report(data, str(path))


def finding_key(finding: dict[str, Any]) -> str:
    """Same fields as ``toolwise.report.fingerprint``, so matching agrees with baselines."""
    return f"{finding.get('rule_id')}|{finding.get('tool') or ''}|{finding.get('message')}"


@dataclass
class ItemChange:
    name: str
    kind: str  # "tool", "resource" or "prompt"
    before: int | None  # None: added
    after: int | None  # None: removed

    @property
    def delta(self) -> int:
        return (self.after or 0) - (self.before or 0)


@dataclass
class Comparison:
    base: Snapshot
    head: Snapshot
    changes: list[ItemChange]
    new: list[dict[str, Any]]
    fixed: list[dict[str, Any]]

    @property
    def delta(self) -> int:
        return self.head.total - self.base.total

    @property
    def new_errors(self) -> list[dict[str, Any]]:
        return [f for f in self.new if f.get("severity") == "error"]

    @property
    def regressed(self) -> bool:
        """The score dropped or a new error appeared. A new target never counts as a drop."""
        dropped = not self.base.empty and self.delta < 0
        return dropped or bool(self.new_errors)


def compare(base: Snapshot, head: Snapshot) -> Comparison:
    changes: list[ItemChange] = []
    for kind, before, after in (
        ("tool", base.per_tool, head.per_tool),
        ("resource", base.per_resource, head.per_resource),
        ("prompt", base.per_prompt, head.per_prompt),
    ):
        for name in sorted(set(before) | set(after)):
            old, new = before.get(name), after.get(name)
            if old != new:
                changes.append(ItemChange(name, kind, old, new))
    return Comparison(
        base,
        head,
        changes,
        _unmatched(head.findings, base.findings),
        _unmatched(base.findings, head.findings),
    )


def _unmatched(findings: list[dict[str, Any]], other: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Findings in ``findings`` with no partner in ``other``. Counted, so a second copy of the
    same finding is new even when one copy was there before."""
    available = Counter(finding_key(f) for f in other)
    out = []
    for f in findings:
        key = finding_key(f)
        if available[key]:
            available[key] -= 1
        else:
            out.append(f)
    return out


# -- output ------------------------------------------------------------------------------------


def _signed(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def score_line(comparison: Comparison) -> str:
    if comparison.base.empty:
        return f"Score {comparison.head.total}/100 (new; not present at the base)"
    return f"Score {comparison.base.total} -> {comparison.head.total} ({_signed(comparison.delta)})"


def _where(finding: dict[str, Any]) -> str:
    location = finding.get("location") or {}
    file = location.get("file")
    if not file:
        return str(location.get("json_pointer") or "<server>")
    parts = [str(file)]
    if location.get("line"):
        parts.append(str(location["line"]))
    return ":".join(parts)


def _finding_line(finding: dict[str, Any]) -> str:
    return (
        f"  {_where(finding)}  {finding.get('rule_id')} {finding.get('severity', ''):<7}  "
        f"{finding.get('message')}"
    )


def render_text(comparison: Comparison) -> str:
    lines = [score_line(comparison)]
    if comparison.changes:
        lines.append("")
        lines.append("Changed scores:")
        for change in comparison.changes:
            if change.before is None:
                what = f"new, {change.after}"
            elif change.after is None:
                what = f"removed, was {change.before}"
            else:
                what = f"{change.before} -> {change.after} ({_signed(change.delta)})"
            lines.append(f"  {change.kind} {change.name}: {what}")
    for title, items in (("New findings", comparison.new), ("Fixed findings", comparison.fixed)):
        lines.append("")
        lines.append(f"{title}: {len(items)}")
        lines.extend(_finding_line(f) for f in items)
    if comparison.regressed:
        reasons = []
        if not comparison.base.empty and comparison.delta < 0:
            reasons.append("the score dropped")
        if comparison.new_errors:
            n = len(comparison.new_errors)
            reasons.append(f"{n} new error{'s' if n != 1 else ''}")
        lines.append("")
        lines.append("Regression: " + " and ".join(reasons) + ".")
    return "\n".join(lines)


def render_json_comparison(comparison: Comparison) -> str:
    payload = {
        "base": {
            "source": comparison.base.source,
            "score": comparison.base.total,
            "present": not comparison.base.empty,
        },
        "head": {"source": comparison.head.source, "score": comparison.head.total},
        "delta": comparison.delta,
        "regressed": comparison.regressed,
        "changes": [
            {"kind": c.kind, "name": c.name, "before": c.before, "after": c.after}
            for c in comparison.changes
        ],
        "new_findings": comparison.new,
        "fixed_findings": comparison.fixed,
    }
    return json.dumps(payload, indent=2)


def _escape_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_prop(text: str) -> str:
    return _escape_data(text).replace(",", "%2C").replace(":", "%3A")


def render_github_comparison(comparison: Comparison) -> str:
    """Annotations for new findings only, plus one notice with the score change."""
    kind = {"error": "error", "warning": "warning", "info": "notice"}
    lines = []
    for f in comparison.new:
        title = f"{f.get('rule_id')} {f.get('rule_name') or ''}".strip()
        props = [f"title={_escape_prop(title)}"]
        location = f.get("location") or {}
        if location.get("file"):
            props.insert(0, f"file={_escape_prop(str(location['file']))}")
            if location.get("line"):
                props.insert(1, f"line={location['line']}")
            if location.get("column"):
                props.insert(2, f"col={location['column']}")
        level = kind.get(str(f.get("severity")), "notice")
        lines.append(f"::{level} {','.join(props)}::{_escape_data(str(f.get('message')))}")
    summary = f"{score_line(comparison)}. {len(comparison.new)} new, {len(comparison.fixed)} fixed."
    lines.append(f"::notice title=toolwise score::{_escape_data(summary)}")
    return "\n".join(lines)


# -- reading the base from git -----------------------------------------------------------------


def _git(args: list[str], cwd: Path, *, input: bytes | None = None) -> bytes:
    try:
        done = subprocess.run(
            ["git", *args], cwd=cwd, input=input, capture_output=True, check=False, timeout=120
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CompareError(f"Could not run git: {exc}") from exc
    if done.returncode != 0:
        message = done.stderr.decode("utf-8", "replace").strip() or f"exit {done.returncode}"
        raise CompareError(f"git {' '.join(args[:2])} failed: {message}")
    return done.stdout


def repo_root(cwd: Path) -> Path:
    out = _git(["rev-parse", "--show-toplevel"], cwd)
    return Path(out.decode("utf-8").strip()).resolve()


def export_ref(ref: str, root: Path, dest: Path) -> int:
    """Write the source files of ``ref`` (Python, TypeScript and project marker files) under
    ``dest``. Files are read from git's object store; nothing at the ref is checked out, built
    or run. Returns the number of files written."""
    if ref.startswith("-"):
        raise CompareError(f"Not a git ref: {ref}")
    try:
        found = _git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], root)
    except CompareError as exc:
        raise CompareError(f"Unknown git ref or not a commit: {ref}") from exc
    commit = found.decode().strip()
    listing = _git(["ls-tree", "-r", "-z", "-l", "--full-tree", commit], root)
    inside = Path(os.path.abspath(dest))
    wanted: list[tuple[str, PurePosixPath]] = []
    total = 0
    for entry in listing.split(b"\0"):
        if not entry:
            continue
        meta, _, raw_path = entry.partition(b"\t")
        mode, kind, sha, size = meta.split()
        path = PurePosixPath(raw_path.decode("utf-8", "replace"))
        if kind != b"blob" or mode == b"120000":  # skip submodules and symlinks
            continue
        if path.suffix not in _SOURCE_SUFFIXES and path.name not in _MARKER_FILES:
            continue
        if any(part in {"node_modules", ".venv", "venv", "site-packages"} for part in path.parts):
            continue
        if path.is_absolute() or ".." in path.parts:
            continue
        # A name git allows can still leave dest on Windows ("..\\x.py", "C:x.py").
        if not Path(os.path.abspath(dest.joinpath(*path.parts))).is_relative_to(inside):
            continue
        length = int(size) if size.isdigit() else 0
        if length > MAX_BASE_FILE_BYTES:
            continue
        total += length
        wanted.append((sha.decode(), path))
        if len(wanted) > MAX_BASE_FILES or total > MAX_BASE_BYTES:
            raise CompareError(f"{ref} has too many source files to compare")
    if not wanted:
        return 0
    written = len(wanted)
    blobs = _git(["cat-file", "--batch"], root, input="".join(f"{s}\n" for s, _ in wanted).encode())
    offset = 0
    for _, path in wanted:
        header_end = blobs.index(b"\n", offset)
        header = blobs[offset:header_end].split()
        if len(header) != 3 or not header[2].isdigit():  # "<sha> missing", e.g. a partial clone
            raise CompareError(f"{path} is not in the git object store at {ref}")
        length = int(header[2])
        start = header_end + 1
        content = blobs[start : start + length]
        offset = start + length + 1  # the blob is followed by a newline
        target = dest.joinpath(*path.parts)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        except OSError:  # a name this file system cannot hold (case clash, reserved name)
            written -= 1
    return written
