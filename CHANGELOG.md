# Changelog

## 1.0.0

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
