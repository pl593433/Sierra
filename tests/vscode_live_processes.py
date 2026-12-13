"""Real process and socket acceptance checks run from the isolated VS Code extension host."""

import json
import contextlib
import http.client
import io
import os
import statistics
import socket
import subprocess
import time
from zipfile import ZipFile
from unittest.mock import patch
from pathlib import Path

from core.background_tasks import BackgroundTasks
from core.financial_policy import child_execution_environment
from core.offline_agent import OfflineAgent
from core.vscode_actions import dispatch
from core.vscode_bridge import LEASE, private_json, runtime, settings


def sample_local_command():
    timings = []
    agent = OfflineAgent()
    with contextlib.redirect_stdout(io.StringIO()):
        for _ in range(50):
            started = time.perf_counter_ns()
            assert agent.execute_text_command("current time")
            timings.append((time.perf_counter_ns() - started) / 1e6)
    return round(statistics.median(timings), 3)


def get(operation, **args):
    result = dispatch(operation, args, background=background)
    assert result["status"] == "ok", result
    return result["data"]


def await_state(identifier, states):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        item = get("terminal_output", process_id=identifier)
        if item["state"] in states:
            return item
        if item["state"] in {"done", "failed", "timed_out", "cancelled", "exited"}:
            raise AssertionError(item)
        time.sleep(0.07)
    raise AssertionError(f"Process {identifier} did not reach {states}: {item}")


