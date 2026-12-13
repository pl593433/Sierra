# Sierra Phase 3 development engine

## Start a development session

Restart Sierra and say “Sierra, ek professional portfolio website banao,” or enter the following in Command Input. Automatic planning uses Sierra's configured model provider.

```text
/develop start {"project":"Portfolio","request":"Build a responsive portfolio website with accessible navigation and a theme toggle."}
```

For fixed, model-free starter projects, use `"template":"static"` for a responsive HTML/CSS/JavaScript page, `"template":"portfolio"` for a dark portfolio with About, Skills, Projects, and Contact sections, or `"template":"python-api"` for a minimal WSGI JSON API. Edit `app.js` in the portfolio to supply public profile details. The starter plans implement predefined features. Use automatic planning for custom requirements. Every new project is stored in its own named directory under `~/Desktop/Sierra Data/Projects/`. Existing name collisions use Sierra's normal numeric suffixes.

To edit an existing project, authorize its exact managed folder and connect its trusted VS Code workspace. Specify the files to change.

```text
/develop start {"project":"Portfolio","existing":true,"files":["styles.css"],"request":"Improve the button focus color contrast."}
```

| Command | Result |
| --- | --- |
| `/develop status` | Show the latest session, task states, test evidence, files, and blockers. |
| `/develop analyze` | Inspect the connected managed workspace, project configuration, and available Git status. |
| `/develop pause`, `/develop resume`, `/develop cancel` | Control the saved session at safe checkpoints. |
| `/develop verify` | Recheck a delivered session's implementation without repeating completed generation tasks. |
| `/develop review` | Show audit findings, VS Code diagnostics, and saved checkpoint references. |
| `/develop preview`, `/develop stop_preview` | Start or stop the owned, HTTP-verified static or Vite preview. |
| `/develop rollback` | Request confirmation before restoring the last ASDE-owned batch, or open the VS Code confirmation for the latest recorded editor edit. |
| `/develop learn {"lesson":"…"}` | Record a user-confirmed programming lesson after successful project tests. |
| `/develop archive` | Stop the owned preview and archive the session state in place. |

Pass `{"project":"Portfolio"}` to address a named session. The CLI also accepts these commands through `.venv/bin/python -m core.asde_actions <operation> '<JSON object>'`. Persistent previews use the running Sierra application. CLI starter runs verify HTTP and stop the temporary server by default.

## Architecture and audit

| Capability | Existing Sierra implementation and Phase 3 integration |
| --- | --- |
| Managed project folders | Implemented through `core/local_data.py`. ASDE reuses allocation, managed roots, and conflict-free naming. |
| Development generation | Earlier development agent planned and generated code without a persistent task graph. ASDE adds bounded task planning and reuses Sierra's Gemini provider and development response parsing. |
| Workspace and verification | The existing VS Code bridge already supported authorizations, trusted workspace queries, editor versions, targeted edits, saves, diagnostics, and checkpoints. ASDE uses those operations for existing projects. The existing process manager runs owned builds, tests, and local previews. |
| Codebase and Git context | Sierra's bounded workspace inventory and read-only Git status provide context. Only explicitly scoped source files are read for existing edits. |
| Skills and learning | The existing SDIE selector supplies approved design metadata and source identities. ASDE records applied references and exposes Sierra's verified programming lesson interface. |
| Background and awareness | Existing queue workers, milestones, observations, priorities, and process supervision are reused. Tasks run in dependency order. Set `SIERRA_ASDE_CONCURRENCY=2` to allow two project lanes. An exclusive per-project lease prevents overlapping workers. |
| Recovery and state | Each project stores an account-private journal in `.sierra-asde/`. It records the requirement specification, task graph, hashes, checkpoints, applied skills, evidence, and blockers. Completed implementation tasks survive restart. |
| New files | `core/asde_state.py`, `core/asde_workspace.py`, `core/asde_engine.py`, `core/asde_templates.py`, `core/asde_actions.py`, `core/asde_intent.py`, and `tests/test_asde.py`. |
| Integrated files | `main.py`, `core/vscode_intent.py`, `core/project_runtime.py`, `core/vscode_actions.py`, and `core/vscode_process.py`. Extended live fixtures in `vscode-bridge/tests/run-host.py` and `tests/vscode_live_processes.py`. |

