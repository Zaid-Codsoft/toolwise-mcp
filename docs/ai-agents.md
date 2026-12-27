# Using toolwise with AI coding agents

AI coding agents write a lot of MCP servers, and they tend to leave tool descriptions short.
Give your agent these instructions so it checks its own work with toolwise.

| Agent | File | Where it goes |
| --- | --- | --- |
| Any agent that reads AGENTS.md (Codex, Jules, Copilot and others) | [integrations/AGENTS.md](../integrations/AGENTS.md) | paste into `AGENTS.md` at your repo root |
| Claude Code | same snippet | paste into `CLAUDE.md` |
| Cursor | [integrations/cursor/toolwise.mdc](../integrations/cursor/toolwise.mdc) | copy to `.cursor/rules/toolwise.mdc` |
| Agents that load skills (folder with a SKILL.md) | [integrations/skill/toolwise/](../integrations/skill/toolwise/SKILL.md) | copy the folder into your skills folder |

The agent then runs `toolwise check`, applies `--fix`, and fixes the rest until the check passes.

For machines, a short summary of the project is in [llms.txt](../llms.txt).
