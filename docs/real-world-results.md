# toolwise on real MCP servers

We ran toolwise 1.0.0rc1 (static mode, default rules) on 18 open source MCP server files to find
false positives before 1.0.0. This page lists what we ran, what we fixed in toolwise because of it,
and what the servers scored.

Scores are a snapshot of each repository at the commit below. They say how clearly the tools are
described for an LLM, not whether the server works well. Several of these servers are written with
care and still score below 90, mostly because their descriptions do not say when to use a tool or
what it returns.

## What we ran

| Repository | Commit |
| --- | --- |
| [awslabs/mcp](https://github.com/awslabs/mcp) | `5ec2f2d` |
| [modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) | `aeb33c4` |
| [jlowin/fastmcp](https://github.com/jlowin/fastmcp) (examples) | `3b5c5fe` |

```bash
pip install --pre toolwise-mcp
toolwise check path/to/server.py --format json
```

## False positives found and fixed

Each of these produced wrong findings on real servers. All are fixed in the next release, with
tests.

| Pattern in the server | Wrong result before | Fix |
| --- | --- | --- |
| `description=SOME_CONSTANT` defined at module level | TW101 "no description" | module-level string constants, `+`, `textwrap.dedent`, `.strip()` and f-strings are read |
| `from fastmcp import FastMCP` with an `Args:` docstring | TW201 "documented in the docstring but not in the schema" | standalone FastMCP copies Google, NumPy and Sphinx docstring params into the schema, so toolwise now counts them for that framework (the official SDK does not) |
| `RepoPath = Annotated[str, Field(description=...)]` used as a type | TW201 "no description" | module-level type aliases are followed |
| `annotations=READ_ONLY` with `ToolAnnotations(read_only_hint=True)` | TW401/TW402 missing hints | annotation constants are followed and snake_case keys are understood |
| `annotations=writes(destructive=True)` (built by a helper) | TW401 missing destructiveHint | annotations built at runtime are treated as unknown, and the hint rules skip them |
| `ctx: Optional[Context] = None` | TW201 on `ctx` | Context is recognised inside `Optional`, `| None`, `Union` and `Annotated` |
| `mcp.tool(fn)` / `mcp.add_tool(fn)` instead of a decorator | tool not found | call registration is supported for functions in the same file |

## Results

| Server | Tools | Score | Errors | Most common findings |
| --- | ---: | ---: | ---: | --- |
| awslabs amazon-translate-mcp-server | 19 | 92 | 0 | TW103, TW402, TW104 |
| awslabs aws-support-mcp-server | 11 | 90 | 0 | TW103, TW402, TW104 |
| awslabs roda-mcp-server | 10 | 89 | 0 | TW103, TW402, TW102 |
| awslabs document-loader-mcp-server | 3 | 88 | 0 | TW103, TW402, TW104 |
| servers mcp_server_time | 3 | 87 | 0 | TW103, TW104 |
| awslabs db2-mcp-server | 5 | 86 | 0 | TW103, TW104, TW402 |
| servers mcp_server_git | 15 | 86 | 0 | TW103, TW104, TW102 |
| awslabs amazon-keyspaces-mcp-server | 6 | 85 | 0 | TW103, TW104, TW402 |
| awslabs aws-iac-mcp-server | 8 | 85 | 0 | TW102, TW402, TW103 |
| awslabs aws-api-mcp-server | 3 | 82 | 1 | TW102, TW403 |
| servers mcp_server_fetch | 1 | 77 | 0 | TW103, TW104, TW302 |
| fastmcp example custom_tool_serializer_decorator.py | 2 | 94 | 0 | TW103, TW402 |
| fastmcp example config_server.py | 2 | 73 | 1 | TW103, TW104, TW402 |
| fastmcp example complex_inputs.py | 1 | 37 | 2 | TW201, TW103, TW104 |

Four awslabs servers (bedrock-custom-model-import, iot-sitewise, network, billing-cost-management)
register their tools from other modules, in a loop or through `mount`. Static mode reads one file
and does not follow imports, so it reports "No tools found" with exit code 3 instead of a false
score of 100. For these, use `--import` or live mode (`--stdio`).

## What the findings say

- **TW103 (no "when to use it")** is the most common finding. Most descriptions say what a tool
  does but not when a model should pick it over a similar one.
- **TW104 (return value not described)** comes next. Models plan better when they know what comes back.
- **TW402 (no readOnlyHint)** appears on most read-style tools (`list_`, `get_`, `describe_`).
  Without the hint, clients can't run safe tools without asking.
- **TW102 (description too long)**: three aws-api tool descriptions are 1,069 to 2,841
  characters. They are sent with every request.
- **TW403** flagged one description that tells the model "you MUST always call this tool". Here
  it is usage guidance from the authors, not an attack, but the same wording is how tool poisoning
  steers a model to one tool, so toolwise reports it for a person to review.
- The well-documented servers (git, time, fetch) have **no errors**: every parameter has a
  description. Parameter descriptions were the most common problem before these fixes, and almost
  all of those were false positives.

## Next

- Follow imports inside the same package, so servers that register tools from other modules can
  be read without `--import`.
- Run this again on more servers before 1.0.0. Found a wrong finding on your server?
  [Open an issue](https://github.com/Zaid-Codsoft/toolwise-mcp/issues).
