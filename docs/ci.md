# Using toolwise in CI

## GitHub Actions

```yaml
name: toolwise
on: [push, pull_request]
permissions:
  contents: read
  security-events: write   # only needed with sarif: true
jobs:
  toolwise:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: Zaid-Codsoft/toolwise-mcp@main
        with:
          target: src/server.py:mcp
          args: --min-score 80
          sarif: true
```

Findings show up as annotations on the pull request, the job summary shows the score, and with
`sarif: true` they also go to the Security tab.

The action installs the `ts` extra, so a TypeScript server works the same way:
`target: src/index.ts`.

## Adopting toolwise on an existing server

Record what is there today and only fail on new problems:

```bash
toolwise check --write-baseline .toolwise-baseline.json
git add .toolwise-baseline.json
toolwise check --baseline .toolwise-baseline.json   # in CI
```

## pre-commit

```yaml
repos:
  - repo: https://github.com/Zaid-Codsoft/toolwise-mcp
    rev: main   # pin to a release tag once one exists
    hooks:
      - id: toolwise
```

`toolwise init` writes both the `[tool.toolwise]` table and this file for you.

## Any other CI

`toolwise check --format json` prints a stable report (`schema_version` 1, see
[json-report.md](json-report.md)). `--format sarif` works with GitLab, Azure DevOps and others
that read SARIF 2.1.0.

## Badge

```bash
toolwise badge -o toolwise-badge.svg
```
