# Sierra learning command reference

Type commands in Sierra's chat box. If Sierra reports it is asleep, type `Wake up` first. The **Learning** panel displays the result. The audit exercised the typed handler, local delegates, bounds and error cases with temporary fixtures. Dry and mock runs are distinguished from real local execution. Public providers and Live voice transport were not used.

## Records and limits

| Command | Behavior |
| --- | --- |
| `learning status` | Shows learning state, character budget, storage rate and optional reflection budget. |
| `learning list` or `learning list <before-id>` | Shows up to ten latest learning rows and five recent task outcomes; use the oldest shown ID as the next cutoff. |
| `learning on` / `learning off` | Enables or disables automatic learning and structured recall. Off preserves records. |
| `learning correct <id> <value>` | Creates an updated version of an active correction or project-knowledge record. |
| `learning rollback <id>` | Restores an older eligible record; skill IDs delegate to skill validation rules. |
| `learning delete <id>` | Deletes the selected lesson and its versions from structured learning. Does not erase independent conversation history or legacy JSON memory. Exact command only. |
| `learning budget <256–2000>` | Sets structured retrieval's character budget. |
| `learning rate <1–60>` | Sets maximum automatic user lessons per hour. |
| `learning reflection <0–5>` | Sets optional Gemini reflection calls per 24 hours. Zero is the default. Budget and extraction guards were tested with a mock reflector. |

## Knowledge and research

| Command | Behavior |
| --- | --- |
| `learning gap <question>`, `learning gaps` | Queue a supported focused question or inspect recent gaps. Example: `learning gap What is birefringence?`. When learning is off, the queue command refuses. |
| `learning gap delete <id>` | Removes a queue item, independently of saved knowledge. |
| `learning research now [id]` | Attempts one eligible gap within the resource limits. Specify the ID to avoid processing a different pending gap. Real temporary-index dispatch was tested. |
| `learning research status` | Reports state and rolling 24-hour attempts and source reservations. |
| `learning research on`, `learning research off`, `learning research cancel` | Enables idle/public research, disables and cancels active work, or cancels current work while keeping the setting. Cancellation is cooperative. |
| `learning research budget <attempts> <requests>` | Sets rolling bounds of 1–12 attempts and 1–24 source requests. Defaults are 3 and 6. |
| `learning knowledge`, `learning sources` | Shows recent active claims or just their references and validation metadata. |

The tested public routing forms were `learning gap Wikipedia: what is birefringence?` and `learning gap Open Library: who wrote <title>?`, using the matching question type. External lookup needs research enabled, the relevant gap, and an available provider. Those paths used provider fixtures. The index is searched first.

## Skills

| Command | Behavior |
| --- | --- |
| `learning skills`, `learning skill gaps`, `learning skill status` | Lists recent skill versions, gaps or idle-testing and trial counts. |
| `learning skill propose <objective>` | Proposes a compatible lookup recipe or records an explicitly unsupported gap. Example: `learning skill propose Find a reference in Given Data`. |
| `learning skill inspect <id>`, `learning skill history <id>` | Shows the stored recipe or versions and recent trials. |
| `learning skill test <id> dry`, `learning skill test <id>` | Checks the recipe and registered tools or runs a synthetic trial. Neither sends the topic to a provider. |
| `learning skill run <id> <topic>` | Runs a previously tested read-only skill on a specific topic. Local index and tool readiness are checked. |
| `learning skill run <id> public: <topic>` | Adds explicit authorization for the stored public fallback. The optional runner clause and public gate were exercised with simulated provider results. |
| `learning skill revise <id>`, `learning skill rollback <id>` | Stages the supported alternative or activates an eligible validated version. |
| `learning skill deprecate <id>`, `learning skill delete <id>` | Stops reuse or deletes the skill and versions. Trial counters remain recorded. |
| `learning skill on`, `learning skill off`, `learning skill cancel`, `learning skill budget <1–12>` | Manages idle mock tests, cancellation and the rolling trial limit. No automatic real skill run is enabled by this switch. |

Verified example sequence: propose the Given Data lookup above, get the ID from `learning skills`, run `learning skill test <id>`, then `learning skill run <id> birefringence` when the topic exists in the local index.

## Meta-learning and improvements

| Command | Behavior |
| --- | --- |
| `learning health`, `learning metrics`, `learning strategies`, `learning mistakes`, `learning quality` | Shows measured counters, strategy descriptions, classified repeated outcomes, and retained feedback samples. Unknown measurements remain unknown. |
| `learning feedback <record-id> useful\|irrelevant\|missed\|incorrect [sample-id]` | Adds one explicit label for an eligible record/sample. A missed record must be eligible and absent from the selection; other labels require the record to have been selected. |
| `learning meta status`, `learning meta review`, `learning meta history` | Shows configuration, runs bounded replay, or inspects decisions and versions. The evaluation data used for this audit was synthetic. |
| `learning meta on`, `learning meta off`, `learning meta cancel` | Controls Phase 5 adaptation. Off cancels active review and preserves the current config. |
| `learning meta rollback <change-id>` | Restores the prior configuration saved on a Phase 5 configuration-change row. |
| `learning capabilities [tool]`, `learning capability gaps` | Shows registered tool/dependency and observation status, or known gaps. Registration is not proof of live authorization. |
| `learning improvements`, `learning improvement status`, `learning improvement review`, `learning improvement history` | Lists recent proposals, reports limits, refreshes evidence and surfaces proposals, or shows audit events. |
| `learning improvement inspect <id>`, `learning improvement test <id>` | Inspects proposal, preview and monitoring. Test runs a retrieval preview for supported configuration proposals; software and workflow proposals require human evaluation. |
| `learning improvement approve <id>` | Applies only an eligible, supported, current-base configuration. For B/D, approval records a reviewable handoff. |
| `learning improvement reject <id>`, `learning improvement delete <id>`, `learning improvement rollback <id>` | Rejects an open proposal, removes an eligible proposal record while keeping audit history, or reverses the currently applied proposal. |
| `learning improvement on`, `learning improvement off`, `learning improvement cancel`, `learning improvement interval <6\|12\|24>` | Controls the optional idle assessment and bounded adaptation, cancels a current review, and sets the interval in hours. |

For the authorized Phase 6 replay sequence, collect distinct labeled samples, run `learning improvement review`, inspect the proposal, then test its ID. Approve only after a supported preview. Use `learning improvement rollback <id>` while that proposal's revision is current.
