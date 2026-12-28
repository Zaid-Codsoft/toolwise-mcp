"""TW1xx: tool descriptions."""

from __future__ import annotations

import re
from collections.abc import Iterator

from toolwise.model import Finding, Severity, ToolDef
from toolwise.rules import Context, tool_rule

DEFAULT_MIN_LENGTH = 20
DEFAULT_MAX_LENGTH = 1024


@tool_rule(
    id="TW101",
    name="missing-description",
    category="description",
    severity=Severity.ERROR,
    summary="Tool has no description (no docstring and no description=).",
    fixable="llm",
    dimension="purpose",
)
def missing_description(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    if not (tool.description or "").strip():
        advice = (
            "Add description to the registerTool config, or pass it after the name in "
            "server.tool(name, description, ...)."
            if tool.language == "typescript"
            else "Add a docstring or description=."
        )
        yield ctx.finding(
            f"Tool '{tool.name}' has no description. An LLM has only its name to decide "
            f"when to call it. {advice}",
            tool=tool,
            fix="llm",
        )


@tool_rule(
    id="TW102",
    name="description-length",
    category="description",
    severity=Severity.WARNING,
    summary="Description is too short to explain the tool, or long enough to waste context.",
    fixable="llm",
    dimension="conciseness",
)
def description_length(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    text = (tool.description or "").strip()
    if not text:
        return  # TW101 covers it
    minimum = int(ctx.options.get("min", DEFAULT_MIN_LENGTH))
    maximum = int(ctx.options.get("max", DEFAULT_MAX_LENGTH))
    if len(text) < minimum:
        yield ctx.finding(
            f"Description of tool '{tool.name}' is {len(text)} characters (minimum {minimum}). "
            "Say what the tool does and when to use it.",
            tool=tool,
            fix="llm",
        )
    elif len(text) > maximum:
        yield ctx.finding(
            f"Description of tool '{tool.name}' is {len(text)} characters (maximum {maximum}). "
            "Long descriptions use up the model's context on every request.",
            tool=tool,
            fix="llm",
        )


_USAGE_RE = re.compile(
    r"\b(use (this|it|when|to|for|if|after|before|only)|call (this|it|when)|useful (for|when)|"
    r"when (the )?user|for when|so that|in order to|helps? (you )?)\b",
    re.IGNORECASE,
)
_RETURN_RE = re.compile(
    r"\b(returns?|returned|gives? back|outputs?|responds? with|yields?)\b", re.I
)


@tool_rule(
    id="TW103",
    name="missing-usage-guidance",
    category="description",
    severity=Severity.INFO,
    summary="Description says what the tool is, but not when to use it.",
    fixable="llm",
    dimension="usage",
)
def missing_usage_guidance(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    text = (tool.description or "").strip()
    if text and not _USAGE_RE.search(text):
        yield ctx.finding(
            f"Description of tool '{tool.name}' does not say when to use it. A line such as "
            "'Use this when the user asks for ...' helps a model choose between similar tools.",
            tool=tool,
            fix="llm",
        )


@tool_rule(
    id="TW104",
    name="missing-return-description",
    category="description",
    severity=Severity.WARNING,
    summary="Nothing tells the model what the tool returns.",
    fixable="llm",
    dimension="output",
)
def missing_return_description(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    if tool.output_schema or tool.returns_description:
        return
    if tool.return_annotation in {"None", "NoReturn"}:
        return
    if _RETURN_RE.search(tool.description or ""):
        return
    advice = (
        "Say it in the description, or declare an outputSchema."
        if tool.language == "typescript"
        else "Add a 'Returns:' section, say it in the description, or declare an output schema."
    )
    yield ctx.finding(
        f"Tool '{tool.name}' does not describe what it returns. {advice}",
        tool=tool,
        fix="llm",
    )


# Return types FastMCP cannot turn into a useful outputSchema: the client learns only that
# "an object" or "anything" comes back.
_LOOSE_RETURN_RE = re.compile(
    r"^(?:typing\.|t\.)?(?:"
    r"Any|object|dict|Dict|Mapping|"
    r"(?:dict|Dict|Mapping)\[\s*str\s*,\s*(?:(?:typing\.|t\.)?Any|object)\s*\]"
    r")$"
)
_LOOSE_LIST_RE = re.compile(r"^(?:typing\.)?(?:list|List|Sequence)(?:\[(?P<item>.+)\])?$")


def loose_return_type(annotation: str | None) -> bool:
    """True for a missing return annotation, ``Any``, ``object``, ``dict``, ``dict[str, Any]``,
    and a bare ``list`` or a list of those."""
    if annotation is None:
        return True
    text = annotation.strip().strip("'\"")
    if _LOOSE_RETURN_RE.match(text):
        return True
    match = _LOOSE_LIST_RE.match(text)
    if match:
        item = match.group("item")
        return item is None or bool(_LOOSE_RETURN_RE.match(item.strip()))
    return False


@tool_rule(
    id="TW105",
    name="untyped-return",
    category="description",
    severity=Severity.INFO,
    summary=(
        "Tool returns dict, Any or has no return annotation, so it gets no useful outputSchema. "
        "Only checked from source; in live mode the result type is unknown."
    ),
    fixable="none",
    dimension="output",
)
def untyped_return(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    if tool.origin != "static" or tool.function_name is None or tool.output_schema:
        return
    if not loose_return_type(tool.return_annotation):
        return
    shown = f"-> {tool.return_annotation}" if tool.return_annotation else "no return annotation"
    yield ctx.finding(
        f"Tool '{tool.name}' has {shown}, so clients get no output schema to validate or plan "
        "with. Return a TypedDict, a Pydantic model or a dataclass (or str for plain text).",
        tool=tool,
    )


# Verbs in a tool name that mean it changes something, so a failure matters to the caller.
SIDE_EFFECT_VERBS = frozenset(
    {
        "create",
        "update",
        "delete",
        "remove",
        "send",
        "write",
        "put",
        "post",
        "patch",
        "insert",
        "upsert",
        "upload",
        "publish",
        "deploy",
        "destroy",
        "drop",
        "purge",
        "revoke",
        "terminate",
        "cancel",
        "pay",
        "transfer",
        "move",
        "rename",
        "submit",
        "approve",
        "commit",
        "merge",
        "push",
        "import",
        "associate",
        "disassociate",
        "link",
        "unlink",
        "resolve",
        "trigger",
        "restart",
        "add",
        "set",
    }
)

_NAME_PREFIXES = frozenset({"batch", "bulk", "async", "try", "do", "tool"})

# "Create a formatted timestamp range" or "Add two numbers": the verb builds a value, nothing
# outside changes
_PURE_RE = re.compile(
    r"\b(formatted|calculates?|computes?|without (changing|modifying|saving|sending|writing)|"
    r"(two |the )?numbers|integers|(the )?sum of)\b",
    re.IGNORECASE,
)

_ERROR_RE = re.compile(
    r"\b(errors?|fail(s|ed|ure|ures|ing)?|raises?|exceptions?|invalid|not found|"
    r"does(n't| not) exist|already exists?|conflicts?|rejects?|rejected|unless|otherwise|"
    r"if (the|it|a|an|no) .{0,60}\b(missing|exists?|unavailable|denied|forbidden)|"
    r"permission|unauthori[sz]ed|retry|retries|rolls? back|rollback|"
    r"on success|success(ful(ly)?)?|status (code|message))\b",
    re.IGNORECASE,
)


@tool_rule(
    id="TW106",
    name="missing-error-behavior",
    category="description",
    severity=Severity.INFO,
    summary=(
        "Tool that changes something never says what happens when it fails. Only checked for "
        "names with a write verb (create, update, delete, send, ...)."
    ),
    fixable="none",
    dimension="behavior",
)
def missing_error_behavior(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    from toolwise.rules.naming import name_tokens

    text = (tool.description or "").strip()
    if not text or tool.annotations.get("readOnlyHint") is True:
        return  # TW101 covers a missing description; read-only tools have nothing to undo
    tokens = name_tokens(tool.name)
    # the verb that leads the name (create_order, batch_put_values); a write word later in
    # the name (get_transfer_job, describe_create_options) does not make the tool write
    while tokens and tokens[0] in _NAME_PREFIXES:
        tokens = tokens[1:]
    verbs = tokens[:1] if tokens and tokens[0] in SIDE_EFFECT_VERBS else []
    if not verbs:
        return
    if _ERROR_RE.search(f"{text} {tool.returns_description or ''}") or _PURE_RE.search(text):
        return
    fails = "throws" if tool.language == "typescript" else "raises"
    yield ctx.finding(
        f"Tool '{tool.name}' changes something ('{verbs[0]}') but its description never says "
        f"what happens on failure. Say what it returns or {fails} when, for example, the target "
        "does not exist or the change is not allowed.",
        tool=tool,
    )
