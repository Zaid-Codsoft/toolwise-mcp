# Changelog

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
