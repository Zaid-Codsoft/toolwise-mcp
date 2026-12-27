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
                   "behavior": 80, "conciseness": 100, "safety": 100}
  },
  "summary": {"error": 1, "warning": 2, "info": 0},
  "findings": [
    {
      "rule_id": "TW201",
      "rule_name": "missing-param-description",
      "severity": "error",
      "message": "Parameter 'status' of 'search_orders' has no description.",
      "tool": "search_orders",
      "location": {"file": "server.py", "line": 14, "column": 5, "json_pointer": ""},
      "fix": "safe"
    }
  ],
  "internal_errors": []
}
```

- `location.json_pointer` is set for live and JSON targets (`/tools/0/inputSchema/properties/status`),
  `file`/`line` for source targets.
- `fix` is `safe` (toolwise can apply it with `--fix`), `llm` (`--llm-rewrite` can draft it) or `none`.
- `internal_errors` lists rules that crashed; the other rules still ran.
