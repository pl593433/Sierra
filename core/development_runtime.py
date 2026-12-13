"""Framework servers and browser checks for Sierra-owned project processes."""

from core.vscode_bridge import BridgeError, project_path

DEV_SERVER = "development server"

# The parent process binds the socket ahead of time. Application code receives only
# that listener, so it does not need permission to open listeners or make connections.
_VITE = """import { createServer } from 'vite';
const server = await createServer({
  configLoader: 'runner',
  cacheDir: `${process.env.TMPDIR}/vite-cache`,
  server: { host: '127.0.0.1', cors: false, watch: { useFsEvents: false } },
});
await new Promise((resolve, reject) => {
  server.httpServer.once('error', reject);
  server.httpServer.listen({ fd: Number(process.argv[1]) }, resolve);
});
"""

_WSGI = """import importlib
import os
import socket
import sys
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

sys.path.insert(0, os.getcwd())
app = importlib.import_module('app').application
with WSGIServer(('127.0.0.1', 0), WSGIRequestHandler, bind_and_activate=False) as server:
    server.socket.close()
    server.socket = socket.socket(fileno=int(sys.argv[1]))
    server.server_address = server.socket.getsockname()
    server.server_name, server.server_port = server.server_address
    server.setup_environ()
    def local_request(environ, start_response):
        host = f'127.0.0.1:{server.server_port}'
        if environ.get('HTTP_HOST') != host or environ.get('HTTP_ORIGIN') not in (None, f'http://{host}'):
            start_response('403 Forbidden', [('Content-Type', 'text/plain')])
            return [b'Local project only']
        return app(environ, start_response)
    server.set_app(local_request)
    server.serve_forever()
"""


_NODE = """import http from 'node:http';
import application from './app.mjs';
const fastify = process.argv[1] === 'fastify';
if (fastify) await application.ready();
const server = http.createServer((req, res) => {
  const host = '127.0.0.1:' + server.address().port;
  if (req.headers.host !== host || (req.headers.origin && req.headers.origin !== 'http://' + host)) {
    res.writeHead(403).end();
    return;
  }
  if (fastify) application.routing(req, res);
  else application(req, res);
});
server.listen({fd: Number(process.argv[2])});
"""

_ASGI = """import os, socket, sys
sys.path.insert(0, os.getcwd())
import uvicorn
from app import app
listener = socket.socket(fileno=int(sys.argv[1]))
host = ('127.0.0.1:%d' % listener.getsockname()[1]).encode()
async def local(scope, receive, send):
    headers = dict(scope.get('headers', []))
    if scope['type'] == 'http' and (headers.get(b'host') != host or
            headers.get(b'origin', b'http://' + host) != b'http://' + host):
        await send({'type':'http.response.start','status':403,'headers':[]})
        await send({'type':'http.response.body','body':b''})
        return
    await app(scope, receive, send)
uvicorn.Server(uvicorn.Config(local, proxy_headers=False, ws='none')).run(sockets=[listener])
"""


def start(root, framework, background, *, label=DEV_SERVER):
    from core.project_runtime import find_web_project
    from core.vscode_process import _executable, manager

    directory = root
    if framework in ("node", "express", "fastify"):
        project_path(root, "app.mjs")
        argv = [_executable("node"), "--input-type=module", "--eval", _NODE, framework]
        health = "/health"
    elif framework in ("wsgi", "flask", "django", "fastapi"):
        if not project_path(root, "app.py", missing=True).is_file():
            raise BridgeError("entry", "The WSGI preset needs app.py exporting application.")
        script = _ASGI if framework == "fastapi" else _WSGI
        if framework == "flask":
            script = script.replace("module('app').application", "module('app').app")
        argv = [_executable("python"), "-I", "-B", "-c", script.replace(
            "sys.path.insert(0, os.getcwd())", "sys.path[:0] = [os.getcwd(), os.path.abspath('vendor')]")]
        health = "/health"
    elif framework == "vite":
        project = find_web_project(root.name)
        if project.root != root or project.vite_cli is None:
            raise BridgeError("project_type", "This development server needs a local Vite installation and index.html.")
        directory = project.working_directory
        argv = [_executable("node"), "--input-type=module", "--eval", _VITE]
        health = "/"
    else:
        raise BridgeError("framework", "Unsupported local server preset.")
    process = manager().start(root, label, (argv, directory, 600, 0, health, False), background,
                              concurrency=3, live=True)
    return {**process, "framework": framework}


