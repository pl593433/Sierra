#youtube_video.py
import json
import re
import sys
import time
import subprocess
import shutil
from pathlib import Path
from datetime import datetime
from urllib.parse import quote_plus
from core.local_data import RESEARCH_DIR

try:
    import pyautogui
    _PYAUTOGUI = True
except ImportError:
    _PYAUTOGUI = False

try:
    import numpy as np
    _NUMPY = True
except ImportError:
    _NUMPY = False

try:
    import requests
    _REQUESTS_OK = True
except ImportError:
    _REQUESTS_OK = False

try:
    from youtube_transcript_api import YouTubeTranscriptApi
    _TRANSCRIPT_OK = True
except ImportError:
    _TRANSCRIPT_OK = False

from config import get_os, is_windows, is_mac, is_linux


def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = _get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_YT_VIDEO_FILTER = "EgIQAQ%3D%3D"


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _open_url(url: str) -> bool:
    import webbrowser

    if is_mac():
        try:
            subprocess.run(["open", url], check=True, timeout=8)
            return True
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        return webbrowser.open(url)
    except OSError:
        return False


def _scrape_video_result_url(query: str, rank: int) -> str | None:
    if not _REQUESTS_OK:
        return None
    search_url = (
        f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp={_YT_VIDEO_FILTER}"
    )
    try:
        response = requests.get(search_url, headers=HEADERS, timeout=10)
        response.raise_for_status()
        match = re.search(r'ytInitialData\s*=\s*(?=\{)', response.text)
        if not match:
            return None
        data, _ = json.JSONDecoder().raw_decode(response.text[match.end():])
        sections = data.get("contents", {}).get("twoColumnSearchResultsRenderer", {}).get("primaryContents", {}).get("sectionListRenderer", {}).get("contents", [])
        found = {}
        for section in sections:
            for item in section.get("itemSectionRenderer", {}).get("contents", []):
                video_id = item.get("videoRenderer", {}).get("videoId", "")
                if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
                    found.setdefault(video_id, f"https://www.youtube.com/watch?v={video_id}")
        results = list(found.values())
        return results[rank - 1] if 1 <= rank <= len(results) else None
    except (requests.RequestException, ValueError, TypeError) as exc:
        print(f"[YouTube] Search results unavailable: {exc}")
        return None


def _scrape_first_video_url(query: str) -> str | None:
    return _scrape_video_result_url(query, 1)


def _extract_video_id(url: str) -> str | None:
    match = re.search(
        r"(?:v=|\/v\/|youtu\.be\/|\/embed\/|\/shorts\/)([A-Za-z0-9_-]{11})", url
    )
    return match.group(1) if match else None


def _is_valid_youtube_url(url: str) -> bool:
    return bool(re.search(r"(youtube\.com|youtu\.be)", url or ""))


def _ask_for_url(prompt_text: str = "YouTube video URL:") -> str | None:
    try:
        import tkinter as tk
        from tkinter import simpledialog

        root = tk._default_root
        if root is None:
            root = tk.Tk()
            root.withdraw()

        url = simpledialog.askstring("Sierra", prompt_text, parent=root)
        return url.strip() if url else None
    except Exception as e:
        print(f"[YouTube] ⚠️ URL dialog failed: {e}")
        return None


def _get_transcript(video_id: str, *, include_timestamps: bool = False) -> str | None:
    if not _TRANSCRIPT_OK:
        return None
    try:
        transcript_list = YouTubeTranscriptApi().list(video_id)
        transcript      = None

        lang_priority = ["en", "hi", "tr", "de", "fr", "es", "it", "pt", "ru", "ja", "ko", "ar", "zh"]

        try:
            transcript = transcript_list.find_manually_created_transcript(lang_priority)
        except Exception:
            pass

        if transcript is None:
            try:
                transcript = transcript_list.find_generated_transcript(lang_priority)
            except Exception:
                for t in transcript_list:
                    transcript = t
                    break

        if transcript is None:
            return None

        fetched = transcript.fetch()
        if include_timestamps:
            return "\n".join(
                f"[{int(entry.start) // 60:02d}:{int(entry.start) % 60:02d}] {entry.text}"
                for entry in fetched
            )
        return " ".join(entry.text for entry in fetched)

    except Exception as e:
        print(f"[YouTube] ⚠️ Transcript fetch failed: {e}")
        return None


