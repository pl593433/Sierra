"""Run the VSIX installation check and extension-host tests in a disposable macOS profile."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[2]
extension = repo / "vscode-bridge"
code = Path("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code")

with tempfile.TemporaryDirectory(prefix="sierra-vs-", dir="/private/tmp") as temporary:
    base = Path(temporary)
    root = base / "Projects" / "project"
    root.mkdir(parents=True)
    profile = base / "profile"
    user = profile / "User"
    user.mkdir(parents=True)
    preferences = {
        "security.workspace.trust.enabled": False,
        "telemetry.telemetryLevel": "off",
        "update.mode": "none",
        "extensions.autoCheckUpdates": False,
        "extensions.autoUpdate": False,
        "workbench.startupEditor": "none",
        "chat.disableAIFeatures": True,
    }
    (user / "settings.json").write_text(json.dumps(preferences))
    runtime = base / "state"
    env = {**os.environ, "SIERRA_VSCODE_HOME": str(runtime), "SIERRA_TEST_PYTHON": sys.executable,
           "SIERRA_TEST_REPO": str(repo), "VSCODE_SKIP_PRELAUNCH": "1"}
    env.pop("VSCODE_IPC_HOOK_CLI", None)
    env.pop("VSCODE_CWD", None)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    subprocess.run([sys.executable, "-m", "core.vscode_actions", "authorize", str(root)],
                   cwd=repo, env=env, check=True)
    arguments = [str(code), "--user-data-dir", str(profile), "--extensions-dir", str(base / "extensions")]
    package = extension / "sierra-development-bridge-0.1.1.vsix"
    subprocess.run([*arguments, "--install-extension", str(package)], env=env, timeout=30, check=True)
    launch = ["--new-window", "--skip-welcome", "--skip-release-notes",
              f"--extensionDevelopmentPath={extension}",
              f"--extensionTestsPath={extension / 'tests' / 'host.js'}", str(root)]
    executable = str(code.parents[3] / "MacOS" / "Code")
    subprocess.run([executable, *arguments[1:], *launch], env=env, timeout=110, check=True)
    assert (base / "acceptance.json").is_file(), "The extension host did not report successful test completion."
    print((base / "acceptance.json").read_text(), flush=True)

    restricted = base / "restricted"
    restricted_settings = restricted / "User"
    restricted_settings.mkdir(parents=True)
    (restricted_settings / "settings.json").write_text(json.dumps({
        **preferences, "security.workspace.trust.enabled": True, "security.workspace.trust.startupPrompt": "never",
    }))
    subprocess.run([executable, "--user-data-dir", str(restricted), "--extensions-dir", str(base / "extensions"),
                    *launch], env={**env, "SIERRA_TEST_RESTRICTED": "1"}, timeout=45, check=True)
    assert (base / "restricted.json").is_file(), "Restricted Mode did not report successful test completion."
    print((base / "restricted.json").read_text(), flush=True)
