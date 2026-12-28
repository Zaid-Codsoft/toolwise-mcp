"""TW3xx: naming and checks across all tools of a server."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator

from toolwise.model import Finding, ServerModel, Severity, ToolDef
from toolwise.rules import Context, server_rule, tool_rule

GENERIC_NAMES = frozenset(
    {
        "run",
        "get",
        "do",
        "execute",
        "exec",
        "query",
        "tool",
        "call",
        "invoke",
        "process",
        "handle",
        "action",
        "main",
        "search",
        "fetch",
        "data",
        "helper",
        "test",
    }
)


def name_tokens(name: str) -> list[str]:
    """Split snake_case, kebab-case, dotted and camelCase names into lowercase words."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return [t.lower() for t in re.split(r"[\s_\-.]+", spaced) if t]


@server_rule(
    id="TW301",
    name="duplicate-tool",
    category="naming",
    severity=Severity.ERROR,
    summary="Two tools share a name, so a client can only reach one of them.",
    dimension="purpose",
)
def duplicate_tool(server: ServerModel, ctx: Context) -> Iterator[Finding]:
    by_name: dict[str, list[ToolDef]] = defaultdict(list)
    for tool in server.tools:
        by_name[tool.name].append(tool)
    for name, tools in by_name.items():
        for dup in tools[1:]:
            yield ctx.finding(
                f"Tool name '{name}' is registered {len(tools)} times. Clients see only one; "
                "give each tool a unique name.",
                tool=dup,
            )


@tool_rule(
    id="TW302",
    name="generic-name",
    category="naming",
    severity=Severity.WARNING,
    summary="Tool name is a bare generic verb such as run, get or query.",
    dimension="purpose",
)
def generic_name(tool: ToolDef, ctx: Context) -> Iterator[Finding]:
    tokens = name_tokens(tool.name)
    if len(tokens) == 1 and tokens[0] in GENERIC_NAMES:
        yield ctx.finding(
            f"Tool name '{tool.name}' does not say what it acts on. Names like "
            "'search_orders' help a model choose between tools.",
            tool=tool,
        )


def naming_style(name: str) -> str | None:
    if re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)+", name):
        return "snake_case"
    if re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)+", name):
        return "kebab-case"
    if re.fullmatch(r"[a-z][a-z0-9]*([A-Z][a-z0-9]*)+", name):
        return "camelCase"
    if re.fullmatch(r"([A-Z][a-z0-9]*){2,}", name):
        return "PascalCase"
    return None  # one word, or unclear


@server_rule(
    id="TW303",
    name="inconsistent-naming",
    category="naming",
    severity=Severity.INFO,
    summary="Tools of one server mix naming styles (snake_case, camelCase, kebab-case).",
)
def inconsistent_naming(server: ServerModel, ctx: Context) -> Iterator[Finding]:
    styles: dict[str, list[str]] = defaultdict(list)
    for tool in server.tools:
        style = naming_style(tool.name)
        if style:
            styles[style].append(tool.name)
    if len(styles) > 1:
        summary = "; ".join(f"{s}: {', '.join(n[:3])}" for s, n in sorted(styles.items()))
        yield ctx.finding(
            f"Tool names mix naming styles ({summary}). Pick one style for the whole server.",
        )


DEFAULT_TOKEN_BUDGET = 8000


def estimate_tokens(server: ServerModel) -> int:
    """Rough token count of the definitions a client loads (about 4 characters a token)."""
    import json

    total = 0
    for tool in server.tools:
        payload: dict[str, object] = {
            "name": tool.name,
            "description": tool.description or "",
            "inputSchema": tool.input_schema
            or {
                "properties": {
                    p.name: {"description": p.description or "", "type": p.annotation or ""}
                    for p in tool.params
                }
            },
        }
        if tool.output_schema:
            payload["outputSchema"] = tool.output_schema
        total += len(json.dumps(payload))
    return total // 4


@server_rule(
    id="TW304",
    name="token-budget",
    category="naming",
    severity=Severity.WARNING,
    summary="All tool definitions together cost more tokens than the budget.",
    dimension="conciseness",
)
def token_budget(server: ServerModel, ctx: Context) -> Iterator[Finding]:
    budget = int(ctx.options.get("token-budget", DEFAULT_TOKEN_BUDGET))
    tokens = estimate_tokens(server)
    if tokens > budget:
        yield ctx.finding(
            f"Tool definitions use about {tokens} tokens (budget {budget}). Every request pays "
            "this cost; shorten descriptions or split the server.",
        )


