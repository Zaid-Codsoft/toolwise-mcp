"""The shell in action.yml, run as the composite action would run it."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ACTION = Path(__file__).resolve().parent.parent / "action.yml"


def _step_script(step_id: str) -> str:
    """The ``run: |`` block of the step with ``id: step_id`` (no YAML parser needed)."""
    lines = ACTION.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"      id: {step_id}")
    run = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    body = []
    for line in lines[run + 1 :]:
        if line.startswith("    - "):
            break
        body.append(line)
    return textwrap.dedent("\n".join(body))


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize("base", ["--upload-pack=touch PWNED; git-upload-pack", "origin/-x"])
def test_base_that_looks_like_an_option_is_refused(tmp_path: Path, base: str) -> None:
    origin = tmp_path / "origin"
    work = tmp_path / "work"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "protocol.file.allow=always"]
    subprocess.run([*git, "init", "-q", str(origin)], check=True)
    (origin / "server.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run([*git, "-C", str(origin), "add", "."], check=True)
    subprocess.run([*git, "-C", str(origin), "commit", "-qm", "one"], check=True)
    subprocess.run([*git, "clone", "-q", "--depth", "1", origin.as_uri(), str(work)], check=True)
    env = {
        **os.environ,
        "TARGET": "server.py",
        "ARGS": "",
        "BASE": base,
        "GITHUB_OUTPUT": str(tmp_path / "out"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    done = subprocess.run(
        ["bash", "-e", "-c", _step_script("compare")],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1
    assert "must be a git ref" in done.stdout
    assert not (work / "PWNED").exists()
