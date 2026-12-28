# toolwise and MCP registries

## Checking a server from the MCP Registry

`toolwise check --registry NAME` looks a server up in the official
[MCP Registry](https://registry.modelcontextprotocol.io) and checks it if it can:

```bash
toolwise check --registry io.github.owner/server
toolwise check --registry https://registry.modelcontextprotocol.io/v0.1/servers/io.github.owner%2Fserver/versions/latest
```

It reads the entry from `GET /v0.1/servers/{name}/versions/latest` (the name is URL-encoded).
Then:

- If the entry has a `streamable-http` remote with a plain `https://` URL, toolwise checks that
  URL in live mode, exactly like `--url`: it calls `initialize` and the list methods only, never
  a tool. When the remote says it needs a header (`Authorization`, an API key), pass it with
  `--header "Authorization=env:MY_TOKEN"`; without it toolwise only prints how to check it.
- Otherwise it prints how to check the server and exits with code 3: from the GitHub repository
  in static mode (nothing is run), or from an npm, PyPI or OCI package with `--stdio` (which
  runs the package, so only do that for code you trust). Remotes with URL variables
  (`https://{tenant}.example.com/mcp`) and SSE remotes are listed but not checked.

Set `TOOLWISE_REGISTRY_URL` to use another registry that serves the same API (a subregistry).
Exit codes are the usual ones; 3 also means the entry could not be fetched.

The tests use registry responses written from the API documentation
([tests/fixtures/registry](../tests/fixtures/registry)), not captured from the live registry.

## Running toolwise on submissions

A registry, marketplace or awesome-list can run toolwise on every server submitted to it. The
score says how clearly the tools are described for an LLM. It does not say whether the server
works, is safe or is any good, so show it as information next to a submission rather than as a
pass or fail, except for findings you choose to require (for example TW403, hidden instructions
in a description).

### A GitHub Actions workflow for submission pull requests

Say each submission is a pull request that adds `servers/<name>.json` with a `repository` URL
and a `path` to the file that creates the server. This workflow checks the submitted server
from source, without installing or running it, and puts the result on the pull request:

```yaml
name: toolwise
on:
  pull_request:
    paths: ["servers/*.json"]
permissions:
  contents: read
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - id: entry
        run: |
          file=$(git diff --name-only origin/${{ github.base_ref }}... -- 'servers/*.json' | head -1)
          # submissions are untrusted: accept only a GitHub URL and a plain relative path
          repo=$(jq -er '.repository | select(test("^https://github.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$"))' "$file")
          path=$(jq -er '.path | select(test("^[A-Za-z0-9_./-]+$") and (contains("..") | not))' "$file")
          echo "repo=$repo" >> "$GITHUB_OUTPUT"
          echo "path=$path" >> "$GITHUB_OUTPUT"
      - name: Clone the submitted server (not built, not run)
        env:
          REPO: ${{ steps.entry.outputs.repo }}
        run: git clone --depth 1 "$REPO" submission
      - uses: Zaid-Codsoft/toolwise-mcp@main
        id: toolwise
        with:
          target: submission/${{ steps.entry.outputs.path }}
          args: --select TW403 --fail-on error   # require only what you choose to require
      - run: echo "Score ${{ steps.toolwise.outputs.score }}/100"
```

The action prints annotations, writes the score and the findings to the job summary and sets
the `score` output. Use `fetch-depth: 0` on the checkout if the `git diff` above cannot see the
base branch.

### Storing results

For a listing page, keep the JSON report. Its format is stable within `schema_version` 1
([json-report.md](json-report.md)):

```bash
toolwise check submission/src/server.py --format json > report.json || true
jq '{score: .score.total, tools: .counts.tools, errors: .summary.error,
     top: [.findings[].rule_id] | group_by(.) | map({rule: .[0], n: length})
          | sort_by(-.n) | .[:3]}' report.json
```

`toolwise check` exits 1 when there are findings at or above `--fail-on`, so add `|| true` when
you only want the report. Exit code 3 means toolwise found no tools it could read statically;
record that instead of a score.

To show what a new version changed, keep the previous report and compare:

```bash
toolwise diff previous.json report.json --format json
```

### Servers in other languages

Static mode reads Python (FastMCP, MCP Python SDK) and TypeScript or JavaScript
(`@modelcontextprotocol/sdk`). For other servers, check a deployed remote with `--url`, or start
the server in a sandbox (a container with no secrets and no network beyond what it needs) and use
`--stdio`. Live mode only lists tools, resources and prompts; starting the server still runs its
code, so never do it on the machine that holds your registry's credentials.
