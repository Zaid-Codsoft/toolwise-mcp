"""Python API, e.g. for a pytest test that guards a minimum score (SRS FR-INT-3).

from toolwise.api import check

def test_tool_quality():
    result = check("my_server/main.py:mcp")
    assert result.score.total >= 80, result.findings
"""

from __future__ import annotations

from pathlib import Path

from toolwise.config import Config, load_config
from toolwise.engine import CheckResult, check_server
from toolwise.loaders import load_json, load_static
from toolwise.loaders.live import LiveTarget, load_live


def check(
    target: str | None = None,
    *,
    config: Config | None = None,
    from_json: str | Path | None = None,
    stdio: str | None = None,
    url: str | None = None,
    import_app: bool = False,
) -> CheckResult:
    """Load a server and run all enabled rules. Raises ``toolwise.loaders.LoadError``."""
    config = config or load_config()
    if from_json is not None:
        server = load_json(Path(from_json))
    elif stdio or url:
        server = load_live(LiveTarget(stdio=stdio, url=url))
    else:
        resolved = target or config.target
        if not resolved:
            raise ValueError("No target given and no `target` in the toolwise config")
        if import_app:
            from toolwise.loaders.imported import load_imported

            server = load_imported(resolved)
        else:
            server = load_static(resolved)
    return check_server(server, config)
