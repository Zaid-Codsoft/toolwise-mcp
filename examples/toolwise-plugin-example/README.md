# toolwise-plugin-example

A tiny rule pack for [toolwise](https://github.com/Zaid-Codsoft/toolwise-mcp). Copy it to start
your own. It adds two rules:

| ID | Name | Severity | What it checks |
| --- | --- | --- | --- |
| EX001 | placeholder-in-description | warning | a tool description contains TODO, FIXME, XXX or TBD |
| EX002 | too-many-tools | info | the server has more than 40 tools |

```bash
pip install ./examples/toolwise-plugin-example
toolwise rules                      # EX001 and EX002 are listed, marked as plugin rules
toolwise check server.py            # they run with the built-in rules
toolwise check server.py --ignore EX002
toolwise check server.py --select EX
```

The entry point in `pyproject.toml` is what makes toolwise load the rules:

```toml
[project.entry-points."toolwise.rules"]
example = "toolwise_plugin_example.rules"
```

Run its tests with `pip install "./examples/toolwise-plugin-example[test]"` and
`pytest examples/toolwise-plugin-example`. See
[docs/writing-rules.md](../../docs/writing-rules.md) for the rule API.
