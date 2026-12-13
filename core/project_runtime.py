"""Find and prepare runnable web projects in Sierra Data."""

from dataclasses import dataclass
from html import escape
import json
import re
from pathlib import Path

from core.local_data import projects_directory
from core.vscode_bridge import BridgeError, project_path, safe_name


@dataclass(frozen=True)
class WebProject:
    root: Path
    working_directory: Path
    health_path: str
    vite_cli: Path | None = None


def _name(text):
    return "".join(character for character in text.casefold() if character.isalnum())


def _projects():
    root = projects_directory()
    if root.is_symlink() or not root.is_dir() or root.parent.is_symlink():
        raise BridgeError("project", "No local Sierra Data/Projects folder is available.")
    return [item for item in root.resolve().iterdir()
            if not item.name.startswith(".") and not item.is_symlink() and item.is_dir()]


def _manifest(directory):
    try:
        path = project_path(directory, "package.json")
    except BridgeError:
        if (directory / "package.json").exists() or (directory / "package.json").is_symlink():
            raise
        return None
    if not path.is_file() or path.stat().st_size > 128 * 1024:
        raise BridgeError("manifest", f"The package.json in {directory.name} is unavailable or too large.")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise BridgeError("manifest", f"The package.json in {directory.name} is invalid.") from exc
    if not isinstance(result, dict):
        raise BridgeError("manifest", f"The package.json in {directory.name} must contain a JSON object.")
    return result


def _npm_project(root):
    manifest = _manifest(root)
    directory = root
    if manifest is None:
        # Some scaffolding tools create one nested project folder. Avoid searching dependencies.
        nested = [item for item in sorted(root.iterdir()) if item.name not in {"src", "public", "dist", "node_modules"}
                  and not item.name.startswith(".") and not item.is_symlink() and item.is_dir()
                  and (item / "package.json").is_file()]
        if len(nested) > 1:
            raise BridgeError("project", f"{root.name} contains several apps. Use its VS Code workspace recipe.")
        if nested:
            directory = nested[0]
            manifest = _manifest(directory)
    return directory, manifest


def _dependencies(manifest):
    dependencies = set()
    for key in ("dependencies", "devDependencies"):
        values = manifest.get(key)
        if isinstance(values, dict):
            dependencies.update(values)
    return dependencies


def _web_project(root):
    directory, manifest = _npm_project(root)
    if manifest is not None:
        if "vite" not in _dependencies(manifest):
            raise BridgeError("project_type", f"{directory.name} uses an unsupported preview tool. Use its project script manually.")
        if not project_path(directory, "index.html", missing=True).is_file():
            raise BridgeError("entry", f"{directory.name} needs an index.html before Vite can build it.")
        # Vite is the project-local installed CLI. Do not run module hooks through npm scripts.
        relative = Path("node_modules/vite/bin/vite.js")
        target = directory / relative
        if not target.is_file() or target.resolve(strict=True) != target:
            raise BridgeError("dependencies", f"{directory.name} needs its local npm dependencies installed before preview.")
        return WebProject(root, directory, "/", target)

    if (root / "index.html").is_file():
        project_path(root, "index.html")
        return WebProject(root, root, "/")
    from urllib.parse import quote

    candidates = [path for path in root.glob("*.html") if not path.is_symlink() and path.is_file()]
    if len(candidates) == 1:
        project_path(root, candidates[0].name)
        return WebProject(root, root, "/" + quote(candidates[0].name))
    if any((root / "src" / name).is_file() for name in ("App.jsx", "App.js", "main.jsx", "index.jsx", "index.js")):
        raise BridgeError("manifest", f"{root.name} contains frontend source but is missing package.json and its runnable setup.")
    raise BridgeError("project_type", f"{root.name} has no supported web app to preview.")


