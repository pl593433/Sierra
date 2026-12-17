# Sierra conversation continuity, background work and alerts

Implementation and verification report · 17 December 2026

## Using the upgrade

Open **Alert settings → Tasks and alerts**. Tasks shows progress, dependencies and state. Select a task to see its available result. Pause and resume queued work, reprioritize queued work within its lane, or cancel a selected task. Running research pauses at the next cooperative checkpoint. Commitments shows pending work and monitor coverage. Select a waiting Nifty level to cancel it. Notifications shows channel status and retry counts. Acknowledging a notification stops its outstanding retries. Approval still requires the original confirmation HUD.

Command Input accepts `list background tasks`, `task status #4`, `pause task 4`, `resume task 4`, `prioritize task 4` and `cancel task 4`. Use the actual assigned number. A short follow-up such as “uska kya hua?” can use the last recorded task ID. For agent plans, the existing `/agents status` and `/agents resume [public] <run ID>` commands retain the original authorization rules.

Keep Sierra running. Voice sleep leaves the local workers running. Quitting, macOS sleep, lost credentials or connectivity can interrupt checks. Use `Connect_FYERS.command` for the existing read-only market data connection. Configure option rules and Trading Intelligence through their existing settings. The Nifty level tool accepts explicit numeric levels for the current regular session. It checks **strictly above or below a completed one-minute close**. It does not offer tick-by-tick, repeated or other-instrument level alerts. The separate configured Trading Intelligence worker retains its own timeframe, indicator, breakout, strategy and provisional intrabar checks.

Allow the existing macOS notification sender in System Settings if banners are desired. Enable task completion alerts in the alerts menu. For speech, enable proactive voice and use a voice-capable channel in settings. Quiet, Focus, silent mode, disabled proactive settings and quiet hours can hold external delivery. Muting or sleeping holds voice. The dashboard remains available. There is no new paid provider, local language model or new camera or screen permission.

## Audit and implementation

| Finding before the change | Implementation and resulting behavior |
| --- | --- |
| The prompt asked for occasional titles and also required “Sir” on every reply. Offline wake inserted the same spoken introduction. | Removed the conflicting rule and fixed wake acknowledgement. A bare wake can stay silent. Startup briefing uses the existing daily preference, time, activity and previous interaction. Existing speech style, pronunciation, emotional and analytical guidance remain in use. |
| Live resumption handles already existed, but summary generation cleared the same log used for fallback context. Typed turns and interrupted topics could disappear. | `core/continuity.py` tracks wake, last meaningful turn, active and previous topics, interruption, clarification and outstanding question separately. It uses the existing memory safety filter. Reconnects receive up to three compact topic records and a small job snapshot. Explicit typed continuation can recover from up to ten existing history rows from the last day with memory continuation enabled. No new full transcript store. |
| Direct research awaited the action inside the Live receiver. Worker IDs reset on launch. | `main.py` now submits research to two lanes of `core/background_tasks.py`, retaining the eight-active-job cap, priority, dependencies, safe checkpoints, existing agent DAGs and progress callbacks. The existing workflow verifier reads the saved Markdown file before success. Other tool calls may remain foreground. |
| User-configured news checks belonged to the Live connection. Voice failures could discard alerts after the source had already marked them announced. | Moved news and system checks to the application lifetime. Added `core/activity.py`, `core/dispatch.py` and `core/monitor_delivery.py`. Task terminal state and notification insertion share a transaction. Daily headlines enter the outbox before recording their source hash. Price alerts and reminders transfer ownership only after durable insertion. Strategy and Trading Intelligence events use an additional source-database handoff table for crash recovery. |
| The financial gate rejected finance-named requests to the local alert tools before their handlers ran. | `core/financial_policy.py` now recognizes only the structured local Nifty alert and strategy-history operations in this path. Broker execution, financial plugins, order and credential requests remain restricted. An unverified or disconnected source is reported separately from saving a level. No order endpoint was added. |
| Dashboard progress was transient. TTS errors were swallowed. | `ui.py`, `ui_task_progress.py` and `ui_activity.py` expose records, controls and a Qt receipt. `core/tts.py` reports local playback success or failure. Live playback and alert speech share existing idle and interruption signals. |
| A generated verbal promise had no necessary connection to a worker. | Tool results are checked against task or monitor state. Recognized prospective requests hold response audio for a transcript check. Detected unsupported promises are replaced with a limitation. Ordinary replies continue streaming. This is a language heuristic and cannot guarantee every paraphrase or late transcription will be caught before audio starts. |

Other edits cover `core/instant_commands.py`, `core/prompt.txt`, `core/reminders.py`, `actions/background_monitor.py`, `actions/price_alerts.py`, `core/price_alerts.py`, `core/trading_alerts.py` and `core/trading_monitor.py`. Existing memory, learning, wake detector, Gemini resumption, alert synthesis, financial analysis, stream, confirmation, and camera and screen access paths were reused. No camera or screen-access implementation was changed.

## Persistence and delivery semantics

