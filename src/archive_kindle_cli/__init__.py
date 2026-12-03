"""Compatibility imports for versions released before the package rename."""

import sys
from importlib import import_module

from article_to_kindle import __version__ as __version__

# Share module objects so exceptions and other types retain their identity.
for _name in ("cli", "epub_builder", "extract", "fetch", "images", "pipeline", "send"):
    _module = import_module(f"article_to_kindle.{_name}")
    sys.modules[f"{__name__}.{_name}"] = _module
    globals()[_name] = _module
