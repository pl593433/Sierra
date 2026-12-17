# Background execution

WhatsApp uses an independent serialized lane in Sierra's background task manager. Other lanes can continue concurrently. The manager supports queue priority, delayed eligibility, dependencies, progress, cooperative timeouts and cancellation. Queued tasks can be paused and resumed. Running work stops at the next safe checkpoint, except during an irreversible operation already being committed. The desktop runtime journals task state and delivery receipts locally. Eligible public research can restart before the final save. Private messaging jobs and unverified external actions require review after interruption. See [continuity and delivery](docs/CONTINUITY_AND_DELIVERY.md).

Background mode reads existing Accessibility controls without app activation, global input or clipboard changes. Hybrid first attempts passive access and switches to the foreground automatically when necessary. Foreground mode uses the visible app directly. Sends require one approval for the exact text and recipient. The operation stops if WhatsApp loses focus. Sierra restores the previous app when appropriate.

The shared confirmation HUD binds answers to individual requests and supports queued or postponed WhatsApp approvals. Postponement does not authorize an action. If an approved local draft changes before sending, Sierra stops. Activity summaries omit private message content and contact names.

Background control availability depends on WhatsApp and whether its window is visible to Accessibility. Hands-on verification across every foreground application, fullscreen workspace and Space remains outstanding. Sierra uses no WhatsApp credentials, private databases, unofficial protocols or browser fallback.

## Runtime evidence

On WhatsApp for Mac 26.45.75 with Accessibility granted, a hidden native launch preserved the active VS Code window, cursor coordinates and clipboard generation. Registered chat-list and unread-count jobs also completed with VS Code still focused and the clipboard unchanged. The pointer coordinates changed during that second observation, so stationary-pointer behavior was not established by that run. The passive execution paths have automated guards against posting input.

The launch initially exposed no enumerated AX windows. A later app snapshot exposed a linked view through the focused-window fallback. The runtime verification did not send messages, place calls, record audio, or perform destructive operations. Terminal, other editors, browser and trading-workspace foreground permutations were not tested.

## File changes

Created: tests/test_whatsapp_background.py and the three documents WHATSAPP_SETUP.md, WHATSAPP_CAPABILITIES.md, and BACKGROUND_EXECUTION.md.

Modified: actions/whatsapp_personal.py, actions/send_message.py, actions/open_app.py, actions/mac_app_control.py, core/whatsapp_desktop.py, core/background_tasks.py, core/confirm.py, core/prompt.txt, main.py, and ui.py.
