# toolwise

**Check and fix the quality of MCP tool definitions. Like ruff, for MCP servers.**

LLMs pick tools by reading their names, descriptions and input schemas. When a description is missing, a parameter is undocumented or a destructive tool is not marked, the model picks the wrong tool or calls it wrong. toolwise finds those problems in your FastMCP or MCP Python SDK server before you ship it, fixes the mechanical ones for you, and gives the server a 0 to 100 score.

## Install

```bash
pip install toolwise-mcp            # static checks and --fix
pip install "toolwise-mcp[live]"    # also check a running server (any language)
pip install "toolwise-mcp[llm]"     # also draft new descriptions with --llm-rewrite
```

From source:

```bash
git clone https://github.com/Zaid-Codsoft/toolwise-mcp
cd toolwise-mcp
pip install -e ".[dev]"
```

## Use

```bash
toolwise check server.py                 # a file
toolwise check server.py:mcp             # a file and the server instance in it
toolwise check my_package.server:mcp     # a module path (looked up in ., src/ and sys.path)
toolwise check server.py --diff          # show the safe fixes (on stderr, as a git diff)
toolwise check server.py --fix           # apply them
toolwise check server.py --format sarif  # also: text (default), json, github
toolwise score server.py                 # just the score and its dimensions
toolwise badge server.py -o badge.svg
toolwise rules                           # list all rules
toolwise explain TW201
toolwise init server.py:mcp              # write [tool.toolwise] and a pre-commit hook
```

By default toolwise reads your code with Python's `ast` module. It **never imports or runs your server**, so it is safe to run on any code, in CI, without the server's dependencies.

Other ways to load tools:

```bash
toolwise check --stdio "node build/index.js"             # a running server, any language
toolwise check --url https://example.com/mcp --header "Authorization=env:MCP_TOKEN"
toolwise check --from-json tools.json                    # a saved tools/list response
toolwise check server.py --import                        # import the module (runs its code)
```

Live mode only calls `initialize` and `tools/list`. It never calls a tool. Header values given as `env:NAME` are read from the environment and masked in every message.

Example output (shortened):

```text
server.py:12:1   TW101 error    Tool 'run' has no description. An LLM has only its name to decide when to call it.
server.py:17:1   TW401 warning  Tool 'delete_order' looks destructive ('delete') but has no destructiveHint. [safe fix]
server.py:17:18  TW201 error    Parameter 'order_id' of tool 'delete_order' is documented in the docstring but not in the schema. [safe fix]

Score 48/100 for 4 tools. 5 errors, 3 warnings, 0 infos.
Dimensions: purpose 70, parameters 40, usage 85, output 90, behavior 75, conciseness 100, safety 100
```

## Fixing

`--fix` edits your source with libcst, so comments and formatting stay as they are. It only makes changes that cannot change behaviour:

- moves a parameter description from the docstring `Args:` into `Annotated[..., Field(description=...)]` (TW201)
- adds the `destructiveHint` annotation (TW401)
- strips invisible characters from descriptions, parameter descriptions and docstrings (TW403); strings in the function body are never touched

Only the tool's own function is edited, never a helper with the same name. Missing imports are added. If a rewritten file would not parse, nothing is written. `readOnlyHint` (TW402) is never added for you, since a name like `get_or_create_user` can still write.

`--llm-rewrite` drafts new descriptions for TW101 to TW104 with Claude (`ANTHROPIC_API_KEY`, model from `TOOLWISE_LLM_MODEL`). It shows you exactly which tools and code will be sent and sends nothing until you confirm (or pass `--yes`). Every change is shown as a diff and written only after you confirm. It is never used unless you ask for it.

## Rules

| ID | Name | Severity | Fix |
| --- | --- | --- | --- |
| TW101 | missing-description | error | llm |
| TW102 | description-length | warning | llm |
| TW103 | missing-usage-guidance | info | llm |
| TW104 | missing-return-description | warning | llm |
| TW201 | missing-param-description | error | safe when the docstring documents it |
| TW202 | required-mismatch | error | none |
| TW203 | untyped-param | warning | none |
| TW204 | enum-in-prose | warning | none |
| TW301 | duplicate-tool | error | none |
| TW302 | generic-name | warning | none |
| TW303 | inconsistent-naming | info | none |
| TW304 | token-budget | warning | none |
| TW401 | missing-destructive-hint | warning | safe |
| TW402 | missing-readonly-hint | info | none |
| TW403 | hidden-instructions | error | safe for invisible characters |

Each rule, with bad and good examples, is in [docs/rules.md](docs/rules.md). That file is generated from the code and CI fails if it is out of date.

Disable a rule for one tool with a comment on the decorator or `def` line, or in its docstring:

```python
@mcp.tool()
def run(code: str) -> str:  # toolwise: disable=TW302
    ...
```

## Score

Each tool starts at 100 and loses 25 per error, 10 per warning and 3 per info. The server score is the average over tools, minus server-wide findings. The score is also split into seven dimensions: purpose, parameters, usage, output, behavior, conciseness and safety.

## Configure

See [docs/configuration.md](docs/configuration.md). Short version:

```toml
[tool.toolwise]
target = "my_package.server:mcp"
min-score = 80
fail-on = "error"
ignore = ["TW303"]
```

Exit codes: 0 clean, 1 findings or low score, 2 usage or config error, 3 server could not be loaded.

## CI

```yaml
- uses: Zaid-Codsoft/toolwise-mcp@v1.0.0rc1
  with:
    target: src/server.py:mcp
    args: --min-score 80
    sarif: true
```

Annotations on the pull request, the score in the job summary, and SARIF for the Security tab. Baselines, pre-commit and other CI systems are in [docs/ci.md](docs/ci.md).

## Python API

```python
from toolwise.api import check

result = check("server.py:mcp")
print(result.score.total, [f.rule_id for f in result.findings])
```

## Your own rules

Plugins register rules through the `toolwise.rules` entry point group. See [docs/writing-rules.md](docs/writing-rules.md).

## License

Apache 2.0
