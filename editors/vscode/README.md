# toolwise for VS Code

Shows [toolwise](https://github.com/Zaid-Codsoft/toolwise-mcp) findings for MCP server tool
definitions while you edit: missing descriptions, undocumented parameters, destructive tools
without `destructiveHint`, hidden instructions and the rest of the rules. Works for FastMCP and
MCP Python SDK servers, and for TypeScript or JavaScript servers built on
`@modelcontextprotocol/sdk`.

The extension only starts `toolwise lsp`. toolwise reads your code statically and never
imports or runs it.

## Requirements

Install toolwise with the language server extra (and the TypeScript extra for TS / JS servers):

```bash
pip install "toolwise-mcp[lsp,ts]"
```

`toolwise` must be on your `PATH`, or set `toolwise.path` to the executable, for example
`.venv/bin/toolwise` or `C:\project\.venv\Scripts\toolwise.exe`.

## Install from a VSIX

The extension is not on the Marketplace yet. Build or download `toolwise-1.0.0.vsix`, then:

```bash
code --install-extension toolwise-1.0.0.vsix
```

or, in VS Code, open the Extensions view, click `...` and choose **Install from VSIX...**.

To build the VSIX yourself:

```bash
cd editors/vscode
npm ci
npm run compile
npx @vscode/vsce package
```

## What you get

- Diagnostics on files that define an MCP server, on open, on save and as you type. Findings
  for tools registered in other files of the project appear in those files.
- Each diagnostic links to the rule's documentation.
- Quick fixes for the safe fixes (Python): move a docstring parameter description into the
  schema, add `destructiveHint`, strip invisible characters. "Fix all safe toolwise problems" is
  available as a source action.
- "Disable TWxxx for tool 'name'" adds a `toolwise: disable=` comment to the tool.

Configuration in `pyproject.toml` (`[tool.toolwise]`) or `toolwise.toml` is respected.

## Settings

| Setting | Default | What it does |
| --- | --- | --- |
| `toolwise.enable` | `true` | Turn the checks on or off. |
| `toolwise.path` | `"toolwise"` | The toolwise executable to run. |

Run **toolwise: Restart the language server** from the command palette after you install or
upgrade toolwise.

## License

Apache 2.0
