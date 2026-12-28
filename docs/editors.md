# Editor support

toolwise has a language server, `toolwise lsp`, so findings show up in your editor while you
write an MCP server. It works in any editor that speaks the Language Server Protocol. For VS Code
there is a small extension in [editors/vscode](../editors/vscode).

## Install

```bash
pip install "toolwise-mcp[lsp]"        # Python servers
pip install "toolwise-mcp[lsp,ts]"     # also TypeScript and JavaScript servers
```

`toolwise lsp` reads and writes LSP messages on stdin and stdout. It never imports or runs your
code: files are read with the same static loaders as `toolwise check`.

## What it does

- **Diagnostics.** When a file that defines an MCP server is opened, saved or changed (checks
  wait for half a second of quiet while you type), toolwise checks it and publishes the findings.
  Python files are checked always, TypeScript and JavaScript files when the `ts` extra is
  installed. Findings for tools registered in other files of the project (`register_tools(mcp)`,
  `./tools/echo.ts`) are shown in those files. Unsaved text in open editors is used instead of
  what is on disk.
- **Severity and links.** Errors, warnings and infos map to the editor's error, warning and
  information levels. The diagnostic code is the rule id, and it links to the rule in
  [rules.md](rules.md).
- **Quick fixes.** Each safe fix (`toolwise check --fix`) is offered as a quick fix in Python
  files: a parameter description moved from the docstring into the schema, a missing
  `destructiveHint`, invisible characters stripped. "Fix all safe toolwise problems" is a
  `source.fixAll.toolwise` action, so it can run on save.
- **Disable for this tool.** "Disable TW302 for tool 'run'" adds `# toolwise: disable=TW302`
  (or `// toolwise: disable=TW302` in TypeScript) to the tool's line, or adds the id to the
  comment already there. In TypeScript, when that line ends inside a multi-line string or
  template literal, the comment goes on its own line just above it instead.
- **Positions.** Diagnostic ranges follow the position encoding agreed with the editor (UTF-16
  unless the client offers UTF-8 or UTF-32), so they stay on the right characters after
  non-ASCII text.

Settings come from `[tool.toolwise]` in `pyproject.toml` or from `toolwise.toml`, found by
walking up from the file, as with `toolwise check`. A file that holds no MCP server gets no
diagnostics.

TypeScript files get diagnostics and the disable action, but no quick fixes: `--fix` edits
Python source only.

## VS Code

The extension in [editors/vscode](../editors/vscode) starts `toolwise lsp` for Python,
TypeScript and JavaScript files. It is not on the Marketplace yet; build it and install the VSIX:

```bash
cd editors/vscode
npm ci
npm run compile
npx @vscode/vsce package          # writes toolwise-1.0.0.vsix
code --install-extension toolwise-1.0.0.vsix
```

Settings:

| Setting | Default | What it does |
| --- | --- | --- |
| `toolwise.enable` | `true` | Turn the checks on or off. |
| `toolwise.path` | `"toolwise"` | The toolwise executable, for example `.venv/bin/toolwise`. |

The extension does not run in Restricted Mode: `toolwise.path` can name any program, so it
waits until you trust the workspace.

To fix safe problems on save, add this to your settings:

```json
"editor.codeActionsOnSave": { "source.fixAll.toolwise": "explicit" }
```

## Other editors

Point your editor's LSP client at the command `toolwise lsp`.

Neovim (0.11 or newer):

```lua
vim.lsp.config("toolwise", {
  cmd = { "toolwise", "lsp" },
  filetypes = { "python", "typescript", "javascript" },
  root_markers = { "pyproject.toml", "package.json", ".git" },
})
vim.lsp.enable("toolwise")
```

Helix (`languages.toml`):

```toml
[language-server.toolwise]
command = "toolwise"
args = ["lsp"]

[[language]]
name = "python"
language-servers = ["pyright", "toolwise"]
```

Zed, Sublime Text (LSP package) and Emacs (eglot or lsp-mode) work the same way: a server whose
command is `toolwise lsp`, added next to your usual language server.
