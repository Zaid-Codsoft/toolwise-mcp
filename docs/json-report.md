# JSON report

`toolwise check --format json` prints one object. Fields are only ever added within a
`schema_version`; anything removed or renamed bumps it.

```json
{
  "schema_version": 1,
  "source": "server.py:mcp",
  "score": {
    "total": 72,
    "per_tool": {"search_orders": 65},
    "dimensions": {"purpose": 90, "parameters": 60, "usage": 85, "output": 70,
                   "behavior": 80, "conciseness": 100, "safety": 100},
    "per_resource": {"config://app": 90},
    "per_prompt": {"review": 97}
  },
  "counts": {"tools": 1, "resources": 1, "prompts": 1},
  "summary": {"error": 1, "warning": 2, "info": 0},
  "findings": [
    {
      "rule_id": "TW201",
      "rule_name": "missing-param-description",
      "severity": "error",
      "message": "Parameter 'status' of 'search_orders' has no description.",
      "tool": "search_orders",
      "location": {"file": "server.py", "line": 14, "column": 5, "json_pointer": ""},
      "fix": "safe",
      "resource": null,
      "prompt": null
    }
  ],
  "internal_errors": []
}
```

- `location.json_pointer` is set for live and JSON targets (`/tools/0/inputSchema/properties/status`),
  `file`/`line` for source targets.
- `fix` is `safe` (toolwise can apply it with `--fix`), `unsafe` (only with `--fix-unsafe`, because
  it changes a type), `llm` (`--llm-rewrite` can draft it) or `none`.
- `resource` (the URI) or `prompt` (the name) is set for TW5xx findings, which have `tool: null`.
  For live and JSON targets their `json_pointer` is `/resources/0`, `/resourceTemplates/0`,
  `/prompts/0` or `/prompts/0/arguments/1`.
- `score.per_resource`, `score.per_prompt` and `counts` were added in 1.0.0 (still schema
  version 1). They are empty or zero for servers without resources and prompts.
- `internal_errors` lists rules that crashed; the other rules still ran.
