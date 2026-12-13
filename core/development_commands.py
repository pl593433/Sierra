"""Local engineering commands routed through ASDE's existing entry point."""

import json
import re

from core import asde_state
from core.vscode_bridge import BridgeError, project_path


def dependency_plan(root):
    manifests = {"package.json": "npm", "pyproject.toml": "uv", "requirements.txt": "pip",
                 "pom.xml": "mvn", "build.gradle": "gradle", "Cargo.toml": "cargo", "go.mod": "go",
                 "pubspec.yaml": "dart", "Package.swift": "swift", "composer.json": "composer",
                 "CMakeLists.txt": "cmake"}
    locks = {"package-lock.json": "npm", "pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "uv.lock": "uv",
             "Cargo.lock": "cargo", "go.sum": "go", "pubspec.lock": "dart", "Package.resolved": "swift",
             "composer.lock": "composer"}
    manifests.update({"build.gradle.kts": "gradle", "packages.config": "nuget",
                      **{path.name: "dotnet" for path in root.glob("*.csproj")}})
    locks.update({"packages.lock.json": "dotnet", "gradle.lockfile": "gradle", "requirements.lock": "pip"})
    inputs = {name: manager for name, manager in manifests.items() if (root / name).is_file()}
    resolved = {name: manager for name, manager in locks.items() if (root / name).is_file()}
    for name in inputs | resolved:
        project_path(root, name)
    result = {"project": root.name, "manifests": inputs, "lockfiles": resolved, "status": "planned"}
    import shutil
    result["executables"] = {m: bool(shutil.which(m)) for m in set(inputs.values()) | set(resolved.values())}
    result["frameworks"] = []
    for filename in ("requirements.txt", "pyproject.toml", "pubspec.yaml", "pom.xml", "build.gradle"):
        if filename in inputs and (root / filename).stat().st_size <= 100000:
            source = (root / filename).read_text().lower()
            result["frameworks"].extend(key for key in ("flask", "fastapi", "django", "flutter", "spring-boot")
                                        if re.search(r"\b" + key + r"\b", source))
    node_locks = [name for name in resolved if resolved[name] in {"npm", "yarn", "pnpm"}]
    if len(node_locks) > 1:
        return {**result, "status": "conflict", "reason": "Multiple Node package-manager lockfiles are present."}
    if "package.json" in inputs:
        from core.project_runtime import _manifest

        manifest = _manifest(root)
        scripts = manifest.get("scripts", {})
        if not isinstance(scripts, dict):
            raise BridgeError("manifest", "package.json scripts must be an object.")
        manager = resolved[node_locks[0]] if node_locks else "npm"
        declared = manifest.get("packageManager")
        if isinstance(declared, str) and declared.split("@", 1)[0] != manager:
            return {**result, "status": "conflict", "reason": "packageManager and the selected lockfile disagree."}
        result["node"] = {"manager": manager, "install_hooks": sorted(set(scripts) & {
            "preinstall", "install", "postinstall", "prepare", "prepublish"}), "missing_direct": []}
        for group in ("dependencies", "devDependencies"):
            dependencies = manifest.get(group, {})
            if not isinstance(dependencies, dict):
                raise BridgeError("manifest", f"package.json {group} must be an object.")
            for name in dependencies:
                if not re.fullmatch(r"(?:@[a-z0-9][a-z0-9_.-]*/)?[a-z0-9][a-z0-9_.-]*", name, re.I):
                    raise BridgeError("manifest", "package.json contains an invalid dependency name.")
                if name in {"next", "vue", "react", "nuxt", "@angular/core", "svelte", "@sveltejs/kit",
                            "astro", "express", "fastify", "vite", "electron", "react-native", "expo"}:
                    result["frameworks"].append(name)
                installed = root / "node_modules" / name / "package.json"
                if installed.resolve() != installed or not installed.is_file():
                    result["node"]["missing_direct"].append(name)
        result["node"]["missing_direct"] = sorted(set(result["node"]["missing_direct"]))[:100]
        if "package-lock.json" in resolved:
            lock = root / "package-lock.json"
            if lock.stat().st_size > 2097152:
                raise BridgeError("dependency", "Lockfile exceeds inspection budget.")
            data = json.loads(lock.read_bytes())
            packages = data.get("packages") if isinstance(data, dict) else None
            if not isinstance(packages, dict) or not isinstance(packages.get(""), dict):
                raise BridgeError("dependency", "Expected an npm v2 or v3 lockfile.")
            result["node"]["locked_packages"] = len(packages) - 1
            result["node"]["install_scripts"] = sum(bool(v.get("hasInstallScript"))
                                                     for v in packages.values() if isinstance(v, dict))
            for group in ("dependencies", "devDependencies", "optionalDependencies"):
                if manifest.get(group, {}) != packages[""].get(group, {}):
                    result.update(status="conflict", reason="Manifest and lockfile constraints differ.")
    return result


