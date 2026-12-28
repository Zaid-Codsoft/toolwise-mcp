# Roadmap

What toolwise does today is in the [README](README.md). This file is the plan from here. It
changes as people use the tool, so treat dates as targets, not promises.

## Now: 1.0 release

- [x] Create the `v1.0.0rc1` tag and a GitHub release with the changelog
- [x] Publish `toolwise-mcp` to PyPI (trusted publishing from a GitHub Actions workflow)
- [ ] Set the repo description and topics so people searching for an MCP linter find it
- [x] Run toolwise on real open source MCP servers and fix false positives ([results](docs/real-world-results.md))
- [x] Follow imports inside a package, for servers that register tools from other modules
- [ ] Tag `v1.0.0` (code is ready: version 1.0.0, all real-world servers load)

## Next: 1.1, prove the score means something

The score is only useful if a higher score really means agents pick and call tools better.

- [ ] Evaluation harness: give an LLM a set of tasks and a server's tools, measure how often it
      picks the right tool with the right arguments, before and after `toolwise check --fix`.
      **Needs an API key, planned later.**
- [ ] Publish the results (which rules matter most) and tune rule weights from them (depends on
      the evaluation harness)
- [x] Rules for resources and prompts, not only tools (TW501, TW502, TW511, TW512)
- [x] Output schema checks: tools that return structured data without an `outputSchema` (TW105)
- [x] Rule for error behaviour: descriptions that never say what happens on failure (TW106)
- [x] Rule for overlapping tools: two tools whose descriptions are so close a model can't choose (TW305)

## Later: 1.2, more servers and editors

- [x] Static source support for TypeScript MCP servers (`@modelcontextprotocol/sdk`), not only live mode
      (`pip install "toolwise-mcp[ts]"`, [results](docs/real-world-results.md#typescript-servers))
- [x] Language server, so problems show in VS Code and other editors as you type (`toolwise lsp`,
      [docs](docs/editors.md))
- [x] VS Code extension built on it ([editors/vscode](editors/vscode), install from a VSIX)
- [ ] Publish the VS Code extension to the Marketplace and Open VSX
- [ ] `--fix` for TypeScript sources
- [x] Enum types from prose with `--fix-unsafe` (with a preview). Parameter examples are not
      generated: toolwise does not invent text
- [x] Config presets: `strict`, `recommended`, `minimal`

## Done in 1.0.0 (were ideas)

- [x] A public scoreboard of popular MCP servers, refreshed weekly
      ([docs/scoreboard.md](docs/scoreboard.md))
- [x] A check for MCP registries: `toolwise check --registry NAME` reads an entry from the MCP
      Registry, and [docs/registries.md](docs/registries.md) shows how a registry can run toolwise
      on submissions
- [x] Comparison mode: `toolwise diff old.json new.json` and `toolwise check --base REF`, with a
      `base` input for the Action that shows the score change on pull requests
- [x] Rule packs through the `toolwise.rules` entry point, with an installable example
      ([examples/toolwise-plugin-example](examples/toolwise-plugin-example))

## Ideas, not planned yet

- Compare toolwise scores with other published MCP quality scores, once their data is public
- Run the registry check on every new MCP Registry entry and publish the results next to the
  scoreboard

## How to help

Open an issue with a server that toolwise gets wrong (a false positive or a miss). That is the
most useful contribution right now. See [CONTRIBUTING.md](CONTRIBUTING.md).