def _summarize_with_gemini(transcript: str, video_url: str) -> str:
    from google.genai import types
    from core import gemini

    max_chars = 80000
    truncated = transcript[:max_chars] + ("..." if len(transcript) > max_chars else "")
    # A whole transcript can be 80k characters, hence the long deadline — but a
    # deadline there is, and the ladder in core/gemini.py picks the model.
    response = gemini.call(
        f"Summarize this timestamped YouTube transcript. Cite the minute and second for each key point. Use only timestamps shown in the captions.\n\n{truncated}",
        tier=gemini.SMART,
        timeout_ms=60_000,
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are SIERRA, an AI assistant. "
                "Summarize YouTube video transcripts clearly and concisely. "
                "Structure: 1-sentence overview, then 3-5 key points. "
                "Be direct. Address the user as 'sir'. "
                "Match the language of the transcript."
            )
        )
    )
    if response is None:
        return "I couldn't reach Gemini to summarise that transcript, sir."
    return (response.text or "").strip()


def _save_summary(content: str, video_url: str) -> str:
    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"youtube_summary_{ts}.txt"
    RESEARCH_DIR.mkdir(parents=True, exist_ok=True)
    filepath = RESEARCH_DIR / filename

    header = (
        f"SIERRA — YouTube Summary\n"
        f"{'─' * 50}\n"
        f"URL    : {video_url}\n"
        f"Date   : {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"{'─' * 50}\n\n"
    )
    filepath.write_text(header + content, encoding="utf-8")

    try:
        if is_windows():
            subprocess.Popen(["notepad.exe", str(filepath)])
        elif is_mac():
            subprocess.Popen(["open", "-t", str(filepath)])
        else:
            subprocess.Popen(["xdg-open", str(filepath)])
    except Exception as e:
        print(f"[YouTube] ⚠️ Could not open text editor: {e}")

    return str(filepath)


def _scrape_video_info(video_id: str) -> dict:
    if not _REQUESTS_OK:
        return {}
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        r    = requests.get(url, headers=HEADERS, timeout=12)
        html = r.text
        info = {}

        for key, pattern in [
            ("title",    r'"title":\{"runs":\[\{"text":"([^"]+)"'),
            ("channel",  r'"ownerChannelName":"([^"]+)"'),
            ("views",    r'"viewCount":"(\d+)"'),
            ("duration", r'"lengthSeconds":"(\d+)"'),
            ("likes",    r'"label":"([0-9,]+ likes)"'),
        ]:
            match = re.search(pattern, html)
            if match:
                raw = match.group(1)
                if key == "views":
                    info[key] = f"{int(raw):,}"
                elif key == "duration":
                    secs = int(raw)
                    info[key] = f"{secs // 60}:{secs % 60:02d}"
                else:
                    info[key] = raw

        return info
    except Exception as e:
        print(f"[YouTube] ⚠️ Info scrape failed: {e}")
        return {}


def _scrape_trending(region: str = "TR", max_results: int = 8) -> list[dict]:
    if not _REQUESTS_OK:
        return []
    url = f"https://www.youtube.com/feed/trending?gl={region.upper()}"
    try:
        r    = requests.get(url, headers=HEADERS, timeout=12)
        html = r.text

        titles   = re.findall(r'"title":\{"runs":\[\{"text":"([^"]+)"\}\]', html)
        channels = re.findall(r'"ownerText":\{"runs":\[\{"text":"([^"]+)"', html)

        results, seen = [], set()
        for i, title in enumerate(titles):
            if title in seen or len(title) < 5:
                continue
            seen.add(title)
            channel = channels[i] if i < len(channels) else "Unknown"
            results.append({"rank": len(results) + 1, "title": title, "channel": channel})
            if len(results) >= max_results:
                break

        return results
    except Exception as e:
        print(f"[YouTube] ⚠️ Trending scrape failed: {e}")
        return []

_LAST_SEARCH = ""
_LAST_VIDEO: tuple[str, str | None] | None = None