if __name__ == "__main__":
    import psutil
    import main

    background = BackgroundTasks(lambda _job: None)
    root, config = settings()
    self_stats = psutil.Process()
    connected = get("status")
    assert connected["connected"]
    idle_ram = self_stats.memory_info().rss / 1048576
    idle_cpu = self_stats.cpu_percent(interval=1)
    idle_latency = sample_local_command()
    file_times = []
    for _ in range(10):
        started = time.perf_counter_ns()
        assert get("read_file", path="index.html")["text"]
        file_times.append((time.perf_counter_ns() - started) / 1e6)
    endpoint = runtime() / private_json(LEASE)["socket"]
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(3)
        peer.connect(str(endpoint))
        peer.sendall(b'{"challenge":"00000000000000000000000000000000"}\n')
        assert json.loads(peer.makefile("rb").readline())["proof"]
        peer.sendall(b'{"body":"{}","auth":"0000000000000000000000000000000000000000000000000000000000000000"}\n')
        assert peer.recv(1) == b""

    config_path = runtime() / "workspace.json"
    original = config_path.read_text()
    denied = root / ".env"
    denied.write_text("DENIED_PRIVATE_FILE\n")
    (root / ".ENV.private").write_text("DENIED_PRIVATE_FILE\n")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    outside = root.parent / "unrelated.txt"
    outside.write_text("private")
    (root / "outside.js").symlink_to(outside)
    config["recipes"] = {
        "dev": {"port": port, "timeout": 30, "health_path": "/index.html"},
        "test": {"argv": ["python3", "-c", "import sys,time; print('stdout'); print('stderr', file=sys.stderr); time.sleep(1)"]},
        "failure": {"argv": ["python3", "-c", "raise SystemExit(7)"]},
        "verify_skill": {"argv": ["python3", "-m", "unittest", "discover", "-p", "test_workspace_skill.py"]},
        "slow": {"argv": ["python3", "-c", "import time; time.sleep(15)"], "timeout": 1},
        "probe": {"argv": ["python3", str(root / "isolation.py"), str(port), str(outside)]},
    }
    (root / "isolation.py").write_text("""
import contextlib
import http.client
import io
import os
import statistics
import pathlib
import socket
import sys

for name in ('.env', '.ENV.private', sys.argv[2]):
    try:
        pathlib.Path(name).read_bytes()
    except OSError:
        continue
    raise SystemExit(f'Unexpected read access: {name}')
try:
    pathlib.Path('should-not-exist.txt').write_text('blocked')
except PermissionError:
    pass
else:
    raise SystemExit('Unexpected project write access')
assert 'FYERS_ACCESS_TOKEN' not in os.environ
try:
    socket.create_connection(('127.0.0.1', int(sys.argv[1])), timeout=1)
except OSError:
    pass
else:
    raise SystemExit('Unexpected outbound network access')
print('sandbox denied private read, workspace write, and outbound loopback')
""".strip())
    config_path.write_text(json.dumps(config))
    process = None
    try:
        env = child_execution_environment({"PATH": "/usr/bin:/bin", "HOME": str(root)})
        subprocess.run(["/usr/bin/git", "init", "-q"], cwd=root, env=env, check=True)
        assert get("git_status")["repository"]
        subprocess.run(["/usr/bin/git", "add", "index.html"], cwd=root, env=env, check=True)
        assert "Sierra acceptance" in get("git_diff", path="index.html", staged=True)["diff"]
        started = time.perf_counter()
        process = get("server_start")["process_id"]
        server = await_state(process, {"ready"})
        server_ms = round(1000 * (time.perf_counter() - started), 1)
        assert server["url"] == f"http://127.0.0.1:{port}"
        for path in ("/.env", "/outside.js", "/../unrelated.txt"):
            with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=1)) as health:
                health.request("GET", path)
                assert health.getresponse().status == 404
        server_latency = sample_local_command()
        started = time.perf_counter()
        test = get("terminal_run")["process_id"]
        running = await_state(test, {"running"})
        launch_ms = round(1000 * (time.perf_counter() - started), 1)
        conversation_ms = sample_local_command()
        get("terminal_output", process_id=test, after=running["generation"], wait_ms=1500)
        completed = await_state(test, {"done"})
        assert "stdout" in completed["stdout"] and "stderr" in completed["stderr"]
        failure = get("terminal_run", recipe="failure")["process_id"]
        assert await_state(failure, {"failed"})["exit_code"] == 7
        timed = get("terminal_run", recipe="slow")["process_id"]
        await_state(timed, {"timed_out"})
        cancelling = get("terminal_run", recipe="slow")["process_id"]
        get("terminal_cancel", process_id=cancelling)
        await_state(cancelling, {"cancelled"})
        sandbox = get("terminal_run", recipe="probe")["process_id"]
        assert "sandbox denied" in await_state(sandbox, {"done"})["stdout"]
        assert get("workspace_tree")["trusted"] is True

        from core.skill_actions import dispatch as skill
        from core.skill_engine import note_development

        source = root.parent / "skillrepo"
        source.mkdir()
        os.environ["SIERRA_SKILL_SOURCE"] = str(source)
        os.environ["SIERRA_SKILL_STATE"] = str(root.parent / "SkillEngine")
        with ZipFile(source / "ui.zip", "w") as archive:
            archive.writestr("ui/SKILL.md", "---\nname: Accessible HTML\ndescription: Accessible website using semantic HTML.\n"
                             "categories: [accessibility]\nlicense: MIT\n---\n"
                             "# Accessible website\nUse landmarks in a semantic website.")
        assert skill("scan")["status"] == "ok"
        selected = skill("select", {"query": "accessible website semantic HTML"})["data"]["selected"]
        identifier = selected[0]["id"]
        assert skill("approve", {"id": identifier})["status"] == "ok"
        context = skill("context", {"query": "accessible website semantic HTML", "workspace": True})
        assert context["data"]["workspace"]["trusted"] is True
        assert context["data"]["selected"][0]["id"] == identifier
        (root / "test_workspace_skill.py").write_text(
            "import unittest\nfrom pathlib import Path\n"
            "class WebsiteTest(unittest.TestCase):\n"
            "    def test_title(self):\n"
            "        self.assertIn('<title>Sierra acceptance</title>', Path('index.html').read_text())\n")
        assert note_development([identifier], root, applied=True)
        verification = get("terminal_run", recipe="verify_skill")["process_id"]
        assert await_state(verification, {"done"})["exit_code"] == 0
        assert skill("verify", {"id": identifier, "process_id": verification})["status"] == "ok"
        print("Verified SDIE workspace context and authorized sandboxed test evidence.")

        from core import asde_engine, local_data
        from core.asde_actions import dispatch as develop

        style = root / "style.css"
        before = style.read_text()
        unrelated = (root / "app.js").read_text()
        plan = {"architecture": "A small CSS change to the existing site.", "technology": "static", "tasks": [
            {"id": "style", "objective": "Change the accent color", "files": ["style.css"], "depends_on": []},
        ]}
        changes = [{"path": "style.css", "find": "#141414", "replace": "#25448f"}]
        with (patch.object(local_data, "DATA_DIR", root.parent.parent),
              patch.object(asde_engine, "_model", side_effect=[plan, changes])):
            result = develop("start", {"project": root.name, "existing": True, "files": ["style.css"],
                                        "request": "Change the existing website accent color and verify it.",
                                        "preview": False})
        assert result["status"] == "ok" and result["data"]["stage"] == "completed", result
        assert style.read_text() == before.replace("#141414", "#25448f")
        assert (root / "app.js").read_text() == unrelated
        print("Verified ASDE's version-checked existing-project edit in the VS Code extension host.")
    finally:
        if process:
            started = time.perf_counter()
            get("server_stop", process_id=process)
            await_state(process, {"cancelled", "timed_out", "failed", "exited"})
            stop_ms = round(1000 * (time.perf_counter() - started), 1)
        config_path.write_text(original)
        with socket.socket() as probe:
            assert probe.connect_ex(("127.0.0.1", port)) != 0

    print(json.dumps({"connected_idle_python_cpu_percent": idle_cpu, "connected_idle_python_rss_mib": round(idle_ram, 1),
                      "connected_idle_local_command_median_ms": idle_latency,
                      "live_file_read_median_ms": round(statistics.median(file_times), 2),
                      "server_local_command_median_ms": server_latency,
                      "test_local_command_median_ms": conversation_ms, "test_queue_to_running_ms": launch_ms,
                      "server_to_http_verified_ms": server_ms, "server_stop_ms": stop_ms}))
