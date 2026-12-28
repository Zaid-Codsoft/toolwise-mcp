"""Mechanical fixes written back into Python source with libcst.

Safe fixes (``--fix``) change only metadata: parameter descriptions, annotations on the
``@tool`` decorator and invisible characters in strings. Function names, parameter names,
types and logic are never changed (SRS 8.1).

Unsafe fixes (``--fix-unsafe`` only) may change a type: TW204 turns ``status: str`` into
``status: Literal["open", "shipped"]`` when the description lists the values exactly. That
changes which values the server accepts, so it is never part of ``--fix``. Nothing is ever
invented: parameter examples and descriptions are not generated.

Every edited file must still parse, or the edit is rolled back.
"""

from __future__ import annotations

import ast
import difflib
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import libcst as cst
from libcst.codemod import CodemodContext
from libcst.codemod.visitors import AddImportsVisitor
from libcst.metadata import MetadataWrapper, PositionProvider

from toolwise.engine import CheckResult
from toolwise.model import Finding, ToolDef
from toolwise.rules.hints import INVISIBLE_CHARS
from toolwise.rules.schema import enum_values_from_prose

HINT_RULES = {"TW401": "destructiveHint"}


@dataclass
class ToolEdits:
    """What to change in one tool function."""

    describe: dict[str, str] = field(default_factory=dict)  # param name -> description
    hints: dict[str, bool] = field(default_factory=dict)  # annotation key -> value
    strip_invisible: bool = False
    literal: dict[str, list[str]] = field(default_factory=dict)  # param name -> values (TW204)

    def empty(self) -> bool:
        return not (self.describe or self.hints or self.strip_invisible or self.literal)


@dataclass
class FileFix:
    path: Path
    original: str
    fixed: str
    applied: list[Finding] = field(default_factory=list)
    skipped: list[tuple[Finding, str]] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.fixed != self.original

    def diff(self) -> str:
        """Unified diff with paths relative to the current folder, for ``git apply``."""
        try:
            shown = self.path.resolve().relative_to(Path.cwd().resolve()).as_posix()
        except ValueError:
            shown = self.path.as_posix().lstrip("/")
        return "".join(
            difflib.unified_diff(
                self.original.splitlines(keepends=True),
                self.fixed.splitlines(keepends=True),
                fromfile=f"a/{shown}",
                tofile=f"b/{shown}",
            )
        )


def plan_fixes(
    result: CheckResult,
    root: Path | None = None,
    *,
    unsafe: bool = False,
    sources: Mapping[Path, str] | None = None,
) -> list[FileFix]:
    """Build the fixed source of every file that has safe findings (and unsafe ones too
    when ``unsafe`` is set). Writes nothing. ``sources`` holds unsaved editor text that
    replaces what is on disk (language server)."""
    texts = {p.resolve(): text for p, text in (sources or {}).items()}

    def read(path: Path) -> str:
        resolved = path.resolve()
        return texts[resolved] if resolved in texts else path.read_text(encoding="utf-8")

    allowed = {"safe", "unsafe"} if unsafe else {"safe"}
    root = root or Path.cwd()
    # keyed by the line of the ``def`` keyword, so a method or helper that happens to share
    # a tool's name is never touched
    edits_by_file: dict[Path, dict[int, ToolEdits]] = defaultdict(dict)
    findings_by_file: dict[Path, list[Finding]] = defaultdict(list)
    skipped: dict[Path, list[tuple[Finding, str]]] = defaultdict(list)

    literal_findings: dict[tuple[Path, int, str], Finding] = {}
    for finding in result.findings:
        if finding.fix not in allowed:
            continue
        tool = _tool_for(finding, result.server.tools)
        if tool is None or tool.origin != "static" or tool.location.file is None:
            continue
        if tool.location.file.suffix != ".py":
            continue  # only Python source is edited
        path = tool.location.file if tool.location.file.is_absolute() else root / tool.location.file
        if tool.location.line is None:
            continue
        edits = edits_by_file[path].setdefault(tool.location.line, ToolEdits())
        if finding.rule_id == "TW201":
            param = next(
                (p for p in tool.params if p.location == finding.location and p.doc_description),
                None,
            )
            if param is None or param.annotation is None:
                skipped[path].append((finding, "parameter has no type annotation to extend"))
                continue
            assert param.doc_description is not None
            edits.describe[param.name] = param.doc_description
        elif finding.rule_id in HINT_RULES:
            if tool.annotations_by_name:
                skipped[path].append(
                    (finding, "annotations= is a shared constant; add the hint where it is defined")
                )
                continue
            if tool.registered_by == "call":
                skipped[path].append(
                    (finding, "tool is registered with a call; add annotations= to that call")
                )
                continue
            edits.hints[HINT_RULES[finding.rule_id]] = True
        elif finding.rule_id == "TW403":
            edits.strip_invisible = True
        elif finding.rule_id == "TW204":
            param = next((p for p in tool.params if p.location == finding.location), None)
            values = (
                enum_values_from_prose(param.description or param.doc_description or "")
                if param is not None
                else None
            )
            if param is None or values is None:
                continue
            edits.literal[param.name] = values
            literal_findings[(path, tool.location.line, param.name)] = finding
        else:
            continue
        findings_by_file[path].append(finding)

    fixes: list[FileFix] = []
    for path, per_tool in edits_by_file.items():
        original = read(path)
        refused: list[tuple[int, str, str]] = []
        fixed = _apply(original, {k: v for k, v in per_tool.items() if not v.empty()}, refused)
        applied = list(findings_by_file[path])
        for line, name, reason in refused:
            refused_finding = literal_findings.get((path, line, name))
            if refused_finding is not None and refused_finding in applied:
                applied.remove(refused_finding)
                skipped[path].append((refused_finding, reason))
        fix = FileFix(path, original, fixed, applied, skipped[path])
        try:
            ast.parse(fixed)
        except SyntaxError as exc:  # roll back: never write a file that does not parse
            fix.fixed = original
            fix.skipped.extend((f, f"edit would not parse: {exc.msg}") for f in fix.applied)
            fix.applied = []
        fixes.append(fix)
    for path, items in skipped.items():
        if path not in edits_by_file:
            text = read(path)
            fixes.append(FileFix(path, text, text, [], items))
    return fixes


