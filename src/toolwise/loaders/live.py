"""Live loader: connects to a running MCP server and lists what it exposes.

Needs the optional ``live`` extra (``pip install toolwise-mcp[live]``), which installs the
official ``mcp`` package. It only calls ``initialize`` and ``tools/list``; it never calls a
tool (SRS 8.1).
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


def load_live(target: LiveTarget) -> ServerModel:
    try:
        import anyio
    except ImportError as exc:  # pragma: no cover - anyio ships with mcp
        raise LoadError(
            "Live mode needs the 'live' extra: pip install 'toolwise-mcp[live]'"
        ) from exc
    try:
        entries = anyio.run(_list_tools, target)
    except LoadError:
        raise
    except TimeoutError as exc:
        raise LoadError(
            f"Timed out after {target.timeout:g}s talking to {target.describe()}"
        ) from exc
    except Exception as exc:
        detail = mask(f"{type(exc).__name__}: {exc}", target.headers)
        raise LoadError(f"Could not list tools from {target.describe()}: {detail}") from exc
    return server_from_entries(entries, source=target.describe())


async def _list_tools(target: LiveTarget) -> list[dict[str, Any]]:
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


async def _list_page(session: Any, cursor: str | None) -> Any:
    if cursor is None:
        return await session.list_tools()
    try:  # mcp 2.x
        from mcp.types import PaginatedRequestParams

        return await session.list_tools(params=PaginatedRequestParams(cursor=cursor))
    except (ImportError, TypeError):  # pragma: no cover - mcp 1.x
        return await session.list_tools(cursor)


async def _collect(session: Any) -> list[dict[str, Any]]:
    await session.initialize()
    entries: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(MAX_PAGES):
        result = await _list_page(session, cursor)
        entries.extend(t.model_dump(by_alias=True, exclude_none=True) for t in result.tools)
        cursor = getattr(result, "next_cursor", None) or getattr(result, "nextCursor", None)
        if not cursor:
            break
    return entries
