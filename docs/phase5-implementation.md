# Sierra Phase 5 engineering implementation

Phase 5A has a working Vite and WSGI path on macOS. It includes approved offline npm installs, native Vite reloads, local browser checks, and a verified real-model development run. Later stages have partial coverage. The tables below reflect the installed tools and completed verification for this implementation.

## Repository audit

| Area | Status before this change | Existing implementation reused |
| --- | --- | --- |
| Phase 1 VS Code | Implemented for one trusted root | Authenticated bridge, document revisions, preview diffs, diagnostics, definitions, references, symbols, formatting, code actions, rollback and controlled task recipes |
| Phase 1.1 project storage | Implemented | `core.local_data` and ASDE's managed path resolver |
| Phase 2 SDIE | Implemented | DOCX and ZIP ingestion, versioned approvals, compatibility and conflict filtering, advisory design context, and usage history |
| Phase 3 ASDE | Implemented for verified workflows | Saved sessions, version-checked edits, per-project leases, web and Python tests, bounded repair, restart recovery, and delivery evidence |
| Phase 4 performance | Partial | Existing condition-based queue, cancellation, timeouts, lazy routing and optional-work resource checks. A separate Phase 4 implementation report was unavailable. |
| Programming intelligence | Implemented | Existing runtime and toolchain probing, AST analysis, deterministic source audit, and SQLite lab |
| RAG and learning | Implemented | Existing incremental programming index and verified, project-scoped lessons |
| Build and browser integrations | Partial | Static/Vite build preview, sandbox supervisor and existing Playwright installation. The existing personal browser integration uses profiles unsuitable for development tests. |
| Networked dev runtime | Missing | The existing server path ran a static HTTP server after a build. |
| MCP | Missing in the inspected Sierra code and environment | No existing MCP SDK or development transport was found. |

Projects remain under `~/Desktop/Sierra Data/Projects/`, with one directory per project. SDIE imports from `~/Desktop/Sierra Data/skillrepo/`. Both resolve the home directory dynamically. The repository workspace and production project directories are separate.

## Runtime and security

