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

## Score change on pull requests

Give the action a `base` and the job summary shows the score at the base and now
(`Score 82 -> 87`), the score change of every tool, and the findings the pull request adds and
fixes. A notice annotation carries the same line, and `steps.<id>.outputs.base-score` holds the
base score.

```yaml
      - uses: actions/checkout@v4
      - uses: Zaid-Codsoft/toolwise-mcp@main
        with:
          target: src/server.py:mcp
          base: ${{ github.event.pull_request.base.sha }}
```

With a shallow checkout the action fetches the base commit itself. The comparison never fails
the job (except for a `base` that starts with `-`, which is refused); the normal check still
does.

To fail a pull request only when it makes things worse, run the comparison yourself:

```bash
toolwise check src/server.py:mcp --base origin/main --fail-on-regression
```

It exits 1 when the score drops or a new error appears. Findings that were already there at the
base do not fail it (`--min-score` still applies). The base is read from git's object store into
a temporary folder (Python and TypeScript sources and project files only) and loaded statically
there; nothing from the base is checked out, imported or run. The same config is used for both
sides. If the target does not exist at the base, every tool counts as new.

`--format json` and `--format github` work here too. To compare two saved reports instead:

```bash
toolwise check server.py --format json > new.json
toolwise diff old.json new.json --fail-on-regression
```

Findings are matched by rule, tool and message (like baselines), so a finding that only moved
to another line is neither new nor fixed.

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
