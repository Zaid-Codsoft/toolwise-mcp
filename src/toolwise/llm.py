"""Opt-in LLM rewrite of weak tool descriptions (SRS FR-FX-6, FR-FX-7).

Nothing here runs unless the user passes ``--llm-rewrite``. The Anthropic provider needs the
``llm`` extra and an ``ANTHROPIC_API_KEY`` in the environment. Before anything is sent,
toolwise prints exactly which tools and code it will send and sends nothing until the user
confirms (or passes ``--yes``). Without a terminal and without ``--yes`` nothing is sent.
Rewrites are shown as a diff and written only after confirmation or with ``--yes``.
"""

from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import libcst as cst

from toolwise.engine import CheckResult
from toolwise.fix import python_string
from toolwise.model import ToolDef

REWRITE_RULES = frozenset({"TW101", "TW102", "TW103", "TW104"})
DEFAULT_MODEL = "claude-sonnet-5-6"
MAX_DESCRIPTION = 1024

PROMPT = """You improve descriptions of MCP tools so that an LLM picks and calls them correctly.

Write a new description for the tool below. Rules:
- Use only facts you can see in the code and schema. Never invent behavior.
- First sentence: what the tool does. Then when to use it ("Use this when ...").
- Say what it returns.
- Plain text, no Markdown, at most 4 sentences and {max_chars} characters.
- Answer with the description only.

Tool name: {name}
Current description: {description}
Problems found: {problems}

Code:
{code}
"""


@dataclass(frozen=True)
class RewriteRequest:
    tool: str
    current: str | None
    problems: list[str]
    code: str


class DescriptionProvider(Protocol):
    def rewrite(self, request: RewriteRequest) -> str: ...


class LLMError(Exception):
    """The provider could not be set up or failed."""


class AnthropicProvider:
    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise LLMError("Set ANTHROPIC_API_KEY to use --llm-rewrite")
        try:
            import anthropic
        except ImportError as exc:
            raise LLMError(
                "--llm-rewrite needs the 'llm' extra: pip install 'toolwise-mcp[llm]'"
            ) from exc
        self._client = anthropic.Anthropic(api_key=key)
        self.model = model or os.environ.get("TOOLWISE_LLM_MODEL") or DEFAULT_MODEL

    def rewrite(self, request: RewriteRequest) -> str:
        prompt = PROMPT.format(
            name=request.tool,
            description=request.current or "(none)",
            problems="; ".join(request.problems),
            code=request.code,
            max_chars=MAX_DESCRIPTION,
        )
        try:
            message = self._client.messages.create(
                model=self.model,
                max_tokens=400,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:
            raise LLMError(f"LLM request failed: {type(exc).__name__}: {exc}") from exc
        text = "".join(getattr(block, "text", "") for block in message.content).strip()
        if not text:
            raise LLMError("LLM returned an empty description")
        return text[:MAX_DESCRIPTION]


@dataclass
class Rewrite:
    tool: ToolDef
    path: Path
    request: RewriteRequest
    new_description: str | None = None


def plan_rewrites(result: CheckResult, root: Path | None = None) -> list[Rewrite]:
    """Tools with description findings that live in Python source we can edit."""
    root = root or Path.cwd()
    problems: dict[tuple[str, object], list[str]] = {}
    for f in result.findings:
        if f.rule_id in REWRITE_RULES and f.tool is not None:
            problems.setdefault((f.tool, f.location), []).append(f"{f.rule_id}: {f.message}")
    rewrites = []
    for tool in result.server.tools:
        found = problems.get((tool.name, tool.location))
        if not found or tool.origin != "static" or tool.location.file is None:
            continue
        path = tool.location.file if tool.location.file.is_absolute() else root / tool.location.file
        code = _function_source(path, tool.function_name or tool.name)
        if code is None:
            continue
        request = RewriteRequest(tool.name, tool.description, found, code)
        rewrites.append(Rewrite(tool, path, request))
    return rewrites


def _function_source(path: Path, func: str) -> str | None:
    source = path.read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func:
            segment = ast.get_source_segment(source, node)
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            header = "\n".join(source.splitlines()[first - 1 : node.lineno - 1])
            return f"{header}\n{segment}" if header and segment else segment
    return None


def apply_rewrite(source: str, func: str, description: str) -> str:
    """Replace ``description=`` on the decorator if present, else the docstring."""
    module = cst.parse_module(source)
    new = module.visit(_DescriptionTransformer(func, description))
    return new.code


def _quoted(text: str) -> cst.SimpleString:
    body = text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return cst.SimpleString(f'"""{body}"""')


class _DescriptionTransformer(cst.CSTTransformer):
    def __init__(self, func: str, description: str) -> None:
        super().__init__()
        self.func = func
        self.description = description

    def leave_FunctionDef(
        self, original_node: cst.FunctionDef, updated_node: cst.FunctionDef
    ) -> cst.FunctionDef:
        if updated_node.name.value != self.func:
            return updated_node
        for i, dec in enumerate(updated_node.decorators):
            call = dec.decorator
            if not isinstance(call, cst.Call):
                continue
            for j, arg in enumerate(call.args):
                if arg.keyword is not None and arg.keyword.value == "description":
                    args = list(call.args)
                    args[j] = arg.with_changes(value=python_string(self.description))
                    decorators = list(updated_node.decorators)
                    decorators[i] = dec.with_changes(decorator=call.with_changes(args=args))
                    return updated_node.with_changes(decorators=decorators)
        return self._set_docstring(updated_node)

    def _set_docstring(self, node: cst.FunctionDef) -> cst.FunctionDef:
        doc = cst.SimpleStatementLine(body=[cst.Expr(value=_quoted(self.description))])
        body = node.body
        if not isinstance(body, cst.IndentedBlock):
            return node
        statements = list(body.body)
        if statements and _is_docstring(statements[0]):
            statements[0] = self._keep_sections(statements[0], doc)
        else:
            statements.insert(0, doc)
        return node.with_changes(body=body.with_changes(body=statements))

    def _keep_sections(
        self, old: cst.BaseStatement, new: cst.SimpleStatementLine
    ) -> cst.BaseStatement:
        """Replace the summary but keep sections such as ``Args:`` and ``Returns:``."""
        assert isinstance(old, cst.SimpleStatementLine)
        expr = old.body[0]
        assert isinstance(expr, cst.Expr)
        value = expr.value
        if not isinstance(value, cst.SimpleString) or not value.value.endswith('"""'):
            return new
        lines = value.value.splitlines(keepends=True)
        for i, line in enumerate(lines[1:], start=1):
            if _SECTION_LINE.match(line):
                rest = "".join(lines[i:])
                body = self.description.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
                indent = line[: len(line) - len(line.lstrip())]
                raw = (
                    f'"""{body}\n\n{rest}'
                    if rest.startswith(indent)
                    else f'"""{body}\n\n{indent}{rest}'
                )
                return old.with_changes(body=[expr.with_changes(value=cst.SimpleString(raw))])
        return new


_SECTION_LINE = re.compile(
    r"^\s*(Args|Arguments|Parameters|Params|Returns|Return|Yields|Raises|Examples?|Notes?)\s*:\s*$"
)


def _is_docstring(stmt: cst.BaseStatement) -> bool:
    return (
        isinstance(stmt, cst.SimpleStatementLine)
        and len(stmt.body) == 1
        and isinstance(stmt.body[0], cst.Expr)
        and isinstance(stmt.body[0].value, (cst.SimpleString, cst.ConcatenatedString))
    )
