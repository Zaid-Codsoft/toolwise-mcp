"""TypeScript and JavaScript servers read from source with tree-sitter (never run)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

pytest.importorskip("tree_sitter_typescript")
pytest.importorskip("tree_sitter_javascript")

from toolwise.cli import app
from toolwise.config import Config
from toolwise.engine import check_server
from toolwise.loaders import LoadError, load_static
from toolwise.loaders.typescript import load_typescript
from toolwise.model import ToolDef

HEADER = (
    'import { McpServer, ResourceTemplate } from "@modelcontextprotocol/sdk/server/mcp.js";\n'
    'import { z } from "zod";\n'
    'const server = new McpServer({ name: "demo", version: "1.0.0" });\n'
)


def _write(root: Path, files: dict[str, str]) -> Path:
    (root / "package.json").write_text("{}", encoding="utf-8")
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _load(tmp_path: Path, body: str, name: str = "server.ts") -> dict[str, ToolDef]:
    _write(tmp_path, {name: HEADER + body})
    server = load_typescript(str(tmp_path / name), cwd=tmp_path)
    return {t.name: t for t in server.tools}


def test_register_tool_with_zod_shape(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
server.registerTool(
  "search_orders",
  {
    title: "Search orders",
    description: "Find orders by customer. Use this when the user asks about past orders.",
    inputSchema: {
      customer: z.string().describe("Customer id, for example c_123"),
      status: z.enum(["open", "shipped"]).optional().describe("Order status"),
      limit: z.number().int().default(10),
      raw: z.any(),
    },
    outputSchema: { orders: z.array(z.string()) },
    annotations: { readOnlyHint: true },
  },
  async ({ customer }) => ({ content: [] }),
);
""",
    )
    tool = tools["search_orders"]
    assert tool.title == "Search orders"
    assert tool.description is not None and tool.description.startswith("Find orders")
    assert tool.annotations == {"readOnlyHint": True}
    assert tool.output_schema == {"type": "object", "properties": {"orders": {}}}
    params = {p.name: p for p in tool.params}
    assert params["customer"].description == "Customer id, for example c_123"
    assert params["customer"].required
    assert params["status"].enum == ["open", "shipped"]
    assert not params["status"].required
    assert not params["limit"].required
    assert params["limit"].description is None
    assert not params["raw"].has_type
    assert tool.location.line == 6
    assert tool.location.column == 3
    assert params["customer"].location.line == 11


def test_z_object_and_shape_and_wrappers(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
const PATH_RULE = "Must be absolute.";
function pathArg(what: string) {
  return z.string().describe(`${what}. ${PATH_RULE}`);
}
const ReadArgs = z.object({ path: pathArg("The file to read"), head: z.number().optional() });
function wrap<S>(shape: S) { return z.object(shape).meta({ $schema: "x" }); }
server.registerTool("read_file", {
  description: "Read a file. " + "Returns its text.",
  inputSchema: wrap(ReadArgs.shape),
}, async () => ({ content: [] }));
server.registerTool("read_two", {
  description: ["Read two files.", "Returns both."].join(" "),
  inputSchema: ReadArgs.extend({ second: z.string().describe("Second file") }),
}, async () => ({ content: [] }));
server.registerTool("read_some", {
  description: `Read a file`,
  inputSchema: ReadArgs.partial(),
}, async () => ({ content: [] }));
""",
    )
    read = {p.name: p for p in tools["read_file"].params}
    assert read["path"].description == "The file to read. Must be absolute."
    assert read["path"].required and not read["head"].required
    assert tools["read_file"].description == "Read a file. Returns its text."
    assert tools["read_two"].description == "Read two files. Returns both."
    assert [p.name for p in tools["read_two"].params] == ["path", "head", "second"]
    assert not any(p.required for p in tools["read_some"].params)


def test_old_tool_api_overloads(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
server.tool("ping", async () => ({ content: [] }));
server.tool("echo", "Echo the text back to the caller.", { text: z.string() }, async () => ({}));
server.tool("wipe", { force: z.boolean().describe("Skip checks") }, async () => ({}));
server.tool("drop_table", "Drop a table.", { name: z.string() }, { destructiveHint: true },
  async () => ({}));
server.tool("hint_only", "Only hints.", { readOnlyHint: true }, async () => ({}));
""",
    )
    assert tools["ping"].description is None and tools["ping"].params == []
    assert tools["echo"].description == "Echo the text back to the caller."
    assert [p.name for p in tools["echo"].params] == ["text"]
    assert tools["wipe"].description is None
    assert tools["wipe"].params[0].description == "Skip checks"
    assert tools["drop_table"].annotations == {"destructiveHint": True}
    assert tools["hint_only"].annotations == {"readOnlyHint": True}
    assert tools["hint_only"].params == []


