"""Focused tests for Sierra's dispatcher, project boundaries, and protocol."""

import hashlib
import hmac
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from core.vscode_actions import dispatch
from core.vscode_bridge import BridgeError, redact, request, settings
from core.vscode_intent import parse
from core.vscode_workspace import initialize


class TemporaryProject(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sv-unit-", dir="/private/tmp" if sys.platform == "darwin" else None)
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = base / "project"
        self.root.mkdir()
        self.runtime = base / "state"
        env = patch.dict(os.environ, {"SIERRA_VSCODE_HOME": str(self.runtime)})
        env.start()
        self.addCleanup(env.stop)
        initialize(self.root, create=False)


class ProjectTests(TemporaryProject):
    def test_configuration_is_private_and_requires_explicit_authorization(self):
        config = self.runtime / "workspace.json"
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
        self.assertEqual(settings()[0], self.root)
        config.chmod(0o644)
        self.assertEqual(dispatch("status")["code"], "configuration")

    def test_offline_disk_reads_are_limited_and_redacted(self):
        (self.root / "script.py").write_text('print("example")\npassword = "some-password"\n')
        result = dispatch("read_file", {"path": "script.py"})
        self.assertEqual(result["data"]["source"], "disk")
        self.assertNotIn("some-password", result["data"]["text"])
        self.assertNotIn("version", result["data"])
        (self.root / "binary.txt").write_bytes(b"abc\x00")
        self.assertEqual(dispatch("read_file", {"path": "binary.txt"})["code"], "encoding")
        (self.root / "large.txt").write_text("x" * (128 * 1024 + 1))
        self.assertEqual(dispatch("read_file", {"path": "large.txt"})["code"], "encoding")

    def test_path_link_and_sensitive_name_enforcement(self):
        outsider = self.root.parent / "private.txt"
        outsider.write_text("outside")
        (self.root / "escape").symlink_to(outsider)
        os.link(outsider, self.root / "hardlink.txt")
        (self.root / ".env").write_text("credential")
        for relative in ("../private.txt", str(outsider), "escape", "hardlink.txt", ".env"):
            with self.subTest(relative=relative):
                self.assertEqual(dispatch("read_file", {"path": relative})["code"], "path")

    def test_literal_search_honors_gitignore_and_excludes_sensitive_files(self):
        (self.root / ".gitignore").write_text("excluded.py\n")
        for name in ("visible.py", "excluded.py", ".env", "credentials.json"):
            (self.root / name).write_text("literal query\n")
        result = dispatch("search", {"query": "literal query"})
        self.assertEqual([match["path"] for match in result["data"]["matches"]], ["visible.py"])

    def test_bridge_denies_financial_execution_without_dispatching(self):
        with patch("core.vscode_actions._dispatch") as downstream:
            result = dispatch("terminal_run", {"recipe": "test"}, source="Execute a live trade on Fyers")
            self.assertEqual(result["code"], "denied")
            result = dispatch("create_file", {"path": "order.py", "text": "https://fyers.in place live order"})
            self.assertEqual(result["code"], "denied")
            downstream.assert_not_called()

    def test_unknown_operations_and_unexpected_fields(self):
        self.assertEqual(dispatch("run_shell")["code"], "request")
        self.assertEqual(dispatch("status", {"token": True})["code"], "request")
        self.assertEqual(dispatch("git_diff", {"staged": "false"})["code"], "request")

    def test_programming_adapter_uses_existing_tool_schema(self):
        from actions.prog_intelligence import prog_intelligence
        result = prog_intelligence({"operation": "vscode", "params_json": '{"subaction":"status"}'})
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["data"]["connected"])
        self.assertEqual(prog_intelligence({"operation": "vscode", "params_json": "false"})["code"], "request")


