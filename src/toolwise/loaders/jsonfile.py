"""Loader for a saved ``tools/list`` result."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from toolwise.loaders.errors import LoadError
from toolwise.loaders.schema import server_from_entries
from toolwise.model import ServerModel


def load_json(path: Path) -> ServerModel:
    """Accepts ``{"tools": [...]}``, a JSON-RPC response with ``result.tools`` or a bare list.

    An object may also hold ``resources``, ``resourceTemplates`` and ``prompts`` lists (the
    results of ``resources/list``, ``resources/templates/list`` and ``prompts/list``), with or
    without ``tools``."""
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise LoadError(f"Could not read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise LoadError(f"{path} is not valid JSON: {exc}") from exc
    if isinstance(data, dict) and isinstance(data.get("result"), dict):
        data = data["result"]
    extra: dict[str, Any] = {}
    if isinstance(data, dict):
        for key, arg in _EXTRA_KEYS.items():
            value = data.get(key)
            if value is not None:
                if not isinstance(value, list) or not all(isinstance(e, dict) for e in value):
                    raise LoadError(f"{path}: '{key}' must be a list of objects")
                extra[arg] = value
        data = data.get("tools", [] if extra else None)
    if not isinstance(data, list) or not all(isinstance(t, dict) for t in data):
        raise LoadError(f"{path} does not look like a tools/list result (expected a 'tools' list)")
    return server_from_entries(data, source=str(path), **extra)


_EXTRA_KEYS = {
    "resources": "resources",
    "resourceTemplates": "resource_templates",
    "resource_templates": "resource_templates",
    "prompts": "prompts",
}
