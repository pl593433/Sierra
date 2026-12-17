"""Automatic process-wide isolation when running under unit test runners."""

from __future__ import annotations

import atexit
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading

_LOCK = threading.Lock()
_ROOT: Path | None = None

_SECRET_ENV_VARS = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "SIERRA_FYERS_APP_ID",
    "SIERRA_FYERS_ACCESS_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "FINNHUB_API_KEY",
    "ALPHA_VANTAGE_API_KEY",
    "FRED_API_KEY",
    "OPENROUTESERVICE_API_KEY",
)


def _normalized_path(raw: str) -> str:
    try:
        return str(Path(raw).resolve()).replace("\\", "/")
    except OSError:
        return str(raw).replace("\\", "/")


def is_test_process() -> bool:
    """Return True only when executing under a real test runner or test script.

    Does NOT treat mere ``unittest`` module presence in ``sys.modules`` as a
    test run, because runtime dependencies such as ``httplib2`` -> ``pyparsing``
    import ``unittest`` during normal application startup.
    """
    if os.environ.get("SIERRA_ALLOW_PROD_DATA_IN_TESTS") == "1":
        return False
    if os.environ.get("SIERRA_TEST_ISOLATION") == "1" or os.environ.get("PYTEST_CURRENT_TEST"):
        return True

    main_mod = sys.modules.get("__main__")
    spec = getattr(main_mod, "__spec__", None)
    spec_name = getattr(spec, "name", "") or ""
    if spec_name.startswith(("unittest", "pytest", "_pytest", "nose")):
        return True

    main_file = getattr(main_mod, "__file__", None)
    if isinstance(main_file, str) and main_file:
        norm_main = _normalized_path(main_file)
        if (
            norm_main.endswith("/unittest/__main__.py")
            or norm_main.endswith("/pytest/__main__.py")
            or "/pytest/" in norm_main
            or "/_pytest/" in norm_main
            or "/tests/test_" in norm_main
            or Path(norm_main).name.startswith("test_")
            or Path(norm_main).name in {"pytest", "py.test"}
        ):
            return True

    argv0 = sys.argv[0] if sys.argv else ""
    if argv0 and argv0 not in {"-", "-c", "-m"}:
        norm_argv = _normalized_path(argv0)
        base_argv = Path(norm_argv).name
        if (
            base_argv.startswith("test_")
            or base_argv in {"pytest", "py.test", "unittest"}
            or "/tests/test_" in norm_argv
            or norm_argv.endswith("/unittest/__main__.py")
        ):
            return True

    for mod in list(sys.modules.values()):
        mod_file = getattr(mod, "__file__", None)
        if isinstance(mod_file, str) and mod_file:
            norm_mod = mod_file.replace("\\", "/")
            if "/tests/test_" in norm_mod or norm_mod.endswith("/tests/__init__.py"):
                return True

    return False


def bootstrap_if_testing(*, force: bool = False) -> Path | None:
    """Redirect storage and credential paths into an isolated temp root during tests."""
    global _ROOT
    if not force and not is_test_process():
        return None

    with _LOCK:
        if _ROOT is not None and _ROOT.exists():
            return _ROOT
        if "SIERRA_DATA_DIR" in os.environ and not force:
            # Respect an explicit test harness override if already configured.
            _ROOT = Path(os.environ["SIERRA_DATA_DIR"]).resolve().parent
            return _ROOT

        root = Path(tempfile.mkdtemp(prefix="sierra-test-iso-")).resolve()
        atexit.register(lambda p=root: shutil.rmtree(p, ignore_errors=True))

        data_dir = root / "Sierra Data"
        for sub in (
            "Conversations",
            "Memory",
            "Trading/Alerts/Strategy",
            "Trading/Alerts/Price",
            "Research",
            "My Files",
            "Given Data",
            "Downloads",
            "Projects",
            "Reminders",
            "Security",
        ):
            (data_dir / sub).mkdir(parents=True, exist_ok=True)

        config_file = root / "api_keys.json"
        config_file.write_text('{"assistant_name": "Sierra", "gemini_api_key": ""}\n', encoding="utf-8")
        registry_dir = root / "registry"
        registry_dir.mkdir(parents=True, exist_ok=True)

        os.environ.setdefault("SIERRA_TEST_ISOLATION", "1")
        os.environ.setdefault("SIERRA_DATA_DIR", str(data_dir))
        os.environ.setdefault("SIERRA_CONFIG_FILE", str(config_file))
        os.environ.setdefault("SIERRA_REGISTRY_DIR", str(registry_dir))
        os.environ.setdefault("SIERRA_LEARNING_DB", str(data_dir / "Memory" / "prog_learning.sqlite3"))
        os.environ.setdefault("SIERRA_GOOGLE_OAUTH_FILE", str(root / "google_oauth.json"))
        os.environ.setdefault("SIERRA_VSCODE_HOME", str(root / "vscode"))
        os.environ.setdefault("SIERRA_SKILL_SOURCE", str(root / "skillrepo"))
        os.environ.setdefault("SIERRA_SKILL_STATE", str(root / "SkillEngine"))
        os.environ.setdefault("SIERRA_DISABLE_KEYCHAIN", "1")

        for name in _SECRET_ENV_VARS:
            os.environ.pop(name, None)

        _ROOT = root
        return _ROOT


def resolve_config_file(default: Path) -> Path:
    """Return isolated synthetic config path under tests, or *default* in normal execution."""
    bootstrap_if_testing()
    override = os.environ.get("SIERRA_CONFIG_FILE")
    return Path(override) if override else default