def _handle_play(parameters: dict, player) -> str:
    from actions.browser_control import (
        active_browser_url, evaluate_active_browser, foreground_browser_name,
        navigate_active_browser,
    )

    global _LAST_SEARCH, _LAST_VIDEO
    query = parameters.get("query", "").strip()
    browser = parameters.get("browser") or None
    rank = int(parameters.get("result_number") or 1)
    if not 1 <= rank <= 20:
        return "Choose a YouTube result from 1 to 20."

    video_url = None
    if not query:
        from urllib.parse import parse_qs, urlsplit

        active = urlsplit("")
        try:
            active = urlsplit(active_browser_url(browser) or "")
        except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError):
            pass
        on_youtube = active.hostname in {"www.youtube.com", "youtube.com", "m.youtube.com"}
        on_home = on_youtube and active.path in ("", "/")
        script = """
        (() => {
            if (!["www.youtube.com", "youtube.com", "m.youtube.com"].includes(location.hostname))
                return "";
            const home = location.pathname === "/";
            if (!home && location.pathname !== "/results") return "";
            const selectors = home
                ? 'ytd-rich-grid-renderer a[href^="/watch?"], ytm-rich-grid-renderer a[href^="/watch?"], main a[href^="/watch?"]'
                : 'ytd-video-renderer a#video-title[href^="/watch?"], ytd-video-renderer a#video-title-link[href^="/watch?"], ytm-video-with-context-renderer a[href^="/watch?"]';
            const videos = new Map();
            for (const link of document.querySelectorAll(selectors)) {
                if (!link.getClientRects().length || link.closest(
                    'ytd-ad-slot-renderer, ytd-promoted-sparkles-web-renderer, ytd-display-ad-renderer, ytd-reel-shelf-renderer, ytd-shorts')) continue;
                const id = new URL(link.href, location.origin).searchParams.get("v");
                if (id && /^[a-zA-Z0-9_-]{11}$/.test(id) && !videos.has(id)) {
                    videos.set(id, "https://www.youtube.com/watch?v=" + id);
                }
            }
            return [...videos.values()][RANK] || "";
        })()
        """.replace("RANK", str(rank - 1))
        access_error = False
        try:
            selected = evaluate_active_browser(script, browser)
            if isinstance(selected, str) and selected.startswith("https://www.youtube.com/watch?v="):
                video_url = selected
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            access_error = True
        if not video_url:
            if on_home:
                if access_error:
                    return ("YouTube Home is open, but I could not read its recommendations. "
                            "Enable JavaScript from Apple Events for this browser on Mac.")
                return f"I could not find a playable video at position {rank} on YouTube Home."
            if on_youtube and active.path == "/results":
                query = parse_qs(active.query).get("search_query", [""])[0]
            query = query or _LAST_SEARCH
    if query:
        _LAST_SEARCH = query
        if player:
            player.write_log(f"[YouTube] Result {rank}: {query}")
        video_url = video_url or _scrape_video_result_url(query, rank)

    if video_url:
        target_browser = browser or foreground_browser_name()
        try:
            navigated = navigate_active_browser(video_url, target_browser)
        except (OSError, RuntimeError, TimeoutError):
            navigated = False
        if not navigated and not _open_url(video_url):
            return f"Found YouTube result {rank}, but the browser did not open it."
        video_id = _extract_video_id(video_url)
        if video_id:
            _LAST_VIDEO = (video_id, target_browser if navigated else None)
        return f"Opened YouTube result {rank}" + (f" for: {query}" if query else ".")

    if query:
        opened = _open_url(f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp={_YT_VIDEO_FILTER}")
        if opened:
            return f"Could not select result {rank}. Opened the YouTube results for: {query}"
        return f"Could not select result {rank} or open the YouTube results."
    return "Open YouTube Home or its search results in the active browser tab, or tell me what to search for."


def _handle_playback(parameters: dict, _player, _speak) -> str:
    from actions.browser_control import active_browser_url, evaluate_active_browser

    action = parameters["action"].strip().lower()
    browser = parameters.get("browser") or None
    expected_video = ""
    if parameters.get("use_recent_video"):
        if not _LAST_VIDEO:
            return "No recent YouTube video is known. Tell me which video to control."
        expected_video, remembered_browser = _LAST_VIDEO
        browser = browser or remembered_browser
    seconds = int(parameters.get("seconds") or 10)
    if action == "seek_backward":
        seconds = -abs(seconds)
    elif action == "seek_forward":
        seconds = abs(seconds)
    script = """
    (() => {
        if (!["www.youtube.com", "youtube.com", "m.youtube.com"].includes(location.hostname))
            return "The active tab is not YouTube.";
        const expected = EXPECTED_VIDEO;
        if (expected && new URLSearchParams(location.search).get("v") !== expected)
            return "That tab is showing a different video. Select the earlier video before changing its playback.";
        const video = document.querySelector("video.html5-main-video") || document.querySelector("video");
        if (!video) return "Open a YouTube video first.";
        try {
            if (ACTION === "pause") {
                video.pause();
                return "YouTube video paused.";
            }
            if (ACTION === "resume") {
                video.play().catch(() => {});
                return "Play requested for the YouTube video.";
            }
            const before = video.currentTime;
            const target = Math.max(0, Math.min(video.duration || Infinity, before + SECONDS));
            video.currentTime = target;
            return "YouTube playback position: " + Math.round(target) + " seconds.";
        } catch {
            return "YouTube did not accept the playback change.";
        }
    })()
    """
    try:
        result = evaluate_active_browser(
            script.replace("ACTION", json.dumps(action)).replace("SECONDS", str(seconds))
                  .replace("EXPECTED_VIDEO", json.dumps(expected_video)),
            browser,
        )
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        if is_mac() and _PYAUTOGUI and action in ("seek_forward", "seek_backward") and 0 < abs(seconds) <= 60 and seconds % 5 == 0:
            try:
                from urllib.parse import urlsplit
                # No explicit browser here: shortcuts go only to the foreground app.
                url = urlsplit(active_browser_url() or "")
                if (url.hostname == "www.youtube.com" and url.path == "/watch"
                        and (not expected_video or _extract_video_id(url.geturl()) == expected_video)):
                    # Escape dismisses transient controls. J/L seek by 10 seconds.
                    pyautogui.press("escape")
                    tens, remainder = divmod(abs(seconds), 10)
                    if tens:
                        pyautogui.press("l" if seconds > 0 else "j", presses=tens, interval=0.16)
                    if remainder:
                        pyautogui.press("right" if seconds > 0 else "left")
                    return f"Sent YouTube's {abs(seconds)}-second seek shortcut."
            except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError):
                pass
        return ("Could not control the YouTube player. On Mac, allow browser Automation "
                f"and JavaScript from Apple Events if the browser requires it. ({exc})")
    return result or "No controllable YouTube tab found. Bring it to the front or name the browser."


