# Contributing to toolwise

Thanks for helping. Issues, rule ideas and pull requests are all welcome.

## Set up

```bash
git clone https://github.com/Zaid-Codsoft/toolwise-mcp
cd toolwise-mcp
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Before you open a pull request

```bash
ruff check .
ruff format --check .
mypy
pytest
```

All four must pass. CI runs them on Linux, macOS and Windows for Python 3.10 to 3.13.

## Adding a rule

1. Pick the next free id in the right range: TW1xx descriptions, TW2xx schemas, TW3xx naming and server-wide checks, TW4xx annotations and safety.
2. Add a function in `src/toolwise/rules/<category>.py` with `@tool_rule(...)` or `@server_rule(...)`.
3. Messages say what is wrong, why it matters to an LLM, and how to fix it, in one or two sentences.
4. Add good and bad cases to the tests. A rule needs at least three passing and three failing cases.
5. Add it to the rules table in the README.

## Ground rules

- toolwise must never import or run the code it checks in its default mode.
- Fixes must never change a tool's name, parameter names or types, or its logic.
- No telemetry, no network calls except to the server under test.

## Sign-off

Sign your commits (`git commit -s`) to certify you wrote the change or have the right to submit it under the project's license ([DCO](https://developercertificate.org/)).
