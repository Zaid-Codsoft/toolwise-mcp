"""Loaders turn an input (source code, a live server, a JSON file) into a ServerModel."""

from toolwise.loaders.errors import LoadError
from toolwise.loaders.jsonfile import load_json
from toolwise.loaders.static import load_static

__all__ = ["LoadError", "load_json", "load_static"]
