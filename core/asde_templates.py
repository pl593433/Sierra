"""Offline starter plans for explicitly requested small websites and APIs."""

from html import escape
import re


def is_static_portfolio(request):
    return (bool(re.search(r"\bportfolio\b", request, re.I))
            and bool(re.search(r"\b(?:web\s*site|web\s*page|site)\b", request, re.I))
            and not re.search(
                r"\b(?:react|next(?:\.js)?|vue|angular|svelte|vite|wordpress|tailwind|bootstrap|"
                r"typescript|backend|full[- ]stack|api|cms|database|auth(?:entication)?|"
                r"login|payment|e-commerce|contact form|dashboard|light theme|portrait|photography)\b|"
                r"https?://|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", request, re.I))


def is_premium_portfolio(request):
    wording = request.casefold()
    return (is_static_portfolio(request) and all(re.search(r"\b" + term + r"\b", wording)
            for term in ("premium", "dark", "about", "skills", "projects", "contact"))
            and not re.search(r"\b(?:blog|gallery|resume|video|shop|testimonials|pricing|services|multilingual)\b",
                              wording))


def starter_plan(template):
    if template in STARTERS:
        tech, architecture, mapping = STARTERS[template]
        return {"technology": tech, "architecture": architecture, "tasks": [
            {"id": "starter", "objective": architecture, "files": list(mapping), "depends_on": []}]}
    if template in {"static", "portfolio"}:
        return {"technology": "static", "architecture": "Semantic HTML, responsive CSS, and a local JavaScript module.",
                "tasks": [
                    {"id": "page", "objective": "Create the responsive page and application assets.",
                     "files": ["index.html", "styles.css", "app.js"], "depends_on": []},
                    {"id": "tests", "objective": "Verify page references and the interactive control.",
                     "files": ["tests/test_site.py"], "depends_on": ["page"]},
                ]}
    return {"technology": "python", "architecture": "A standard-library WSGI adapter with validation and isolated tests.",
            "tasks": [
                {"id": "api", "objective": "Implement health and validated JSON endpoints.",
                 "files": ["app.py"], "depends_on": []},
                {"id": "tests", "objective": "Exercise success and validation responses without an external service.",
                 "files": ["tests/test_api.py"], "depends_on": ["api"]},
            ]}


