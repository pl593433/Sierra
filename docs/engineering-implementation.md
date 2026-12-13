# Sierra engineering implementation and verification

13 December 2026 · macOS arm64 · Python 3.12.14

## Scope and evidence

The existing ASDE orchestrator remains the authority for project creation, scoped edits, recovery and delivery. This change expands all five phases. **All five phases remain partial.** The strongest verified paths are local web development, selected offline dependency installation, an isolated Git workflow, SwiftUI compilation, and MCP stdio generation. No account, repository, workflow or deployment was published. No model weights, credentials, production databases or personal browser profiles were used for acceptance.

The starting tree included uncommitted changes and untracked ASDE and VS Code sources. The audit used source inspection, the Phase 1–3 and Phase 5 reports, installed executables and test fixtures. The previous report's 138 passes, ten opt-in skips, 32-case run and real Gemini result are historical evidence. No new live model claim follows from them.

| Phase | Starting capability and reuse | Additions | Remaining work |
| --- | --- | --- | --- |
| 4 | Implemented queue, condition waits, job budgets, process supervision, optional resource checks and project leases | Pressure check for optional parallel scheduling, incremental summaries, prompt limits and counts, earlier resume checks, timing and cancellation commands | No full-app startup, speech, sustained memory or sleep recovery study. Parallel lanes can collide and serialize. |
| 5A | Verified Vite, WSGI, static preview, cached npm, local Chromium, approved skills | More listener adapters, wheel installer, network opt-in, synthetic interactions and Firefox checks | Other package managers, framework-native reload beyond Vite, deeper accessibility and authentication flows |
| 5B | Authenticated editor, project-specific journals, version checks, rollback, AST, SQLite lab and read-only Git | Scoped provider operations, local Git mutations, task maps, API and migration checks, refactoring baseline | Debugger lifecycle, complex Git, code transformations, production-scale database and API engineering |
| 5C | Environment probes, no existing development MCP implementation found | SwiftUI, Flutter starter, stdio MCP, release and container drafts | Mobile runtime, desktop packaging, container runtime and hosting integrations |
| 5D | Approved SDIE retrieval, registry history and compatibility filters, programming RAG, bounded repairs, verified lesson store | Per-task roles, refreshed approval checks, diagnostic prioritization, configuration review and timing | Live model evidence for new roles, project-specific effectiveness learning, richer cross-language analysis and profiling |

## Final architecture

Projects stay in `~/Desktop/Sierra Data/Projects/`. Skill sources stay in `~/Desktop/Sierra Data/skillrepo/`. The home directory resolves dynamically. No projects were moved and no original DOCX or ZIP was edited. Tests replace the data root, bridge directory and skill registry with temporary fixtures.

Sierra's existing text and voice parser delegates to ASDE or the authenticated VS Code dispatcher. ASDE validates command fields and financial policy, selects the project, then uses the existing background queue and per-project lease. New local starters follow the same plan, review, checkpoint, build, test and delivery stages. Existing-project edits still require the trusted, authorized editor and exact target files. Programming intelligence, RAG source analysis, the SQLite lab, SDIE registry, programming lessons and awareness resource reporting remain shared services. No permanent workers or startup servers were added.

On a model task, the objective and file list select one focus. SDIE queries approved metadata again before generation, including after a resume. Planning, debugging, implementation, tests, review and documentation use existing orchestration. Stored role and skill IDs show selected context. A selected skill is not proof that it improved an outcome. Deterministic starters do not execute instructions from repositories. The provider budget remains nine logical requests per session, at most two provider attempts per call and 8,192 output tokens per request. Prompts over 48,000 characters are rejected. Character counts are not token counts.

Project files, tests and delivery notes remain in the chosen project. The private `.sierra-asde` journal holds state, prior session, task checkpoints and optional cached symbol summaries. Draft preparation is create-only and checkpointed. Dependency directories use staged publication. Git uses its own index and history, with a separate approval for each supported change. ASDE file rollback does not undo Git commits or change refs.

## Capability matrix

