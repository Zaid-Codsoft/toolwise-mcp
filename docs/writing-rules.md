# Writing your own rules

A rule pack is an ordinary Python package. Its rules are plain functions registered with a
decorator, and the package exposes the module that holds them through the `toolwise.rules`
entry point group. toolwise imports every module in that group when it starts, and importing
the module registers the rules.

A complete, installable example with two rules and tests is in
[examples/toolwise-plugin-example](../examples/toolwise-plugin-example). Copy it to start.

## The entry point

```toml
# your package's pyproject.toml
[project]
name = "mycompany-toolwise"
dependencies = ["toolwise-mcp>=1.0.0"]

[project.entry-points."toolwise.rules"]
mycompany = "mycompany_toolwise.rules"
```

## A rule

```python
# mycompany_toolwise/rules.py
from toolwise.model import Severity
from toolwise.rules import tool_rule


@tool_rule(
    id="XC001",
    name="no-internal-urls",
    category="description",
    severity=Severity.ERROR,
    summary="Descriptions must not leak internal hostnames.",
    dimension="safety",
)
def no_internal_urls(tool, ctx):
    if ".corp.internal" in (tool.description or ""):
        yield ctx.finding("Description mentions an internal host.", tool=tool)
```

- **Ids**: use your own prefix (not `TW`) so ids never clash. A rule whose id is already taken is an
  error, and the rest of that plugin is not loaded.
- **Scopes**: `tool_rule` runs once per tool and gets a `ToolDef`. `server_rule` runs once and
  gets the whole `ServerModel`. `resource_rule` runs once per resource (or resource template)
  and `prompt_rule` once per prompt; pass the item to `ctx.finding(..., resource=resource)` or
  `ctx.finding(..., prompt=prompt)`.
- **Score**: findings cost points like built-in ones (25 per error, 10 per warning, 3 per
  info) and count against the `dimension` you give: `purpose`, `parameters`, `usage`,
  `output`, `behavior`, `conciseness` or `safety`. Any other dimension is an error, like a
  taken id.
- **Options**: `ctx.options` holds the rule's table from the config, plus `severity` when the
  user changed it:

  ```toml
  [tool.toolwise.rule-options.XC001]
  allowed-hosts = ["docs.corp.internal"]
  ```

- **Fixes**: plugin rules report findings only; `--fix` applies toolwise's own fixes. Leave
  `fixable` at its default (`"none"`).

## What users see

Once the package is installed (`pip install mycompany-toolwise`):

- `toolwise rules` lists the rules, marked `(plugin mycompany_toolwise.rules)`, and
  `toolwise explain XC001` shows them.
- `toolwise check` runs them with the built-in rules. `--select XC`, `--ignore XC001`, the
  `select` / `ignore` config keys, `severity = { XC001 = "warning" }` and
  `# toolwise: disable=XC001` work as for built-in rules.
- Their findings appear in every output format. In SARIF, plugin rules carry a `plugin`
  property and no `helpUri` (docs/rules.md only documents built-in rules).
- A rule that raises is reported under `internal_errors` (in the text output as
  `internal error: XC001 (no-internal-urls) crashed: ...`) and makes the run exit 1, but every
  other rule still runs. A plugin that fails to import is logged as an error on stderr and
  skipped; the run goes on without it.

## Testing a rule pack

Call the engine directly; `select` keeps the built-in rules out of the way:

```python
from toolwise.config import Config
from toolwise.engine import check_server
from toolwise.model import ServerModel, ToolDef

import mycompany_toolwise.rules  # noqa: F401  (registers the rules)


def test_internal_url() -> None:
    server = ServerModel(source="t", tools=[ToolDef(name="x", description="See wiki.corp.internal")])
    result = check_server(server, Config(select=["XC"]))
    assert [f.rule_id for f in result.findings] == ["XC001"]
```
