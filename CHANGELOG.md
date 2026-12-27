# Changelog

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
