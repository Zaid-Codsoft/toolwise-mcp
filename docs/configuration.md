# Configuration

toolwise reads `toolwise.toml`, or the `[tool.toolwise]` table of `pyproject.toml`, from the
current folder or the nearest parent. Command line flags win over the file.

```toml
[tool.toolwise]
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
```

## Turning rules off in code

Put a comment on the decorator or def line, or inside the docstring:

```python
@mcp.tool()  # toolwise: disable=TW103,TW104
def ping() -> str: ...
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No finding at or above `fail-on`, and the score is at least `min-score` |
| 1 | Findings or a low score |
| 2 | Bad usage or configuration |
| 3 | The server could not be loaded |