| Capability | Implementation status | Verification and evidence | Toolchain and authorization | Limits |
| --- | --- | --- | --- | --- |
| A. Static preview and forms | Implemented and live verified | Generated assets, local preview, DOM interaction at two widths in Chromium and Firefox | Playwright, owned loopback preview | Structural checks only. No visual sign-off or WebKit run. |
| B. Vite and React | Implemented and live verified | Existing live Vite build, Node test, native reload in Chromium, failed lifecycle hook ignored, lock preserved | npm cache, Node, explicit approval callback in fixture | No broad HMR claim for other frameworks |
| npm public registry retrieval | Implemented and unit tested | Mocked HTTPS, wrong digest and changed lock rejected, no connection before approval | Explicit network option and prompt for the locked inputs | No live downloads. Only canonical public registry tarballs with SHA-512. No redirects, auth, hooks or global install. |
| Offline pip | Implemented and live verified | Synthetic wheel published into vendor after hash check. Missing or altered artifacts rejected. | Resolved Python with pip, explicit approval, local wheels | Strict pins, one hash per line. No source builds, pip network, global install, automatic replacement or cleanup. Approved packages can execute when imported. |
| Additional package managers | Partially implemented | Manifest, executable and lock inspection. Node constraint mismatch tested. | Local files and installed tools | No full solver, CVE database, hook approval workflow, installer or cleanup for remaining managers |
| Node HTTP | Implemented and live verified | Local app.mjs response and shutdown | Node and managed listener | Default export must be an HTTP handler with /health |
| Fastify, Express, Flask, Django, FastAPI | Implemented but not live verified | Adapter paths inspected | Local packages, FastAPI also needs uvicorn | Fastify instance, Express handler, Flask app, Django WSGI application or FastAPI app. No native watcher. |
| Next, Nuxt, Angular, Astro, SvelteKit, Spring Boot | Partially implemented | Dependency hints | Project manifests | No dedicated server adapter. Compatible Vite projects can use Vite. |
| C. Local full stack | Implemented and live verified | Generated inbox, browser form, actual HTTP and SQLite responses, validation, constraints and foreign keys | Python standard library and Chromium | In-memory, single-user, latest 50 tasks. No persistent service, accounts or production credentials. |
| Migration and OpenAPI review | Implemented and unit tested | In-memory schema, query plan and integrity checks, forbidden SQL, removed API method detected | Bounded local SQL and OpenAPI 3 JSON | Additive SQLite subset. No external DB, destructive migration, remote refs, full compatibility proof or SDK generator. |
| D. Bounded repair | Implemented and live verified | Actual failing Python test, mocked generation and patch, test source preserved and rerun passed | ASDE sandbox, approved project | No new provider-based repair run |
| VS Code multi-folder scope and DAP | Partially implemented | TypeScript compiled, VSIX rebuilt. Mock tested folder filtering, approval rejection, thread IDs, stack frames and step over. | Trusted local window, one authorized folder, user-started selected session, in-editor approval | No simultaneous grants, automatic debug launch, expression evaluation, conditional or exception breakpoints, locals or console capture. Installed debug contributions do not establish adapter support. |
| VS Code providers | Implemented but not live verified | Compiled workspace symbols, installed extensions and single-document rename | Existing bridge and language providers, checked revision and version | Multi-file rename refused. No extension installation. Terminal access remains through managed recipes. |
| E. Local Git | Implemented and live verified | Init, stage, commit, branch, feature commit, tag, history and merge overlap test. Stale receipt and linked metadata rejected. | macOS sandbox, Git, explicit confirmation simulated per mutation | Simple standalone local config only, synthetic local identity. No checkout of existing branches, worktrees, merge resolution, Git history rewrite or remote operations. No automated Git rollback. |
| F. Multiple workspaces | Implemented and live verified | Two servers, cross-project stop denied, peer remained available. Lease exclusion and file conflicts tested. | Existing manager, private journal and workspace selection | Selection remains process-local. Background development defaults to one lane, optional two. |
| Code analysis | Partially implemented | Incremental Python symbol, call and import summaries, duplicate bodies, changed-file refresh and secret exclusion tested | Local AST and RAG helpers, project lease | 60 small Python sources, approximate unused names. No complete data-flow or semantic graph. Header hints only for selected artifacts. No disassembly. |
| G. Flutter | Blocked by missing toolchain | Generated Dart counter and widget test, missing-tool handling tested | Flutter, Dart, Android SDK and emulator absent | No platform wrappers, APK, simulator, signing or runtime verification |
| H. SwiftUI | Implemented and live verified | Sandboxed compiler linked the scratchpad. Separately compiled a temporary instrumented copy whose view emitted an onAppear marker and exited. | Swift 6.3.1, macOS SDK, separate GUI approval | ASDE discards scratch output. No packaged app, GUI interaction suite, signing, notarization or other desktop OS verification. |
| I. Container preparation | Partially implemented | Generated SQLite demo drafts, checked loopback mapping, resource restrictions, no host mounts and changed draft detection | Local preparation, Docker and Podman absent | No image build, container execution, production server, or runtime inspection. Review and pin base image before use. |
| CI/CD and deployment preparation | Partially implemented | Local JSON-subset YAML and TOML parsing, preset comparison and inactive drafts verified | Python unittest workflow or static dist directory | No actionlint, remote workflow, deployment or destination. No automatic publication. |
| J. MCP | Implemented and live verified | Generated server subprocess, initialize, discovery, allow and deny cases, bad arguments and unknown tool over stdio | Python, demo tool disabled unless started with --allow-length | Limited local protocol example. No client connection to external servers, SDK conformance suite or access to Sierra tools. |
| K. Review and refactor | Partially implemented | Local static audit, sandbox cProfile, measured RSS and CPU instrumentation, controlled refactor with passing tests before and after, file rollback | Python, trusted scope for existing edits | Refactor patch supplied by test harness. No general migration engine, leak certification or comprehensive security assurance. |
| L. Recovery | Implemented and live verified | Resume from saved partial session, file modification time unchanged, no repeated generation. User-modified rollback refused. | Existing private ASDE state | No live sleep, disconnection or provider quota experiment |
| Gemini and SDIE | Partially implemented | Prior real Gemini result retained. New focus selection, context cap, approval refresh and skill conflict tests passed locally. | Configured provider and approved versions | New live provider run intentionally skipped. No claim about current credentials or quota. |
| Further platform support | Not implemented | No verified new adapters | Additional SDKs, databases, runtimes or authorization as appropriate | No dedicated React Native, Expo, Android native, Electron, Tauri, Qt, external database, GraphQL or WebSocket delivery suite |

