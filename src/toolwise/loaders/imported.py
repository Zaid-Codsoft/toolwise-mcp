"""``--import`` mode: import the server module and ask the FastMCP instance for its tools.

This RUNS the module's top-level code, so it is opt-in only (SRS NFR-7). It is more
accurate than AST mode for servers that register tools dynamically. Source locations are
merged back from AST mode when tool names match.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

from toolwise.loaders.errors import LoadError
from toolwise.loaders.schema import tool_from_mcp
from toolwise.loaders.static import load_static, resolve_target
from toolwise.model import ServerModel


def load_imported(target: str, cwd: Path | None = None) -> ServerModel:
    path, attr = resolve_target(target, cwd)
    module = _import_file(path)
    server = _find_server(module, attr)
    entries = _list_tools(server)
    static = _try_static(target, cwd)
    static_tools = {t.name: t for t in (static.tools if static is not None else [])}
    tools = []
    for i, entry in enumerate(entries):
        tool = tool_from_mcp(entry, i, origin="live")
        found = static_tools.get(tool.name)
        if found is not None:
            # Keep the live schema, but point findings at source and allow source fixes.
            params = {p.name: p for p in found.params}
            tool = tool.model_copy(
                update={
                    "location": found.location,
                    "origin": "static",
                    "function_name": found.function_name,
                    "suppressed": found.suppressed,
                    "returns_description": found.returns_description,
                    "return_annotation": found.return_annotation,
                    "params": [
                        p.model_copy(
                            update={
                                "location": params[p.name].location,
                                "doc_description": params[p.name].doc_description,
                                "annotation": params[p.name].annotation,
                            }
                        )
                        if p.name in params
                        else p
                        for p in tool.params
                    ],
                }
            )
        tools.append(tool)
    # resources and prompts come from the source: listing them would need the server running
    return ServerModel(
        source=str(path),
        tools=tools,
        resources=static.resources if static is not None else [],
        prompts=static.prompts if static is not None else [],
    )


def _try_static(target: str, cwd: Path | None) -> ServerModel | None:
    try:
        return load_static(target, cwd)
    except LoadError:
        return None


def _import_file(path: Path) -> Any:
    name = f"_toolwise_target_{abs(hash(path))}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise LoadError(f"Could not import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise LoadError(f"Importing {path} failed: {type(exc).__name__}: {exc}") from exc
    finally:
        sys.path.remove(str(path.parent))
    return module


def _find_server(module: Any, attr: str | None) -> Any:
    if attr is not None:
        if not hasattr(module, attr):
            raise LoadError(f"Module has no attribute '{attr}'")
        return getattr(module, attr)
    for value in vars(module).values():
        if type(value).__name__ in {"FastMCP", "MCPServer"}:
            return value
    raise LoadError("No FastMCP instance found in the module; pass path.py:name")


def _list_tools(server: Any) -> list[dict[str, Any]]:
    import anyio

    lister = getattr(server, "list_tools", None)
    if lister is None:
        raise LoadError(f"{type(server).__name__} has no list_tools(); is it a FastMCP server?")

    async def run() -> list[Any]:
        result = lister()
        if hasattr(result, "__await__"):
            result = await result
        return list(result)

    try:
        tools = anyio.run(run)
    except Exception as exc:
        raise LoadError(f"list_tools() failed: {type(exc).__name__}: {exc}") from exc
    out: list[dict[str, Any]] = []
    for tool in tools:
        if hasattr(tool, "model_dump"):
            out.append(tool.model_dump(by_alias=True, exclude_none=True))
        elif isinstance(tool, dict):
            out.append(tool)
    return out