def test_consts_spreads_and_dynamic_annotations(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
const name = "delete_note";
const base = { readOnlyHint: false };
const config = {
  description: "Delete one note by id.",
  inputSchema: { id: z.string().describe("Note id") },
  annotations: { ...base, destructiveHint: process.env.X === "1" },
};
export function register(server: McpServer) {
  server.registerTool(name, config, async () => ({ content: [] }));
}
""",
    )
    tool = tools["delete_note"]
    assert tool.description == "Delete one note by id."
    assert tool.annotations["_dynamic"] is True
    assert tool.annotations["readOnlyHint"] is False


def test_unreadable_values_are_not_reported(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "server.ts": HEADER
            + 'import { describeTool, shared } from "some-package";\n'
            + "server.registerTool('dyn', { description: describeTool('dyn'),"
            " inputSchema: { a: shared, b: z.string().describe(describeTool('b')) } },"
            " async () => ({}));\n",
        },
    )
    server = load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)
    result = check_server(server, Config())
    assert [f.rule_id for f in result.findings if f.rule_id.startswith("TW1")] == []
    assert [p.name for p in server.tools[0].params] == ["b"]
    assert not [f for f in result.findings if f.rule_id == "TW201"]


def test_json_schema_input(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
server.registerTool("lookup", {
  description: "Look up a word.",
  inputSchema: { type: "object", properties: {
    word: { type: "string", description: "The word" },
    lang: { type: "string", enum: ["en", "fr"] },
    loose: {},
  }, required: ["word"] },
}, async () => ({}));
""",
    )
    params = {p.name: p for p in tools["lookup"].params}
    assert params["word"].required and params["word"].description == "The word"
    assert params["lang"].enum == ["en", "fr"] and not params["lang"].required
    assert not params["loose"].has_type


def test_resources_and_prompts(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "server.ts": HEADER
            + """
server.resource("config", "config://app", async () => ({ contents: [] }));
server.resource("user", new ResourceTemplate("users://{id}", { list: undefined }),
  { description: "A user by id", mimeType: "application/json" }, async () => ({}));
server.registerResource("doc", "docs://readme", { title: "Readme", description: "The readme" },
  async () => ({}));
server.prompt("review", "Review code", { code: z.string() }, () => ({ messages: [] }));
server.registerPrompt("summarize", {
  title: "Summarize",
  description: "Summarize a text",
  argsSchema: { text: z.string().describe("Text"), style: z.string().optional() },
}, () => ({ messages: [] }));
""",
        },
    )
    server = load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)
    resources = {r.name: r for r in server.resources}
    assert resources["config"].uri == "config://app" and resources["config"].description is None
    assert resources["user"].template and resources["user"].uri == "users://{id}"
    assert resources["user"].mime_type == "application/json"
    assert resources["doc"].title == "Readme"
    prompts = {p.name: p for p in server.prompts}
    assert prompts["review"].description == "Review code"
    assert [a.name for a in prompts["review"].arguments] == ["code"]
    args = {a.name: a for a in prompts["summarize"].arguments}
    assert args["text"].required and not args["style"].required
    assert prompts["summarize"].title == "Summarize"


