---
name: toolwise
description: Lint, validate and fix MCP server tool definitions with toolwise. Use when building, reviewing or publishing an MCP server, when an agent picks the wrong MCP tool, or when asked to improve MCP tool descriptions, input schemas or annotations.
---

# Checking MCP tools with toolwise

1. Install if needed: `pip install toolwise-mcp` (add `[live]` to check non-Python servers).
2. Find the server: a Python file with `FastMCP(...)` or `MCPServer(...)`, or a start command
   for a server in another language.
3. Run the check:
   - Python source: `toolwise check path/to/server.py`
   - Any language: `toolwise check --stdio "<start command>"`
4. Preview and apply safe fixes: `toolwise check path/to/server.py --diff`, then `--fix`.
5. Fix the remaining findings by hand. `toolwise explain <RULE_ID>` explains each one, and
   https://github.com/Zaid-Codsoft/toolwise-mcp/blob/main/docs/rules.md has bad and good
   examples.
6. Re-run until it exits 0, then report the score (`toolwise score`).

Never set `readOnlyHint: True` on a tool unless it really changes nothing.