def _handle_summarize(parameters: dict, player, speak) -> str:
    from actions.browser_control import active_browser_url
    if not _TRANSCRIPT_OK:
        return "youtube-transcript-api is not installed. Run: pip install youtube-transcript-api"

    url = parameters.get("url", "").strip()
    if not url:
        try:
            url = active_browser_url(parameters.get("browser")) or ""
        except (OSError, RuntimeError, subprocess.SubprocessError):
            url = ""
    if not url:
        return "Open the YouTube video or give me its link, Sir."
    if not _is_valid_youtube_url(url):
        return "That doesn't appear to be a valid YouTube URL, sir."

    video_id = _extract_video_id(url)
    if not video_id:
        return "Could not extract video ID from that URL, sir."

    if player:
        player.write_log(f"[YouTube] Summarizing: {url}")
    if speak:
        speak("Fetching the transcript now, sir. One moment.")

    transcript = _get_transcript(video_id, include_timestamps=True)
    if not transcript:
        return "I couldn't retrieve a transcript for that video, sir."

    if speak:
        speak("Transcript retrieved. Generating summary now.")

    try:
        summary = _summarize_with_gemini(transcript, url)
    except Exception as e:
        return f"Summary generation failed, sir: {e}"

    if player:
        player.show_content("VIDEO NOTES", summary)
    if parameters.get("save", False):
        saved_path = _save_summary(summary, url)
        return f"Summary complete and saved to Desktop: {saved_path}"

    return summary


def _handle_get_info(parameters: dict, player, speak) -> str:
    url = parameters.get("url", "").strip()
    if not url:
        url = _ask_for_url("Please paste the YouTube video URL:")
    if not url or not _is_valid_youtube_url(url):
        return "Please provide a valid YouTube URL, sir."

    video_id = _extract_video_id(url)
    if not video_id:
        return "Could not extract video ID, sir."

    if player:
        player.write_log(f"[YouTube] Getting info: {url}")

    info = _scrape_video_info(video_id)
    if not info:
        return "Could not retrieve video information, sir."

    lines = [
        f"{key.capitalize()}: {info[key]}"
        for key in ("title", "channel", "views", "duration", "likes")
        if key in info
    ]
    result = "\n".join(lines)

    if speak:
        speak(f"Here's the video info, sir. {result.replace(chr(10), '. ')}")

    return result


