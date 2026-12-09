# Sierra

## macOS quick start

From the project folder, use Python 3.12 to create a local environment and run setup.

```sh
python3.12 -m venv .venv
.venv/bin/python setup.py
./Start_Sierra.command
```

Open **Open SIERRA** from the macOS menu bar to see the controls. If macOS prompts for access, allow Microphone for voice, Accessibility for keyboard and mouse actions, and Screen & System Audio Recording for screen capture. You can manage these permissions in System Settings → Privacy & Security.

## Windows quick start

The project dependencies are installed in the local `venv` folder. To start Sierra from PowerShell:

```powershell
.\venv\Scripts\python.exe main.py
```

To reinstall the declared dependencies later:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m playwright install chromium firefox
```

Sierra needs a Gemini API key in `config/api_keys.json`. Keep that file private and do not share it. Screen analysis uses the installed `mss` package. Browser automation uses the installed Playwright browsers.

The optional `pandas`, `pydub`, and `mediapipe` packages are not part of the base install. When wake-word mode is enabled, the app downloads the local `sherpa-onnx` keyword spotter and its model on first launch; audio conversion with `pydub` also needs FFmpeg. Wake-word listening can be turned off in Sierra settings.

## Telegram

1. In Telegram, open [@BotFather](https://t.me/BotFather) and use `/newbot` to create a dedicated Sierra bot.
2. On macOS, open `Connect_Telegram.command` and paste the token at the hidden prompt. You can also run `python -m core.telegram` from the project's activated virtual environment.
3. Open the bot link shown in Terminal, tap **Start**, and send the pairing code. Sierra saves the token and pairing in the system credential vault.
4. In Sierra, say **“Telegram pe mujhe test message bhejo”**. Review the message in the HUD and click **Confirm** to send it.

The bot sends text to one paired private chat. Running setup again replaces the pairing.

For your personal Telegram account, follow [Telegram Personal setup](TELEGRAM_PERSONAL_SETUP.md).

## Research notes

Say **“Wake up, research this topic and make a note”**. Sierra opens Google
and up to four source tabs in the browser, analyzes one public YouTube video
when available, and saves the note under `research_notes/`. Research and file
analysis run in the background. Ask “Kitna hua?”, “Kaun sa kaam chal raha hai?”
or “Task 2 cancel karo”. Sierra posts completion in the Activity Log and
opens the result panel. Cancelling a running task stops it at the next stage;
a network request already in progress may take time to return.

To add an OpenAI model's review to the note, set `OPENAI_API_KEY` in the
environment that launches Sierra. The review sends the research topic, note
excerpt, and public source links to the OpenAI API.

## Background assistant

After setup, Sierra registers itself to start with your Windows user account. It listens locally for **Wake up** or **Turn on**; the floating icon and Gemini session stay off while it sleeps. After the wake phrase, audio is buffered locally while Gemini connects so the same spoken request can be handled. Sierra returns to local wake-word listening after 5 minutes without user speech. The first run sets up the local wake-word package and model; an internet connection is needed for that one-time download.

Use the tray menu to open controls, wake or sleep Sierra manually, or exit. The dashboard and audio device meters pause while the main window is hidden.

On Windows, Sierra registers a hidden `pythonw.exe` launch under the current
user's Windows startup items. This registration is repaired whenever Sierra
opens, so closing VS Code or the project folder does not stop the background
assistant. Restart Windows once after enabling it to confirm the startup path;
the tray icon is the visible control while Sierra is asleep.

Windows keeps the lock screen under its own sign-in security. Sierra can lock the laptop, but it cannot collect or replay your Windows password to unlock it; unlock with Windows Hello or the normal Windows sign-in screen.

Sierra's default voice is Kore. The desktop interface uses white text on black, with static status labels.

## Screen watch and voice privacy

Screen watch is on by default. While SIERRA is awake, it sends one compressed
desktop screenshot to the Gemini Live session about every five seconds. Frames
are held only long enough to send and are not saved by SIERRA. Say **"Sierra, stop
watching my screen"** to disable it, or **"Sierra, watch my screen"** to enable it
again. It pauses while SIERRA is asleep and while Windows is showing its secure
sign-in/UAC desktop. The five-second interval is a low-rate view, not a video
recording.

While asleep, microphone audio is processed locally for **Wake up** or **Turn on** and is not sent to Gemini. The wake phrase detects words; it does
not identify Vedant's voice, so another person who says the phrase can wake SIERRA.
Once awake, microphone audio is sent to Gemini until SIERRA sleeps or the mic is
muted. SIERRA sleeps after 5 minutes without user speech. Push-to-talk is also
available in settings for a shorter mic-open window.

### FYERS 1-minute alerts on macOS

Sierra creates `~/Desktop/Sierra Data/Trading/Alerts/Strategy/strategy.json` at launch. Set
`underlying` to the FYERS symbol whose chart Sierra should evaluate,
`option_symbol` to the exact CE/PE contract, and `expiry_epoch` to the matching
value from FYERS Option Chain `expiryData`. The default session is 09:15–15:30
India time on weekdays. Adjust these times for the instrument you monitor.
Set `enabled` to true after adding your rules.

Each rule has a `field`, `op` (one of `>`, `>=`, `<`, `<=`, `==`),
and `value` (a number or another field from the same group). Chart fields
are `open`, `high`, `low`, `close` and `volume`. Prefix a chart field with
`prev_` for the previous minute. Option fields are `oi`, `oi_change`
(since a recent snapshot of the same contract), `oi_day_change`, `delta`,
`gamma`, `theta`, `vega`, `iv`, `spread` (ask minus bid), and
`spread_pct` (percentage of the bid-ask midpoint). For example,
`{"field":"close","op":">","value":"prev_high"}` describes a candle closing
above the previous high. Add your own option filters and thresholds.

To authorize the app, close any running Sierra session, then launch
`./Connect_FYERS.command` from the project directory. Enter your Non-Trading
App ID and secret in Terminal, complete FYERS login in the browser, and paste
the final redirect URL into the hidden Terminal prompt. Sierra verifies a
read-only Nifty 50 quote and starts with the token for that session.

If you already have an access token, launch Sierra with your FYERS
app ID and authorized access token in its environment. These zsh prompts
keep the token out of terminal history and mask entry.

```zsh
read 'SIERRA_FYERS_APP_ID?FYERS app ID: '
read -s 'SIERRA_FYERS_ACCESS_TOKEN?FYERS access token: '
printf '\n'
export SIERRA_FYERS_APP_ID SIERRA_FYERS_ACCESS_TOKEN
./Start_Sierra.command
```

Sierra reads FYERS market data and checks only completed 1-minute candles.
An option snapshot's time is when Sierra retrieved it. Charts and option
filters are evaluated locally, saved to `Trading/Alerts/Strategy/alerts.sqlite3`, and shown
in the side panel on status changes. Ask "Latest FYERS alert batao" to read
the saved result. The sample config starts disabled. Order placement is
outside this integration.
