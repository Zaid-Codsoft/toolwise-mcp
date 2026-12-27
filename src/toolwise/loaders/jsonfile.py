"""Loader for a saved ``tools/list`` result."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from toolwise.loaders.errors import LoadError
from toolwise.loaders.schema import server_from_entries
from toolwise.model import ServerModel


def load_json(path: Path) -> ServerModel:
    """Accepts ``{"tools": [...]}``, a JSON-RPC response with ``result.tools`` or a bare list."""
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise LoadError(f"Could not read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise LoadError(f"{path} is not valid JSON: {exc}") from exc
    if isinstance(data, dict) and isinstance(data.get("result"), dict):
        data = data["result"]
    if isinstance(data, dict):
        data = data.get("tools")
    if not isinstance(data, list) or not all(isinstance(t, dict) for t in data):
        raise LoadError(f"{path} does not look like a tools/list result (expected a 'tools' list)")
    return server_from_entries(data, source=str(path))
