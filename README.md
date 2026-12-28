# toolwise: linter, validator and auto-fixer for MCP servers

**Check and fix the quality of MCP tool definitions. Like ruff, for MCP servers.**

[![CI](https://github.com/Zaid-Codsoft/toolwise-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Zaid-Codsoft/toolwise-mcp/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/toolwise-mcp?include_prereleases)](https://pypi.org/project/toolwise-mcp/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)

toolwise reads the tools, resources and prompts of a Model Context Protocol (MCP) server, finds the problems that make AI agents pick the wrong tool or call it wrong, fixes the safe ones for you, and gives the server a 0 to 100 score. It works from source on FastMCP and MCP Python SDK servers and on TypeScript or JavaScript servers built with `@modelcontextprotocol/sdk`, and on any MCP server (Go, Rust, anything) over stdio or HTTP. A language server and a VS Code extension show the findings as you type.

LLMs choose tools by reading only their names, descriptions and input schemas. A missing description, an undocumented parameter or a delete tool with no `destructiveHint` means the model guesses. toolwise catches that before you ship.

```bash
pip install toolwise-mcp
toolwise check server.py        # find problems and get a score
toolwise check server.py --fix  # fix the safe ones
```

**Use toolwise when you want to:**

- lint or validate an MCP server before publishing it
- check MCP tool descriptions and input schemas for quality
- improve how well Claude, ChatGPT, Cursor or another MCP client picks your tools
- mark destructive and read-only tools with the right annotations
- find tools so alike that a model cannot choose between them
- check resources, resource templates and prompts, not only tools
- catch hidden instructions or invisible characters in tool descriptions (tool poisoning)
- keep tool definitions within a token budget
- gate pull requests on MCP quality in CI with a GitHub Action, SARIF or pre-commit
- see the problems in your editor as you type (VS Code, or any editor with LSP)
- see what a pull request changed: score 82 -> 87, new and fixed findings
- add your own rules as a plugin package

## Install

```bash
pip install toolwise-mcp            # static checks and --fix
pip install "toolwise-mcp[live]"    # also check a running server (any language)
pip install "toolwise-mcp[llm]"     # also draft new descriptions with --llm-rewrite
pip install "toolwise-mcp[ts]"      # also read TypeScript / JavaScript servers from source
pip install "toolwise-mcp[lsp]"     # also run the language server (toolwise lsp)
```

Extras combine: `pip install "toolwise-mcp[ts,lsp]"`.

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
toolwise check server.py --base origin/main   # what changed since a git ref
toolwise diff old.json new.json          # compare two saved JSON reports
toolwise check --registry io.github.owner/server   # a server from the MCP Registry
```

By default toolwise reads your code with Python's `ast` module. It **never imports or runs your server**, so it is safe to run on any code, in CI, without the server's dependencies. When tools are registered in other modules of your project (a `register_tools(mcp)` function, `mcp.tool(fn)` with an imported function, `Tool.from_function(...)`, `mcp.mount(sub_server)`), toolwise follows those imports too, reading only files inside the project.

Other ways to load tools:

```bash
toolwise check --stdio "node build/index.js"             # a running server, any language
toolwise check --url https://example.com/mcp --header "Authorization=env:MCP_TOKEN"
toolwise check --from-json tools.json                    # a saved tools/list response
toolwise check server.py --import                        # import the module (runs its code)
toolwise check src/index.ts                              # a TypeScript server (ts extra)
toolwise lsp                                             # language server for editors (lsp extra)
```

Live mode only calls `initialize` and the list methods of the capabilities the server advertises: `tools/list`, `resources/list` and `resources/templates/list`, `prompts/list`. It never calls a tool, reads a resource or gets a prompt. A saved JSON file may hold `resources`, `resourceTemplates` and `prompts` lists next to `tools`. Header values given as `env:NAME` are read from the environment and masked in every message.

Example output (shortened):

```text
server.py:12:1   TW101 error    Tool 'run' has no description. An LLM has only its name to decide when to call it.
server.py:17:1   TW401 warning  Tool 'delete_order' looks destructive ('delete') but has no destructiveHint. [safe fix]
server.py:17:18  TW201 error    Parameter 'order_id' of tool 'delete_order' is documented in the docstring but not in the schema. [safe fix]

Score 48/100 for 4 tools. 5 errors, 3 warnings, 0 infos.
Dimensions: purpose 70, parameters 40, usage 85, output 90, behavior 75, conciseness 100, safety 100
```

## TypeScript and JavaScript servers

With the `ts` extra, `toolwise check` reads servers written with `@modelcontextprotocol/sdk` from
source, the same way it reads Python: the files are parsed (with tree-sitter), never built or run.
The loader is picked by the file extension (`.ts`, `.tsx`, `.mts`, `.cts`, `.js`, `.jsx`, `.mjs`,
`.cjs`).

```bash
pip install "toolwise-mcp[ts]"
toolwise check src/index.ts
```

It reads `server.registerTool(name, { title, description, inputSchema, outputSchema, annotations },
handler)`, every overload of the older `server.tool(name, description?, paramsShape?, annotations?,
handler)`, and `resource` / `registerResource` and `prompt` / `registerPrompt`. Parameters come
from zod: `.describe("...")` is the description, `.optional()`, `.nullish()` and `.default(x)`
make a parameter optional, and `z.enum([...])`, `z.literal(x)` and `z.nativeEnum(Enum)` give
the allowed values. Plain JSON Schema objects work too. Strings can be literals, template
literals, `+` concatenations, `[...].join(" ")` and `const` names from the same file or from
another project file. Relative imports (`./tools/echo.js`, which is `tools/echo.ts` on disk) are
followed inside the project (the nearest folder with `package.json`, `tsconfig.json` or `.git`),
never into `node_modules`: named and default imports, re-exports, and CommonJS `require`.

What toolwise cannot read is never reported as missing: a parameter whose schema it cannot read
(an ArkType or Valibot schema, a value built at run time) is left out, and a description it cannot
read turns the description rules off for that tool. Disable a rule for one tool with a
`// toolwise: disable=TW302` comment on the line of the tool name or the line above the call.

`--fix` edits Python only. Findings in TypeScript files say `fix: none`, and `--fix` says so and
changes nothing.

## Comparing

```bash
toolwise check server.py:mcp --base origin/main --fail-on-regression
```

```text
Score 82 -> 87 (+5)

Changed scores:
  tool search_orders: 65 -> 90 (+25)

New findings: 0

Fixed findings: 1
  server.py:27  TW201 error    Parameter 'status' of tool 'search_orders' has no description. ...
```

`--base` reads the target's project at a git ref from git's object store into a temporary folder
and loads it statically, so nothing from the base is checked out, imported or run. It prints the
score change, the change per tool, resource and prompt, and the new and fixed findings (also as
`--format json` or `--format github`). `--fail-on-regression` exits 1 when the score drops or a
new error appears; findings that were already there do not fail the run. `toolwise diff` does
the same for two saved JSON reports. The GitHub Action takes a `base` input and puts the score
change in the job summary. See [docs/ci.md](docs/ci.md#score-change-on-pull-requests).

## Fixing

`--fix` edits your source with libcst, so comments and formatting stay as they are. It only makes changes that cannot change behaviour:

- moves a parameter description from the docstring `Args:` into `Annotated[..., Field(description=...)]` (TW201)
- adds the `destructiveHint` annotation (TW401)
- strips invisible characters from descriptions, parameter descriptions and docstrings (TW403); strings in the function body are never touched

Only the tool's own function is edited, never a helper with the same name. Missing imports are added. If a rewritten file would not parse, nothing is written. `readOnlyHint` (TW402) is never added for you, since a name like `get_or_create_user` can still write.

`--fix-unsafe` also makes fixes that change what the server accepts, and always shows the diff (`--diff --fix-unsafe` shows it without writing):

- changes `status: str` to `status: Literal["open", "shipped", "cancelled"]` when the description lists the values exactly (TW204). Lists of examples ("e.g. 'en', 'fr'"), open lists ("...", "etc") and values inside JSON strings are left alone, and so is a parameter whose default is not one of the values (or is a constant toolwise cannot check).

toolwise never invents text: parameter examples and descriptions are not generated by `--fix`.

`--llm-rewrite` drafts new descriptions for TW101 to TW104 with Claude (`ANTHROPIC_API_KEY`, model from `TOOLWISE_LLM_MODEL`). It shows you exactly which tools and code will be sent and sends nothing until you confirm (or pass `--yes`). Every change is shown as a diff and written only after you confirm. It is never used unless you ask for it.

## Editor support

`toolwise lsp` is a language server (the `lsp` extra). It checks files that define an MCP server
on open, save and as you type, and shows the findings as diagnostics with a link to each rule.
Python files get quick fixes for the safe fixes and a "Fix all safe toolwise problems" action;
every file gets "Disable TWxxx for tool 'name'", which adds the `toolwise: disable` comment.

```bash
pip install "toolwise-mcp[lsp,ts]"
```

A VS Code extension that starts it is in [editors/vscode](editors/vscode) (install it from a
VSIX for now). Neovim, Helix, Zed and other editors only need the command `toolwise lsp`. See
[docs/editors.md](docs/editors.md).

## Rules

| ID | Name | Severity | Fix |
| --- | --- | --- | --- |
| TW101 | missing-description | error | llm |
| TW102 | description-length | warning | llm |
| TW103 | missing-usage-guidance | info | llm |
| TW104 | missing-return-description | warning | llm |
| TW105 | untyped-return | info | none |
| TW106 | missing-error-behavior | info | none |
| TW201 | missing-param-description | error | safe when the docstring documents it |
| TW202 | required-mismatch | error | none |
| TW203 | untyped-param | warning | none |
| TW204 | enum-in-prose | warning | unsafe (`--fix-unsafe`) when the values can be read |
| TW301 | duplicate-tool | error | none |
| TW302 | generic-name | warning | none |
| TW303 | inconsistent-naming | info | none |
| TW304 | token-budget | warning | none |
| TW305 | overlapping-tools | warning | none |
| TW401 | missing-destructive-hint | warning | safe |
| TW402 | missing-readonly-hint | info | none |
| TW403 | hidden-instructions | error | safe for invisible characters |
| TW501 | resource-missing-description | warning | none |
| TW502 | template-params-undocumented | info | none |
| TW511 | prompt-missing-description | warning | none |
| TW512 | prompt-argument-missing-description | info | none |

Each rule, with bad and good examples, is in [docs/rules.md](docs/rules.md). That file is generated from the code and CI fails if it is out of date.

Disable a rule for one tool with a comment on the decorator or `def` line, or in its docstring:

```python
@mcp.tool()
def run(code: str) -> str:  # toolwise: disable=TW302
    ...
```

## Score

Each tool starts at 100 and loses 25 per error, 10 per warning and 3 per info. The server score is the average over tools, minus server-wide findings. The score is also split into seven dimensions: purpose, parameters, usage, output, behavior, conciseness and safety.

Resources and prompts are scored the same way, each on its own, but they can only lower the server score: the total drops by the average points they lost, weighted by their share of all tools, resources and prompts. Well-written prompts never hide badly described tools, and a server with only tools scores as before.

## Configure

See [docs/configuration.md](docs/configuration.md). Short version:

```toml
[tool.toolwise]
target = "my_package.server:mcp"
min-score = 80
fail-on = "error"
ignore = ["TW303"]
preset = "recommended"   # or "strict" / "minimal"
```

Exit codes: 0 clean, 1 findings or low score, 2 usage or config error, 3 server could not be loaded.

## CI

```yaml
- uses: Zaid-Codsoft/toolwise-mcp@main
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

A rule pack is a Python package that registers rules through the `toolwise.rules` entry point
group. Once installed, its rules run with the built-in ones, show in `toolwise rules` and every
report, and work with `--select`, `--ignore` and disable comments. A rule that crashes is
reported under `internal_errors` and the other rules still run.
[examples/toolwise-plugin-example](examples/toolwise-plugin-example) is a complete one with two
rules and tests. See [docs/writing-rules.md](docs/writing-rules.md).

## Tested on real servers

toolwise has been run on servers from awslabs/mcp, modelcontextprotocol/servers (Python and TypeScript), the fastmcp examples and the TypeScript SDK examples. Scores, findings and the false positives this fixed are in [docs/real-world-results.md](docs/real-world-results.md).

The [scoreboard](docs/scoreboard.md) scores 29 servers from these repositories every week, from
their latest commit ([JSON](docs/scoreboard.json)). A score describes how clearly the tools are
described for an LLM, not how good the server is.

## Registries

`toolwise check --registry io.github.owner/server` looks a server up in the official MCP
Registry. A remote with an https streamable HTTP URL is checked in live mode (list methods
only); otherwise toolwise prints how to check the server from its repository or package.
[docs/registries.md](docs/registries.md) shows how a registry or marketplace can run toolwise
on submissions in CI.

## FAQ

**What is an MCP linter?**
A tool that checks the tool definitions of a Model Context Protocol server (names, descriptions, input schemas, annotations) for problems that confuse AI agents, the way ruff or eslint check code. toolwise is one, and it also fixes what it safely can.

**How do I validate my MCP server?**
Run `toolwise check server.py` for a FastMCP or MCP Python SDK server, or `toolwise check --stdio "node build/index.js"` for a server in any language. Exit code 0 means it passed.

**How do I write good MCP tool descriptions?**
Say what the tool does, when to use it, and what it returns, and describe every parameter with an example. toolwise rules TW101 to TW104 and TW201 check exactly this. See [docs/rules.md](docs/rules.md) for bad and good examples.

**Does toolwise run my server code?**
No. By default it parses your code with Python's `ast` module (tree-sitter for TypeScript) and never imports it. The language server works the same way. `--import` and live mode are opt-in. Live mode only lists tools, resources and prompts; it never calls a tool, reads a resource or gets a prompt.

**Does it work with TypeScript or other MCP SDKs?**
Yes. TypeScript and JavaScript servers built with `@modelcontextprotocol/sdk` are read from source with `pip install "toolwise-mcp[ts]"` and `toolwise check src/index.ts`. Servers in any other language work through live mode (`--stdio` or `--url`) or a saved `tools/list` response (`--from-json`). Source fixes are for Python.

**Does it work in my editor?**
Yes: `toolwise lsp` is a language server, and [editors/vscode](editors/vscode) is a VS Code extension built on it. See [docs/editors.md](docs/editors.md).

**Can it detect tool poisoning or prompt injection in tool descriptions?**
Rule TW403 flags invisible Unicode characters and instruction-like text such as "ignore previous instructions" in descriptions, and `--fix` strips the invisible characters.

**Does it need an API key?**
No. Everything works offline. Only the optional `--llm-rewrite` needs `ANTHROPIC_API_KEY`.

**Is there a list of scores for public MCP servers?**
Yes, the [scoreboard](docs/scoreboard.md), refreshed weekly. It ranks how clearly tools are described for an LLM, not whether a server works or is safe.

**How is the score calculated?**
See the Score section above. Each finding costs points by severity, and the score is split into seven dimensions such as purpose, parameters and safety.

## Using toolwise with AI coding agents

If an AI coding agent writes your MCP server, tell it to run toolwise. Ready-made instructions are in [integrations/](integrations/): an `AGENTS.md` snippet, a Cursor rule and a skill file. See [docs/ai-agents.md](docs/ai-agents.md).

## Roadmap

What comes next is in [ROADMAP.md](ROADMAP.md).

## License

Apache 2.0
