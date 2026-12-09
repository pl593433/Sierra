import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen
from unittest.mock import Mock, patch

import httplib2
from google.auth.exceptions import RefreshError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from core import workflows
from core.google_services import auth, registry
from core.google_services.auth import GoogleAuth, GoogleIntegrationError


class Vault:
    def __init__(self):
        self.records = {}

    def get_password(self, service, key):
        return self.records.get((service, key))

    def set_password(self, service, key, value):
        self.records[service, key] = value

    def delete_password(self, service, key):
        del self.records[service, key]


def authorized_account(expiry=None):
    return {
        "subject": "account-A", "email": "user@example.test",
        "granted": [registry.TOOLS["google_gmail_read"][1].permission],
        "credentials": {
            "client_id": "id.apps.googleusercontent.com", "client_secret": "secret",
            "refresh_token": "refresh", "token": "access",
            "scopes": [registry.TOOLS["google_gmail_read"][1].permission],
            "expiry": expiry or (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    }


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.auth = GoogleAuth(Vault())

    def test_import_connect_and_disconnect(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "client.json"
            path.write_text(json.dumps({"installed": {
                "client_id": "id.apps.googleusercontent.com", "client_secret": "secret",
                "auth_uri": auth.AUTH_URL, "token_uri": auth.TOKEN_URL,
            }}))
            self.auth.import_client(path)
            self.assertTrue(self.auth.status()["imported"])

        account = authorized_account()
        creds = Mock(refresh_token="refresh", granted_scopes=account["granted"])
        creds.to_json.return_value = json.dumps(account["credentials"])
        with patch.object(auth, "InstalledAppFlow") as flow, patch.object(auth, "AuthorizedSession") as session, \
             patch.object(auth, "_authorize", return_value=creds) as authorize:
            response = session.return_value.__enter__.return_value.get.return_value
            response.json.return_value = {"sub": account["subject"], "email": account["email"]}
            self.auth.connect(account["granted"])
            authorize.assert_called_once_with(flow.from_client_config.return_value)
            self.assertTrue(flow.from_client_config.call_args.kwargs["autogenerate_code_verifier"])
        self.assertEqual(self.auth.status()["email"], account["email"])
        self.assertNotIn("refresh", json.dumps(self.auth.status()))
        self.auth.disconnect()
        self.assertIsNone(self.auth.status()["email"])

    def test_default_file_path_missing(self):
        with TemporaryDirectory() as folder, patch.object(auth, "DEFAULT_CLIENT", Path(folder) / "missing.json"):
            self.assertFalse(self.auth.status()["default_client"])
            with self.assertRaisesRegex(GoogleIntegrationError, "OAuth JSON not found"):
                self.auth.connect(set())

    def test_loopback_rejects_wrong_state_and_accepts_matching_state(self):
        flow = Mock()
        browser_results = []

        def open_browser(_url, **_kwargs):
            state = flow.authorization_url.call_args.kwargs["state"]
            def send():
                for value in ("incorrect", state):
                    query = urlencode({"code": "synthetic-code", "state": value})
                    try:
                        with urlopen(f"{flow.redirect_uri}?{query}", timeout=3) as response:
                            browser_results.append(response.status)
                    except HTTPError as error:
                        browser_results.append(error.code)
            worker = Thread(target=send)
            worker.start()
            threads.append(worker)
            return True

        threads = []
        flow.authorization_url.return_value = ("https://accounts.google.com/", "unused")
        with patch.object(auth.webbrowser, "open", side_effect=open_browser):
            self.assertIs(auth._authorize(flow, timeout=4), flow.credentials)
        threads[0].join()
        self.assertEqual(browser_results, [400, 200])
        self.assertTrue(flow.redirect_uri.startswith("http://127.0.0.1:"))
        flow.fetch_token.assert_called_once_with(code="synthetic-code", timeout=15)

    def test_expired_token_is_refreshed_and_saved(self):
        account = authorized_account("2000-01-01T00:00:00Z")
        self.auth._set("account", account)

        def refresh(credentials, request):
            credentials.token = "new"
            credentials.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)

        with patch.object(auth.Credentials, "refresh", autospec=True, side_effect=refresh) as mock:
            credentials = self.auth.credentials(account["granted"][0], expected_subject="account-A")
        mock.assert_called_once()
        self.assertEqual(credentials.token, "new")
        self.assertEqual(self.auth._get("account")["credentials"]["token"], "new")

    def test_scope_denial_and_revocation(self):
        account = authorized_account("2000-01-01T00:00:00Z")
        self.auth._set("account", account)
        with self.assertRaisesRegex(GoogleIntegrationError, "permission missing"):
            self.auth.credentials("a denied scope")
        with patch.object(auth.Credentials, "refresh", side_effect=RefreshError("private token value")):
            with self.assertRaisesRegex(GoogleIntegrationError, "expired or was revoked"):
                self.auth.credentials(account["granted"][0])


class FakeHttp:
    def __init__(self, payload=None):
        self.payload = payload or {}
        self.requests = []

    def request(self, uri, method="GET", body=None, headers=None, **kwargs):
        self.requests.append((uri, method, body))
        return httplib2.Response({"status": "200"}), json.dumps(self.payload).encode()

    def close(self):
        pass


class ConnectorTests(unittest.TestCase):
    def test_all_tools_match_google_discovery(self):
        self.assertEqual(len(registry.SERVICES), 12)
        for name, (service, operation) in registry.TOOLS.items():
            with self.subTest(name=name):
                self.assertIn(operation.permission, operation.method_info(service)["scopes"])
                self.assertEqual(operation.schema(service)["type"], "OBJECT")

    def test_one_http_operation_for_each_service(self):
        cases = [
            ("google_gmail_read", {"userId": "me", "id": "abc"},
             {"id": "abc", "payload": {"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(b"hello").decode()}}}, "GET", "/messages/abc"),
            ("google_drive_search", {"q": "trashed = false"}, {"files": []}, "GET", "/files?"),
            ("google_calendar_availability", {"body_json": '{"items":[{"id":"primary"}],"timeMin":"2026-12-04T09:00:00Z","timeMax":"2026-12-04T10:00:00Z"}'}, {}, "POST", "/freeBusy"),
            ("google_docs_read", {"documentId": "doc"}, {"documentId": "doc"}, "GET", "/documents/doc"),
            ("google_sheets_read", {"spreadsheetId": "sid", "range": "A1:B3"}, {"values": [[1, 2]]}, "GET", "/values/"),
            ("google_slides_read", {"presentationId": "deck"}, {"slides": []}, "GET", "/presentations/deck"),
            ("google_tasks_pending", {"tasklist": "@default"}, {"items": []}, "GET", "/tasks?"),
            ("google_contacts_read", {"resourceName": "people/c1", "personFields": "names"}, {"names": []}, "GET", "/people/c1"),
            ("google_forms_responses", {"formId": "form"}, {"responses": []}, "GET", "/forms/form/responses"),
            ("google_meet_space", {"name": "spaces/abc"}, {"name": "spaces/abc"}, "GET", "/spaces/abc"),
            ("google_chat_messages", {"parent": "spaces/abc"}, {"messages": []}, "GET", "/spaces/abc/messages"),
            ("google_youtube_video", {"id": ["abcdef"]}, {"items": []}, "GET", "/videos?"),
        ]
        for name, args, payload, verb, path in cases:
            with self.subTest(name=name):
                service, op = registry.TOOLS[name]
                http = FakeHttp(payload)
                client = build(service.api, service.version, http=http, static_discovery=True)
                with patch.object(registry, "_permission", return_value="account-A"), \
                     patch.object(registry.auth, "credentials"), patch.object(registry, "api_client", return_value=client):
                    result = registry.run(name, args)
                self.assertEqual(result["status"], "ok", result)
                self.assertEqual(http.requests[0][1], verb)
                self.assertIn(path, http.requests[0][0])

    def test_connection_checks_only_authorized_read_probes(self):
        status = {"subject": "account-A", "granted": [
            *registry.SERVICES["gmail"].scopes(), *registry.SERVICES["docs"].scopes(),
        ]}
        with patch.object(registry.auth, "status", return_value=status), \
             patch.object(registry.auth, "credentials"), \
             patch.object(registry, "modes", return_value={"gmail": "read", "docs": "read", "tasks": "read"}), \
             patch("google.auth.transport.requests.AuthorizedSession") as session:
            session.return_value.__enter__.return_value.get.return_value.json.return_value = {"sub": "account-A"}
            http = FakeHttp({"labels": []})
            client = build("gmail", "v1", http=http, static_discovery=True)
            with patch.object(registry, "api_client", return_value=client):
                results = registry.test_connection()
        self.assertEqual(results["gmail"], "API read verified")
        self.assertIn("resource ID", results["docs"])
        self.assertIn("missing", results["tasks"])
        self.assertEqual(len(http.requests), 1)
        self.assertEqual(http.requests[0][1], "GET")

    def test_disabled_invalid_and_failed_reads(self):
        with patch.object(registry, "modes", return_value={}):
            self.assertEqual(registry.run("google_drive_search", {})["status"], "error")
        self.assertEqual(registry.run("google_drive_search", {"confirmed": True})["status"], "error")
        name = "google_drive_search"
        service, op = registry.TOOLS[name]
        with patch.object(registry, "_permission", return_value="account-A"), \
             patch.object(registry.auth, "credentials"), patch.object(registry, "api_client"), \
             patch.object(registry, "_api_call", side_effect=HttpError(
                 httplib2.Response({"status": "403"}), b'{"error":{"message":"private request"}}')):
            result = registry._execute(service, op, {}, "account-A")
        self.assertIn("denied", result["message"])
        self.assertNotIn("private request", str(result))

    def test_network_failure_and_retry_policy(self):
        name = "google_drive_search"
        service, op = registry.TOOLS[name]
        with patch.object(registry, "_permission", return_value="account-A"), \
             patch.object(registry.auth, "credentials"), patch.object(registry, "api_client"), \
             patch.object(registry, "_api_call", side_effect=OSError("private endpoint")) as call:
            result = registry._execute(service, op, {}, "account-A")
        self.assertIn("connection", result["message"])
        self.assertNotIn("private endpoint", str(result))
        self.assertTrue(call.call_args.kwargs["retry"])

    def test_send_requires_human_confirmation_and_writes_once(self):
        account = authorized_account()
        account["granted"].append(registry.TOOLS["google_gmail_send"][1].permission)
        http = FakeHttp({"id": "sent"})
        client = build("gmail", "v1", http=http, static_discovery=True)
        with patch.object(registry, "modes", return_value={"gmail": "write"}), \
             patch.object(registry.auth, "status", return_value=account), \
             patch.object(registry.auth, "credentials"), patch.object(registry, "api_client", return_value=client), \
             patch.object(registry.confirm, "request", return_value="[CONFIRMATION_PENDING]") as confirm:
            result = registry.run("google_gmail_send", {"to": "who@example.test", "subject": "Hello", "text": "Test"})
            self.assertEqual(result["status"], "confirmation_pending")
            self.assertEqual(http.requests, [])
            self.assertIn("who@example.test", confirm.call_args.args[2])
            confirm.call_args.args[3]()
        self.assertEqual(len(http.requests), 1)
        self.assertIn("/messages/send", http.requests[0][0])


class WorkflowTests(unittest.TestCase):
    def test_tasks_sheet_preserves_untrusted_cell_values_as_strings(self):
        steps = workflows.validate_plan([
            {"kind": "google", "tool": "google_tasks_pending", "arguments_json": '{"tasklist":"@default"}'},
            {"kind": "google", "tool": "google_sheets_create", "copy_tasks": True,
             "arguments_json": '{"body_json":"{\\"properties\\":{\\"title\\":\\"Tasks\\"}}"}'},
        ])
        run = Mock(side_effect=[
            {"status": "ok", "data": {"items": [{"title": "=2+2"}], "nextPageToken": "next"}},
            {"status": "ok", "data": {"items": [{"title": "Second page"}]}},
            {"status": "confirmation_pending"},
        ])
        result = workflows.execute_plan("Export tasks", steps, run)
        self.assertEqual(result["status"], "confirmation_pending")
        workbook = json.loads(run.call_args.args[1]["body_json"])
        row = workbook["sheets"][0]["data"][0]["rowData"][1]
        self.assertEqual(row["values"][0]["userEnteredValue"], {"stringValue": "=2+2"})
        self.assertEqual(run.call_args_list[1].args[1]["pageToken"], "next")
        row = workbook["sheets"][0]["data"][0]["rowData"][2]
        self.assertEqual(row["values"][0]["userEnteredValue"], {"stringValue": "Second page"})

    def test_private_results_cannot_enter_public_workflow_steps(self):
        with self.assertRaisesRegex(ValueError, "Google-only"):
            workflows.validate_plan([{"kind": "google"}, {"kind": "research", "query": "example"}])


if __name__ == "__main__":
    unittest.main()
