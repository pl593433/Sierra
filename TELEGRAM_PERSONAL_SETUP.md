# Telegram Personal in Sierra

Sierra uses Telegram’s MTProto API through Telethon. Telegram Personal signs in as your user account. The paired bot has its own credentials and launcher.

## Connect your account

1. Sign in at [my.telegram.org](https://my.telegram.org) with your own phone number. Open **API development tools** and create an application to get its `api_id` and `api_hash`.
2. Open `Connect_Telegram_Personal.command` in the Sierra folder. If it reports that Telethon is missing, run `.venv/bin/python -m pip install 'Telethon>=1.45,<2'` from that folder and try again.
3. Enter the API ID, API hash, and phone number with country code in Terminal. Read the login code from Telegram and enter it in Terminal. If Telegram asks for your two-step verification password, enter it there too. Keep the API hash, code and password out of the Sierra conversation.
4. Open or restart Sierra. Start with **“Show my Telegram Personal chats”** or **“Send ‘Sierra connected’ to Saved Messages on Telegram Personal.”** Review the account destination and text in the HUD and click **Confirm** to send.

Sierra stores the reusable sign-in session in macOS Keychain, under `Sierra-Telegram-Personal`. If asked, allow Sierra’s Python process to access that item. To revoke access, terminate the **Sierra** session from **Telegram → Settings → Devices**, then remove the corresponding Keychain item. Quit Sierra before changing accounts or removing its local credentials.

## Use Telegram Personal

- Search your saved contacts and existing chats by name or username. List private chats, groups or channels. The HUD shows the exact chat reference and unread count for chats.
- Ask to show or search history in a private conversation or group. Use a message ID shown in the HUD to request older messages, reply, forward, edit, delete, or download an attachment. Add the destination chat when forwarding.
- Ask to send a file by its full local path. Specify photo or video to send it as media. Sierra writes downloads to a separate Sierra Telegram folder under Downloads.
- Ask Sierra to start monitoring incoming Telegram Personal messages and approve on the HUD. Alerts are local and omit sender and message content. Ask for monitoring status or stop it at any time. Start monitoring again after restarting Sierra.
- Ask **“Show history of [channel name] on Telegram Personal”** and confirm in the HUD to open the broadcast channel in the official app, where Telegram’s sponsored messages are supported. Sierra also hands protected history off to Telegram. Telegram’s permissions, privacy controls, and rate limits apply to personal operations.

Contact listings, chat names, message bodies and download paths are displayed locally when returned by Telegram. Sierra’s model receives a generic tool result. Uploads, downloads, message changes and monitoring start require HUD approval.

[Telegram login and API setup](https://core.telegram.org/api/obtaining_api_id) · [Telegram API terms](https://core.telegram.org/api/terms)