def files(template, task, project):
    if template in STARTERS:
        from pathlib import Path
        base = Path(__file__).with_name("starters")
        return [{"path": name, "text": (base / resource).read_text()} for name, resource in STARTERS[template][2].items()]
    if template == "portfolio":
        from core.asde_portfolio import files as portfolio_files

        return portfolio_files(task, project)
    if template == "static" and task == "page":
        title = escape(project)
        return [
            {"path": "index.html", "text": f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title}</title>
    <link rel="stylesheet" href="styles.css">
    <script src="app.js" defer></script>
</head>
<body>
    <header><a href="#main">{title}</a></header>
    <main id="main">
        <section>
            <h1>{title}</h1>
            <p>A starting point for your project.</p>
            <button id="theme" type="button" aria-pressed="false">Dark mode</button>
        </section>
    </main>
</body>
</html>
"""},
            {"path": "styles.css", "text": """* { box-sizing: border-box; }
:root { font: 100%/1.6 system-ui, sans-serif; color: #172337; background: #f1f4fa; }
:root[data-theme="dark"] { color: #eff4ff; background: #131b2b; }
body { margin: 0; }
header, main { width: min(66rem, 100% - 2rem); margin-inline: auto; }
header { padding-block: 1.3rem; border-block-end: 1px solid currentColor; }
header a { color: inherit; text-decoration-thickness: 1px; }
main { padding-block: clamp(3rem, 12vw, 9rem); }
h1 { font-size: clamp(2.5rem, 10vw, 6rem); line-height: 1; margin: 0; overflow-wrap: anywhere; }
button { color: #fff; background: #234d99; border: 0; border-radius: .35rem; padding: .7rem 1rem; cursor: pointer; }
button:focus-visible { outline: 2px solid currentColor; outline-offset: 4px; }
"""},
            {"path": "app.js", "text": """const control = document.querySelector('#theme');

control.addEventListener('click', () => {
    const enabled = control.getAttribute('aria-pressed') === 'true';
    document.documentElement.dataset.theme = enabled ? 'light' : 'dark';
    control.setAttribute('aria-pressed', String(!enabled));
});
"""},
        ]
    if template == "static":
        return [{"path": "tests/test_site.py", "text": """from pathlib import Path
import unittest


class WebsiteTests(unittest.TestCase):
    def test_page_assets_and_controls(self):
        page = Path('index.html').read_text()
        javascript = Path('app.js').read_text()
        self.assertTrue(Path('styles.css').is_file())
        self.assertIn('name="viewport"', page)
        self.assertIn('id="theme"', page)
        self.assertIn('aria-pressed="false"', page)
        self.assertIn('addEventListener', javascript)
"""}]
    if task == "api":
        return [{"path": "app.py", "text": """import json
from urllib.parse import parse_qs


def application(environ, start_response):
    method = environ.get("REQUEST_METHOD")
    path = environ.get("PATH_INFO")
    status = "200 OK"
    if method != "GET":
        status, data = "405 Method Not Allowed", {"error": "Use GET"}
    elif path == "/health":
        data = {"status": "ok"}
    elif path == "/greet":
        query = environ.get("QUERY_STRING", "")
        name = parse_qs(query).get("name", [""])[0].strip() if len(query) <= 300 else ""
        if not name or len(name) > 60:
            status, data = "400 Bad Request", {"error": "Provide a name of 1 to 60 characters"}
        else:
            data = {"message": f"Hello, {name}!"}
    else:
        status, data = "404 Not Found", {"error": "Unknown route"}
    body = json.dumps(data).encode("utf-8")
    start_response(status, [("Content-Type", "application/json; charset=utf-8"),
                            ("Content-Length", str(len(body))),
                            ("X-Content-Type-Options", "nosniff")])
    return [body]


if __name__ == "__main__":
    from wsgiref.simple_server import make_server

    with make_server("127.0.0.1", 8000, application) as server:
        print("Listening at http://127.0.0.1:8000", flush=True)
        server.serve_forever()
"""}]
    return [{"path": "tests/test_api.py", "text": """import json
import unittest
from wsgiref.util import setup_testing_defaults

from app import application


class ApiTests(unittest.TestCase):
    def request(self, path, query="", method="GET"):
        environ = {}
        setup_testing_defaults(environ)
        environ.update(PATH_INFO=path, QUERY_STRING=query, REQUEST_METHOD=method)
        statuses = []
        body = b"".join(application(environ, lambda status, headers: statuses.append(status)))
        return statuses[0], json.loads(body)

    def test_health(self):
        self.assertEqual(self.request("/health"), ("200 OK", {"status": "ok"}))

    def test_greeting(self):
        self.assertEqual(self.request("/greet", "name=Sierra"), ("200 OK", {"message": "Hello, Sierra!"}))

    def test_validation(self):
        self.assertEqual(self.request("/greet")[0], "400 Bad Request")
        self.assertEqual(self.request("/unknown")[0], "404 Not Found")
        self.assertEqual(self.request("/greet", method="POST")[0], "405 Method Not Allowed")
"""}]


# Trusted, fixed file mappings. Neither project names nor model output select a resource path.
STARTERS = {
    "sqlite-app": ("python", "Single-user WSGI inbox with transient SQLite storage and a versioned HTTP contract.",
                   {"app.py": "app.py", "schema.sql": "schema.sql", "openapi.json": "openapi.json",
                    "client.js": "client.js", "index.html": "index.html", "tests/test_api.py": "api_test.txt"}),
    "mcp": ("python", "Local JSON-RPC stdio server. Only an explicitly enabled string-length tool can run.",
            {"server.py": "server.py", "tests/test_stdio.py": "mcp_test.txt"}),
    "swiftui": ("other", "Native macOS SwiftUI scratchpad using local preferences.", {"Workspace.swift": "Workspace.swift"}),
    "flutter": ("other", "Flutter Material counter and widget test.",
                {"pubspec.yaml": "pubspec.yaml", "lib/main.dart": "main.dart", "test/widget_test.dart": "widget_test.dart"}),
}
RUN = {"mcp": "Run `python3 -I server.py` over stdio. Add `--allow-length` to enable the demo tool.",
       "sqlite-app": "Run `/develop dev_start` in Sierra. All data is transient. No production use.",
       "swiftui": "Compile with `swiftc -parse-as-library Workspace.swift -o Workspace`. Launch manually on macOS.",
       "flutter": "Use Flutter with a configured SDK. Run `flutter test`. Native platform wrappers are not included."}
