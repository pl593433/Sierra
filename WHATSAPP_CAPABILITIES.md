# WhatsApp Personal capabilities

| Classification | Operations |
| --- | --- |
| BACKGROUND_SUPPORTED | Background launch with focus verification, app/version/Accessibility status, local draft creation/editing/preview/discard, task and approval status. If WhatsApp exposes its AX window, list/search visible chats, show visible unread counts, read/filter messages from the already selected exact chat and monitor increases in the visible unread count. |
| FOREGROUND_REQUIRED | Open WhatsApp for use or QR setup, select an exact chat, read a different chat, and submit single-line text, links or emoji. In Hybrid mode, reads switch to the foreground directly if necessary. Sending requires message approval. |
| UNSUPPORTED | Independent contacts or phone lookup, profile management, message editing, forwarding, reply targeting, reactions, deletion, scheduling, multiline messages, chat administration, file/media operations, voice notes, calls and controls, group administration, statuses, call/network event monitoring, isolated Web fallback, and external AI summarization or translation of private content. |

Opening another chat may mark messages read. Sierra cannot infer disconnection from the absence of an Accessibility window. Local monitoring samples visible counts every 25 seconds, starts disabled, and omits contact names and message content. An outgoing bubble verifies submission, not delivery or read status. If submission cannot be verified, inspect WhatsApp before retrying.