The local SQLite WAL journal lives in `Sierra Data/Activity/activity.sqlite3`. It stores job IDs, types, stages, progress, dependencies, priorities, eligible research queries while resumable, commitments, alert text, receipts, acknowledgement and retry state. Protect it like the existing Sierra Data directory. It uses local filesystem protection. Alert history has no automatic deletion policy. Full job results remain in the bounded in-process task list or their original saved artifacts.

Registration creates a queued job and a waiting completion commitment. A job can run, wait at a checkpoint, finish, fail, be cancelled or become incomplete. Incomplete work stays explicitly identified. On restart, eligible short public research without attached documents or URLs can restart from the beginning before final save. This may repeat public lookups. Once final save starts, uncertain work is marked interrupted. Arbitrary closures, private messaging, external writes and user approvals are never automatically replayed. Existing agent checkpoint recovery still requires explicit resume. A process restart or detected sleep gap warns about uncertain coverage. Missed intrabar events cannot be reconstructed.

Each event has a stable key. Dashboard, desktop and voice attempts are tracked independently. The dispatcher wakes on new events and retry deadlines, with capped backoff. A dashboard receipt means Qt accepted the log update. Desktop submission means the sender returned successfully. The OS may still suppress a banner. Voice success means the player returned successfully. Only acknowledgement records user action. A crash between a side effect and its receipt can cause another attempt.

Time-sensitive external announcements expire to prevent stale playback. One-shot Nifty messages have a five-minute window from candle close. Strategy announcements have three minutes. Task announcements have one hour. Other held messages without a specific deadline expire externally after a day of suppression. The dashboard retains history. Critical notices receive priority within each channel, without a silence override. Low-priority recovery summaries stay on the dashboard.

## Verification

**751 Python tests ran in 21.849 seconds. 729 passed and 22 were skipped.** The final full run used isolated data and offscreen Qt with localhost access for the Google OAuth callback test. The sandbox had denied the temporary loopback listener on the first run. The separate offscreen Qt integration check passed. Python compilation and the whitespace check with the repository's CRLF convention passed.

```sh
PYTHONPATH=.:tests SIERRA_TEST_ISOLATION=1 QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -t .
.venv/bin/python -m tests.activity_offscreen
```

| Requested scenarios | Evidence |
| --- | --- |
| 1–3, wake, silence and reconnect | Synthetic Live input and PCM, deterministic time, reconnect-handle regression tests and real Live config construction after clearing the summary log. |
| 4–6, 15, concurrent research, unrelated turns and unprompted completion | Real bounded worker threads, two concurrent held research jobs, local note writes and verification, SQLite and dispatcher. Research provider, Live sink and UI receipt were simulated in this test. |
| 7–8, 11, 13, trading, concurrent work, duplicates and stale feeds | Real level and strategy evaluators, temporary SQLite stores and simulated FYERS responses. Confirmed the closed value 104 was used in place of a developing 201, replay produced one event and outages produced warnings. |
| 9–10, 12, 14, voice contention, retries, restart and preferences | Simulated busy speech, failed TTS, Qt and macOS transports, controlled clock, reopened SQLite files, interrupted delivery claims, safe and unsupported work, and policy tests. |
| 16–17, explicit controls and unsupported commitments | Real pause, resume, priority and cancellation, ambiguous-change rejection, simulated Live audio guard, bounded receipt tests and unsupported Nifty conditions. |
| 18–19, privacy and financial restrictions | Existing camera, screen privacy, security, financial and trading suites, plus local-only alert registration, order, plugin, credential and disconnected-source tests. |
| 20, cost | Local typed-turn preparation benchmark below. |

The separate Qt smoke check used real application widgets, worker state, log receipt and dashboard button clicks. **No live Gemini, FYERS, macOS banner visibility, physical microphone or speaker playback, real sleep cycle or subjective multilingual conversation was verified in this upgrade.** Simulated inputs validate routing and state changes, not the naturalness of generated speech. No live financial account operation was performed.

## Performance

Median of three alternating fresh processes per version on this Mac, each with 20 warm-ups and 500 typed turns. The benchmark called `_send_typed_with_learning` with the same Python-iterator request, isolated learning data, no trading context, a mocked UI and a no-network session sink. CPU is process time consumed over 500 turns. RSS is resident memory at the end. These figures exclude provider, audio and real-world monitoring latency.

| Metric | Source checkpoint | Updated |
| --- | ---: | ---: |
| Median local preparation | 0.056 ms | 0.087 ms |
| p95 local preparation | 0.068 ms | 0.104 ms |
| CPU time per 500 turns | 24.4 ms | 40.6 ms |
| End RSS | 196.3 MiB | 197.1 MiB |

The added local checks cost about 0.031 ms per typical measured turn. Requests held for a promise check can take until the transcript completes before playback. The benchmark does not measure that delay.

## Recovery reference

The pre-edit source archive is `/private/tmp/sierra-before.LPe11s8R/source.tgz` on the implementation machine. Temporary storage may be cleared by macOS. The corresponding repository baseline is `9ff3117d99287a4e961ec0315c8f88653089b4dc`. To examine or recover source, extract the archive into a separate folder and compare files first. It excludes production credentials, JSON data and databases. Leave live Sierra Data intact.
