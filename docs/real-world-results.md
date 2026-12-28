# toolwise on real MCP servers

We ran toolwise (static mode, default rules) on 18 open source MCP server files to find false
positives before 1.0.0. The results below are from toolwise 1.0.0, with all 22 rules (the
resource, prompt, output schema, error behaviour and overlap rules included). This page lists what we ran, what we fixed in toolwise because of it,
and what the servers scored. TypeScript servers are in [their own section](#typescript-servers).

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
| `description="text " + IMPORTED_CONSTANT + " text"` (billing-cost-management) | the docstring ("FastMCP wrapper for ...") was taken as the description, so TW305 saw 8 pairs of near-identical tools | UPPER_CASE string constants imported from project files are read, unknown parts of `+` are kept as `...` |
| Templated descriptions: "Gets detailed information about a keyspace" / "... about a table", "Associate ..." / "Disassociate ..." | TW305 overlapping tools | a pair is not reported when the differing word is in the tool names or is an opposite (un-, dis-, de-, re-, in-) |
| Write verb later in the name: `get_metadata_transfer_job`, `describe_create_case_options` | TW106 on read tools | only the verb that starts the name counts (after `batch_` / `bulk_`) |
| `create_timestamp_range`, "Create a formatted timestamp range" | TW106 on a pure helper | descriptions that say the tool formats or calculates are skipped |
| "Language code (e.g., 'en', 'es', 'fr')" (amazon-translate, roda) | TW204 enum-in-prose | example lists are not allowed values; `--fix-unsafe` also skips open lists ("...", "etc") and values inside JSON strings |

## Results

| Server | Tools | Resources | Prompts | Score | Errors | Most common findings |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| awslabs roda-mcp-server | 10 | 0 | 0 | 94 | 0 | TW103, TW402, TW204 |
| awslabs amazon-translate-mcp-server | 19 | 0 | 0 | 90 | 0 | TW105, TW103, TW402 |
| awslabs aws-bedrock-custom-model-import-mcp-server | 6 | 0 | 6 | 88 | 0 | TW102, TW402, TW103 |
| awslabs document-loader-mcp-server | 3 | 0 | 0 | 88 | 0 | TW103, TW402, TW104 |
| servers mcp_server_time | 3 | 0 | 0 | 87 | 0 | TW103, TW104 |
| awslabs aws-support-mcp-server | 11 | 1 | 0 | 86 | 0 | TW105, TW103, TW402 |
| servers mcp_server_git | 15 | 0 | 2 | 86 | 0 | TW103, TW104, TW106 |
| awslabs amazon-keyspaces-mcp-server | 6 | 0 | 0 | 85 | 0 | TW103, TW104, TW402 |
| awslabs aws-iac-mcp-server | 8 | 0 | 0 | 85 | 0 | TW102, TW402, TW103 |
| awslabs db2-mcp-server | 5 | 0 | 0 | 85 | 0 | TW103, TW104, TW402 |
| awslabs aws-api-mcp-server | 3 | 0 | 0 | 81 | 1 | TW102, TW105, TW403 |
| awslabs aws-network-mcp-server | 27 | 0 | 0 | 80 | 0 | TW105, TW402, TW102 |
| servers mcp_server_fetch | 1 | 0 | 1 | 77 | 0 | TW103, TW104, TW302 |
| awslabs billing-cost-management-mcp-server | 50 | 0 | 0 | 71 | 0 | TW105, TW102, TW103 |
| awslabs aws-iot-sitewise-mcp-server | 73 | 0 | 5 | 58 | 110 | TW201, TW105, TW103 |
| fastmcp example custom_tool_serializer_decorator.py | 2 | 0 | 0 | 91 | 0 | TW103, TW105, TW402 |
| fastmcp example config_server.py | 2 | 0 | 0 | 73 | 1 | TW103, TW104, TW201 |
| fastmcp example complex_inputs.py | 1 | 0 | 0 | 37 | 2 | TW201, TW103, TW104 |

Compared with the tools-only run before the 1.0.0 rule additions, most scores move by 0 to 4
points, almost all from TW105 (an info). Two move more, for real reasons: billing-cost-management
drops from 81 to 71 because its tools now get their real `description=` text (the loader fix
above), and 41 of those descriptions are over 1,024 characters (TW102); roda rises from 92 to 94
because two example lists are no longer taken for enums.

All 18 files load in static mode. Four awslabs servers register their tools from other modules:
bedrock-custom-model-import (classes that call `mcp.tool(self.method)`), iot-sitewise
(`Tool.from_function` objects added in a loop), network (a loop over each module's `__all__`) and
billing-cost-management (29 mounted sub-servers). toolwise follows the imports to the real files,
so findings point at the line where each tool is defined.

The iot-sitewise errors are real: its parameters are documented in `Args:` docstrings, but it uses
the official SDK's FastMCP, which does not copy docstring parameters into the input schema, so the
model sees no parameter descriptions. `toolwise check --fix` moves all 110 into
`Annotated[..., Field(description=...)]` across the tool files, and the score goes from 58 to 79
(80 with `--fix-unsafe`, which also turns one "Valid values: ALL, PENDING, ..." filter into a
`Literal`).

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

## The 1.0.0 rules on these servers

Every new finding type was spot-checked by reading the source of at least three instances.

- **TW105 (untyped return)**: 182 tools, info. 177 of them return `Dict[str, Any]` or `dict[str, Any]` (for example
  amazon-translate `translate_text`, network `get_cwan`), so clients get an output schema that
  only says "an object". Servers that return models (git `DiffSummary`, time `TimeResult`,
  document-loader `DocumentReadResponse`) have none.
- **TW106 (no failure behaviour)**: 36 tools, info, such as amazon-translate
  `create_terminology`, support `add_communication_to_case` and git `commit`: each changes
  something and its description never says what happens when it fails. The first version also
  flagged sitewise `create_timestamp_range`, which only formats a value; that is fixed.
- **TW305 (overlapping tools)**: no findings after the fixes above. The 16 pairs it first reported
  were all false positives: 8 from the description loader bug, 8 from templated descriptions
  whose differing word is in the names or is an opposite.
- **TW501 / TW502 / TW511 / TW512 (resources and prompts)**: 14 prompts and 1 resource were
  found (bedrock, sitewise, support, fetch, git). The only findings are 5 TW512 on sitewise:
  its prompts document arguments in `Args:` docstrings, which the official SDK does not copy
  into `prompts/list`, so clients show them without descriptions (the same cause as its TW201).
- **`--fix-unsafe` (TW204)**: 13 parameters can be turned into `Literal[...]`, for example
  billing `free-tier-usage` `operation` and network `get_tgw_routes` `route_state`. Four of the
  lists (those two, billing `sp-performance` `operation` and document-loader `file_type`) were
  checked against the code that handles the values, and all matched it exactly. The fixed files
  compile.

## TypeScript servers

toolwise 1.0.0 also reads TypeScript and JavaScript servers from source (`pip install
"toolwise-mcp[ts]"`). We ran it on the four TypeScript servers in modelcontextprotocol/servers
and on the 35 example servers of the official TypeScript SDK, without building or running any
of them.

| Repository | Commit |
| --- | --- |
| [modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) | `aeb33c4` |
| [modelcontextprotocol/typescript-sdk](https://github.com/modelcontextprotocol/typescript-sdk) (examples) | `09a097d` |

```bash
toolwise check src/everything/index.ts
```

| Server | Tools | Resources | Prompts | Score | Errors | Most common findings |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| servers sequentialthinking | 1 | 0 | 0 | 100 | 0 | none |
| servers filesystem | 18 | 1 | 0 | 97 | 0 | TW103, TW502, TW106 |
| servers memory | 9 | 1 | 0 | 97 | 0 | TW103, TW106 |
| servers everything | 25 | 6 | 4 | 90 | 0 | TW103, TW104, TW106 |
| typescript-sdk examples (31 that register tools, resources or prompts) | 59 | 10 | 4 | 37 to 100 | 29 | TW103, TW104, TW201 |

The four servers in modelcontextprotocol/servers register their tools in different ways, and
all of them load: everything calls `registerTools(server)` from `tools/index.ts`, which calls
one `register...Tool(server)` function per file, each with `const name` and `const config`
objects; filesystem builds its input schemas with a helper (`jsonSchema2020(Args.shape)`) and
its parameters with another (`pathArg("The file to read")`, whose description is a template
literal). toolwise follows the relative imports (`./tools/echo.js` is `tools/echo.ts` on
disk), the `const` names and the small helper functions, so every parameter gets its real
description. The 4 SDK examples that load nothing register only custom methods or a client.

The 29 errors in the SDK examples are real: 28 are TW201 on parameters written as
`z.string()` with no `.describe()`, which clients receive with no description, and one is TW101
(gateway `uppercase` has no description at all). Schemas written with ArkType or Valibot
(schema-validators) cannot be read statically; toolwise leaves those parameters out instead of
reporting them as undescribed.

### False positives found and fixed

| Pattern in the server | Wrong result before | Fix |
| --- | --- | --- |
| everything `trigger-url-elicitation`: the same `registerTool(name, config, ...)` in an `if` branch for one protocol era and after it for the other | TW301 "registered 2 times" | identical registrations in one file count as one tool; two registrations with different definitions are still reported |
| filesystem `inputSchema: jsonSchema2020(ReadTextFileArgsSchema.shape)`, where the helper returns `z.object(shape)` | no parameters read | `Schema.shape` is followed through helper arguments, as is `Schema.extend(...)`, `.partial()`, `.pick()` and `.omit()` |
| memory `read_graph`: "Return only entities whose entityType is one of these (exact match)" | TW204 enum-in-prose | "one of these / them / those" without a list after it points back at the parameter's own values; this also applies to Python servers |

Spot checks, by reading the source: every TW104 on everything (15) is a tool whose description
says what it triggers but not what comes back; the TW502 on filesystem is the `file://{+path}`
template, whose description gives an example URI but never names `path`; the TW106 findings on
memory are the `create_` and `delete_` tools, whose descriptions do not say what happens when an
entity is missing. stickynotes `remove_note` and `remove_all` have no `destructiveHint`
(TW401), which is true in the source.

## Next

- The [scoreboard](scoreboard.md) runs toolwise on 29 servers from these repositories every week, from their
  latest commit.
- Run this on more servers. Found a wrong finding on your server?
  [Open an issue](https://github.com/Zaid-Codsoft/toolwise-mcp/issues).