def _handle_trending(parameters: dict, player, speak) -> str:
    region = parameters.get("region", "TR").upper()

    if player:
        player.write_log(f"[YouTube] Trending: {region}")

    trending = _scrape_trending(region=region, max_results=8)
    if not trending:
        return f"Could not fetch trending videos for region {region}, sir."

    lines  = [f"Top trending videos in {region}:"]
    lines += [f"{v['rank']}. {v['title']} — {v['channel']}" for v in trending]
    result = "\n".join(lines)

    if speak:
        top3   = trending[:3]
        spoken = "Here are the top trending videos, sir. " + ". ".join(
            f"Number {v['rank']}: {v['title']} by {v['channel']}" for v in top3
        )
        speak(spoken)

    return result

def _handle_captions(parameters: dict, _player, _speak) -> str:
    from actions.browser_control import evaluate_active_browser

    enabled = json.dumps(parameters.get("enabled", True) is not False)
    script = """
    (() => {
        if (!["www.youtube.com", "youtube.com", "m.youtube.com"].includes(location.hostname))
            return "The active tab is not YouTube.";
        const control = document.querySelector(".ytp-subtitles-button");
        if (!control || control.disabled || !control.getClientRects().length)
            return "Captions are not available on this video.";
        const requested = ENABLED;
        if ((control.getAttribute("aria-pressed") === "true") !== requested) control.click();
        return (control.getAttribute("aria-pressed") === "true") === requested
            ? "YouTube captions " + (requested ? "on." : "off.")
            : "Caption change requested; the player state could not be verified yet.";
    })()
    """.replace("ENABLED", enabled)
    return evaluate_active_browser(script, parameters.get("browser")) or "No controllable YouTube tab found."


_ACTION_MAP = {
    "play":      _handle_play,
    "play_result": _handle_play,
    "pause": _handle_playback,
    "captions": _handle_captions,
    "resume": _handle_playback,
    "seek_forward": _handle_playback,
    "seek_backward": _handle_playback,
    "summarize": _handle_summarize,
    "get_info":  _handle_get_info,
    "trending":  _handle_trending,
}


def youtube_video(
    parameters:     dict,
    response=None,
    player=None,
    session_memory=None,
    speak=None,
) -> str:
    params = parameters or {}
    action = params.get("action", "play").lower().strip()

    if player:
        player.write_log(f"[YouTube] Action: {action}")
    print(f"[YouTube] ▶️  Action: {action}  Params: {params}")

    handler = _ACTION_MAP.get(action)
    if handler is None:
        return (
            f"Unknown YouTube action: '{action}'. "
            "Available: play, play_result, pause, resume, seek_forward, seek_backward, summarize, get_info, trending."
        )

    try:
        if action in ("play", "play_result"):
            return handler(params, player) or "Done."
        return handler(params, player, speak) or "Done."
    except Exception as e:
        print(f"[YouTube] ❌ Error in {action}: {e}")
        return f"YouTube {action} failed, sir: {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "youtube_video",
    "description": "Controls YouTube. Use for playing a video by number on YouTube Home or search results, pausing, resuming, seeking through the active YouTube video, summarizing, or getting video info.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "play | play_result | pause | resume | seek_forward | seek_backward | captions | summarize | get_info | trending"
            },
            "result_number": {
                "type": "INTEGER",
                "description": "One-based video number on YouTube Home or search results. Use 1 if the user asks for any video. Omit query to use the current page."
            },
            "use_recent_video": {
                "type": "BOOLEAN",
                "description": "For follow-ups referring to the last video Sierra opened. Verify the same video is still in that browser before changing playback."
            },
            "enabled": {"type": "BOOLEAN", "description": "Turn captions on when true, off when false."},
            "seconds": {
                "type": "INTEGER",
                "description": "Seconds to skip for seek_forward or seek_backward (default: 10)."
            },
            "browser": {
                "type": "STRING",
                "description": "Browser name when the user specifies one, e.g. chrome or safari."
            },
            "query": {
                "type": "STRING",
                "description": "Search query for play action"
            },
            "save": {
                "type": "BOOLEAN",
                "description": "Save summary to Notepad (summarize only)"
            },
            "region": {
                "type": "STRING",
                "description": "Country code for trending e.g. TR, US"
            },
            "url": {
                "type": "STRING",
                "description": "Video URL for get_info action"
            }
        },
        "required": []
    },
    "handler": youtube_video,
}
