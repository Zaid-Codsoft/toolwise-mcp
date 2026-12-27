"""Errors shared by all loaders."""

from __future__ import annotations


class LoadError(Exception):
    """The target could not be found, parsed or connected to."""
