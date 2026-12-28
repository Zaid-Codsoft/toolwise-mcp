"""TW5xx: resources, resource templates and prompts.

These are usually picked by the user or the client app rather than by the model, so the rules
here are warnings at most. A model still reads their descriptions when it is offered them.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from toolwise.model import Finding, PromptDef, ResourceDef, Severity
from toolwise.rules import Context, prompt_rule, resource_rule


@resource_rule(
    id="TW501",
    name="resource-missing-description",
    category="resources",
    severity=Severity.WARNING,
    summary="A resource or resource template has no description.",
    fixable="none",
    dimension="purpose",
)
def resource_missing_description(resource: ResourceDef, ctx: Context) -> Iterator[Finding]:
    if not (resource.description or "").strip():
        kind = "Resource template" if resource.template else "Resource"
        yield ctx.finding(
            f"{kind} '{resource.uri}' ({resource.name}) has no description. Clients and models "
            "see only its name and URI. "
            + (
                "Add description to its metadata object."
                if resource.language == "typescript"
                else "Add a docstring or description=."
            ),
            resource=resource,
        )


def _mentions(text: str, name: str) -> bool:
    """True when the description names the variable: ``city``, ``{city}`` or ``user id`` for
    ``user_id``."""
    lowered = text.lower()
    variants = {name.lower(), name.lower().replace("_", " "), name.lower().replace("_", "-")}
    return any(re.search(rf"(?<![\w]){re.escape(v)}(?![\w])", lowered) for v in variants)


@resource_rule(
    id="TW502",
    name="template-params-undocumented",
    category="resources",
    severity=Severity.INFO,
    summary="A resource template has URI variables that nothing describes.",
    fixable="none",
    dimension="parameters",
)
def template_params_undocumented(resource: ResourceDef, ctx: Context) -> Iterator[Finding]:
    if not resource.template:
        return
    text = resource.description or ""
    described = {p.name for p in resource.params if (p.description or "").strip()}
    missing = [
        v for v in resource.template_variables if v not in described and not _mentions(text, v)
    ]
    if missing:
        names = ", ".join(f"'{v}'" for v in missing)
        noun = "variable" if len(missing) == 1 else "variables"
        yield ctx.finding(
            f"Resource template '{resource.uri}' has URI {noun} {names} that its description "
            "never mentions. Say what values they take, with an example.",
            resource=resource,
        )


@prompt_rule(
    id="TW511",
    name="prompt-missing-description",
    category="prompts",
    severity=Severity.WARNING,
    summary="A prompt has no description.",
    fixable="none",
    dimension="purpose",
)
def prompt_missing_description(prompt: PromptDef, ctx: Context) -> Iterator[Finding]:
    if not (prompt.description or "").strip():
        yield ctx.finding(
            f"Prompt '{prompt.name}' has no description. Clients show prompts to the user by "
            "name and description; "
            + (
                "add description to the registerPrompt config, or pass it after the name in "
                "server.prompt(name, description, ...)."
                if prompt.language == "typescript"
                else "add a docstring or description=."
            ),
            prompt=prompt,
        )


@prompt_rule(
    id="TW512",
    name="prompt-argument-missing-description",
    category="prompts",
    severity=Severity.INFO,
    summary="A prompt argument has no description.",
    fixable="none",
    dimension="parameters",
)
def prompt_argument_missing_description(prompt: PromptDef, ctx: Context) -> Iterator[Finding]:
    for arg in prompt.arguments:
        if not (arg.description or "").strip():
            yield ctx.finding(
                f"Argument '{arg.name}' of prompt '{prompt.name}' has no description. Clients "
                "ask the user for it with only its name as a label."
                + (
                    ' Add .describe("...") to its schema.'
                    if prompt.language == "typescript"
                    else ""
                ),
                prompt=prompt,
                location=arg.location,
            )
