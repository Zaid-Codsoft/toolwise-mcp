"""Look up a server in the official MCP Registry and say how to check it.

``toolwise check --registry NAME_OR_URL`` reads one entry from the registry's read-only REST
API (``GET /v0.1/servers/{name}/versions/latest``, the name URL-encoded). An entry is a
``server.json`` document, wrapped as ``{"server": {...}, "_meta": {...}}`` in API responses.

What toolwise does with it:

* the entry has a ``streamable-http`` remote with a plain https URL: that URL is checked in
  live mode, exactly like ``--url`` (``initialize`` and the list methods only, never a tool call)
* otherwise it prints how to check the server: from the GitHub repository in static mode
  (nothing is run), or from the package in live mode (which runs the package)

Set ``TOOLWISE_REGISTRY_URL`` to use another registry that implements the same API.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shlex
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from toolwise import __version__

DEFAULT_REGISTRY = "https://registry.modelcontextprotocol.io"
API_VERSION = "v0.1"
MAX_RESPONSE_BYTES = 2_000_000
OFFICIAL_META = "io.modelcontextprotocol.registry/official"


class RegistryError(Exception):
    """The entry could not be fetched or is not a server entry."""


@dataclass
class Package:
    registry_type: str
    identifier: str
    version: str | None = None
    transport: str | None = None


@dataclass
class Remote:
    type: str
    url: str
    required_headers: list[str] = field(default_factory=list)


@dataclass
class RegistryEntry:
    name: str
    version: str | None
    description: str | None
    repository_url: str | None
    repository_subfolder: str | None
    packages: list[Package]
    remotes: list[Remote]
    status: str | None = None

    def checkable_remote(self) -> Remote | None:
        """The first remote toolwise can check as is: streamable HTTP, https, no URL variables."""
        for remote in self.remotes:
            if (
                remote.type == "streamable-http"
                and remote.url.startswith("https://")
                and "{" not in remote.url
            ):
                return remote
        return None


def registry_base() -> str:
    return os.environ.get("TOOLWISE_REGISTRY_URL", DEFAULT_REGISTRY).rstrip("/")


def entry_url(name_or_url: str, base: str | None = None) -> str:
    """A full URL is used as given; a server name becomes its ``versions/latest`` URL."""
    if name_or_url.startswith(("https://", "http://")):
        return name_or_url
    name = name_or_url.strip()
    if not name or "/" not in name:
        raise RegistryError(
            f"'{name_or_url}' is not a registry server name (like io.github.owner/server) or URL"
        )
    quoted = urllib.parse.quote(name, safe="")
    return f"{base or registry_base()}/{API_VERSION}/servers/{quoted}/versions/latest"


def fetch(url: str, timeout: float = 20.0) -> Any:
    """GET a JSON document. Tests replace this function."""
    if not url.startswith(("https://", "http://")):
        raise RegistryError(f"Only http(s) registry URLs are supported: {url}")
    try:
        request = urllib.request.Request(
            url, headers={"Accept": "application/json", "User-Agent": f"toolwise/{__version__}"}
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise RegistryError(f"Not found in the registry: {url}") from exc
        raise RegistryError(f"The registry answered HTTP {exc.code} for {url}") from exc
    except (urllib.error.URLError, OSError, TimeoutError, http.client.HTTPException) as exc:
        raise RegistryError(f"Could not reach the registry at {url}: {exc}") from exc
    except ValueError as exc:  # a malformed URL, e.g. "http://[::1"
        raise RegistryError(f"Not a valid registry URL: {url}: {exc}") from exc
    if len(body) > MAX_RESPONSE_BYTES:
        raise RegistryError(f"The registry response is larger than {MAX_RESPONSE_BYTES} bytes")
    try:
        return json.loads(body)
    except (ValueError, RecursionError) as exc:  # not JSON, not UTF-8, or nested too deeply
        raise RegistryError(f"The registry did not return JSON: {exc}") from exc


def lookup(name_or_url: str, timeout: float = 20.0) -> RegistryEntry:
    return parse_entry(fetch(entry_url(name_or_url), timeout))


def parse_entry(data: Any) -> RegistryEntry:
    """Read a registry API response or a bare ``server.json``."""
    if isinstance(data, dict) and isinstance(data.get("servers"), list):
        servers = data["servers"]
        if len(servers) != 1:
            raise RegistryError(
                f"The registry returned {len(servers)} servers; give one server's name"
            )
        data = servers[0]
    if not isinstance(data, dict):
        raise RegistryError("The registry response is not a server entry")
    meta: dict[str, Any] = data["_meta"] if isinstance(data.get("_meta"), dict) else {}
    server = data.get("server", data)
    if not isinstance(server, dict) or not isinstance(server.get("name"), str):
        raise RegistryError("The registry response has no server name")
    repo: dict[str, Any] = server.get("repository") or {}
    if not isinstance(repo, dict):
        repo = {}
    official: dict[str, Any] = meta.get(OFFICIAL_META) or {}
    if not isinstance(official, dict):
        official = {}
    return RegistryEntry(
        name=_CONTROL.sub("", server["name"]),
        version=_str(server.get("version")),
        description=_str(server.get("description")),
        repository_url=_str(repo.get("url")),
        repository_subfolder=_str(repo.get("subfolder")),
        packages=[p for p in map(_package, _list(server.get("packages"))) if p is not None],
        remotes=[r for r in map(_remote, _list(server.get("remotes"))) if r is not None],
        status=_str(official.get("status")) or _str(server.get("status")),
    )


_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _str(value: Any) -> str | None:
    """A non-empty string from the entry. Control characters (terminal escapes) are removed,
    since entries are written by anyone and get printed."""
    return (_CONTROL.sub("", value) or None) if isinstance(value, str) else None


def _list(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _package(data: dict[str, Any]) -> Package | None:
    kind = _str(data.get("registryType"))
    identifier = _str(data.get("identifier"))
    if kind is None or identifier is None:
        return None
    transport = data.get("transport")
    return Package(
        registry_type=kind,
        identifier=identifier,
        version=_str(data.get("version")),
        transport=_str(transport.get("type")) if isinstance(transport, dict) else None,
    )


def _remote(data: dict[str, Any]) -> Remote | None:
    kind, url = _str(data.get("type")), _str(data.get("url"))
    if kind is None or url is None:
        return None
    required = [
        name
        for h in _list(data.get("headers"))
        # Real entries often mark an auth header only as a secret (GitHub's Authorization
        # header has isSecret and no isRequired), and the server refuses a call without it.
        if (name := _str(h.get("name"))) is not None
        and (h.get("isRequired") is True or h.get("isSecret") is True)
    ]
    return Remote(type=kind, url=url, required_headers=required)


def _package_command(package: Package) -> str | None:
    """A command that starts the package over stdio, for ``--stdio``. It runs the package."""
    pinned = package.version
    # Entries are untrusted: quote what they give, since users copy these commands.
    if package.registry_type == "npm":
        return f"npx -y {shlex.quote(package.identifier + ('@' + pinned if pinned else ''))}"
    if package.registry_type == "pypi":
        return f"uvx {shlex.quote(package.identifier + ('==' + pinned if pinned else ''))}"
    if package.registry_type == "oci":
        return f"docker run -i --rm {shlex.quote(package.identifier)}"
    return None


def explain(entry: RegistryEntry) -> str:
    """How to check a server toolwise cannot check from the entry alone."""
    lines = [f"{entry.name} {entry.version or ''}".rstrip()]
    if entry.description:
        lines.append(entry.description)
    if entry.status and entry.status != "active":
        lines.append(f"Registry status: {entry.status}")
    lines.append("")
    lines.append("toolwise cannot check this entry directly. Ways to check it:")
    steps = 0
    if entry.repository_url:
        steps += 1
        folder = (entry.repository_subfolder or "").strip("/")
        if folder in ("", ".") or ".." in folder.split("/"):
            folder = ""
        lines += [
            f"{steps}. From source, without running anything (static mode):",
            f"     git clone --depth 1 -- {shlex.quote(entry.repository_url)} server-src",
            f"     cd {shlex.quote('server-src/' + folder if folder else 'server-src')}",
            "     toolwise check <the file that creates the server: server.py, src/index.ts>",
        ]
    for package in entry.packages:
        if package.transport not in (None, "stdio"):
            continue
        command = _package_command(package)
        if command is None:
            continue
        steps += 1
        lines += [
            f"{steps}. From the {package.registry_type} package "
            "(live mode; this RUNS the package):",
            f"     toolwise check --stdio {shlex.quote(command)}",
        ]
    for remote in entry.remotes:
        steps += 1
        if remote.type != "streamable-http":
            lines.append(
                f"{steps}. The {remote.type} remote {remote.url} is not supported by toolwise."
            )
        elif "{" in remote.url:
            lines.append(
                f"{steps}. The remote {remote.url} has URL variables. Fill them in and run "
                "toolwise check --url URL"
            )
        else:
            headers = " ".join(
                f"--header {shlex.quote(h + '=env:VAR')}" for h in remote.required_headers
            )
            command = f"toolwise check --url {shlex.quote(remote.url)} {headers}".rstrip()
            lines.append(f"{steps}. The remote: {command}")
    if steps == 0:
        lines.append("   The entry lists no repository, package or remote toolwise can use.")
    return "\n".join(lines)