def write_fixes(fixes: list[FileFix]) -> int:
    """Write changed files. Returns how many findings were fixed."""
    count = 0
    for fix in fixes:
        if fix.changed:
            fix.path.write_text(fix.fixed, encoding="utf-8")
            count += len(fix.applied)
    return count


def _tool_for(finding: Finding, tools: list[ToolDef]) -> ToolDef | None:
    for tool in tools:
        if tool.name != finding.tool:
            continue
        if finding.location == tool.location or any(
            p.location == finding.location for p in tool.params
        ):
            return tool
    return None


def _apply(
    source: str, edits: dict[int, ToolEdits], refused: list[tuple[int, str, str]] | None = None
) -> str:
    wrapper = MetadataWrapper(cst.parse_module(source))
    imported = _imported_names(source)
    # `from typing import Literal as L`: write L[...] instead of adding a second import
    literal_name = "Literal" if "Literal" in imported else _typing_alias(source, "Literal")
    transformer = _ToolTransformer(edits, literal_name or "Literal")
    module = wrapper.visit(transformer)
    if refused is not None:
        refused.extend(transformer.refused)
    if transformer.needs_annotated or transformer.needs_field or transformer.needs_literal:
        context = CodemodContext()
        if transformer.needs_annotated and "Annotated" not in imported:
            AddImportsVisitor.add_needed_import(context, "typing", "Annotated")
        if transformer.needs_field and "Field" not in imported:
            AddImportsVisitor.add_needed_import(context, "pydantic", "Field")
        if transformer.needs_literal and literal_name is None:
            AddImportsVisitor.add_needed_import(context, "typing", "Literal")
        module = AddImportsVisitor(context).transform_module(module)
    return module.code


def _imported_names(source: str) -> set[str]:
    """Names imported with ``from x import y`` at module level and available at runtime: a
    name imported only under ``if TYPE_CHECKING:`` would be a NameError in an annotation the
    server evaluates."""
    names: set[str] = set()

    def visit(statements: list[ast.stmt]) -> None:
        for node in statements:
            if isinstance(node, ast.ImportFrom):
                names.update(a.asname or a.name for a in node.names)
            elif isinstance(node, ast.If):
                if not _is_type_checking(node.test):
                    visit(node.body)
                visit(node.orelse)
            elif isinstance(node, ast.Try):
                visit(node.body)
                for handler in node.handlers:
                    visit(handler.body)
                visit(node.orelse)
                visit(node.finalbody)

    visit(ast.parse(source).body)
    return names


def _typing_alias(source: str, name: str) -> str | None:
    """The local name of ``typing.<name>`` (or ``typing_extensions.<name>``) when it is
    imported under another name at runtime, like ``from typing import Literal as L``."""
    runtime = _imported_names(source)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module in ("typing", "typing_extensions"):
            for alias in node.names:
                if alias.name == name and alias.asname and alias.asname in runtime:
                    return alias.asname
    return None


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def python_string(text: str) -> cst.SimpleString:
    text = text.replace("\\", "\\\\").replace("\n", " ")
    if '"' in text and "'" not in text:
        return cst.SimpleString(f"'{text}'")
    return cst.SimpleString('"' + text.replace('"', '\\"') + '"')


