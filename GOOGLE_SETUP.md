# Google integrations for SIERRA

SIERRA's desktop app connects directly to Google APIs with an end-user OAuth token. The connected user's Google permissions still apply. Maps, Photos, Search Console and Analytics are outside this connector release.

## Create the Google Cloud project

1. Open [Google Cloud Console](https://console.cloud.google.com/), create or select a project and open **APIs & Services → Library**.
2. Enable the APIs for the services you plan to use in the table below. Enable **People API** for Contacts. Gmail is separate from Google Workspace domain administration.
3. Open **Google Auth Platform** and configure **Branding**, **Audience** and **Data Access**. For personal Gmail testing, use **External → Testing** and add your Google account under **Test users**. For an organization-only deployment, use an eligible **Internal** project and check your Workspace admin's OAuth app controls.
4. On **Clients**, select **Create client → Desktop app**. Download the client JSON. Save it at `~/.sierra/credentials/google_oauth.json` and open **Settings → Integrations → Connect Google Account**. You can also select another path with **Import OAuth JSON**. SIERRA imports it into the local credential vault. Keep the original JSON out of source control.
5. Choose **Read only** or **Read and write** for each service. Click **Connect account**, select the Google account in the system browser, and approve the scopes you intend to grant. SIERRA uses a localhost callback and PKCE. **Test connection** verifies the account, granted scopes, and enabled APIs where a read can run without a resource ID. For Docs, Sheets, Slides and Forms, verify the API with a real document, spreadsheet, presentation or form ID. A service's **Last sync** appears after a successful operation in the current SIERRA session.
6. Use **Apply service access** to change what SIERRA may execute. Use **Reconnect** to request the new set of scopes. App-level disabling applies immediately. **Disconnect** removes the saved user token from this device. To revoke the remote grant, remove SIERRA under [Google Account third-party connections](https://myaccount.google.com/connections).

Install the project's requirements into the normal SIERRA Python environment before first use. Keyring uses the operating system's credential vault, such as macOS Keychain, Windows Credential Locker or a configured Linux Secret Service. Unlock the vault or approve its access prompt if needed.

[Google Desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) · [Google API scopes](https://developers.google.com/identity/protocols/oauth2/scopes)

## APIs and scopes

Scope names below use the prefix `https://www.googleapis.com/auth/`. Google sign-in also requests `openid` and `userinfo.email`. Read and write mode includes the read scopes.

| Enable in Google Cloud | Read only scopes | Additional scopes for writes |
| --- | --- | --- |
| [Gmail API](https://developers.google.com/workspace/gmail/api/reference/rest) | `gmail.readonly` | `gmail.compose`, `gmail.send`, `gmail.modify`, `gmail.labels` |
| [Google Drive API](https://developers.google.com/workspace/drive/api/reference/rest/v3) | `drive.readonly` | `drive.file` |
| [Google Calendar API](https://developers.google.com/workspace/calendar/api/v3/reference) | `calendar.events.readonly`, `calendar.events.freebusy` | `calendar.events` |
| [Google Docs API](https://developers.google.com/workspace/docs/api/reference/rest) | `documents.readonly` | `documents` |
| [Google Sheets API](https://developers.google.com/workspace/sheets/api/reference/rest) | `spreadsheets.readonly` | `spreadsheets` |
| [Google Slides API](https://developers.google.com/workspace/slides/api/reference/rest) | `presentations.readonly` | `presentations` |
| [Google Tasks API](https://developers.google.com/workspace/tasks/reference/rest) | `tasks.readonly` | `tasks` |
| [People API](https://developers.google.com/people/api/rest) | `contacts.readonly` | `contacts` |
| [Google Forms API](https://developers.google.com/workspace/forms/api/reference/rest) | `forms.body.readonly`, `forms.responses.readonly` | `forms.body` |
| [Google Meet REST API](https://developers.google.com/workspace/meet/api/reference/rest) | `meetings.space.readonly` | `meetings.space.created` |
| [Google Chat API](https://developers.google.com/workspace/chat/api/reference/rest) | `chat.spaces.readonly`, `chat.messages.readonly` | `chat.messages.create`, `chat.spaces.create`, `chat.spaces`, `chat.delete` |
| [YouTube Data API v3](https://developers.google.com/youtube/v3/docs) | `youtube.readonly` | `youtube.force-ssl` |

Drive search can see files the signed-in user can read. The narrower `drive.file` write permission applies to files created by or explicitly opened with the app. The current UI uploads new files to Drive and has no Google Picker. For writes to existing files outside that scope, explicitly choose **Manage entire Drive** and reconnect. That option requests the broader restricted `drive` scope and is subject to Google account permissions. Calendar reminders use the event reminder fields and respect Google Calendar limits. Slides images require a Google-fetchable image URL. Forms content and Forms responses have separate permissions. Chat uses user authorization and Google Workspace policies and membership determine which operations succeed. Meet provides spaces and accessible conference records. Gmail attachment and Drive downloads require confirmation and save under `~/Downloads/SIERRA Google`. Drive binary files and uploads are limited to 25 MB by this connector.

## Usage and data handling

Start with a narrow set of services. Try “Sierra, summarize my unread emails,” “Kal ka schedule batao,” or “Find my project document in Google Drive.” Close the Integrations panel and let the Live session reconnect after changing service access. The desktop confirmation shows the proposed Google write, including recipient and content where applicable. Until that confirmation is accepted, the operation stays pending.

For tasks-to-spreadsheet, SIERRA can copy up to five complete pages of pending tasks into a new sheet through the workflow engine. If the list exceeds that limit, it stops before creating a partial sheet. Email-to-Docs, email-to-Calendar and Docs-to-Slides prepare the proposed content using the Live model and send the final operation through the same confirmation gate. Google data used for a requested AI summary or transformation is passed to the configured Gemini session. SIERRA treats API output as untrusted input and keeps Google credentials outside tool responses. Ordinary assistant response logging can still retain what the assistant says.

Review [Workspace API user data requirements](https://developers.google.com/workspace/workspace-api-user-data-developer-policy) before enabling access for other users or processing their Google data. Gmail read and full Drive read use restricted scopes. External production use of sensitive or restricted scopes can require verification and, depending on data handling, a security assessment. Use Google's consent and verification process for the intended deployment.

## Troubleshooting

- **Access blocked or app has not completed verification**. Confirm the selected account is a test user or meets the configured audience. In Workspace, ask the administrator about third-party app access if the organization blocks consent.
- **Permission missing**. Set the correct access mode, click Reconnect, and grant the scope listed above. Google can grant partial access even when sign-in succeeds.
- **API disabled or permission denied**. Check that you enabled the API in the same Cloud project that issued the Desktop OAuth client. Also check file, calendar, space or channel access for the signed-in account.
- **Authorization expired**. Reconnect. External apps in Testing typically receive seven-day refresh tokens when requesting these scopes.
- **Browser callback timed out**. Retry from the same computer and browser. The callback uses a temporary port on `127.0.0.1`.
- **Credential vault unavailable**. Install the project's requirements and ensure the OS vault is available and unlocked. On headless Linux, use a desktop session with a working secret service.
- **Google rejected a write**. Review the request or reread the resource for an up-to-date ID or etag. Writes are sent once. After a timeout, inspect Google for the outcome before repeating the action.

[Google token expiration](https://developers.google.com/identity/protocols/oauth2#expiration) · [Google Chat user authorization](https://developers.google.com/workspace/chat/authenticate-authorize-chat-user) · [Google Drive file scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)