class ProtocolTests(TemporaryProject):
    """Protocol peer is a mock. The extension-host suite exercises the actual TypeScript server."""

    def _lease(self):
        directory = self.runtime
        key = b"a" * 32
        filename = "bridge-deadbeef1234.sock"
        descriptor = directory / "session.json"
        descriptor.write_text(json.dumps({"root": str(self.root), "socket": filename, "key": key.hex()}))
        descriptor.chmod(0o600)
        return key, directory / filename

    def _serve(self, key, endpoint, *, correct):
        # Use real byte streams on a connected socket pair. Dialing the filesystem endpoint
        # is exercised in the VS Code host acceptance suite.
        client, server = socket.socketpair()
        server.settimeout(3)
        received = []
        adapter = MagicMock(wraps=client)
        adapter.__enter__.return_value = adapter
        adapter.__exit__.side_effect = lambda *_: client.close()
        adapter.connect.return_value = None

        def work():
            with server, server.makefile("rb") as stream:
                challenge = json.loads(stream.readline())["challenge"]
                secret = key if correct else b"wrong"
                proof = hmac.new(secret, f"server:{challenge}".encode(), hashlib.sha256).hexdigest()
                nonce = "0123456789abcdef" * 2
                server.sendall(json.dumps({"proof": proof, "nonce": nonce}).encode() + b"\n")
                raw = stream.readline()
                if not raw:
                    return
                auth = json.loads(raw)
                expected = hmac.new(key, (nonce + auth["body"]).encode(), hashlib.sha256).hexdigest()
                received.append(hmac.compare_digest(auth["auth"], expected))
                identifier = json.loads(auth["body"])["id"]
                server.sendall(json.dumps({"id": identifier, "result": {"connected": True}}).encode() + b"\n")
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        from core.vscode_bridge import check_private

        def validated(path, mode):
            if path != endpoint or mode is not stat.S_ISSOCK:
                check_private(path, mode)

        self.enterContext(patch("core.vscode_bridge.socket.socket", return_value=adapter))
        self.enterContext(patch("core.vscode_bridge.check_private", side_effect=validated))
        return worker, received

    def test_mutual_authentication_and_request_id(self):
        key, endpoint = self._lease()
        worker, received = self._serve(key, endpoint, correct=True)
        self.assertTrue(request(self.root, "status")["connected"])
        worker.join(2)
        self.assertEqual(received, [True])

    def test_invalid_peer_never_receives_payload(self):
        key, endpoint = self._lease()
        worker, received = self._serve(key, endpoint, correct=False)
        with self.assertRaisesRegex(BridgeError, "authenticated"):
            request(self.root, "status")
        worker.join(2)
        self.assertEqual(received, [])

    def test_reloads_lease_and_key_when_endpoint_rotates(self):
        key, endpoint = self._lease()
        worker, received = self._serve(key, endpoint, correct=True)
        current = json.loads((self.runtime / "session.json").read_text())
        stale = dict(current, socket="bridge-111111111111.sock", key="01" * 32)
        # The stale endpoint and the replacement must not share a socket descriptor.
        socket.socket.side_effect = [MagicMock(), socket.socket.return_value]
        with patch("core.vscode_bridge.private_json", side_effect=[stale, current]) as load:
            self.assertTrue(request(self.root, "status")["connected"])
        worker.join(2)
        self.assertEqual(load.call_count, 2)
        self.assertEqual(received, [True])

    def test_offline_status_identifies_the_authorized_window(self):
        with patch("core.vscode_bridge.time.sleep"):
            reply = dispatch("status")
        self.assertFalse(reply["data"]["connected"])
        self.assertIn(str(self.root), reply["data"]["message"])
        self.assertIn("window", reply["data"]["message"])

    def test_wrong_lease_root_is_never_retried(self):
        with patch("core.vscode_bridge.private_json", return_value={"root": str(self.root.parent)}) as load:
            with self.assertRaises(BridgeError) as raised:
                request(self.root, "status")
        self.assertEqual(raised.exception.code, "workspace")
        load.assert_called_once()

    def test_connection_loss_and_recovery(self):
        key, endpoint = self._lease()
        with self.assertRaisesRegex(BridgeError, "offline"):
            request(self.root, "status")
        self._serve(key, endpoint, correct=True)
        self.assertTrue(request(self.root, "status")["connected"])


class IntegrationTests(unittest.TestCase):
    def test_hinglish_and_programmatic_arguments_preserve_case(self):
        self.assertEqual(parse("Sierra, VS Code open karo."), ("open_vscode", {}))
        self.assertEqual(parse("Sierra, project ke errors check karo"), ("diagnostics", {}))
        self.assertEqual(parse('/vscode read-file {"path":"ProjectA.js"}'), ("read-file", {"path": "ProjectA.js"}))
        self.assertIsNone(parse("I have a software project idea."))

    def test_import_remains_lazy(self):
        result = subprocess.run([sys.executable, "-c", """
import sys
import actions.prog_intelligence
assert 'core.vscode_bridge' not in sys.modules
assert 'core.vscode_process' not in sys.modules
assert 'core.vscode_workspace' not in sys.modules
"""], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_known_secret_shapes_are_redacted(self):
        payload = redact({"output": ['api_key = "secret-value"', 'ghp_01234567890123456789',
                                     "-----BEGIN PRIVATE KEY-----\nvalue\n-----END PRIVATE KEY-----"]})
        self.assertEqual(payload["output"], ["[REDACTED]"] * 3)
