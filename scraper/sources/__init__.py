"""Sources by key. Register a new one here."""
from __future__ import annotations

from importlib import import_module

from sources.base import Source

# key -> "module:Class" (imported only when used)
SOURCES = {
    "isr":     "sources.isr:IsrSource",
    "example": "sources.example:ExampleSource",
}
DEFAULT_SOURCE = "isr"

_loaded: dict[str, Source] = {}


def get_source(key: str) -> Source:
    if key not in SOURCES:
        raise KeyError(f"unknown source {key!r}; choose from {', '.join(SOURCES)}")
    if key not in _loaded:
        module, cls = SOURCES[key].split(":")
        _loaded[key] = getattr(import_module(module), cls)()
    return _loaded[key]
