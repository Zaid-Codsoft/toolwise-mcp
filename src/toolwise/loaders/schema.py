"""Turns MCP ``tools/list`` entries (JSON Schema based) into the normalized model."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from toolwise.model import ParamDef, ServerModel, SourceLocation, ToolDef

_TYPE_KEYS = ("type", "anyOf", "oneOf", "allOf", "$ref", "enum", "const")


def tool_from_mcp(entry: Mapping[str, Any], index: int, origin: str = "live") -> ToolDef:
    """Build a ToolDef from one MCP Tool object (as a dict)."""
    name = str(entry.get("name") or f"<tool {index}>")
    schema = entry.get("inputSchema") or entry.get("input_schema") or {}
    if not isinstance(schema, dict):
        schema = {}
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    base = f"/tools/{index}"
    params = [
        _param(pname, pschema if isinstance(pschema, dict) else {}, pname in required, base)
        for pname, pschema in properties.items()
    ]
    annotations = entry.get("annotations") or {}
    output_schema = entry.get("outputSchema") or entry.get("output_schema")
    return ToolDef(
        name=name,
        description=entry.get("description"),
        title=entry.get("title")
        or (annotations.get("title") if isinstance(annotations, dict) else None),
        params=params,
        annotations={k: v for k, v in annotations.items() if v is not None and k != "title"}
        if isinstance(annotations, dict)
        else {},
        location=SourceLocation(json_pointer=base),
        origin="live" if origin == "live" else "static",
        input_schema=schema,
        output_schema=output_schema if isinstance(output_schema, dict) else None,
    )


def _param(name: str, schema: dict[str, Any], required: bool, base: str) -> ParamDef:
    enum = schema.get("enum")
    if enum is None:
        for option in schema.get("anyOf") or schema.get("oneOf") or []:
            if isinstance(option, dict) and "enum" in option:
                enum = option["enum"]
                break
    return ParamDef(
        name=name,
        annotation=_type_text(schema),
        required=required,
        description=schema.get("description"),
        has_type=any(k in schema for k in _TYPE_KEYS),
        enum=list(enum) if isinstance(enum, list) else None,
        location=SourceLocation(json_pointer=f"{base}/inputSchema/properties/{name}"),
    )


def _type_text(schema: dict[str, Any]) -> str | None:
    kind = schema.get("type")
    if isinstance(kind, list):
        return " | ".join(str(k) for k in kind)
    if isinstance(kind, str):
        return kind
    return None


def server_from_entries(entries: Iterable[Mapping[str, Any]], source: str) -> ServerModel:
    return ServerModel(source=source, tools=[tool_from_mcp(e, i) for i, e in enumerate(entries)])