- `/develop` delegates to the existing ASDE router and `BackgroundTasks`. Vite and Python WSGI run under the existing macOS sandbox and child supervisor. The trusted parent binds an IPv4 loopback socket and passes that single listener to the child. A live test verified that the backend could neither bind a new wildcard listener nor connect to an unrelated loopback port. HTTP readiness, logs, timeout, cancellation and reaping use the same manager as existing previews. Vite watches with native filesystem notifications.
- The scoped npm confirmation captures a specific manifest and lockfile. The installer hashes only the referenced cached registry tarballs and runs `npm ci` offline with installation hooks disabled. It stages the install in scratch storage, rechecks the approved inputs and publishes a new `node_modules` directory with an exclusive rename. A live test exercised cached installation, ignored a deliberately failing lifecycle hook and confirmed the lockfile remained byte-for-byte identical. Existing `node_modules` directories, inconsistent package managers, cache misses and non-registry or unsupported lock entries require a separate workflow. [npm ci reference](https://docs.npmjs.com/cli/v11/commands/npm-ci/)
- Playwright uses new contexts with desktop and mobile viewports, blocked service workers, and HTTP and WebSocket routes restricted to the selected Sierra server. It records page and console errors, same-origin HTTP failures, overflow and unlabeled controls. Browser timing values are individual navigation measurements. The live browser test used Chromium. [Playwright BrowserContext reference](https://playwright.dev/python/docs/api/class-browsercontext)
- ASDE's structured code and planning calls use Gemini Flash-Lite through the existing configured key and client. The prior model returned a 404 in live testing. Planning and edits request schema-constrained JSON, with capped outputs and provider attempts. The default model ladder for voice and other features remains in place. [Gemini model pricing and availability](https://ai.google.dev/gemini-api/docs/pricing)
- Workspaces are listed from existing project directories. Switching selects the default for this Sierra process. An explicit project name still selects its own journal, checks and processes. This does not alter the VS Code bridge lease.
- Audit and profile commands run only when requested. The audit reuses Sierra's static checks over a bounded visible source set. The profiler runs the project's Python unittest suite in the existing sandbox and returns cumulative timing for the top calls.

## Commands in Sierra Command Input

Use the optional `project` field to address a specific workspace. An explicit process ID disambiguates multiple previews, returns logs for status operations, and identifies a server to restart.

| Command | Result |
| --- | --- |
| `/develop workspaces` | List local projects and show the active selection |
| `/develop workspace_use {"project":"My App"}` | Select the default development workspace for this Sierra process |
| `/develop dependencies {"project":"My App"}` | Inspect manifests, lockfiles, npm hooks, missing direct packages and conflicting manager declarations |
| `/develop deps_install {"project":"My App"}` | Request confirmation for an offline, locked npm installation |
| `/develop deps_status {"project":"My App","process_id":"ID"}` | Inspect installer state and output |
| `/develop dev_start {"project":"My App","framework":"vite"}` | Start Vite with its native development watcher |
| `/develop dev_start {"project":"My API","framework":"wsgi"}` | Serve `app.py` exporting `application` with a successful `/health` route |
| `/develop dev_status`, `/develop dev_stop`, `/develop dev_restart {"process_id":"ID"}` | Inspect, stop or restart the selected development server |
| `/develop browser_check {"project":"My App"}` | Check a ready, Sierra-owned localhost server in fresh browser contexts |
| `/develop audit`, `/develop profile`, `/develop resource_status` | Run the static review or Python test profile, or inspect current resource and process status |
| `/develop git_status`, `/develop git_diff`, `/develop toolchains` | Inspect Git or probe available development tools |

The router also recognizes `Development server hot reload ke saath start karo`, `Dependencies install karne ka plan batao`, and `Website ke browser errors check karo`.

## Acceptance and remaining scope

| Area | Status and evidence |
| --- | --- |
| A. Advanced web | Live verified locked npm install, Vite HTTP readiness, edit-triggered native reload observed in Chromium, and browser checks at two viewports. Phase 3 React/Vite build and Node tests also ran. |
| B. Full stack | Live verified a browser page and HTTP API backed by isolated, in-memory SQLite. Persistent migrations, external databases, API SDK generation and authentication flows are pending. |
| C. Debugging | Live verified bounded correction using a real failed test and a generated repair. VS Code DAP session and breakpoint control, adapter inspection, stepping and variable inspection are pending. |
| D. Multi-workspace | Live verified two concurrent servers, cross-project process-ID rejection, and the remaining server after stopping its peer. Existing ASDE leases and cancellation tests passed. A simultaneous multi-folder VS Code lease is pending. |
| E–F. Mobile and desktop | Existing toolchain inspection is available. The shell found Swift, Java and the macOS developer command shims. Flutter and Docker were unavailable on `PATH`. SDK capabilities, signing, mobile packaging, native desktop applications and simulator tests remain unverified. |
| G. Engineering quality | Bounded static review and Python profiling run on demand. Comprehensive vulnerability databases, cross-language profilers, intrusive security testing and automated large refactors are outside the verified scope. |
| H. Real model | Passed on the configured Gemini provider. The disposable natural-language request selected an approved SDIE fixture, generated an initial HTML page, ran a harness-provided failing test, received a real model correction, preserved the test source and verified the localhost preview. The harness inserted the controlled failing test while the production ASDE verification, provider calls and file writes ran normally. The budget was four requests, one provider attempt per request, and 4,096 output tokens per request. |
| Other install and server presets | Manifest inspection recognizes several ecosystems. Installation is implemented for cached npm registry artifacts only. Network downloads, executable hooks and additional package-manager installers are pending. The live server presets are Vite and WSGI. Other framework-specific commands and cross-browser Firefox/WebKit checks are unverified. |
| Git, CI/CD, deployment, containers and MCP | Git status and diffs reuse the read-only adapter. ASDE retains file checkpoints. Git mutation workflows, container build and execution, CI and deployment generation, and MCP scaffolding and integration are pending. No deployments were initiated. |
| Engineering roles, SDIE and learning | Existing ASDE planning, implementation, verification and repair stages retain approved SDIE context and verified learning. Stage-specific skill selection and independent engineering-worker scheduling are pending. |

## Implementation files and verification

Added `core/development_commands.py`, `core/development_dependencies.py`, `core/development_runtime.py`, `core/development_quality.py`, `tests/test_development_runtime.py`, `tests/test_development_model_live.py`, and this report. Updated `core/asde_actions.py`, `core/asde_engine.py`, `core/asde_intent.py`, `core/asde_state.py`, `core/gemini.py`, `core/vscode_intent.py`, `core/vscode_process.py`, and `core/vscode_runner.py`.

Reviewed the source diff for camera and screen paths. It was empty. Phase 5 did not edit the UI, camera or screen permissions, awareness implementation, or financial policy. The working tree already contained unrelated changes, including UI progress code.

Warm parsing of an equal mix of a conversational turn and three development commands measured a median of 3.5 µs per command over seven runs of 10,000 calls. This used the workspace Python environment and had no comparable pre-change baseline. Sierra startup, idle CPU/RAM and voice latency were not benchmarked. New engineering modules load on command and no background development process starts on app startup.

The ordinary regression suite ran 148 cases with ten opt-in skips and no failures. The live Phase 5 and ASDE suite passed all 32 cases. The configured Gemini acceptance passed separately. The live model test is opt-in and records a provider blocker if the configured model is unavailable.

```sh
.venv/bin/python -m unittest tests.test_development_runtime tests.test_development_model_live tests.test_asde tests.test_task_progress tests.test_project_storage tests.test_skill_engine tests.test_vscode_bridge tests.test_prog_intelligence tests.test_awareness tests.test_wake_and_latency tests.test_finance_continuation

SIERRA_PHASE5_LIVE=1 SIERRA_ASDE_LIVE=1 SIERRA_ASDE_VITE=1 .venv/bin/python -m unittest tests.test_development_runtime tests.test_asde

SIERRA_PHASE5_MODEL=1 .venv/bin/python -m unittest tests.test_development_model_live
```

Manual verification remains for the interactive Sierra approval prompt, spoken command delivery, and a user's own project under the VS Code bridge. The live npm fixture invoked the approval callback in a controlled test and ran the real installer; it did not click the Sierra HUD.
