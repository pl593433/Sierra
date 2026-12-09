# X Personal capabilities

| Class | Capabilities |
| --- | --- |
| BACKGROUND_SUPPORTED | Safari background tab handoff, local profile status, in-memory multiline drafts, archive account/posts/follower/following/DM excerpts, market source research, local watchlists, and task status/cancellation at safe checkpoints. |
| FOREGROUND_REQUIRED | Approved manual navigation to X login, home, search, profiles, specific posts, DMs, lists, bookmarks, settings, composer, export request and sign-out. The user completes account actions. |
| UNSUPPORTED | Live timeline or DM extraction, automatic login checks, automated posting or engagement, scheduled sends, media handling through the account, calls and voice recording, automated relationship or profile changes, and continuous X monitoring. |

X rules prohibit non-API website scripting. The no-API configuration therefore offers manual handoffs instead of account automation. The legacy X News entry point now performs a manual handoff. Unrelated browser automation still uses its existing tools. The explicit X foreground approval is separate from any action the user manually completes in X.

Archive support is for recognized sections of the official ZIP, bounded to 24 MiB of matching data per operation and without extraction or JavaScript execution. Chat text stays on the local HUD. An archive is a snapshot; group messages, media and alternate formats may be absent. Draft count is Unicode code points, not X's weighted character calculation.

[Automation rules](https://help.x.com/en/rules-and-policies/x-automation) · [X Terms](https://x.com/en/tos)