## Command reference

Use `/develop` followed by an operation and optional JSON. Pass `project` for explicit workspace selection. Existing operations remain available, including start, status, pause, resume, cancel, archive, review, verify, learn, analyze, rollback, preview, stop_preview, workspaces, workspace_use, dependencies, deps_install, deps_status, dev_start, dev_restart, dev_status, dev_stop, browser_check, toolchains, audit, profile, resource_status, git_status and git_diff.

```text
/develop capabilities
/develop start {"template":"sqlite-app","project":"Local Inbox","request":"Build a local SQLite inbox"}
/develop start {"template":"mcp","project":"Local MCP","request":"Build a local character count tool"}
/develop start {"template":"swiftui","project":"Scratchpad","request":"Build a local scratchpad"}
/develop start {"template":"flutter","project":"Counter","request":"Build a Flutter counter"}
/develop skills {"project":"Local Inbox"}
/develop code_map {"project":"Local Inbox"}
/develop migration_check {"project":"Local Inbox","path":"schema.sql"}
/develop api_review {"project":"Local Inbox","path":"openapi.json"}
/develop binary_metadata {"project":"Example","path":"dist/example.wasm"}
/develop deps_install {"project":"Example","manager":"pip"}
/develop deps_install {"project":"Example","manager":"npm","network":true}
/develop deps_status {"project":"Example","manager":"pip"}
/develop dev_start {"project":"Example","framework":"node"}
/develop browser_check {"project":"Local Inbox","engine":"chromium","steps":[{"action":"fill","id":"title"},{"action":"click","id":"save"}]}
/develop git {"project":"Example","action":"stage","files":["app.py"]}
/develop git {"project":"Example","action":"commit","name":"Add health endpoint","files":["app.py"]}
/develop git {"project":"Example","action":"merge_plan","name":"feature"}
/develop debug {"project":"Example","action":"threads"}
/develop build {"project":"Scratchpad","target":"swiftui"}
/develop build_status {"project":"Scratchpad","process_id":"ID"}
/develop process_cancel {"project":"Scratchpad","process_id":"ID"}
/develop prepare {"project":"Local Inbox","kind":"docker"}
/develop release_check {"project":"Local Inbox","kind":"docker"}
/vscode extensions
/vscode workspace_symbols {"query":"Workspace"}
```

- The pip installer expects a `wheels/` directory and `requirements.lock` lines of the form `package==1.0 --hash=sha256:HEX`. The npm network flag requests a separate confirmation. Downloaded artifacts are checked before npm runs offline.
- Browser steps support visible, click and fill by ID with a fixed synthetic address. Git actions also include init, branch, tag, history, branches, stash and conflicts. Branch creates and selects a new branch from the current tip.
- Debug supports status, threads, stackTrace, next, stepIn, stepOut, pause, continue, breakpoint and stop where provided by the selected adapter. Use a numeric thread ID, or a path and zero-based line for a breakpoint. Provider rename needs path, position, version, revision and name.
- Build targets include swiftui, flutter, c, cpp, node and php. The last four are syntax checks. Release kinds include docker, ci and deploy. Drafts stay under release and require review. The CI draft is for Python tests. Static hosting expects a separately prepared public dist folder.
- Shortcuts include “full-stack application banao”, “MCP server banao”, “SwiftUI mein macOS app banao”, “Flutter mein Android app banao”, “Docker configuration banao”, “project ki security audit karo” and “प्रोजेक्ट की प्रगति बताओ”. Spoken audio was not exercised.