def test_follows_relative_imports(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "src/index.ts": HEADER
            + 'import { registerTools } from "./tools/index.js";\nregisterTools(server);\n',
            "src/tools/index.ts": 'import { registerEcho } from "./echo.js";\n'
            'export * from "./sum.js";\n'
            "export const registerTools = (s) => { registerEcho(s); };\n",
            "src/tools/echo.ts": 'import { McpServer } from "@modelcontextprotocol/sdk";\n'
            'import { DESC, Schema } from "../shared/index.js";\n'
            "export const registerEcho = (server: McpServer) => {\n"
            '  server.tool("echo", DESC, Schema.shape, async () => ({}));\n'
            "};\n",
            "src/tools/sum.ts": 'import { McpServer } from "@modelcontextprotocol/sdk";\n'
            "export function registerSum(server: McpServer) {\n"
            '  server.registerTool("sum", { description: "Add numbers" }, async () => ({}));\n'
            "}\n",
            "src/shared/index.ts": 'import { z } from "zod";\n'
            'export const DESC = "Echo a message back.";\n'
            "export const Schema = z.object({ message: z.string().describe('Text') });\n",
            "node_modules/pkg/index.ts": "server.registerTool('hidden', {}, () => {});\n",
        },
    )
    server = load_typescript(str(tmp_path / "src/index.ts"), cwd=tmp_path)
    tools = {t.name: t for t in server.tools}
    assert sorted(tools) == ["echo", "sum"]
    assert tools["echo"].description == "Echo a message back."
    assert tools["echo"].params[0].description == "Text"
    assert tools["echo"].location.file == Path("src/tools/echo.ts")
    assert tools["echo"].params[0].location.file == Path("src/shared/index.ts")


