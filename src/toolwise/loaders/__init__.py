"""Loaders turn an input (source code, a live server, a JSON file) into a ServerModel."""

from toolwise.loaders.static import LoadError, load_static

__all__ = ["LoadError", "load_static"]
