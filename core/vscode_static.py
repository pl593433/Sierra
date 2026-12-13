"""Loopback HTTP preview for authorized static assets."""

import http.server
import mimetypes
import os
import re
from pathlib import Path
import socketserver
import stat
from urllib.parse import unquote, urlsplit

from core.vscode_bridge import BridgeError, project_path

_ASSETS = {".html", ".htm", ".css", ".js", ".mjs", ".png", ".jpg", ".jpeg", ".webp",
           ".gif", ".ico", ".woff", ".woff2"}


_SECRET_LITERAL = re.compile(
    r"""(?i)\b(?:authorization|api[_-]?key|secret|password|access[_-]?token)\b['"]?\s*[:=]\s*"""
    r"""['"][^'"\r\n]{8,}['"]|\b(?:gh[pousr]_[A-Za-z0-9_]{15,}|github_pat_[A-Za-z0-9_]{15,}|"""
    r"AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{25,})"
)


def static_server(root: Path, port: int, log):
    class StaticHandler(http.server.BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(0.5)
            super().setup()

        def do_GET(self):
            self._respond(body=True)

        def do_HEAD(self):
            self._respond(body=False)

        def _respond(self, *, body):
            port = self.server.server_address[1]
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                self.send_error(403)
                return
            # Browser requests from an unrelated origin do not get access to local assets.
            fetch_site = self.headers.get("Sec-Fetch-Site")
            origin = self.headers.get("Origin")
            if fetch_site not in {None, "none", "same-origin"} or (
                    origin is not None and origin not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}):
                self.send_error(403)
                return
            try:
                if root.resolve(strict=True) != root:
                    raise BridgeError("workspace", "The project directory changed.")
                relative = unquote(urlsplit(self.path).path).removeprefix("/") or "index.html"
                target = project_path(root, relative)
                if target.suffix.lower() not in _ASSETS:
                    raise BridgeError("type", "Unsupported static asset.")
                with os.fdopen(os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 8 * 1024 * 1024:
                        raise BridgeError("size", "Unsupported static asset size.")
                    content = stream.read(8 * 1024 * 1024 + 1)
                if len(content) != info.st_size or b"PRIVATE KEY-----" in content:
                    raise BridgeError("private", "This static asset is unavailable.")
                if target.suffix.lower() in {".html", ".htm", ".css", ".js", ".mjs"}:
                    text = content.decode("utf-8")
                    if _SECRET_LITERAL.search(text):
                        raise BridgeError("private", "This static asset appears to contain credentials.")
            except (BridgeError, OSError, ValueError):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(target)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; object-src 'none'; "
                             "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.end_headers()
            if body:
                try:
                    self.wfile.write(content)
                except OSError:
                    return

        def log_message(self, format, *args):
            request_line = str(args[0]).split("?", 1)[0] if args else ""
            log(f"HTTP {self.command or 'request'} {request_line[:140]}")

    class LoopbackServer(socketserver.TCPServer):
        allow_reuse_address = True
        request_queue_size = 8

    return LoopbackServer(("127.0.0.1", port), StaticHandler)
