# X Personal setup

Sierra uses Safari by default for manual access to X. An isolated Chrome profile is optional. There are no X API keys, developer accounts, subscriptions, or API charges.

1. On macOS, open Connect_X_Personal.command or open **Integrations → X Personal → Open X** to open a background Safari tab. Choose **Bring X forward** and approve if you want Sierra to activate the browser.
2. If you are already signed in to X in Safari, use that session. If Safari asks you to sign in, complete login and any security check yourself. You can choose isolated Chrome from the integration panel if you want a separate session.
3. Reopen **Open X** from Sierra to use the selected browser. **Check local profile** verifies the folder, not the signed-in username or session. Check the username in X. **Open manual sign-out** takes you to X's sign-out page, where you complete the action yourself.
4. For offline reading, use X's official **Download an archive of your data** flow. Give Sierra the original ZIP. For DMs, list conversation IDs locally before requesting one exact ID.

The optional Chrome profile is under your Mac user’s Application Support directory with owner-only permissions. Chrome handles the session. Sierra does not inspect cookies, credentials, tokens, or the authenticated webpage DOM. No live login was performed during testing.

[Official archive instructions](https://help.x.com/en/managing-your-account/how-to-download-your-x-archive)