def browser_check(url, engine, steps=()):
    from urllib.parse import urlsplit

    from core.background_tasks import checkpoint
    from core.vscode_bridge import redact

    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise BridgeError("browser", "Playwright is unavailable in Sierra's environment.") from exc

    target = urlsplit(url)
    if target.scheme != "http" or target.hostname != "127.0.0.1" or not target.port:
        raise BridgeError("browser", "Browser checks need an owned IPv4 localhost preview.")
    if not isinstance(steps, (tuple, list)) or len(steps) > 8:
        raise BridgeError("browser", "Specify at most eight synthetic form or DOM checks.")
    import re
    for step in steps:
        if (not isinstance(step, dict) or set(step) != {"action", "id"}
                or step["action"] not in ("fill", "click", "visible")
                or not isinstance(step["id"], str) or not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,63}", step["id"])):
            raise BridgeError("browser", "Use fill, click or visible with a simple element id.")
    urls = {("http", target.netloc), ("ws", target.netloc)}
    issues = []

    def record(kind, value):
        if len(issues) < 25:
            issues.append({"kind": kind, "detail": redact(value)[:350]})

    checks = []
    try:
        with sync_playwright() as playwright:
            browser = getattr(playwright, engine).launch(headless=True, timeout=7000)
            try:
                for width, height in ((1366, 768), (390, 844)):
                    checkpoint(f"Checking {width}px browser viewport")
                    context = browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
                    try:
                        if not hasattr(context, "route_web_socket"):
                            raise BridgeError("browser", "Update Playwright to enable isolated WebSocket routing.")
                        def same_server(value):
                            candidate = urlsplit(value)
                            return (candidate.scheme, candidate.netloc) in urls

                        context.route("**/*", lambda route: route.continue_() if same_server(route.request.url)
                                      else route.abort())
                        context.route_web_socket("**/*", lambda route: route.connect_to_server()
                                                 if same_server(route.url) else route.close())
                        page = context.new_page()
                        page.on("console", lambda message: record("console", message.text) if message.type == "error" else None)
                        page.on("pageerror", lambda error: record("uncaught", str(error)))
                        page.on("response", lambda response: record("http", f"{response.status} {urlsplit(response.url).path}")
                                if response.status >= 400 and same_server(response.url) else None)
                        result = page.goto(url, wait_until="load", timeout=6500)
                        for step in steps:
                            checkpoint("Checking synthetic browser interaction")
                            element = page.locator("#" + step["id"])
                            if step["action"] == "fill":
                                element.fill("tester@example.invalid", timeout=1200)
                            elif step["action"] == "click":
                                element.click(timeout=1200)
                            else:
                                element.wait_for(state="visible", timeout=1200)
                        metrics = page.evaluate("""() => ({
                          resources: performance.getEntriesByType('resource').length,
                          missingAlt: document.querySelectorAll('img:not([alt])').length,
                          headings: document.querySelectorAll('h1').length,
                          title: document.title, language: document.documentElement.lang,
                          horizontalOverflow: document.documentElement.scrollWidth > innerWidth,
                          unlabeledFields: [...document.querySelectorAll('input,select,textarea')]
                            .filter(el => !el.hidden && !['hidden','button','submit','reset','image'].includes(el.type)
                              && !el.labels?.length && !el.getAttribute('aria-label')
                              && !el.getAttribute('aria-labelledby')).length,
                          navigationMs: Math.round(performance.getEntriesByType('navigation')[0].duration)
                        })""")
                        checks.append({"width": width, "height": height, "http": result.status if result else None, **metrics})
                    finally:
                        context.close()
            finally:
                browser.close()
    except Error as exc:
        raise BridgeError("browser", redact(str(exc).splitlines()[0])) from exc
    return {"engine": engine, "checks": checks, "issues": issues, "passed": not issues and all(
        check["http"] is not None and 200 <= check["http"] < 400 and not check["horizontalOverflow"]
        and not check["missingAlt"] and not check["unlabeledFields"] for check in checks)}