_NO_SPACE = cst.AssignEqual(
    whitespace_before=cst.SimpleWhitespace(""), whitespace_after=cst.SimpleWhitespace("")
)


def _kwarg(name: str, value: cst.BaseExpression) -> cst.Arg:
    return cst.Arg(keyword=cst.Name(name), value=value, equal=_NO_SPACE)


def _field_call(description: str) -> cst.Call:
    return cst.Call(
        func=cst.Name("Field"),
        args=[_kwarg("description", python_string(description))],
    )


class _StripInvisible(cst.CSTTransformer):
    def leave_SimpleString(
        self, original_node: cst.SimpleString, updated_node: cst.SimpleString
    ) -> cst.SimpleString:
        cleaned = INVISIBLE_CHARS.sub("", updated_node.value)
        return updated_node.with_changes(value=cleaned)


def _strip_metadata_strings(node: cst.FunctionDef) -> cst.FunctionDef:
    """Strip invisible characters from what the LLM reads: decorator arguments, parameter
    annotations and defaults (``Field(description=...)``) and the docstring. String literals
    in the function body are code and stay exactly as they are."""
    stripper = _StripInvisible()
    decorators = [d.visit(stripper) for d in node.decorators]
    params = node.params.visit(stripper)
    body = node.body
    if isinstance(body, cst.IndentedBlock) and body.body:
        first = body.body[0]
        if (
            isinstance(first, cst.SimpleStatementLine)
            and len(first.body) == 1
            and isinstance(first.body[0], cst.Expr)
            and isinstance(first.body[0].value, (cst.SimpleString, cst.ConcatenatedString))
        ):
            body = body.with_changes(body=[first.visit(stripper), *body.body[1:]])
    return node.with_changes(decorators=decorators, params=params, body=body)