def test_import_cycle_and_outside_project(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    (tmp_path / "outside.ts").write_text(
        'server.registerTool("outside", { description: "x" }, () => ({}));\n', encoding="utf-8"
    )
    _write(
        project,
        {
            "a.ts": HEADER
            + 'import "./b.js";\nimport "../outside.js";\n'
            + 'server.registerTool("a", { description: "Tool a." }, () => ({}));\n',
            "b.ts": 'import "./a.js";\nimport { McpServer } from "@modelcontextprotocol/sdk";\n'
            'server.tool("b", "Tool b.", () => ({}));\n',
        },
    )
    server = load_typescript(str(project / "a.ts"), cwd=project)
    assert sorted(t.name for t in server.tools) == ["a", "b"]


def test_suppression_comments(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
// toolwise: disable=TW302
server.tool("run", async () => ({}));
server.registerTool(
  "process", // toolwise: disable=TW101, TW104
  {}, async () => ({}));
""",
    )
    assert tools["run"].suppressed == frozenset({"TW302"})
    assert tools["process"].suppressed == frozenset({"TW101", "TW104"})


def test_identical_registrations_in_branches_are_one_tool(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "server.ts": HEADER
            + """
const config = { description: "Greets." };
if (modern) {
  server.registerTool("greet", config, async () => ({ a: 1 }));
} else {
  server.registerTool("greet", config, async () => ({ b: 2 }));
}
server.registerTool("dupe", { description: "One" }, async () => ({}));
server.registerTool("dupe", { description: "Two" }, async () => ({}));
""",
        },
    )
    server = load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)
    assert [t.name for t in server.tools] == ["greet", "dupe", "dupe"]


@pytest.mark.parametrize("suffix", [".js", ".mjs", ".cjs", ".tsx", ".jsx"])
def test_javascript_and_tsx(tmp_path: Path, suffix: str) -> None:
    body = (
        'const { McpServer } = require("@modelcontextprotocol/sdk/server/mcp.js");\n'
        'const { z } = require("zod");\n'
        "const server = new McpServer({ name: 'x', version: '1' });\n"
        "server.registerTool('delete_user', { description: 'Delete a user.',"
        " inputSchema: { id: z.string() } }, async () => ({}));\n"
    )
    _write(tmp_path, {f"server{suffix}": body})
    server = load_static(str(tmp_path / f"server{suffix}"), cwd=tmp_path)
    assert server.tools[0].name == "delete_user"
    assert server.tools[0].params[0].name == "id"


def test_js_require_is_followed(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "index.cjs": "const { McpServer } = require('@modelcontextprotocol/sdk');\n"
            "require('./tools.cjs');\n",
            "tools.cjs": "const { McpServer } = require('@modelcontextprotocol/sdk');\n"
            "server.tool('t', 'A tool.', async () => ({}));\n",
        },
    )
    server = load_static(str(tmp_path / "index.cjs"), cwd=tmp_path)
    assert [t.name for t in server.tools] == ["t"]


def test_generic_tool_method_needs_the_sdk(tmp_path: Path) -> None:
    _write(tmp_path, {"other.ts": "builder.tool('x', () => 1);\n"})
    with pytest.raises(LoadError, match="No tools found"):
        load_typescript(str(tmp_path / "other.ts"), cwd=tmp_path)


def test_unsaved_source_override(tmp_path: Path) -> None:
    _write(tmp_path, {"server.ts": HEADER})
    path = tmp_path / "server.ts"
    text = HEADER + "server.tool('fresh', 'From the editor.', async () => ({}));\n"
    server = load_static(str(path), cwd=tmp_path, sources={path: text})
    assert [t.name for t in server.tools] == ["fresh"]


def test_missing_file_and_target_with_name(tmp_path: Path) -> None:
    with pytest.raises(LoadError, match="Not a file"):
        load_typescript(str(tmp_path / "nope.ts"), cwd=tmp_path)
    _write(tmp_path, {"server.ts": HEADER})
    with pytest.raises(LoadError, match="file path only"):
        load_static(str(tmp_path / "server.ts") + ":server", cwd=tmp_path)


def test_findings_offer_no_source_fix_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(
        tmp_path,
        {
            "server.ts": HEADER
            + "server.registerTool('delete_order', { description: 'Delete an order.',"
            " inputSchema: { id: z.string() } }, async () => ({}));\n"
        },
    )
    server = load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)
    result = check_server(server, Config())
    tw401 = [f for f in result.findings if f.rule_id == "TW401"]
    assert tw401 and tw401[0].fix == "none"
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    out = runner.invoke(app, ["check", "server.ts", "--fix"])
    assert "Python source only" in out.output
    assert "server.ts:4:21" in out.output
    assert (tmp_path / "server.ts").read_text(encoding="utf-8").count("destructiveHint") == 0
    out = runner.invoke(app, ["check", "server.ts", "--import"])
    assert out.exit_code == 2


def test_string_forms(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
const A = 'single \\'quoted\\'\\n';
server.tool("t1", A + `tpl ${UNKNOWN_THING}`, async () => ({}));
server.tool("t2", dedent`
    Indented text.
    Second line.
  `, async () => ({}));
server.tool("t3", ("  padded  ").trim(), async () => ({}));
server.tool("t4", "\\u0041\\x42\\u{43}", async () => ({}));
""",
    )
    assert tools["t1"].description == "single 'quoted'\ntpl ..."
    assert tools["t2"].description == "Indented text.\nSecond line."
    assert tools["t3"].description == "padded"
    assert tools["t4"].description == "ABC"


def test_crlf_template_literal(tmp_path: Path) -> None:
    _write(tmp_path, {})
    path = tmp_path / "server.ts"
    path.write_bytes(
        (HEADER + "server.tool('t', `Line one.\nLine two.`, async () => ({}));\n")
        .replace("\n", "\r\n")
        .encode()
    )
    server = load_typescript(str(path), cwd=tmp_path)
    assert server.tools[0].description == "Line one.\nLine two."


def test_zod_variants(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
const Modes = ["fast", "slow"] as const;
server.registerTool("z", {
  description: "Zod variants.",
  inputSchema: z.object({
    a: z.optional(z.string().describe("A")),
    b: z.union([z.literal("x"), z.literal("y")]),
    c: z.enum(Modes),
    d: z.string({ description: "D" }),
    e: z.coerce.number().describe("E").nullish(),
    f: z.string().meta({ description: "F" }),
    g: z.object({ inner: z.string() }).describe("G"),
    h: z.string().array(),
    i: z.literal(3),
  }).pick({ a: true, b: true, c: true, d: true, e: true, f: true, g: true, h: true, i: true }),
}, async () => ({}));
""",
    )
    params = {p.name: p for p in tools["z"].params}
    assert params["a"].description == "A" and not params["a"].required
    assert params["b"].enum == ["x", "y"]
    assert params["c"].enum == ["fast", "slow"]
    assert params["d"].description == "D"
    assert params["e"].description == "E" and not params["e"].required
    assert params["f"].description == "F"
    assert params["g"].description == "G"
    assert params["h"].annotation == "z.array()"
    assert params["i"].enum == [3]


def test_re_exports_namespaces_and_index_files(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "server.mts": HEADER
            + 'import * as text from "./text/index.mjs";\n'
            + 'import { Shape as S, NAME } from "./barrel";\n'
            + 'import Default from "./default.mjs";\n'
            + "server.tool(NAME, text.DESC, S, async () => ({}));\n"
            + "server.tool('other', text.MORE, async () => ({}));\n",
            "text/index.mts": 'export { DESC } from "./desc.mjs";\nexport * from "./more.mjs";\n',
            "text/desc.mts": 'export const DESC = "Described in another file.";\n',
            "text/more.mts": 'export const MORE = "More text.";\n',
            "barrel/index.ts": 'import { NAME } from "./name";\nexport { NAME };\n'
            'export * from "./shape";\n',
            "barrel/name.ts": 'export const NAME = "named_tool";\n',
            "barrel/shape.ts": 'import { z } from "zod";\n'
            'export const Shape = { q: z.string().describe("Query") };\n',
            "default.mts": "export default 1;\n",
        },
    )
    server = load_static(str(tmp_path / "server.mts"), cwd=tmp_path)
    tools = {t.name: t for t in server.tools}
    assert tools["named_tool"].description == "Described in another file."
    assert tools["named_tool"].params[0].description == "Query"
    assert tools["other"].description == "More text."


def test_const_object_members_and_shadowing(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
const TEXT = { short: "Short text.", nested: { deep: "Deep text." } };
const label = "outer";
server.tool("member", TEXT.short, async () => ({}));
server.tool("deep", TEXT.nested.deep, async () => ({}));
function add(server: McpServer, label: string) {
  server.tool("shadowed", label, async () => ({}));
}
const inner = () => {
  const label = "Inner label text.";
  server.tool("inner", label, async () => ({}));
};
server.tool("numeric", "Answer " + 42, async () => ({}));
""",
    )
    assert tools["member"].description == "Short text."
    assert tools["deep"].description == "Deep text."
    assert tools["shadowed"].description == "..."  # a parameter: unknown, not missing
    assert "TW101" in tools["shadowed"].suppressed
    assert tools["inner"].description == "Inner label text."
    assert tools["numeric"].description == "Answer 42"


def test_json_schema_literals(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
const LIMIT = -5;
server.registerTool("j", {
  description: "JSON schema literals.",
  inputSchema: zodToJsonSchemaLike({
    type: "object",
    properties: {
      n: { type: "integer", description: `Count`, minimum: LIMIT, maximum: 1e3, default: null },
      flag: { type: "boolean", description: DYNAMIC_TEXT },
      hex: { anyOf: [{ type: "string" }], default: 0x10 },
      junk: 5,
    },
    required: ["n", 7],
  }),
}, async () => ({}));
""",
    )
    params = {p.name: p for p in tools["j"].params}
    assert params["n"].required and params["n"].description == "Count"
    assert params["flag"].description == "..."
    assert params["hex"].has_type
    assert "junk" not in params


def test_prompt_and_resource_edge_cases(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "server.ts": HEADER
            + """
server.prompt("bare", () => ({ messages: [] }));
server.prompt("shaped", { topic: z.string() }, () => ({ messages: [] }));
server.registerPrompt("dyn", { description: makeText() }, () => ({ messages: [] }));
server.resource("short", "a://b");
server.registerResource("dyn_res", URI_FROM_ENV, { description: makeText() }, async () => ({}));
""",
        },
    )
    server = load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)
    prompts = {p.name: p for p in server.prompts}
    assert prompts["bare"].description is None
    assert [a.name for a in prompts["shaped"].arguments] == ["topic"]
    assert "TW511" in prompts["dyn"].suppressed
    resources = {r.name: r for r in server.resources}
    assert "short" not in resources  # no handler: not a registration
    assert resources["dyn_res"].uri == "<unknown uri: dyn_res>"
    assert "TW501" in resources["dyn_res"].suppressed


def test_files_that_are_not_read(tmp_path: Path) -> None:
    from toolwise.loaders import typescript

    _write(
        tmp_path,
        {
            "server.ts": HEADER
            + 'import "./big.js";\nimport "./missing.js";\nimport "pkg";\n'
            + 'import "./dir";\n'
            + "server.tool('t', 'A tool.', async () => ({}));\n",
            "big.ts": "// " + "x" * 100 + "\n",
            "dir/index.ts": 'import { McpServer } from "@modelcontextprotocol/sdk";\n'
            "server.tool('from_index', 'From the index file.', async () => ({}));\n",
        },
    )
    old = typescript.MAX_FILE_BYTES
    typescript.MAX_FILE_BYTES = 50
    try:
        with pytest.raises(LoadError, match="Could not read"):
            load_typescript(str(tmp_path / "big.ts"), cwd=tmp_path)
    finally:
        typescript.MAX_FILE_BYTES = old
    server = load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)
    assert sorted(t.name for t in server.tools) == ["from_index", "t"]


def test_install_hint_when_tree_sitter_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    _write(tmp_path, {"server.ts": HEADER})
    monkeypatch.setitem(sys.modules, "tree_sitter_typescript", None)
    with pytest.raises(LoadError, match=r"toolwise-mcp\[ts\]"):
        load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)


# -- fixes from the review of the TypeScript loader -----------------------------------------


def test_default_exports_and_local_export_aliases(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "schemas/id.ts": 'import { z } from "zod";\n'
            'export default z.string().describe("The order id");\n',
            "schemas/arg.ts": 'import { z } from "zod";\n'
            "export default function arg(what: string) { return z.string().describe(what); }\n",
            "schemas/named.ts": 'import { z } from "zod";\n'
            'const local = z.number().describe("How many to return");\n'
            "export { local as limit, local as default };\n",
            "schemas/index.ts": 'export { default as idSchema, limit as max } from "./named.js";\n'
            'export * as all from "./id.js";\n',
        },
    )
    tools = _load(
        tmp_path,
        """
import idSchema from "./schemas/id.js";
import arg from "./schemas/arg";
import { limit } from "./schemas/named.js";
import named from "./schemas/named.js";
import { idSchema as viaIndex, max, local } from "./schemas";
server.tool("get_order", "Get one order. Use this when the user names an order; returns it.", {
  id: idSchema,
  note: arg("A note for the log"),
  limit,
  again: named,
  viaIndex,
  max,
  local,
}, async () => ({ content: [] }));
""",
    )
    params = {p.name: p.description for p in tools["get_order"].params}
    assert params == {
        "id": "The order id",
        "note": "A note for the log",
        "limit": "How many to return",
        "again": "How many to return",
        "viaIndex": "How many to return",
        "max": "How many to return",
    }  # "local" is not exported by that name, so it is left out


def test_commonjs_require_and_exports(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "args.js": 'const { z } = require("zod");\n'
            'const query = z.string().describe("Text to search for");\n'
            'module.exports = { query, page: z.number().describe("Page number") };\n'
            'module.exports.size = z.number().describe("Page size");\n'
            'exports.sort = z.enum(["asc", "desc"]).describe("Sort order");\n',
            "whole.js": 'const z = require("zod");\n'
            'module.exports = z.string().describe("Language code");\n',
            "legacy.ts": 'import { z } from "zod";\n'
            'export const region = z.string().describe("Region name");\n',
            "server.js": "const { McpServer } = "
            'require("@modelcontextprotocol/sdk/server/mcp.js");\n'
            'const { z } = require("zod");\n'
            'const { query, page: pageArg } = require("./args");\n'
            'const args = require("./args.js");\n'
            'const lang = require("./whole");\n'
            'const server = new McpServer({ name: "x", version: "1" });\n'
            'server.tool("search_docs", "Search the docs. Use this when asked; returns hits.", {\n'
            "  query, page: pageArg, size: args.size, sort: args.sort, lang,\n"
            "}, async () => ({ content: [] }));\n",
        },
    )
    server = load_typescript(str(tmp_path / "server.js"), cwd=tmp_path)
    params = {p.name: p for p in server.tools[0].params}
    assert {n: p.description for n, p in params.items()} == {
        "query": "Text to search for",
        "page": "Page number",
        "size": "Page size",
        "sort": "Sort order",
        "lang": "Language code",
    }
    assert params["sort"].enum == ["asc", "desc"]
    # TypeScript's import x = require(...)
    (tmp_path / "server.ts").write_text(
        HEADER + 'import legacy = require("./legacy");\n'
        'server.tool("pick_region", { region: legacy.region }, async () => ({}));\n',
        encoding="utf-8",
    )
    server = load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)
    assert server.tools[0].params[0].description == "Region name"


def test_native_enum_values(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        """
enum Status { Open = "open", Closed = "closed" }
enum Level { Low, Mid, High = 10, Top }
const Sizes = { S: "s", M: "m" } as const;
enum Computed { A = Math.random() }
server.tool("list_tickets", "List tickets. Use this when asked; returns a list.", {
  status: z.nativeEnum(Status).describe("One of open or closed"),
  level: z.nativeEnum(Level).describe("Priority"),
  size: z.nativeEnum(Sizes).describe("Shirt size"),
  other: z.nativeEnum(Computed).describe("Something"),
}, async () => ({ content: [] }));
""",
    )
    params = {p.name: p for p in tools["list_tickets"].params}
    assert params["status"].enum == ["open", "closed"]
    assert params["level"].enum == [0, 1, 10, 11]
    assert params["size"].enum == ["s", "m"]
    assert params["other"].enum is None
    server = load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)
    found = check_server(server, Config(select=["TW204"])).findings
    assert found == []  # the values are in the schema: not "enum in prose"


def test_suppressions_count_lines_as_tree_sitter_does(tmp_path: Path) -> None:
    tools = _load(
        tmp_path,
        'const NOTE = "line\u2028separator";\n'
        "server.tool('delete_a', 'Delete A.', async () => ({})); // toolwise: disable=TW401\n"
        "server.tool('delete_b', 'Delete B.', async () => ({}));\n",
    )
    assert "TW401" in tools["delete_a"].suppressed
    assert "TW401" not in tools["delete_b"].suppressed


def _messages(tmp_path: Path, body: str) -> dict[str, str]:
    _write(tmp_path, {"server.ts": HEADER + body})
    server = load_typescript(str(tmp_path / "server.ts"), cwd=tmp_path)
    return {f.rule_id: f.message for f in check_server(server).findings}


def test_typescript_findings_give_typescript_advice(tmp_path: Path) -> None:
    messages = _messages(
        tmp_path,
        """
server.registerTool("delete_order", {
  inputSchema: {
    id: z.string(),
    mode: z.string().describe("One of 'soft' or 'hard'"),
    extra: z.any().describe("Anything else"),
  },
}, async () => ({ content: [] }));
server.tool("get_order", "Get an order by id, for the order page.", async () => ({}));
server.tool("create_order", "Create an order for the cart. Use this when asked.", async () => ({}));
server.resource("orders", "orders://all", async () => ({ contents: [] }));
server.registerPrompt("summary", { argsSchema: { topic: z.string() } }, async () => ({}));
""",
    )
    expected = {
        "TW101": "Add description to the registerTool config",
        "TW104": "Say it in the description, or declare an outputSchema.",
        "TW106": "Say what it returns or throws when",
        "TW201": 'Add .describe("...") to its schema.',
        "TW203": "Use a concrete zod type",
        "TW204": "Use z.enum([...]) so the schema enforces them.",
        "TW401": "Add annotations: { destructiveHint: true }.",
        "TW402": "add annotations: { readOnlyHint: true }; otherwise set readOnlyHint to false.",
        "TW501": "Add description to its metadata object.",
        "TW511": "add description to the registerPrompt config",
        "TW512": 'Add .describe("...") to its schema.',
    }
    for rule_id, text in expected.items():
        assert text in messages[rule_id], rule_id
    python_only = ("docstring", "description=", "Returns:", "Literal[", "Field(", "True}")
    for rule_id, message in messages.items():
        assert not any(word in message for word in python_only), (rule_id, message)


def test_json_schema_findings_give_json_schema_advice(tmp_path: Path) -> None:
    messages = _messages(
        tmp_path,
        """
server.registerTool("set_mode", {
  description: "Set the mode. Use this when asked; returns the new mode or an error.",
  inputSchema: {
    type: "object",
    properties: { mode: { description: "One of 'fast' or 'slow'" }, level: { type: "number" } },
  },
}, async () => ({ content: [] }));
""",
    )
    assert 'Add "description" to its property in the input schema.' in messages["TW201"]
    assert 'Give its property a JSON Schema "type"' in messages["TW203"]
    assert 'Add an "enum" list to its property so the schema enforces them.' in messages["TW204"]
