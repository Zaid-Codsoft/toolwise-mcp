# Configuration

toolwise reads `toolwise.toml`, or the `[tool.toolwise]` table of `pyproject.toml`, from the
current folder or the nearest parent. Command line flags win over the file.

```toml
[tool.toolwise]
preset = "recommended"                  # recommended (default) | strict | minimal
target = "src/myserver/server.py:mcp"   # what `toolwise check` runs on with no argument
select = ["TW1", "TW2", "TW4"]          # rule ids or prefixes; default is every rule
ignore = ["TW303"]
fail-on = "error"                       # error | warning | info: lowest severity that fails
min-score = 80                          # fail when the score is below this
description-length = { min = 20, max = 1024 }   # TW102
token-budget = 8000                     # TW304

[tool.toolwise.severity]                # change the severity of single rules
TW103 = "warning"
TW402 = "error"

[tool.toolwise.rule-options.EX002]      # options for one rule, read by plugin rules
max-tools = 30
```

`rule-options` passes any table to the rule with that id as `ctx.options` (see
[writing-rules.md](writing-rules.md)). Built-in rules use `description-length` and
`token-budget` instead.

## Presets

A preset is a starting point. Anything else you set in the file, and any command line flag,
wins over it.

| Preset | What it does |
| --- | --- |
| `recommended` | The default: every rule at its default severity, fail on errors, no minimum score. |
| `strict` | `fail-on = "warning"`, `min-score = 85`, and TW103, TW104 and TW402 become warnings. |
| `minimal` | Only the rules that are errors by default, plus TW401 and TW403. Good for adding toolwise to an old server without a wall of findings. |

```toml
[tool.toolwise]
preset = "strict"
min-score = 80                  # overrides the preset's 85
severity = { TW402 = "info" }   # overrides the preset for this rule
```

With `minimal`, `select` still works: if you list rules there, exactly those run.

## Turning rules off in code

Put a comment on the decorator or def line, or inside the docstring:

```python
@mcp.tool()  # toolwise: disable=TW103,TW104
def ping() -> str: ...
```

The same comment works on `@mcp.resource(...)` and `@mcp.prompt()` functions, for the TW5xx
rules.

## Fixes

| Flag | What it does |
| --- | --- |
| `--diff` | Show the safe fixes as a diff on stderr; write nothing. |
| `--fix` | Apply the safe fixes. They change only descriptions, annotations and invisible characters. |
| `--fix-unsafe` | Apply the safe fixes and the ones that change types (TW204: `str` to `Literal[...]`), and show the diff. With `--diff`, only show it. |

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No finding at or above `fail-on`, and the score is at least `min-score` |
| 1 | Findings or a low score |
| 2 | Bad usage or configuration |
| 3 | The server could not be loaded |
