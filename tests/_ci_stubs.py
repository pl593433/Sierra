"""Fallback stubs for optional desktop/audio dependencies in minimal CI environments.

When real packages (e.g. sounddevice, numpy, PyQt6, google-genai) are installed,
this module leaves sys.modules untouched so tests exercise the real imports.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import types
from unittest.mock import MagicMock

STUBS_INSTALLED = False

_OPTIONAL_MAIN_MODULES = (
    "sounddevice",
    "numpy",
    "bs4",
    "google.genai",
    "google.genai.types",
    "PyQt6",
    "PyQt6.QtCore",
    "PyQt6.QtGui",
    "PyQt6.QtWidgets",
    "googleapiclient",
    "googleapiclient.discovery",
    "googleapiclient.errors",
    "googleapiclient.discovery_cache",
    "google.auth",
    "google.auth.exceptions",
    "google.auth.transport",
    "google.auth.transport.requests",
    "google.oauth2",
    "google.oauth2.credentials",
    "google_auth_oauthlib",
    "google_auth_oauthlib.flow",
    "httplib2",
)


class _StubModule(types.ModuleType):
    """Lightweight package-like stub returning MagicMock attributes on demand."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.__path__ = []
        self.__file__ = f"<ci-stub:{name}>"
        self.__spec__ = importlib.machinery.ModuleSpec(name, loader=None, is_package=True)

    def __getattr__(self, item: str):
        if item.startswith("__") and item.endswith("__"):
            raise AttributeError(item)
        value = MagicMock(name=f"{self.__name__}.{item}")
        setattr(self, item, value)
        return value


def _is_importable(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except ModuleNotFoundError:
        return False


def _install_stub_tree(module_name: str) -> None:
    parts = module_name.split(".")
    for index in range(1, len(parts) + 1):
        sub_name = ".".join(parts[:index])
        if sub_name in sys.modules:
            continue
        stub = _StubModule(sub_name)
        sys.modules[sub_name] = stub
        if index > 1:
            parent = sys.modules[".".join(parts[: index - 1])]
            setattr(parent, parts[index - 1], stub)


def ensure_main_imports_available() -> bool:
    """Stub missing desktop/audio/cloud dependencies so `import main` works in headless CI.

    Returns True if any stub was installed, False when all dependencies already exist.
    """
    global STUBS_INSTALLED
    stubbed = False
    for module_name in _OPTIONAL_MAIN_MODULES:
        if module_name in sys.modules or _is_importable(module_name):
            continue
        _install_stub_tree(module_name)
        stubbed = True
    if stubbed:
        STUBS_INSTALLED = True
    return STUBS_INSTALLED
