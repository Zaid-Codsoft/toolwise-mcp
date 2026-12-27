# toolwise

**Check and fix the quality of MCP tool definitions. Like ruff, for MCP servers.**

LLMs pick tools by reading their names, descriptions and input schemas. When a description is missing, a parameter is undocumented or a destructive tool is not marked, the model picks the wrong tool or calls it wrong. toolwise finds those problems in your FastMCP / MCP Python SDK server before you ship it, and gives the server a 0 to 100 score.

> Status: early development (v0.1). The checks below work today; auto-fix, live mode, SARIF and the GitHub Action are on the roadmap.

## Install

```bash
pip install toolwise-mcp
```

Until the first PyPI release, install from source:

```bash
git clone https://github.com/Zaid-Codsoft/toolwise-mcp
cd toolwise-mcp
pip install -e ".[dev]"
```

## Use

```bash
toolwise check my_server.py            # a file
toolwise check my_server.py:mcp        # a file and the FastMCP instance in it
toolwise check my_package.server:mcp   # a module path (looked up in ., src/ and sys.path)
toolwise check my_server.py --format json
toolwise rules                         # list all rules
toolwise explain TW201                 # explain one rule
```

toolwise reads your code with Python's `ast` module. It **never imports or runs your server**, so it is safe to run on any code, in CI, without installing the server's dependencies.

Example output (shortened):

```text
server.py:12:1   TW101 error    Tool 'run' has no description. An LLM has only its name to decide when to call it. Add a docstring or description=.
server.py:17:1   TW401 warning  Tool 'delete_order' looks destructive ('delete') but has no destructiveHint. Clients use it to ask the user before running the tool. Add annotations={'destructiveHint': True}.
server.py:17:18  TW201 error    Parameter 'order_id' of tool 'delete_order' is documented in the docstring but not in the schema, so clients never see it. Move it into Annotated[..., Field(description=...)].

Score 48/100 for 4 tools. 5 errors, 3 warnings, 0 infos.
```

The JSON output (`--format json`) marks each finding with `fix`: `safe` (toolwise will fix it automatically once `--fix` lands), `llm` (needs new wording) or `none`.

## Rules (v0.1)

| ID | Name | Severity | What it catches |
| --- | --- | --- | --- |
| TW101 | missing-description | error | Tool with no docstring and no `description=` |
| TW102 | description-length | warning | Description under 20 or over 1,024 characters (configurable) |
| TW201 | missing-param-description | error | Parameter with no description in the input schema |
| TW301 | duplicate-tool | error | Two tools registered under the same name |
| TW302 | generic-name | warning | Bare generic names such as `run`, `get`, `query` |
| TW401 | missing-destructive-hint | warning | Destructive verb in the name (delete, drop, send, pay...) and no `destructiveHint` |

Disable a rule for one tool with a comment on the decorator or `def` line, or in its docstring:

```python
@mcp.tool()
def run(code: str) -> str:  # toolwise: disable=TW302
    ...
```

## Configure

In `pyproject.toml` (or a `toolwise.toml` without the `[tool.toolwise]` header):

```toml
[tool.toolwise]
target = "my_package.server:mcp"
min-score = 80          # exit 1 if the score is lower
fail-on = "error"       # lowest severity that fails the run: error, warning or info
select = ["TW1", "TW2"] # only these rules or prefixes
ignore = ["TW302"]
severity = { TW102 = "info" }

[tool.toolwise.description-length]
min = 30
max = 800
```

Command line options override the file: `--min-score`, `--fail-on`, `--select`, `--ignore`, `--config`.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No failing findings and the score meets `min-score` |
| 1 | Findings at or above `fail-on`, or score below `min-score` |
| 2 | Usage or config error |
| 3 | Could not find or parse the target |

## Roadmap

- `--fix` for safe fixes (copy docstring parameter docs into `Field(description=...)`, add `destructiveHint` and `readOnlyHint`)
- Live mode: check any running server over stdio or Streamable HTTP, in any language
- More rules: required/schema mismatch, enums written in prose, return value docs, hidden characters, token budget
- SARIF output, GitHub Action, pre-commit hook
- Opt-in LLM rewrite of weak descriptions
- Score dimensions aligned with Glama's Tool Definition Quality Score

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Issues and pull requests are welcome.

## License

Apache-2.0
