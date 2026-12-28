"""Parse Python source without letting a deeply nested file crash the process.

``ast.parse`` recurses in C. On a thread with a small stack (the main thread on
Windows gets 1 MB) a very deeply nested expression overflows that stack and the
interpreter aborts, which no ``except`` can catch. Parsing runs on a worker
thread with a large stack instead, so the parser reaches its own limit first and
raises an exception the caller handles.
"""

from __future__ import annotations

import ast
import threading
from typing import Any

# Tried in order: Windows refuses 256 MB and larger, so stay well below that.
PARSE_STACK_SIZES = (64 * 1024 * 1024, 16 * 1024 * 1024)
_STACK_LOCK = threading.Lock()


def parse_source(source: str, filename: str) -> ast.Module:
    """Return ``ast.parse(source, filename)``, run on a thread with a large stack.

    Raises whatever ``ast.parse`` raises (SyntaxError, ValueError, RecursionError,
    MemoryError).
    """
    result: dict[str, Any] = {}

    def run() -> None:
        try:
            result["tree"] = ast.parse(source, filename=filename)
        except BaseException as exc:  # re-raised in the calling thread
            result["error"] = exc

    with _STACK_LOCK:
        previous = threading.stack_size()
        for size in PARSE_STACK_SIZES:
            try:
                threading.stack_size(size)
                break
            except (ValueError, RuntimeError):  # the platform refuses this stack size
                continue
        else:
            return ast.parse(source, filename=filename)
        try:
            worker = threading.Thread(target=run, name="toolwise-parse", daemon=True)
            worker.start()
        finally:
            threading.stack_size(previous)
    worker.join()
    if "error" in result:
        raise result["error"]
    tree: ast.Module = result["tree"]
    return tree