def find_web_project(name=None):
    projects = _projects()
    if name is not None:
        if (not isinstance(name, str) or not _name(name) or len(name) > 200
                or "/" in name or "\\" in name):
            raise BridgeError("project", "Use a project name from Sierra Data/Projects.")
        exact = next((project for project in projects if project.name.casefold() == name.strip().casefold()), None)
        if exact is not None:
            return _web_project(exact)
        normalized = _name(name)
        matches = [project for project in projects if _name(project.name) == normalized]
        if len(matches) == 1:
            return _web_project(matches[0])
        if len(matches) > 1:
            raise BridgeError("project", "Several folders match. Say the exact project name, including its suffix.")
        if normalized not in {"react", "reactproject", "reactapp", "webapp", "webproject"}:
            raise BridgeError("project", f"No Sierra project matches {name}.")
    else:
        normalized = ""

    def created(project):
        info = project.stat()
        return getattr(info, "st_birthtime", info.st_ctime), project.name

    issue = None
    for root in sorted(projects, key=created, reverse=True):
        try:
            project = _web_project(root)
        except BridgeError as exc:
            if not normalized and exc.code in {"manifest", "dependencies", "entry"}:
                raise
            if issue is None and exc.code != "project_type":
                issue = exc
            continue
        if normalized.startswith("react"):
            manifest = _manifest(project.working_directory) if project.vite_cli else {}
            dependencies = manifest.get("dependencies") if manifest else None
            if not isinstance(dependencies, dict) or "react" not in dependencies:
                continue
        return project
    if issue:
        raise issue
    raise BridgeError("project", "No runnable web project was found in Sierra Data/Projects.")


def start_preview(project, background, *, label="project preview", concurrency=2):
    from core.vscode_process import _executable, manager

    command = ([_executable("node"), str(project.vite_cli), "build", "--configLoader", "runner"]
               if project.vite_cli else None)
    spec = (command, project.working_directory, 600, 0, project.health_path, False)
    return manager().start(project.root, label, spec, background, concurrency=concurrency)


_VITE_ENTRY_POINTS = tuple(
    f"{folder}{name}.{extension}" for folder in ("src/", "")
    for name in ("main", "index", "app") for extension in ("jsx", "tsx", "js", "ts", "mjs")
)


def vite_scaffold_changes(root, *, title, react=False, entry_point=None):
    """Return the missing Vite root files without changing the workspace."""
    from urllib.parse import quote

    directory, manifest = _npm_project(root)
    dependencies = _dependencies(manifest or {})
    if manifest is not None and "vite" not in dependencies:
        return []

    prefix = directory.relative_to(root)
    html_path = project_path(directory, "index.html", missing=True)
    has_index = html_path.is_file()
    if html_path.exists() and not has_index:
        raise BridgeError("entry", f"{directory.name}/index.html must be a file.")
    if manifest is not None and has_index:
        return []

    entry = None
    for name in (entry_point, *_VITE_ENTRY_POINTS):
        if not safe_name(name) or Path(name).suffix not in {".jsx", ".tsx", ".js", ".ts", ".mjs"}:
            continue
        # Missing source folders are normal; check the actual entry path before using it.
        if (directory / name).is_file():
            project_path(directory, name)
            entry = name
            break
    if not has_index and entry is None:
        raise BridgeError("entry", f"{directory.name} needs an index.html or a browser entry such as src/main.jsx.")

    react = react or "react" in dependencies or (entry is not None and Path(entry).suffix in {".jsx", ".tsx"})
    changes = []
    if manifest is None:
        manifest = {
            "name": (re.sub(r"[^a-z0-9-]+", "-", directory.name.lower()).strip("-") or "sierra-web-app")[:214],
            "version": "0.1.0", "private": True, "type": "module",
            "scripts": {"start": "vite --host 127.0.0.1", "dev": "vite --host 127.0.0.1", "build": "vite build"},
            "devDependencies": {"vite": "^8.2.1"},
        }
        if react:
            manifest["dependencies"] = {"react": "^19.2.8", "react-dom": "^19.2.8"}
        changes.append({"path": (prefix / "package.json").as_posix(), "text": json.dumps(manifest, indent=2) + "\n"})
    if not has_index:
        mount = "root" if react else "app"
        html = ('<!doctype html>\n<html lang="en">\n<head>\n'
                '<meta charset="UTF-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n'
                f'<title>{escape(title)}</title>\n</head>\n<body>\n<div id="{mount}"></div>\n'
                f'<script type="module" src="/{quote(entry)}"></script>\n</body>\n</html>\n')
        changes.append({"path": (prefix / "index.html").as_posix(), "text": html})
    return changes


def prepare_react_project(root, *, title, entry_point):
    """Complete the minimal frontend scaffold when a React plan omitted its root files."""
    for change in vite_scaffold_changes(root, title=title, react=True, entry_point=entry_point):
        path = project_path(root, change["path"], missing=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(change["text"])