def dispatch_engineering(operation, args, background):
    if operation == "workspaces":
        from core.project_runtime import _projects

        return {"active": asde_state.active_workspace(), "projects": [{"name": path.name, "path": str(path),
                              "managed": (path / asde_state.STATE_DIR / "state.json").is_file()}
                             for path in sorted(_projects())[:100]]}
    if operation == "workspace_use":
        root = asde_state.use_workspace(args.get("project"))
        return {"project": root.name, "path": str(root)}
    if operation == "toolchains":
        from core.prog_env import inspect_environment

        return inspect_environment()

    if operation == "capabilities":
        from core.development_platform import capabilities
        return capabilities()
    root = asde_state.resolve(args.get("project"))
    if operation == "git":
        from core.development_git import local_git
        return local_git(root, args)
    if operation == "debug":
        from core.asde_workspace import need_bridge
        from core.vscode_bridge import request
        need_bridge(root)
        return request(root, "debug", {k: v for k, v in args.items() if k != "project"}, timeout=47)
    if operation == "skills":
        saved = asde_state.load(root)
        return {"selected": saved["skills"], "stages": saved.get("roles", {})}
    if operation == "migration_check":
        from core.asde_workspace import read
        from core.prog_execution import sql_lab_validate

        def sql(path):
            if not isinstance(path, str) or not path.endswith(".sql") or not (text := read(root, path)):
                raise BridgeError("migration", "Select an existing project SQL file.")
            return text

        schema = sql(args.get("path", "schema.sql"))
        query = sql(args["query"]) if "query" in args else ""
        if query and not re.match(r"(?i)^\s*select\b", query):
            raise BridgeError("migration", "Choose a SELECT statement for query planning.")
        return sql_lab_validate(schema_sql=schema, query_sql=query, project_preview=True)
    if operation == "api_review":
        from core.development_quality import api_review
        return api_review(root, args.get("path", "openapi.json"), args.get("previous"))
    if operation == "binary_metadata":
        from core.development_quality import binary_metadata
        return binary_metadata(root, args.get("path"))
    if operation == "release_check":
        from core.development_platform import check_release
        return check_release(root, args.get("kind"))
    if operation == "code_map":
        from core.development_quality import code_map
        return code_map(root)
    if operation in ("prepare", "build", "build_status"):
        from core.development_platform import platform_command
        return platform_command(root, operation, args, background)
    if operation == "resource_status":
        from core.vscode_actions import _resource_status

        return _resource_status(root)
    if operation == "dependencies":
        return dependency_plan(root)
    if operation == "deps_install":
        from core.development_dependencies import request_install

        if background is None:
            raise BridgeError("queue", "Use Sierra Command Input to authorize and install project dependencies.")
        network = args.get("network", False)
        if type(network) is not bool or network and args.get("manager", "npm") != "npm":
            raise BridgeError("dependency", "Only npm supports an explicit network request.")
        plan = dependency_plan(root)
        if args.get("manager") == "pip":
            from core.development_dependencies import request_wheels
            return request_wheels(root, background)
        if args.get("manager", "npm") != "npm":
            raise BridgeError("dependency", "Available installers are npm and pip.")
        if plan["status"] == "conflict" or plan.get("node", {}).get("manager") != "npm":
            raise BridgeError("dependency", "Use a consistent npm manifest and lockfile for the offline installer.")
        return request_install(root, background, network=network)

    from core.development_runtime import DEV_SERVER, browser_check, start
    from core.vscode_process import git, manager

    if operation in {"git_status", "git_diff"}:
        return git(root, operation, args)
    if operation == "audit":
        from core.development_quality import audit

        return audit(root, background)
    if operation == "profile":
        from core.development_quality import profile

        return profile(root, background)
    identifier = args.get("process_id")
    if identifier is not None and not isinstance(identifier, str):
        raise BridgeError("process", "Supply a Sierra-owned process ID.")
    if operation in {"dev_start", "dev_restart", "browser_check"} and background is None:
        raise BridgeError("queue", "Use Sierra Command Input to run this background command.")
    if operation in {"dev_start", "dev_restart"}:
        framework = args.get("framework")
        if framework is None:
            if (root / "app.mjs").is_file():
                framework = "fastify" if "fastify" in dependency_plan(root)["frameworks"] else "node"
            elif (root / "app.py").is_file() and not (root / "package.json").is_file():
                detected = dependency_plan(root)["frameworks"]
                framework = next((name for name in ("flask", "fastapi", "django") if name in detected), "wsgi")
            else:
                framework = "vite"
        if framework not in ("vite", "wsgi", "flask", "django", "node", "express", "fastify", "fastapi"):
            raise BridgeError("framework", "Unsupported local server preset.")
        if operation == "dev_restart":
            from core.asde_engine import stop_preview

            if identifier is None:
                raise BridgeError("process", "Supply the development server process ID to restart it.")
            stop_preview(root, identifier, label=DEV_SERVER)
        return start(root, framework, background)
    processes = manager()
    if operation == "process_cancel":
        if not identifier:
            raise BridgeError("process", "Choose a specific owned process from resource_status.")
        owned = processes.status(root, identifier)
        if owned["recipe"] not in {DEV_SERVER, "offline npm install", "offline pip install",
                                   "platform build", "Python test profile"}:
            raise BridgeError("process", "Cancel this process through its originating workflow.")
        return processes.status(root, identifier, stop=True)
    if operation == "deps_status":
        return {"install": processes.status(root, identifier, name="offline pip install" if args.get("manager") == "pip" else "offline npm install", logs=identifier is not None)}
    if operation in {"dev_status", "dev_stop"}:
        result = processes.status(root, identifier, name=DEV_SERVER, server=True,
                                  logs=identifier is not None, stop=operation == "dev_stop")
        items = result if isinstance(result, list) else [result]
        urls = [item["url"] for item in items if item.get("url")]
        if operation == "dev_stop":
            message = "Development server stop requested."
        elif urls:
            message = "Local development server ready at " + ", ".join(urls)
        elif items:
            message = "Development server " + items[-1]["state"] + "."
        else:
            message = "No development server has been started in this workspace."
        return {"server": result, "message": message}

    engine = args.get("engine", "chromium")
    if engine not in ("chromium", "firefox", "webkit"):
        raise BridgeError("browser", "Choose chromium, firefox, or webkit.")
    ready = [process for process in processes.status(root, server=True) if process["state"] == "ready"
             and (identifier is None or process["process_id"] == identifier)]
    if len(ready) != 1:
        raise BridgeError("browser", "Start a local project preview or choose one ready Sierra process ID.")
    server = ready[0]

    def verify():
        current = processes.status(root, server["process_id"], server=True)
        if current.get("url") != server["url"] or current["state"] != "ready":
            raise BridgeError("browser", "Preview stopped before verification.")
        result = browser_check(server["url"].removesuffix("/health"), engine, args.get("steps", []))
        return json.dumps(result, ensure_ascii=False)

    reply = background.submit("asde", f"Browser verification for {root.name}", verify,
                              lane="asde-browser", intent=f"{root}:browser", timeout=45)
    return {"project": root.name, "task": reply}
