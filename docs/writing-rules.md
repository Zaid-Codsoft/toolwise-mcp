# Writing your own rules

Rules are plain functions registered with a decorator. Ship them in any package and expose them
through the `toolwise.rules` entry point group:

```toml
# your package's pyproject.toml
[project.entry-points."toolwise.rules"]
mycompany = "mycompany_toolwise.rules"
```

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
    if ".corp.internal" in tool.description:
        yield ctx.finding("Description mentions an internal host.", tool=tool)
```

Use your own prefix (not `TW`) so ids never clash. `server_rule` works the same way but gets the
whole `ServerModel`. `resource_rule` and `prompt_rule` run once per resource (or resource
template) and once per prompt, and get a `ResourceDef` or `PromptDef`; pass it to
`ctx.finding(..., resource=resource)` or `ctx.finding(..., prompt=prompt)`. A rule that raises is reported under `internal_errors` and does not stop the run. A plugin that fails to import is reported as a warning on stderr.