Earlier source audits and implementation reports remain available. [VS Code integration](vscode-phase1.md) · [SDIE](skill-engine-phase2.md)

The workflow moves through analysis, planning, implementation, review, build, testing, bounded debugging, and delivery. Invalid model plans receive one correction attempt with the exact validation reason. A supported framework-free portfolio can recover from a rejected plan using the local portfolio template. File hashes and recorded revisions guard replay and rollback. Missing providers, dependencies, workspace authorization, unexpected changes, and unresolved failures produce blocked sessions with the reason shown in status. New projects receive `SIERRA-DEVELOPMENT.md` with architecture, files, and verification results. Existing project diagnostics and delivery evidence are available in the session report.

## Safety and limits

ASDE checks Sierra's financial policy before planning or processing changes. The model provides structured task and source data. Build commands and executable paths come from the existing runtime adapters or a user-authorized Sierra recipe. Generated tests and build tooling run in the macOS subprocess sandbox. A directory lease and checked file hashes protect project writes, and existing files go through VS Code's document revision checks. External skills contribute approved design metadata only. Package install hooks, protected files, and recognized credential material are blocked from autonomous changes.

Verified workflows cover static sites, Vite React builds served through a localhost preview, standard-library Python API tests, and authorized scoped edits in existing projects. Vite previews serve built assets. The Python API fixture exercises WSGI request and response handling inside real tests. Framework-specific hot reload and networked backend servers, broader mobile and desktop toolchains, package installation flows, Git commits and branching, and production security certification are outside the verified scope. Existing editor rollback uses the recorded live checkpoint and the VS Code confirmation and save workflow. New-project local rollback requires Sierra's confirmation UI.

## Verification

The opt-in ASDE tests run real subprocesses, HTTP checks, and filesystem operations in disposable managed projects. Model-driven fixture outputs are mocked. The static and Python API starter fixtures use deterministic generation. The Vite fixture uses cached, versioned npm dependencies. Recovery reopens the saved session and checks the timestamp of an already completed file. The debugging fixture introduces a failing assertion and verifies the correction while preserving the test file.

```sh
.venv/bin/python -m unittest tests.test_asde
SIERRA_ASDE_LIVE=1 SIERRA_ASDE_VITE=1 .venv/bin/python -m unittest tests.test_asde
.venv/bin/python vscode-bridge/tests/run-host.py
```

The focused regression run passed 123 tests, with five live cases skipped. The opt-in ASDE run passed all 20 tests, including those five live cases. The live VS Code suite verified that ASDE changed the selected CSS file through the authenticated bridge, preserved an unrelated file, and completed the existing project's sandboxed regression test. Restricted Mode rejection also passed. Real model-driven generation, microphone-to-speaker delivery, and interactive confirmation clicks remain available for manual verification. Source diffs confirmed that camera and screen implementation, UI, and their test files were unchanged.

## Performance

Single-run Python measurements from the existing Phase 1 and 2 probe follow. The offline command is a deterministic current-time request. Full GUI startup, audio latency, and external model round trips are outside the measurements.

| Metric | Before | After |
| --- | ---: | ---: |
| Import through `main` | 1,210.4 ms | 1,082.6 ms |
| Idle CPU | 0.1% | 0.0% |
| Idle Python RSS | 139.7 MiB | 139.6 MiB |
| Offline command median | 0.342 ms | 0.376 ms |
| Offline command during background work | 0.245 ms | 0.246 ms |
| Existing queue to worker start | 0.226 ms | 0.225 ms |

A temporary offline ASDE static starter reached its worker in 9.04 ms and completed in 555.8 ms in the recorded run. Concurrent offline command latency had a median of 0.033 ms. Python RSS rose by 3.0 MiB across the run, and the starter invoked zero model requests. Model-backed sessions count and cap logical provider calls, using the provider's existing bounded fallback behavior.
