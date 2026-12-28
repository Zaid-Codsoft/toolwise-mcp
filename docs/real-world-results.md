# toolwise on real MCP servers

We ran toolwise (static mode, default rules) on 18 open source MCP server files to find false
positives before 1.0.0. The results below are from toolwise 1.0.0. This page lists what we ran, what we fixed in toolwise because of it,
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
pip install toolwise-mcp
toolwise check path/to/server.py --format json
```

## False positives found and fixed

Each of these produced wrong findings on real servers. All are fixed, with tests.

| Pattern in the server | Wrong result before | Fix |
| --- | --- | --- |
| `description=SOME_CONSTANT` defined at module level | TW101 "no description" | module-level string constants, `+`, `textwrap.dedent`, `.strip()` and f-strings are read |
| `from fastmcp import FastMCP` with an `Args:` docstring | TW201 "documented in the docstring but not in the schema" | standalone FastMCP copies Google, NumPy and Sphinx docstring params into the schema, so toolwise now counts them for that framework (the official SDK does not) |
| `RepoPath = Annotated[str, Field(description=...)]` used as a type | TW201 "no description" | module-level type aliases are followed |
| `annotations=READ_ONLY` with `ToolAnnotations(read_only_hint=True)` | TW401/TW402 missing hints | annotation constants are followed and snake_case keys are understood |
| `annotations=writes(destructive=True)` (built by a helper) | TW401 missing destructiveHint | annotations built at runtime are treated as unknown, and the hint rules skip them |
| `ctx: Optional[Context] = None` | TW201 on `ctx` | Context is recognised inside `Optional`, `| None`, `Union` and `Annotated` |
| `mcp.tool(fn)` / `mcp.add_tool(fn)` instead of a decorator | tool not found | call registration is supported, also for functions imported from other modules |
| Standalone `fastmcp` docstring with `Args:` / `Returns:` sections | TW102 counted the whole docstring | the description is the text before the first section, as fastmcp sends it |
| Tools registered from other modules: `register(mcp)`, classes calling `mcp.tool(self.method)`, `Tool.from_function(...)` objects, `mcp.mount(sub_server)`, loops over `module.__all__` | "No tools found" | imports inside the project are followed (static, never into site-packages) |

## Results

| Server | Tools | Score | Errors | Most common findings |
| --- | ---: | ---: | ---: | --- |
| awslabs amazon-translate-mcp-server | 19 | 92 | 0 | TW103, TW402, TW104 |
| awslabs roda-mcp-server | 10 | 92 | 0 | TW103, TW402, TW204 |
| awslabs aws-support-mcp-server | 11 | 90 | 0 | TW103, TW402, TW104 |
| awslabs aws-bedrock-custom-model-import-mcp-server | 6 | 88 | 0 | TW102, TW402, TW103 |
| awslabs document-loader-mcp-server | 3 | 88 | 0 | TW103, TW402, TW104 |
| servers mcp_server_time | 3 | 87 | 0 | TW103, TW104 |
| awslabs db2-mcp-server | 5 | 86 | 0 | TW103, TW104, TW402 |
| servers mcp_server_git | 15 | 86 | 0 | TW103, TW104, TW102 |
| awslabs amazon-keyspaces-mcp-server | 6 | 85 | 0 | TW103, TW104, TW402 |
| awslabs aws-iac-mcp-server | 8 | 85 | 0 | TW102, TW402, TW103 |
| awslabs aws-network-mcp-server | 27 | 83 | 0 | TW402, TW102, TW204 |
| awslabs aws-api-mcp-server | 3 | 82 | 1 | TW102, TW403 |
| awslabs billing-cost-management-mcp-server | 50 | 81 | 0 | TW103, TW402, TW204 |
| servers mcp_server_fetch | 1 | 77 | 0 | TW103, TW104, TW302 |
| awslabs aws-iot-sitewise-mcp-server | 73 | 61 | 110 | TW201, TW103, TW402 |
| fastmcp example custom_tool_serializer_decorator.py | 2 | 94 | 0 | TW103, TW402 |
| fastmcp example config_server.py | 2 | 73 | 1 | TW103, TW104, TW402 |
| fastmcp example complex_inputs.py | 1 | 37 | 2 | TW201, TW103, TW104 |

All 18 files load in static mode. Four awslabs servers register their tools from other modules:
bedrock-custom-model-import (classes that call `mcp.tool(self.method)`), iot-sitewise
(`Tool.from_function` objects added in a loop), network (a loop over each module's `__all__`) and
billing-cost-management (29 mounted sub-servers). toolwise follows the imports to the real files,
so findings point at the line where each tool is defined.

The iot-sitewise errors are real: its parameters are documented in `Args:` docstrings, but it uses
the official SDK's FastMCP, which does not copy docstring parameters into the input schema, so the
model sees no parameter descriptions. `toolwise check --fix` moves all 110 into
`Annotated[..., Field(description=...)]` across the tool files, and the score goes from 61 to 84.

## What the findings say

- **TW103 (no "when to use it")** is the most common finding. Most descriptions say what a tool
  does but not when a model should pick it over a similar one.
- **TW104 (return value not described)** comes next. Models plan better when they know what comes back.
- **TW201 on iot-sitewise**: 110 parameters are documented only in `Args:` docstrings. The server
  uses the official SDK's FastMCP, which sends the docstring as the description but does not copy
  parameter descriptions into the input schema, so clients see the parameters without them.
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

- Run this on more servers. Found a wrong finding on your server?
  [Open an issue](https://github.com/Zaid-Codsoft/toolwise-mcp/issues).