class _ToolTransformer(cst.CSTTransformer):
    METADATA_DEPENDENCIES = (PositionProvider,)

    def __init__(self, edits: dict[int, ToolEdits], literal_name: str = "Literal") -> None:
        super().__init__()
        self.edits = edits
        self.literal_name = literal_name
        self.needs_annotated = False
        self.needs_field = False
        self.needs_literal = False
        self.refused: list[tuple[int, str, str]] = []  # (def line, param, reason)

    def leave_FunctionDef(
        self, original_node: cst.FunctionDef, updated_node: cst.FunctionDef
    ) -> cst.FunctionDef:
        def_line = self.get_metadata(PositionProvider, original_node.name).start.line
        edits = self.edits.get(def_line)
        if edits is None:
            return updated_node
        if edits.literal:
            updated_node = updated_node.with_changes(
                params=self._literal_params(updated_node.params, edits.literal, def_line)
            )
        if edits.describe:
            updated_node = updated_node.with_changes(
                params=self._describe_params(updated_node.params, edits.describe)
            )
        if edits.hints:
            updated_node = updated_node.with_changes(
                decorators=[self._add_hints(d, edits.hints) for d in updated_node.decorators]
            )
        if edits.strip_invisible:
            updated_node = _strip_metadata_strings(updated_node)
        return updated_node

    # -- Literal types from prose (TW204, unsafe) -------------------------------------------

    def _literal_params(
        self, params: cst.Parameters, literal: dict[str, list[str]], def_line: int
    ) -> cst.Parameters:
        def fix(p: cst.Param) -> cst.Param:
            values = literal.get(p.name.value)
            if values is None or p.annotation is None:
                return p
            problem = _default_problem(p, values)
            if problem is not None:
                self.refused.append((def_line, p.name.value, problem))
                return p
            new = _replace_str(p.annotation.annotation, _literal_of(values, self.literal_name))
            if new is None:
                self.refused.append((def_line, p.name.value, "type is not a plain str"))
                return p
            self.needs_literal = True
            return p.with_changes(annotation=p.annotation.with_changes(annotation=new))

        return params.with_changes(
            params=[fix(p) for p in params.params],
            kwonly_params=[fix(p) for p in params.kwonly_params],
            posonly_params=[fix(p) for p in params.posonly_params],
        )

    # -- parameter descriptions (TW201) ---------------------------------------------------

    def _describe_params(self, params: cst.Parameters, describe: dict[str, str]) -> cst.Parameters:
        def fix(p: cst.Param) -> cst.Param:
            text = describe.get(p.name.value)
            if text is None or p.annotation is None:
                return p
            if p.default is not None and _is_field_call(p.default):
                assert isinstance(p.default, cst.Call)
                return p.with_changes(default=_add_description_kwarg(p.default, text))
            return p.with_changes(annotation=self._annotate(p.annotation, text))

        return params.with_changes(
            params=[fix(p) for p in params.params],
            kwonly_params=[fix(p) for p in params.kwonly_params],
            posonly_params=[fix(p) for p in params.posonly_params],
        )

    def _annotate(self, annotation: cst.Annotation, text: str) -> cst.Annotation:
        self.needs_field = True
        node = annotation.annotation
        if isinstance(node, cst.Subscript) and _name_of(node.value) == "Annotated":
            elements = [*node.slice]
            if elements:
                last = elements[-1].with_changes(
                    comma=cst.Comma(whitespace_after=cst.SimpleWhitespace(" "))
                )
                elements = [*elements[:-1], last]
            elements.append(cst.SubscriptElement(slice=cst.Index(value=_field_call(text))))
            return annotation.with_changes(annotation=node.with_changes(slice=elements))
        self.needs_annotated = True
        wrapped = cst.Subscript(
            value=cst.Name("Annotated"),
            slice=[
                cst.SubscriptElement(
                    slice=cst.Index(value=node),
                    comma=cst.Comma(whitespace_after=cst.SimpleWhitespace(" ")),
                ),
                cst.SubscriptElement(slice=cst.Index(value=_field_call(text))),
            ],
        )
        return annotation.with_changes(annotation=wrapped)

    # -- annotations on the decorator (TW401, TW402) ---------------------------------------

    def _add_hints(self, decorator: cst.Decorator, hints: dict[str, bool]) -> cst.Decorator:
        target = decorator.decorator
        func = target.func if isinstance(target, cst.Call) else target
        if not (isinstance(func, cst.Attribute) and func.attr.value == "tool"):
            return decorator
        if not isinstance(target, cst.Call):
            call = cst.Call(func=target, args=[_annotations_arg(hints)])
            return decorator.with_changes(decorator=call)
        args = list(target.args)
        for i, arg in enumerate(args):
            if arg.keyword is not None and arg.keyword.value == "annotations":
                args[i] = arg.with_changes(value=_merge_hints(arg.value, hints))
                return decorator.with_changes(decorator=target.with_changes(args=args))
        if args:
            args[-1] = args[-1].with_changes(
                comma=cst.Comma(whitespace_after=cst.SimpleWhitespace(" "))
            )
        args.append(_annotations_arg(hints))
        return decorator.with_changes(decorator=target.with_changes(args=args))


def _literal_of(values: list[str], name: str = "Literal") -> cst.Subscript:
    elements = [
        cst.SubscriptElement(
            slice=cst.Index(value=python_string(v)),
            comma=cst.MaybeSentinel.DEFAULT
            if i == len(values) - 1
            else cst.Comma(whitespace_after=cst.SimpleWhitespace(" ")),
        )
        for i, v in enumerate(values)
    ]
    return cst.Subscript(value=cst.Name(name), slice=elements)


def _field_default(call: cst.Call) -> cst.BaseExpression | None:
    """The default of ``Field("x", ...)`` / ``Field(default="x")``; a ``default_factory`` is
    returned as the call itself, which no check accepts."""
    for arg in call.args:
        if arg.keyword is None and arg.star == "":
            return arg.value
        if arg.keyword is not None and arg.keyword.value == "default":
            return arg.value
        if arg.keyword is not None and arg.keyword.value == "default_factory":
            return call
    return None


def _default_problem(param: cst.Param, values: list[str]) -> str | None:
    """Why the parameter's default stops ``Literal[values]``, or None when it is fine: no
    default, ``None``, ``...`` (required) or a string literal that is one of the values. The
    default may sit on the parameter, in ``= Field(...)`` or in ``Annotated[..., Field(...)]``."""
    defaults: list[cst.BaseExpression] = []
    if param.default is not None:
        if _is_field_call(param.default):
            assert isinstance(param.default, cst.Call)
            inner = _field_default(param.default)
            if inner is not None:
                defaults.append(inner)
        else:
            defaults.append(param.default)
    annotation = param.annotation.annotation if param.annotation is not None else None
    if isinstance(annotation, cst.Subscript) and _name_of(annotation.value) == "Annotated":
        for element in annotation.slice[1:]:
            if isinstance(element.slice, cst.Index) and _is_field_call(element.slice.value):
                call = element.slice.value
                assert isinstance(call, cst.Call)
                inner = _field_default(call)
                if inner is not None:
                    defaults.append(inner)
    for default in defaults:
        if isinstance(default, cst.Ellipsis) or (
            isinstance(default, cst.Name) and default.value == "None"
        ):
            continue
        if isinstance(default, cst.SimpleString):
            if default.evaluated_value in values:
                continue
            return "default value is not one of the listed values"
        return "default value is not a string literal, so it cannot be checked"
    return None