## Verification and limits

The normal discovery run passed 597 of 614 tests with 17 opt-in skips at that point. After additional implementation and tests the combined run below passed 618 of 619 in 104.460 seconds, including all 17 local opt-ins. Only the configured Gemini test was skipped. After adding the API, artifact, release and migration checks, 62 focused cases passed, including the original SQLite read-only regression. Counts overlap. The full suite was not repeated after those final additions. The rebuilt extension passed all three Node mock tests. No external package was fetched for testing. Compiler types were staged from the local npm cache.

```sh
SIERRA_PHASE5_LIVE=1 SIERRA_ASDE_LIVE=1 SIERRA_ASDE_VITE=1 .venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m unittest tests.test_engineering.EngineeringTests tests.test_prog_intelligence.ProgrammingIntelligenceTests.test_11_sql_lab_isolated_and_readonly_existing_db tests.test_asde.DevelopmentTests tests.test_development_runtime.DevelopmentCommandsTests tests.test_vscode_bridge tests.test_skill_engine
node --test vscode-bridge/tests/editor-mock.js
shasum -a 256 -c docs/engineering-protected.sha256
```

The outer workspace sandbox prevented nested sandbox execution and macOS UI test services. Approved local runs used Sierra's own sandbox for generated programs. Browser, Git and package tests used temporary roots. Confirmation callbacks were exercised directly. Interactive HUD approval and the host bridge still need manual verification with Workspace Trust enabled. The existing host harness disables Workspace Trust in its positive fixture, so it was not used. No VSIX was installed in the user's profile.

The protected-source manifest captures 22 pre-edit SHA-256 values, including the camera service and vision, screen privacy, trading screen, UI, main entry point, awareness, financial policy, trading, wake and TTS files. A unified diff between starting and ending manifests was empty. Git's path-filtered diff for camera and screen files was also empty. UI and main already had unrelated local changes, so their hashes were compared against the working tree at entry. No camera or screen permissions were modified. Financial rejection, redaction, path, link, workspace, process, approval, untrusted archive and lock integrity tests passed. These checks do not certify all untrusted workloads.

### Measurements

Warm parser comparison used the saved original and current parser in the same Python process, median of seven repetitions of 10,000 calls each. Measurements are microseconds per call.

| Input | Original | Updated |
| --- | ---: | ---: |
| hello | 1.289 | 1.330 |
| /develop status | 2.281 | 2.280 |
| /develop dependencies | 2.347 | 2.337 |
| development server status | 1.414 | 1.479 |

With two temporary workspaces, selecting a workspace took 118 µs and an empty skill-registry lookup took 136 µs per call. Mapping 20 small Python files took 43.92 ms initially, then 13.17 and 14.62 ms with 20 summaries reused. These last measurements have no historical baseline. There were no paid model requests in this verification. Full Sierra startup, idle and active CPU/RAM, voice latency, scheduler and cancellation latency, actual provider tokens and post-cleanup memory were not benchmarked. The parser sample cannot establish conversation or voice performance.

### Tools and changed files

Found Python, pip, Git, Node, npm, Clang, Swift command-line tools, VS Code, Chromium and Firefox. The controlled path had no pnpm, Yarn, uv, Maven, Gradle, Cargo, Go, Dart, Flutter, Composer, dotnet, CMake, Docker, Podman, adb, kotlinc, rustc, php, actionlint, Trivy or pip-audit. Default full Xcode and Android SDK probes were negative. A command shim is not proof of a usable SDK.

- Added core/development_git.py, core/development_platform.py, core/development_roles.py, tests/test_engineering.py, this report and docs/engineering-protected.sha256.
- Added core/starters/Workspace.swift, api_test.txt, app.py, client.js, index.html, main.dart, mcp_test.txt, openapi.json, pubspec.yaml, schema.sql, server.py and widget_test.dart.
- Updated core/asde_actions.py, asde_engine.py, asde_intent.py, asde_state.py, asde_templates.py, development_commands.py, development_dependencies.py, development_quality.py, development_runtime.py, prog_execution.py, prog_rag.py, vscode_actions.py, vscode_bridge.py, vscode_intent.py and vscode_process.py.
- Updated vscode-bridge/src/editor.ts, src/extension.ts and tests/editor-mock.js. Rebuilt out/editor.js, out/extension.js and sierra-development-bridge-0.1.0.vsix.

Local implementation snapshots were taken at baseline, adapters, editor, Git, analysis, backend, platform integration, worker integration, quality and final integration stages. They are temporary recovery copies on this machine. Existing project state and source-control history were preserved.
