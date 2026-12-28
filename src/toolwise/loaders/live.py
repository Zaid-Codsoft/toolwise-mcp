"""Live loader: connects to a running MCP server and lists what it exposes.

Needs the optional ``live`` extra (``pip install toolwise-mcp[live]``), which installs the
official ``mcp`` package. It only calls ``initialize`` and, for each capability the server
advertises, ``tools/list``, ``resources/list`` and ``resources/templates/list``, or
``prompts/list``. It never calls a tool, reads a resource or gets a prompt (SRS 8.1).
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from toolwise.loaders.errors import LoadError
from toolwise.loaders.schema import server_from_entries
from toolwise.model import ServerModel

DEFAULT_TIMEOUT = 20.0
MAX_PAGES = 100
METHOD_NOT_FOUND = -32601


@dataclass(frozen=True)
class LiveTarget:
    """Where and how to reach a running server."""

    stdio: str | None = None
    url: str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    timeout: float = DEFAULT_TIMEOUT

    def describe(self) -> str:
        return self.url or f"stdio: {self.stdio}"


def split_command(command: str, windows: bool | None = None) -> list[str]:
    """Split a ``--stdio`` command. On Windows, keep backslashes but drop the quotes."""
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return shlex.split(command)
    parts = shlex.split(command, posix=False)
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]


class HeaderError(ValueError):
    """A bad ``--header`` value. A usage error (exit 2), and never echoes the value."""


def parse_headers(
    specs: list[str] | None, environ: Mapping[str, str] | None = None
) -> dict[str, str]:
    """``NAME=env:VAR`` reads the value from the environment; ``NAME=value`` uses it as is."""
    env = os.environ if environ is None else environ
    headers: dict[str, str] = {}
    for spec in specs or []:
        name, sep, value = spec.partition("=")
        if not sep or not name.strip() or ":" in name:
            shown = spec.split(":", 1)[0].split("=", 1)[0].strip() or "?"
            raise HeaderError(
                f"Header '{shown}' must look like NAME=env:VAR or NAME=value "
                "(not the curl 'Name: value' form). The value is not shown."
            )
        if value.startswith("env:"):
            var = value[4:]
            if var not in env:
                raise HeaderError(
                    f"Header {name.strip()} needs environment variable {var}, which is not set"
                )
            value = env[var]
        headers[name.strip()] = value
    return headers


def mask(text: str, secrets: Mapping[str, str]) -> str:
    """Replace every header value that appears in text (NFR-6), longest first."""
    for value in sorted(secrets.values(), key=len, reverse=True):
        if value:
            text = text.replace(value, "****")
    return text


def _innermost(exc: BaseException) -> BaseException:
    """The first leaf of an exception group (anyio task groups wrap the real error)."""
    while True:
        inner = getattr(exc, "exceptions", None)
        if not isinstance(inner, (list, tuple)) or len(inner) == 0:
            return exc
        first = inner[0]
        if not isinstance(first, BaseException):
            return exc
        exc = first


def load_live(target: LiveTarget) -> ServerModel:
    try:
        import anyio
    except ImportError as exc:  # pragma: no cover - anyio ships with mcp
        raise LoadError(
            "Live mode needs the 'live' extra: pip install 'toolwise-mcp[live]'"
        ) from exc
    try:
        listed = anyio.run(_list_tools, target)
    except LoadError:
        raise
    except TimeoutError as exc:
        raise LoadError(
            f"Timed out after {target.timeout:g}s talking to {target.describe()}"
        ) from exc
    except Exception as exc:
        cause = _innermost(exc)
        if isinstance(cause, TimeoutError):
            raise LoadError(
                f"Timed out after {target.timeout:g}s talking to {target.describe()}"
            ) from exc
        detail = mask(f"{type(cause).__name__}: {cause}", target.headers)
        raise LoadError(f"Could not list tools from {target.describe()}: {detail}") from exc
    return server_from_entries(
        listed["tools"],
        source=target.describe(),
        resources=listed["resources"],
        resource_templates=listed["resourceTemplates"],
        prompts=listed["prompts"],
    )


async def _list_tools(target: LiveTarget) -> dict[str, list[dict[str, Any]]]:
    try:
        import anyio
        from mcp import ClientSession
    except ImportError as exc:
        raise LoadError(
            "Live mode needs the 'live' extra: pip install 'toolwise-mcp[live]'"
        ) from exc

    with anyio.fail_after(target.timeout):
        if target.stdio:
            from mcp.client.stdio import StdioServerParameters, stdio_client

            parts = split_command(target.stdio)
            if not parts:
                raise LoadError("--stdio needs a command")
            params = StdioServerParameters(command=parts[0], args=parts[1:])
            # stdio_client cleans up the child process when the block exits
            async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
                return await _collect(session)
        if target.url:
            async with _http_streams(target) as streams:
                read, write = streams[0], streams[1]
                async with ClientSession(read, write) as session:
                    return await _collect(session)
    raise LoadError("Give --stdio or --url for live mode")


def _http_streams(target: LiveTarget) -> Any:
    """Streamable HTTP client for both the 1.x and 2.x ``mcp`` packages."""
    from mcp.client import streamable_http

    url = target.url or ""
    new_client = getattr(streamable_http, "streamable_http_client", None)
    if new_client is not None:  # mcp 2.x takes a ready httpx client
        make_http = streamable_http.__dict__["create_mcp_http_client"]
        return new_client(url, http_client=make_http(headers=dict(target.headers)))
    old_client = streamable_http.__dict__["streamablehttp_client"]  # pragma: no cover - mcp 1.x
    return old_client(url, headers=dict(target.headers))  # pragma: no cover


async def _list_page(session: Any, method: str, cursor: str | None) -> Any:
    lister = getattr(session, method)
    if cursor is None:
        return await lister()
    try:  # mcp 2.x
        from mcp.types import PaginatedRequestParams

        return await lister(params=PaginatedRequestParams(cursor=cursor))
    except (ImportError, TypeError):  # pragma: no cover - mcp 1.x
        return await lister(cursor)


def _method_not_found(exc: Exception) -> bool:
    """A JSON-RPC "method not found" error (``McpError`` in mcp 1.x, ``MCPError`` in 2.x)."""
    return getattr(getattr(exc, "error", None), "code", None) == METHOD_NOT_FOUND


async def _list_all(
    session: Any, method: str, field: str, *, optional: bool = False
) -> list[dict[str, Any]]:
    """Every page of one ``*/list`` method, up to MAX_PAGES. With ``optional``, a server that
    does not implement the method gives an empty list instead of an error."""
    entries: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(MAX_PAGES):
        try:
            result = await _list_page(session, method, cursor)
        except Exception as exc:
            if optional and _method_not_found(exc):
                return entries
            raise
        camel = "".join(w if i == 0 else w.title() for i, w in enumerate(field.split("_")))
        items = getattr(result, field, None) or getattr(result, camel, None) or []  # 2.x, 1.x
        entries.extend(item.model_dump(by_alias=True, exclude_none=True) for item in items)
        cursor = getattr(result, "next_cursor", None) or getattr(result, "nextCursor", None)
        if not cursor:
            break
    return entries


async def _collect(session: Any) -> dict[str, list[dict[str, Any]]]:
    init = await session.initialize()
    capabilities = getattr(init, "capabilities", None)
    listed: dict[str, list[dict[str, Any]]] = {
        "tools": [],
        "resources": [],
        "resourceTemplates": [],
        "prompts": [],
    }
    # only what the server says it supports; a server without them may answer with an error
    if capabilities is None or getattr(capabilities, "tools", None) is not None:
        listed["tools"] = await _list_all(session, "list_tools", "tools")
    if getattr(capabilities, "resources", None) is not None:
        listed["resources"] = await _list_all(session, "list_resources", "resources")
        # the resources capability covers templates, but servers built on the low-level SDK
        # often implement only resources/list
        listed["resourceTemplates"] = await _list_all(
            session, "list_resource_templates", "resource_templates", optional=True
        )
    if getattr(capabilities, "prompts", None) is not None:
        listed["prompts"] = await _list_all(session, "list_prompts", "prompts")
    return listed