def _is_str(node: cst.BaseExpression) -> bool:
    return isinstance(node, cst.Name) and node.value == "str"


def _replace_str(node: cst.BaseExpression, literal: cst.Subscript) -> cst.BaseExpression | None:
    """``str`` -> ``Literal[...]``, also as ``str | None``, ``Optional[str]`` or the first
    element of ``Annotated[...]``. None for any other type."""
    if _is_str(node):
        return literal
    if isinstance(node, cst.BinaryOperation) and isinstance(node.operator, cst.BitOr):
        if _is_str(node.left) and _name_of(node.right) == "None":
            return node.with_changes(left=literal)
        return None
    if isinstance(node, cst.Subscript) and node.slice:
        first = node.slice[0]
        if not isinstance(first.slice, cst.Index):
            return None
        name = _name_of(node.value)
        if name == "Optional" and len(node.slice) == 1 and _is_str(first.slice.value):
            return node.with_changes(
                slice=[first.with_changes(slice=first.slice.with_changes(value=literal))]
            )
        if name == "Annotated":
            inner = _replace_str(first.slice.value, literal)
            if inner is None:
                return None
            new_first = first.with_changes(slice=first.slice.with_changes(value=inner))
            return node.with_changes(slice=[new_first, *node.slice[1:]])
    return None


def _name_of(node: cst.BaseExpression) -> str:
    if isinstance(node, cst.Name):
        return node.value
    if isinstance(node, cst.Attribute):
        return node.attr.value
    return ""


def _is_field_call(node: cst.BaseExpression) -> bool:
    return isinstance(node, cst.Call) and _name_of(node.func) == "Field"


def _add_description_kwarg(call: cst.Call, text: str) -> cst.Call:
    if any(a.keyword is not None and a.keyword.value == "description" for a in call.args):
        return call
    args = list(call.args)
    if args:
        args[-1] = args[-1].with_changes(
            comma=cst.Comma(whitespace_after=cst.SimpleWhitespace(" "))
        )
    args.append(_kwarg("description", python_string(text)))
    return call.with_changes(args=args)


def _hint_element(key: str, value: bool, last: bool) -> cst.DictElement:
    return cst.DictElement(
        key=cst.SimpleString(f'"{key}"'),
        value=cst.Name("True" if value else "False"),
        comma=cst.MaybeSentinel.DEFAULT
        if last
        else cst.Comma(whitespace_after=cst.SimpleWhitespace(" ")),
    )


def _annotations_arg(hints: dict[str, bool]) -> cst.Arg:
    items = list(hints.items())
    elements = [_hint_element(k, v, i == len(items) - 1) for i, (k, v) in enumerate(items)]
    return _kwarg("annotations", cst.Dict(elements=elements))


def _merge_hints(value: cst.BaseExpression, hints: dict[str, bool]) -> cst.BaseExpression:
    if isinstance(value, cst.Dict):
        existing = {
            e.key.evaluated_value
            for e in value.elements
            if isinstance(e, cst.DictElement) and isinstance(e.key, cst.SimpleString)
        }
        new = {k: v for k, v in hints.items() if k not in existing}
        if not new:
            return value
        elements: list[Any] = list(value.elements)
        if elements:
            elements[-1] = elements[-1].with_changes(
                comma=cst.Comma(whitespace_after=cst.SimpleWhitespace(" "))
            )
        items = list(new.items())
        elements.extend(_hint_element(k, v, i == len(items) - 1) for i, (k, v) in enumerate(items))
        return value.with_changes(elements=elements)
    if isinstance(value, cst.Call):  # ToolAnnotations(...)
        present = {a.keyword.value for a in value.args if a.keyword is not None}
        args = list(value.args)
        for key, flag in hints.items():
            if key in present:
                continue
            if args:
                args[-1] = args[-1].with_changes(
                    comma=cst.Comma(whitespace_after=cst.SimpleWhitespace(" "))
                )
            args.append(_kwarg(key, cst.Name("True" if flag else "False")))
        return value.with_changes(args=args)
    return value  # an expression we cannot safely edit: leave it alone
