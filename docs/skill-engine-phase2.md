# Sierra Phase 2 Skill Discovery and Integration Engine

## Use skillrepo

Drop DOCX files containing GitHub repository links, or ZIP archives containing repository skills and references, into `~/Desktop/Sierra Data/skillrepo/`. Nested folders work up to the scan depth limit. Sierra reads sources in place. The default matches the requested folder name and Sierra's existing Desktop data location.

After restarting Sierra, say **“Sierra, skillrepo folder scan karo.”** The scan imports ZIP references and discovers DOCX links locally. Say **“Sierra, sync skills”** to download the discovered public GitHub references. Follow progress through the shared background task list or the Skills panel.

| Task | Sierra Command Input |
| --- | --- |
| Check sources and pending changes | `/skills status` |
| Scan local files or fetch new GitHub references | `/skills scan` or `/skills sync` |
| Refresh previously resolved GitHub refs | `/skills update` |
| List and search | `/skills list` or `/skills search {"query":"React accessibility"}` |
| Inspect provenance and versions | `/skills inspect {"id":"<skill ID prefix>"}` |
| Select and combine compatible references | `/skills compose {"query":"Build a responsive React portfolio","framework":"react"}` |
| Select approved references using the authorized workspace | `/skills context {"query":"Improve checkout accessibility","workspace":true}` |
| Review safety or quarantine a version | `/skills audit` or `/skills quarantine {"id":"<skill ID prefix>"}` |
| Approve an instructional reference after review | `/skills approve {"id":"<skill ID prefix>"}` |
| Disable or re-enable a reference | `/skills disable {"id":"<skill ID prefix>"}` or `/skills enable {"id":"<skill ID prefix>"}` |
| Inspect usage or resources | `/skills history` or `/skills resources` |
| Cancel a scan or sync | `/skills cancel` or `/skills cancel {"task_id":123}` |
| Confirm an applied reference with an owned test result | `/skills verify {"id":"<skill ID prefix>","process_id":"<Sierra test process ID>"}` |

The CLI accepts these operations as `.venv/bin/python -m core.skill_actions <operation> '<JSON object>'`. The existing `prog_intelligence` tool accepts `operation=skills` and the operation name in `params_json.subaction`. Trust changes, network sync, cancellation, and verification require a direct Sierra or CLI command. Source text and retrieved results display in the local Skills panel.

## Storage and permissions

- Original DOCX and ZIP files stay under `Sierra Data/skillrepo`. Set `SIERRA_SKILL_SOURCE` to an absolute, unlinked folder to use a different source.
- `Sierra Data/SkillEngine/skills.sqlite3` contains the registry and existing Programming RAG schema for redacted reference chunks. Set `SIERRA_SKILL_STATE` to change this private storage location. The index keeps content hashes and source relationships instead of creating executable repository copies.
- ZIP validation checks traversal, symlinks and other special entries, colliding paths, encrypted members, archive size, expansion ratio, and file counts. Only bounded, supported text enters the index. DOCX ingestion reads paragraph and table text, hyperlink relationships, and common field hyperlinks through the existing document library.
- Public GitHub fetches use the existing fixed-host REST client. Branch, tag, commit, and file or directory scopes resolve to commit IDs. Synchronization fetches selected text files and reuses cached revisions. Use `/skills sync {"authenticated":true}` only when you choose to use a connected GitHub account for a repository with restricted access. [GitHub repository contents](https://docs.github.com/en/rest/repos/contents) · [Git trees](https://docs.github.com/en/rest/git/trees) · [Commit resolution](https://docs.github.com/en/rest/commits/commits#get-a-commit)
- New versions start as reference-only. Suspicious instruction text and unsafe scripts are quarantined. Approval applies to the specific reference version. Dependency audit flags and license evidence are visible during review. The index treats external implementation code as reference material. License metadata and a static audit support review.
- The development agent selects approved, compatible references on demand and receives bounded design metadata. For a skill-assisted build, the agent creates project files through the existing confined writer. A Sierra-owned recipe in an authorized workspace carries out verification. A successful test process for that project supports a verified record. Add an explicit `lesson` to the verification command to record a user-confirmed programming lesson using Sierra's own verified-learning interface.

## Implementation audit

| Area | Result |
| --- | --- |
| DOCX and archives | Reused the existing python-docx dependency. Added relationship-aware ingestion and ZIP validation for untrusted references. |
| GitHub | Extended `core/github_integration.py` with bounded public reads. Existing account integrations retain authenticated defaults. |
| RAG and registry | Reused `core/prog_rag.py` chunking, redaction, and FTS schema in the SDIE registry. Repository versions and reference provenance live alongside the index. |
| Development and VS Code | Added a read-only skill interface to programming intelligence, design metadata to the development writer, an authorized workspace context lookup, and a test evidence adapter. |
| Self-learning and runtime | Reused verified programming lessons, the shared background queue, and Sierra awareness resource snapshots. Original learning and awareness behavior is preserved. |
| New files | `core/skill_sources.py`, `core/skill_registry.py`, `core/skill_engine.py`, `core/skill_actions.py`, and `core/skill_intent.py`. |
| Existing files integrated | `main.py`, `actions/dev_agent.py`, `actions/prog_intelligence.py`, `core/github_integration.py`, `core/vscode_intent.py`, `core/vscode_process.py`, and `requirements.txt`. |

A source diff confirmed that camera and screen implementation, UI, and related tests were unchanged. Development projects continue to use `Sierra Data/Projects`.

## Verification and benchmarks

- The combined focused and regression run passed 108 tests. The focused suite includes malicious ZIP fixtures, DOCX hyperlink and table extraction, duplicate content, indexed retrieval, framework and dependency conflict detection, trust decisions, source changes, cancellation, mocked development generation, and the existing finance gate. Run it with `.venv/bin/python -m unittest tests.test_skill_engine`.
- The public GitHub acceptance check used a disposable DOCX pointing to `octocat/Hello-World` and a ZIP with two independent skill references. It registered three references, retrieved them with network calls disabled, and selected the two website references. Reproduce it with `PYTHONPATH=. .venv/bin/python tests/skill_live_acceptance.py`.
- The isolated VS Code host exercises workspace-aware skill context and a real authorized unittest process. The development agent's skill-assisted writer test uses a mocked model. Live microphone and spoken playback remain manual checks.

| Single-run metric | Before | After |
| --- | ---: | ---: |
| Python import through `main` | 1,280.3 ms | 1,086.0 ms |
| Idle Python CPU | 0.0% | 0.0% |
| Idle Python RSS | 140.1 MiB | 139.7 MiB |
| Offline command median | 0.283 ms | 0.378 ms |
| Offline command median during a background lane job | 0.247 ms | 0.249 ms |

The public GitHub and ZIP run took 2,140.0 ms. Cached queries took a median 0.873 ms and the concurrent local-command proxy took a median 0.075 ms. The Python process RSS ended 18.2 MiB above its pre-ingestion sample with document and index modules loaded. The existing queue finished the work and released its lane. These snapshots measure Python and deterministic local command processing. They exclude full GUI startup, audio latency, and live model response time. Local scan, synchronization, indexing, search, and selection invoke zero LLM requests.

The current retrieval engine uses SQLite keyword search and rules for compatibility. Remote ingestion is selective and bounded, with a default budget of 36 GitHub requests per sync run. Larger source sets may take several syncs. The source check runs on demand, and ingestion uses one shared background lane. Repository scripts and archive binaries remain reference-only. Semantic embeddings, automatic dependency installation from skills, and autonomous application or deployment are outside this release.
