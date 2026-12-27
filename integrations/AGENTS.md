<!-- Copy this section into your project's AGENTS.md (or CLAUDE.md, .github/copilot-instructions.md). -->

## MCP tool quality

This project contains an MCP server. After adding or changing any MCP tool:

1. Run `toolwise check` (install with `pip install toolwise-mcp`). Our target is set in
   `[tool.toolwise]` in pyproject.toml.
2. Run `toolwise check --fix` to apply the safe fixes, then fix the rest by hand.
3. Every tool needs: a description that says what it does, when to use it and what it
   returns; a description for every parameter, with an example value; `destructiveHint`
   on tools that delete, send, pay or overwrite; `readOnlyHint: True` only on tools that
   really change nothing.
4. Do not finish the task while `toolwise check` reports errors.
