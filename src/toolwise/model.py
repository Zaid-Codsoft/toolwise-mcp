"""Normalized model shared by every loader, rule, scorer and reporter."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Severity(str, Enum):
    """How serious a finding is. Ordered from most to least serious."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"

    @property
    def rank(self) -> int:
        return {"error": 0, "warning": 1, "info": 2}[self.value]


FixKind = Literal["safe", "llm", "none"]


class SourceLocation(BaseModel):
    """Where something lives: a source position (static mode) and/or a JSON pointer."""

    model_config = ConfigDict(frozen=True)

    file: Path | None = None
    line: int | None = None
    column: int | None = None
    json_pointer: str = ""

    def display(self) -> str:
        if self.file is None:
            return self.json_pointer or "<server>"
        parts = [str(self.file)]
        if self.line is not None:
            parts.append(str(self.line))
            if self.column is not None:
                parts.append(str(self.column))
        return ":".join(parts)


class ParamDef(BaseModel):
    """One input parameter of a tool."""

    name: str
    annotation: str | None = None
    required: bool = True
    description: str | None = None
    """Description that ends up in the tool's input schema."""
    doc_description: str | None = None
    """Description found only in the docstring (not in the schema)."""
    has_type: bool = True
    """False when the type is missing or is a bare Any / object."""
    enum: list[Any] | None = None
    """Allowed values from a Literal[...] annotation or a JSON Schema enum."""
    location: SourceLocation = Field(default_factory=SourceLocation)


class ToolDef(BaseModel):
    """One tool as an MCP client would see it, plus where it came from."""

    name: str
    description: str | None = None
    title: str | None = None
    params: list[ParamDef] = Field(default_factory=list)
    annotations: dict[str, Any] = Field(default_factory=dict)
    suppressed: frozenset[str] = frozenset()
    """Rule ids disabled for this tool with ``# toolwise: disable=...``."""
    location: SourceLocation = Field(default_factory=SourceLocation)
    origin: Literal["static", "live"] = "static"
    # "call" for tools registered with mcp.tool(fn) / mcp.add_tool(fn) instead of a decorator
    registered_by: Literal["decorator", "call"] = "decorator"
    # True when annotations= is a name (annotations=READ_ONLY), so --fix cannot edit it in place
    annotations_by_name: bool = False
    function_name: str | None = None
    """Python function that implements the tool (static mode)."""
    returns_description: str | None = None
    """``Returns:`` section of the docstring (static mode)."""
    return_annotation: str | None = None
    input_schema: dict[str, Any] | None = None
    """Raw JSON Schema of the input (live mode)."""
    output_schema: dict[str, Any] | None = None


class ServerModel(BaseModel):
    """Everything toolwise knows about one server."""

    source: str
    tools: list[ToolDef] = Field(default_factory=list)


class Finding(BaseModel):
    """One rule violation at one location."""

    model_config = ConfigDict(frozen=True)

    rule_id: str
    rule_name: str
    severity: Severity
    message: str
    tool: str | None = None
    location: SourceLocation = Field(default_factory=SourceLocation)
    fix: FixKind = "none"
