# Changelog

## 1.0.0

Comparison, rule packs, scoreboard and registries:

- Comparison mode. `toolwise check TARGET --base REF` loads the same target at a git ref and
  prints the score change, the change per tool, resource and prompt, and the new and fixed
  findings (text, `--format json` or `--format github`). The base is read with `git ls-tree`
  and `git cat-file` into a temporary folder (Python and TypeScript sources and project files)
  and loaded statically; nothing from it is checked out, imported or run. `--base` also takes a
  saved JSON report. `toolwise diff old.json new.json` compares two saved reports.
  `--fail-on-regression` exits 1 when the score drops or a new error appears; with `--base`,
  findings that were already there do not fail the run. Findings are matched like baselines
  (rule, tool and message). See [docs/ci.md](docs/ci.md#score-change-on-pull-requests).
- The GitHub Action has a `base` input: the job summary and a notice show "Score 82 -> 87"
  with the new and fixed findings, and a `base-score` output. A shallow checkout fetches the
  base itself.
- Rule packs. `examples/toolwise-plugin-example` is an installable package with the
  `toolwise.rules` entry point, two rules (EX001 placeholder-in-description, EX002
  too-many-tools) and tests; CI installs it and checks that its rules load. `toolwise rules`
  and `toolwise explain` mark plugin rules with their module, SARIF gives them a `plugin`
  property instead of a link to docs/rules.md, and `docs_gen` leaves installed plugins out.
  New config table `rule-options` passes options to any rule by id (`ctx.options`).
  [docs/writing-rules.md](docs/writing-rules.md) covers ids, scopes, scoring, options, what
  users see and how to test a pack.
- A public scoreboard: [docs/scoreboard.md](docs/scoreboard.md) and `docs/scoreboard.json`
  score 29 open source MCP servers (awslabs/mcp, modelcontextprotocol/servers in Python and
  TypeScript, fastmcp examples, TypeScript SDK examples) in static mode. `scripts/scoreboard.py`
  shallow-clones the repositories listed in `scripts/scoreboard.toml` with a sparse checkout
  and never installs, builds or runs them. A weekly workflow (and manual runs) regenerates the
  files and commits them to main only when they changed. The scores describe how clearly tools
  are described for an LLM, not server quality.
- `toolwise check --registry NAME_OR_URL` reads a server's entry from the official MCP Registry
  (`GET /v0.1/servers/{name}/versions/latest`, or any URL that returns an entry;
  `TOOLWISE_REGISTRY_URL` points it at a subregistry). An https `streamable-http` remote is
  checked in live mode with the same safety as `--url` (list methods only); remotes that need
  a header are checked once `--header` gives it. Otherwise toolwise prints how to check the
  server, from its repository (static) or its npm, PyPI or OCI package (`--stdio`), and exits
  3. The tests use responses written from the API documentation, because the registry could
  not be reached from the build environment.
- [docs/registries.md](docs/registries.md): how a registry or marketplace can run toolwise on
  submissions in CI with the Action and the JSON report.

Fixes found in review of the above:

- The Action's `base` input is refused when it starts with `-`; before, a value like
  `--upload-pack=...` reached `git fetch` as an option and could run a command.
- `--base` with an unknown ref says "Unknown git ref or not a commit" instead of a bare git
  error. Base files whose names would leave the temporary folder on Windows (`..\x.py`,
  `C:x.py`) are skipped, as are names the file system refuses; a blob missing from a partial
  clone is a clear error instead of a crash.
- With `--base`, a crashed rule is printed as an internal error and fails the run, as it does
  without `--base`.
- `toolwise diff` and `--base REPORT.json` refuse reports with non-integer scores or that are
  not UTF-8, and no longer crash on a finding whose `location` is not an object; a non-integer
  line or column is dropped instead of being written into a GitHub annotation.
- A plugin rule that yields something other than a finding is an internal error instead of
  a crash, and a plugin rule with an unknown `dimension` is refused when the plugin loads.
- `--registry`: commands printed for an entry are shell-quoted and control characters are
  removed from what the entry gives, since anyone can publish an entry; a repository subfolder
  with `..` is not offered. A malformed URL, a dropped connection, a response that is not UTF-8
  or JSON nested too deeply is a registry error (exit 3) instead of a crash.
- A target file that is not UTF-8, or nested too deeply for Python's parser, is a load error
  (exit 3) instead of a crash; an imported module like that is skipped, so one such file can
  no longer stop a whole scoreboard run.
- Python files are parsed on a thread with a large stack, so a very long expression chain is
  a load error instead of a stack overflow that killed the process on Windows.
- `--registry` asks for a remote header marked `isSecret` as well as one marked `isRequired`
  (the live GitHub entry marks its Authorization header only as a secret).
- Live-mode errors show the underlying cause instead of "unhandled errors in a TaskGroup".

TypeScript servers and editors:

- TypeScript and JavaScript servers built with `@modelcontextprotocol/sdk` are read from source
  (`pip install "toolwise-mcp[ts]"`, tree-sitter). `toolwise check src/index.ts` picks the
  loader by extension (`.ts`, `.tsx`, `.mts`, `.cts`, `.js`, `.jsx`, `.mjs`, `.cjs`). It reads
  `server.registerTool(...)`, every `server.tool(...)` overload, `resource` /
  `registerResource` and `prompt` / `registerPrompt`, with zod shapes (`.describe`,
  `.optional`, `.nullish`, `.default`, `z.enum`, `z.literal`, `z.object`, `.shape`, `.extend`,
  `.partial`, `.pick`, `.omit`) or JSON Schema. Strings may be literals, template literals,
  `+`, `[...].join()` and `const` names, also imported from project files, and small helper
  functions that return a zod schema are followed. Relative imports are followed inside the
  project (package.json, tsconfig.json or .git marks its root), never into node_modules, at most
  200 files of 1 MB each. Files are never built or run. Values toolwise cannot read are never
  reported as missing. `// toolwise: disable=ID` works as in Python. `--fix` edits Python
  only: findings in TypeScript files carry `fix: "none"` and `--fix` says so.
- `toolwise lsp`: a language server over stdio (`pip install "toolwise-mcp[lsp]"`, pygls).
  Files that define an MCP server are checked on open, save and change (debounced), with unsaved
  editor text. Findings become diagnostics (rule id as the code, linked to its docs), also in
  the project files the tools come from. Code actions: quick fixes for safe fixes, "Fix all safe
  toolwise problems" (`source.fixAll.toolwise`), and "Disable ID for tool 'name'", which writes
  the `toolwise: disable` comment. See [docs/editors.md](docs/editors.md).
- A VS Code extension in `editors/vscode` that starts `toolwise lsp` (settings `toolwise.path`
  and `toolwise.enable`). It is built in CI and installed from a VSIX; it is not on the
  Marketplace yet.
- Checked on the four TypeScript servers in modelcontextprotocol/servers and the 35 TypeScript
  SDK examples ([results](docs/real-world-results.md#typescript-servers)). Fixed from that run:
  the same tool registered in two exclusive branches was reported as a duplicate (TW301), and
  schemas passed through a helper as `Schema.shape` were not read.
- TW204 no longer reads "one of these" / "one of them" (with no list after it) as a list of
  allowed values. Found on the memory server; applies to Python servers too.
- Rule messages on TypeScript and JavaScript findings give TypeScript advice:
  `.describe("...")`, `z.enum([...])`, `annotations: { destructiveHint: true }`, the
  `description` of the `registerTool` / `registerPrompt` config or resource metadata, an
  `outputSchema`, "throws" instead of "raises", and `"description"` / `"type"` / `"enum"` for
  JSON Schema parameters. Tools, resources and prompts carry a `language` field for this.
  Python messages are unchanged.

Found in review of the TypeScript loader and the language server, all fixed with tests:

- Default exports were never followed: `import idSchema from "./id.js"` with
  `export default z.string().describe(...)` (or `export default function`) dropped the
  parameter. `export { local as name }` and `export { a as b } from "./a"` are now followed by
  their exported name, and `export * as ns from` no longer re-exports every name.
- CommonJS servers lost every imported schema: `const { a } = require("./args")`,
  `const args = require("./args")` with `args.a`, `import x = require("./x")`,
  `module.exports = { ... }`, `module.exports.a = ...` and `exports.a = ...` are now read.
- `z.nativeEnum(Status)` gave no allowed values, so a description that lists them was reported
  as an enum in prose (TW204). Values of TypeScript `enum`s (string and numeric, also counted
  up) and of const objects are now read.
- `// toolwise: disable=...` lookups split the file at U+2028 and form feeds while tree-sitter
  does not, so a comment could be read for the wrong tool after such a character in a string.
- Language server: diagnostic columns were Python byte offsets or characters, not the UTF-16
  units editors count in, so ranges were off after non-ASCII text on the line. They now follow
  the negotiated position encoding. Lines were split at U+2028 and form feeds as well, which
  moved diagnostics to the wrong line, and the "fix" edits ended short on a last line with an
  emoji.
- Language server: "Disable ID for tool" appended `// toolwise: disable=ID` at the end of the
  tool's line even when that line ends inside a multi-line template literal, which changed the
  description. The comment now goes on its own line above in that case, and a second rule is
  added to that comment.
- The VS Code extension now declares that it does not run in untrusted workspaces (it never
  did, but said nothing), since a workspace could set `toolwise.path` to any program.

New rules (22 in all):

- Resources and prompts are loaded and checked, not only tools. Static mode reads
  `@mcp.resource("uri")`, `@mcp.prompt()`, `mcp.prompt(fn)`, `mcp.add_prompt(...)`,
  `Prompt.from_function(...)` / `Resource.from_function(...)` objects, also from other modules
  of the project. Live mode calls `resources/list`, `resources/templates/list` and
  `prompts/list` (paginated) only when the server advertises those capabilities, and never reads
  a resource or gets a prompt. `--from-json` accepts `resources`, `resourceTemplates` and
  `prompts` lists. New rules: TW501 resource-missing-description (warning), TW502
  template-params-undocumented (info), TW511 prompt-missing-description (warning), TW512
  prompt-argument-missing-description (info).
- Resources and prompts get their own scores (`per_resource`, `per_prompt` in the JSON report)
  and can only lower the server score, weighted by their share of all items. A server with only
  tools scores as before.
- TW105 untyped-return (info, output): a tool returns `dict`, `dict[str, Any]`, `Any`, a bare
  `list` or has no return annotation, so it gets no useful output schema. Source only.
- TW106 missing-error-behavior (info, behavior): a tool whose name starts with a write verb
  (create, update, delete, send, put, ...) never says what happens on failure.
- TW305 overlapping-tools (warning, purpose): two tools with names that mean the same thing
  (`get_user` / `fetch_user`) or near-identical descriptions (80% of words shared, at least six
  words each). Templated descriptions whose differing word is in the tool names, or is an
  opposite (associate / disassociate), are not reported. At most 300 tools are compared.

Fixes and configuration:

- `--fix-unsafe`: also changes `str` to `Literal[...]` when the description lists the allowed
  values exactly (TW204), adds the `Literal` import, and always shows the diff (`--diff
  --fix-unsafe` only previews). Plain `--fix` stays safe-only and says how many such fixes it
  held back. Findings carry `fix: "unsafe"` for these.
- Config presets: `preset = "recommended"` (default), `"strict"` (fail on warnings, minimum
  score 85, TW103/TW104/TW402 as warnings) or `"minimal"` (only error rules plus TW401 and
  TW403). Settings in the file and command line flags win over the preset.
- JSON report: added `counts`, `score.per_resource`, `score.per_prompt` and the `resource` /
  `prompt` fields of findings. Still schema version 1.

Found in review before the release, all fixed with tests:

- Live mode called `tools/list` even when the server did not advertise tools, so a server
  with only resources or prompts failed to load. A server that advertises resources but does
  not implement `resources/templates/list` (common with the low-level SDK) now loads with no
  templates instead of failing.
- `--fix-unsafe` checked only a plain string default. A default in `Field("x")`,
  `Field(default="x")` or `Annotated[..., Field(default="x")]` that is not a listed value, and
  a default it cannot read (a constant, `default_factory`), now leave the type alone.
- `--fix-unsafe` treated `Literal` imported under `if TYPE_CHECKING:` as available and wrote
  an annotation that fails at import time. It now adds a real import, and reuses an alias
  such as `from typing import Literal as L`. The same check applies to the `Annotated` and
  `Field` imports that `--fix` adds.
- TW305 compared name words in sorted order, so `copy_local_to_remote` and
  `copy_remote_to_local` were reported as the same tool. Word order now counts.
- TW106 reported arithmetic helpers such as `add` ("Add two numbers").
- Resources whose URI cannot be read shared one `<unknown uri>` key, so their scores were
  merged. They are now `<unknown uri: function_name>`.

False positives found while checking the new rules on the 18 real-world servers, all fixed with
tests:

- TW204 no longer reports lists of examples ("e.g., 'en', 'es', 'fr'") as allowed values.
- `description="text " + IMPORTED_CONSTANT + " text"` was not understood, so the docstring was
  taken as the description. UPPER_CASE string constants imported from project files are now
  read, and unknown parts of a `+` are kept as `...` (billing-cost-management: 50 tools now get
  their real descriptions).

- Static mode follows imports inside the project, so tools registered from other modules are
  found: `register_tools(mcp)` functions, classes that call `mcp.tool(self.method)`,
  `mcp.tool(fn)` / `mcp.add_tool(fn)` with imported functions, `Tool.from_function(...)` objects,
  `mcp.mount(sub_server, prefix=...)` and loops over a module's `__all__`. Files are parsed,
  never imported, and only inside the project (never `site-packages`); at most 50 files and
  5 levels deep. Findings point at the file and line where each tool is defined, and `--fix`
  edits that file.
- Standalone `fastmcp` servers: the description is the docstring text before the first
  section (`Args:`, `Returns:`, NumPy or Sphinx), as fastmcp sends it.
- `Prompt.from_function` and other non-tool objects are not taken for tools.
- Also found: `import app.tools` in the server module, where `app/tools.py` imports the server and
  decorates functions with `@mcp.tool`; and `Tool` objects registered in a loop
  (`for t in tools: mcp.add_tool(t.fn, t.name, ...)`).
- A `Tool.from_function(...)` object only counts when it is added to the server being checked.
- `description=CONSTANT` in a registration call is read with the constants of the file that
  registers the tool.
- Only files inside the project are read: the nearest folder with `pyproject.toml`, `setup.cfg`,
  `setup.py` or `.git` (never `/` or the home folder), even when run from a parent folder.
  Symlinks that point outside are refused, and files over 1 MB are skipped.
- Servers that mount each other no longer produce repeated tools.
- All 18 real-world server files now load ([results](docs/real-world-results.md)).

## 1.0.0rc2

Fixes from running toolwise on real MCP servers ([results](docs/real-world-results.md)):

- Read descriptions from module-level string constants, `+`, `textwrap.dedent`, `.strip()` and f-strings
- Standalone `fastmcp` servers: count Google, NumPy and Sphinx docstring parameter descriptions, as fastmcp does
- Follow module-level type aliases such as `RepoPath = Annotated[str, Field(...)]`
- Follow annotation constants and understand snake_case hint keys (`read_only_hint`)
- Skip hint rules when annotations are built at runtime
- Recognise `Context` inside `Optional`, `| None`, `Union` and `Annotated`
- Support `mcp.tool(fn)` and `mcp.add_tool(fn)` registration
- Windows: drive-letter paths in targets and quoted `--stdio` commands

## 1.0.0rc1

- 15 rules across descriptions, schemas, naming and annotations (TW101 to TW403)
- 0 to 100 score with seven dimensions
- `--fix` and `--diff` with libcst for safe fixes; missing imports are added
- Opt-in `--llm-rewrite` for descriptions, with a preview and confirmation
- Live mode: `--stdio`, `--url` with headers from the environment, `--from-json`, `--import`
- Output as text, JSON, SARIF 2.1.0 and GitHub annotations
- Baselines, SVG badge, `toolwise init`, pre-commit hook and a GitHub Action
- Plugin rules through the `toolwise.rules` entry point group
- Generated rule reference in docs/rules.md, checked in CI

## 0.1.0.dev0

- AST loader, first six rules, score and CLI
