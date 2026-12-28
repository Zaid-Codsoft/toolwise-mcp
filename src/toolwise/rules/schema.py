"""TW2xx: input schemas."""

from __future__ import annotations

import re
from collections.abc import Iterator

from toolwise.model import Finding, ParamDef, Severity, ToolDef
from toolwise.rules import Context, tool_rule


def _zod(param: ParamDef) -> bool:
    """True for a TypeScript parameter declared with zod (``z.string()``), False for one from a
    JSON Schema object."""
    return (param.annotation or "").startswith("z.")


@tool_rule(
    id="TW201",
    name="missing-param-description",
    category="schema",
    severity=Severity.ERROR,
    summary="A parameter has no description in the input schema.",
    fixable="safe when the docstring documents it, otherwise llm",
    dimension="parameters",
)
def missing_param_description(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    for param in tool.params:
        if (param.description or "").strip():
            continue
        if param.doc_description:
            yield ctx.finding(
                f"Parameter '{param.name}' of tool '{tool.name}' is documented in the docstring "
                "but not in the schema, so clients never see it. Move it into "
                "Annotated[..., Field(description=...)].",
                tool=tool,
                location=param.location,
                fix="safe",
            )
        else:
            advice = ""
            if tool.language == "typescript":
                advice = (
                    ' Add .describe("...") to its schema.'
                    if _zod(param)
                    else ' Add "description" to its property in the input schema.'
                )
            yield ctx.finding(
                f"Parameter '{param.name}' of tool '{tool.name}' has no description. "
                f"An LLM cannot tell what values are valid.{advice}",
                tool=tool,
                location=param.location,
                fix="llm",
            )


# "one of these (exact match)" points back at the parameter's own values, not at a fixed list
_ONE_OF = r"(?:must be )?one of(?!\s+(?:these|them|those)\b(?!\s*(?:values|options)?\s*:))"
_ENUM_PROSE_RE = re.compile(
    rf"\b({_ONE_OF}|possible values|allowed values|valid values|either .+ or)\b"
    r"|(?:['\"`][\w-]+['\"`]\s*(?:,|or)\s*){2,}",
    re.IGNORECASE,
)


@tool_rule(
    id="TW202",
    name="required-mismatch",
    category="schema",
    severity=Severity.ERROR,
    summary="The schema's required list names unknown parameters or misses required ones.",
    dimension="parameters",
)
def required_mismatch(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    schema = tool.input_schema
    if not schema:
        return  # static mode: FastMCP builds `required` from the signature, so it cannot drift
    properties = schema.get("properties") or {}
    required = schema.get("required")
    if required is None:
        missing = [n for n, p in properties.items() if isinstance(p, dict) and "default" not in p]
        if missing:
            yield ctx.finding(
                f"Input schema of tool '{tool.name}' has no 'required' list, so clients treat "
                f"every parameter as optional, including {', '.join(sorted(missing))}.",
                tool=tool,
            )
        return
    unknown = [n for n in required if n not in properties]
    if unknown:
        yield ctx.finding(
            f"'required' of tool '{tool.name}' names parameters that do not exist: "
            f"{', '.join(unknown)}.",
            tool=tool,
        )


@tool_rule(
    id="TW203",
    name="untyped-param",
    category="schema",
    severity=Severity.WARNING,
    summary="A parameter has no type, or a bare Any / object type.",
    dimension="parameters",
)
def untyped_param(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    for param in tool.params:
        if not param.has_type:
            advice = "Give it a concrete type so the model knows what to send."
            if tool.language == "typescript" and _zod(param):
                advice = (
                    "Use a concrete zod type (z.string(), z.number(), z.object({...})) instead "
                    "of z.any() or z.unknown() so the model knows what to send."
                )
            elif tool.language == "typescript":
                advice = 'Give its property a JSON Schema "type" so the model knows what to send.'
            yield ctx.finding(
                f"Parameter '{param.name}' of tool '{tool.name}' has no usable type. {advice}",
                tool=tool,
                location=param.location,
            )


_INTRO_RE = re.compile(
    r"\b(?:must be one of|one of|possible values(?: are)?|allowed values(?: are)?|"
    r"valid values(?: are)?|either)(?:\s+the following)?(?:\s+values)?\s*:?\s*"
    r"(?P<list>[^.;\n()]+)",
    re.IGNORECASE,
)
_QUOTED_RUN_RE = re.compile(
    r"(?:['\"`][\w.-]+['\"`]\s*(?:,\s*)?(?:(?:or|and)\s+)?){2,}", re.IGNORECASE
)
_QUOTED_RE = re.compile(r"['\"`]([\w.-]+)['\"`]")
_ANY_QUOTED_RE = re.compile(r"['\"`]([^'\"`]+)['\"`]")
_VALUE_RE = re.compile(r"^[A-Za-z0-9_][\w.-]*$")
_SPLIT_RE = re.compile(r"\s*(?:,|\bor\b|\band\b|/)\s*")
# "(e.g., 'en', 'fr')" lists examples, not the allowed values
_EXAMPLE_RE = re.compile(
    r"\b(e\.\s?g\b|eg\b|for example|for instance|such as|including|like)\W*$", re.IGNORECASE
)
# the list is open, or describes fields inside a JSON value: never turn it into a Literal
_OPEN_LIST_RE = re.compile(
    r"\.\.\.|…|\betc\b|\band so on\b|\bother values\b|\bjson\b|\be\.\s?g\b|"
    r"\bfor example\b|\bsuch as\b",
    re.IGNORECASE,
)
# annotations that --fix-unsafe can turn into Literal[...]: str, alone or in Optional / Annotated
STR_ANNOTATION_RE = re.compile(
    r"^(?:Annotated\[)?(?:str|Optional\[str\]|str \| None)(?:,.*\])?$", re.DOTALL
)


def lists_examples(text: str) -> bool:
    """True when the only list in the text is a list of examples ("e.g., 'en', 'fr'")."""
    match = _ENUM_PROSE_RE.search(text)
    if match is None or match.group(1):
        return False  # "one of", "allowed values", ...: a real list of values
    return bool(_EXAMPLE_RE.search(text[: match.start()]))


def enum_values_from_prose(text: str) -> list[str] | None:
    """The values a description lists ("One of open, shipped or cancelled", "'c' or 'f'"),
    or None when they cannot be read with confidence. Never guesses: lists of examples,
    open lists ("...", "etc") and values inside JSON give None."""
    if _OPEN_LIST_RE.search(text):
        return None
    candidates: list[list[str]] = []
    intro = _INTRO_RE.search(text)
    if intro:
        parts = [p.strip().strip("'\"`") for p in _SPLIT_RE.split(intro.group("list").strip())]
        candidates.append([p for p in parts if p])
    run = _QUOTED_RUN_RE.search(text)
    if run:
        values = _QUOTED_RE.findall(run.group(0))
        # every quoted string in the text must be one of them ('creative commons' is not)
        if set(_ANY_QUOTED_RE.findall(text)) <= set(values):
            candidates.append(values)
    for values in candidates:
        unique = list(dict.fromkeys(values))
        if len(unique) >= 2 and all(_VALUE_RE.match(v) for v in unique):
            return unique
    return None


@tool_rule(
    id="TW204",
    name="enum-in-prose",
    category="schema",
    severity=Severity.WARNING,
    summary=(
        "Allowed values are listed in the description but not in the schema. "
        "--fix-unsafe changes `str` to `Literal[...]` when the values can be read exactly."
    ),
    fixable="unsafe (--fix-unsafe) when the values can be read",
    dimension="parameters",
)
def enum_in_prose(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    for param in tool.params:
        text = param.description or param.doc_description or ""
        if param.enum or not text or not _ENUM_PROSE_RE.search(text) or lists_examples(text):
            continue
        fixable = (
            tool.origin == "static"
            and param.annotation is not None
            and STR_ANNOTATION_RE.match(param.annotation) is not None
            and enum_values_from_prose(text) is not None
        )
        advice = "Use Literal[...] (or an enum)"
        if tool.language == "typescript":
            advice = "Use z.enum([...])" if _zod(param) else 'Add an "enum" list to its property'
        yield ctx.finding(
            f"Parameter '{param.name}' of tool '{tool.name}' lists its allowed values in prose. "
            f"{advice} so the schema enforces them.",
            tool=tool,
            location=param.location,
            fix="unsafe" if fixable else "none",
        )