# Verbs a model treats as the same action. Names that differ only by these (get_user and
# fetch_user) look like two ways to do one thing.
VERB_SYNONYMS = {
    "fetch": "get",
    "retrieve": "get",
    "read": "get",
    "load": "get",
    "lookup": "get",
    "show": "get",
    "enumerate": "list",
    "find": "search",
    "query": "search",
    "remove": "delete",
    "erase": "delete",
    "destroy": "delete",
    "add": "create",
    "new": "create",
    "make": "create",
    "insert": "create",
    "modify": "update",
    "edit": "update",
    "change": "update",
    "run": "execute",
    "exec": "execute",
    "invoke": "execute",
    "call": "execute",
}

_STOPWORDS = frozenset(
    {
        *("a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into"),
        *("is", "it", "its", "of", "on", "or", "that", "the", "this", "to", "with"),
        *("use", "when", "you", "your", "can", "will", "all", "any"),
    }
)
DEFAULT_OVERLAP = 0.8
MIN_WORDS = 6
MAX_TOOLS = 300


def canonical_name(name: str) -> tuple[str, ...]:
    """Name words with synonym verbs merged, in their order (get_user == fetchUser). The order
    is kept: copy_local_to_remote and copy_remote_to_local are different tools."""
    return tuple(VERB_SYNONYMS.get(t, t) for t in name_tokens(name))


def description_words(text: str) -> frozenset[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return frozenset(w for w in words if w not in _STOPWORDS)


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _same_word(a: str, b: str) -> bool:
    """'asset' and 'assets', or a short name word that starts a description word ('hist' and
    'historical', 'aggregates' and 'aggregated')."""
    a, b = _singular(a), _singular(b)
    if a == b:
        return True
    shorter, longer = sorted((a, b), key=len)
    return len(shorter) >= 4 and (longer.startswith(shorter) or a[:6] == b[:6])


_OPPOSITE_PREFIXES = ("un", "dis", "de", "re", "in")


def difference_is_named(
    first: ToolDef, second: ToolDef, a: frozenset[str], b: frozenset[str]
) -> bool:
    """True when the words only one description has tell the tools apart anyway: a word that
    is also in a tool name ('about a keyspace' / 'about a table' for describe_keyspace /
    describe_table), or an opposite ('associate' / 'disassociate', 'link' / 'unlink')."""
    names = [*name_tokens(first.name), *name_tokens(second.name)]
    if any(_same_word(w, n) for w in a ^ b for n in names):
        return True
    return any(x == p + y or y == p + x for x in a - b for y in b - a for p in _OPPOSITE_PREFIXES)


@server_rule(
    id="TW305",
    name="overlapping-tools",
    category="naming",
    severity=Severity.WARNING,
    summary=(
        "Two tools have near-identical descriptions, or names that differ only by separators "
        "or a synonym verb (get_user and fetch_user), so a model cannot tell which to call."
    ),
    dimension="purpose",
)
def overlapping_tools(server: ServerModel, ctx: Context) -> Iterator[Finding]:
    tools = server.tools[:MAX_TOOLS]  # pairwise; servers this large have bigger problems
    words = [description_words(t.description or "") for t in tools]
    reported: set[tuple[str, str]] = set()
    for j, second in enumerate(tools):
        for i in range(j):
            first = tools[i]
            if first.name == second.name:
                continue  # TW301
            pair = (first.name, second.name)
            if pair in reported:
                continue
            if canonical_name(first.name) == canonical_name(second.name):
                reported.add(pair)
                yield ctx.finding(
                    f"Tools '{first.name}' and '{second.name}' have names that mean the same "
                    "thing. Merge them, or rename one so its name says how it differs.",
                    tool=second,
                )
                continue
            if len(words[i]) < MIN_WORDS or len(words[j]) < MIN_WORDS:
                continue
            similarity = jaccard(words[i], words[j])
            if similarity >= DEFAULT_OVERLAP and not difference_is_named(
                first, second, words[i], words[j]
            ):
                reported.add(pair)
                yield ctx.finding(
                    f"Tools '{first.name}' and '{second.name}' have near-identical descriptions "
                    f"({similarity:.0%} of words shared). Say in each one when to use it "
                    "instead of the other.",
                    tool=second,
                )
