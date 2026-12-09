import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image

from actions import browser_control, computer_control
from core.financial_targets import MacInputTarget


class MacHotkeyAndLineTests(unittest.TestCase):
    def test_mac_hotkey_sets_quartz_modifier_flags_and_cmd_alias(self):
        posted = []

        class _Quartz:
            kCGEventFlagMaskCommand = 1 << 20
            kCGEventFlagMaskControl = 1 << 18
            kCGEventFlagMaskAlternate = 1 << 19
            kCGEventFlagMaskShift = 1 << 17
            kCGHIDEventTap = 0

            @staticmethod
            def CGEventCreateKeyboardEvent(_src, keycode, down):
                return {"keycode": keycode, "down": down, "flags": 0}

            @staticmethod
            def CGEventSetFlags(ev, flags):
                ev["flags"] = flags

            @staticmethod
            def CGEventPost(_tap, ev):
                posted.append(dict(ev))

        with patch.dict("sys.modules", {"Quartz": _Quartz}), patch.object(
            computer_control.time, "sleep"
        ):
            computer_control._mac_hotkey("cmd", "v")

        v_events = [e for e in posted if e["keycode"] == 9]
        self.assertEqual(len(v_events), 2)
        self.assertTrue(all(e["flags"] == _Quartz.kCGEventFlagMaskCommand for e in v_events))

    def test_screen_find_supports_anchors_and_fenced_boxes(self):
        img = Image.new("RGB", (1000, 1000))
        bounds = (0, 0, 1000, 1000)

        with patch.object(computer_control, "_get_api_key", return_value="k"), patch.object(
            computer_control, "_capture_pointer_screen", return_value=(img, bounds)
        ), patch("core.gemini.call", return_value=SimpleNamespace(text="```\n[100, 200, 140, 400]\n```")):
            center = computer_control._screen_find("line 5", anchor="center")
            start = computer_control._screen_find("line 5", anchor="start")
            end = computer_control._screen_find("line 5", anchor="end")

        self.assertEqual(center, (300, 120))
        self.assertEqual(start, (200, 120))
        self.assertEqual(end, (402, 120))

    def test_screen_find_accepts_zero_width_cursor_spot(self):
        img = Image.new("RGB", (1000, 1000))
        bounds = (0, 0, 1000, 1000)

        with patch.object(computer_control, "_get_api_key", return_value="k"), patch.object(
            computer_control, "_capture_pointer_screen", return_value=(img, bounds)
        ), patch("core.gemini.call", return_value=SimpleNamespace(text="250, 500, 250, 500")):
            spot = computer_control._screen_find("after semicolon")

        self.assertEqual(spot, (500, 250))

    def test_go_to_line_vscode_and_unsupported_app(self):
        vscode = MacInputTarget(1, "com.microsoft.VSCode", 10)
        textedit = MacInputTarget(2, "com.apple.TextEdit", 11)
        calls = []

        with patch.object(computer_control, "_require_pyautogui"), patch.object(
            computer_control, "_get_os", return_value="mac"
        ), patch.object(
            computer_control, "_mac_typing_target", return_value=vscode
        ), patch.object(
            computer_control, "_mac_hotkey", side_effect=lambda *a: calls.append(a)
        ), patch.object(computer_control.time, "sleep"):
            msg = computer_control._go_to_line(12, 4)

        self.assertIn("12:4", msg)
        self.assertEqual(calls[0], ("ctrl", "g"))
        self.assertEqual(calls[-1], ("return",))
        self.assertIn(("1",), calls)
        self.assertIn(("2",), calls)
        self.assertIn(("shift", ";"), calls)
        self.assertIn(("4",), calls)

        with patch.object(computer_control, "_require_pyautogui"), patch.object(
            computer_control, "_get_os", return_value="mac"
        ), patch.object(
            computer_control, "_mac_typing_target", return_value=textedit
        ):
            with self.assertRaisesRegex(RuntimeError, "VS Code and Xcode"):
                computer_control._go_to_line(5)

    def test_replace_line_never_selects_all_and_replaces_only_line(self):
        vscode = MacInputTarget(1, "com.microsoft.VSCode", 10)
        hotkeys = []
        pasted = []

        with patch.object(computer_control, "_require_pyautogui"), patch.object(
            computer_control, "_get_os", return_value="mac"
        ), patch.object(
            computer_control, "_mac_typing_target", return_value=vscode
        ), patch.object(
            computer_control, "_mac_hotkey", side_effect=lambda *a: hotkeys.append(a)
        ), patch.object(
            computer_control, "_paste_clipboard_text", side_effect=lambda t: pasted.append(t)
        ), patch.object(computer_control.time, "sleep"):
            res = computer_control._replace_line('printf("hi");', line=7)

        self.assertIn("Replaced line 7", res)
        self.assertNotIn(("command", "a"), hotkeys)
        self.assertIn(("command", "right"), hotkeys)
        self.assertIn(("command", "left"), hotkeys)
        self.assertIn(("command", "shift", "right"), hotkeys)
        self.assertEqual(pasted, ['printf("hi");'])


class BrowserCompilerTypingTests(unittest.TestCase):
    def test_browser_type_without_selector_does_not_clear_and_uses_insert_text(self):
        fake_keyboard = SimpleNamespace(
            insert_text=AsyncMock(),
            press=AsyncMock(),
        )
        fake_el = SimpleNamespace(
            clear=AsyncMock(),
            type=AsyncMock(),
            focus=AsyncMock(),
        )
        fake_page = SimpleNamespace(
            url="https://example.org/compiler",
            is_closed=Mock(return_value=False),
            title=AsyncMock(return_value="Online Compiler"),
            locator=Mock(return_value=SimpleNamespace(first=fake_el)),
            keyboard=fake_keyboard,
            evaluate=AsyncMock(return_value="monaco:5:12"),
        )
        sess = browser_control._BrowserSession("chrome")
        sess._page = fake_page
        sess._get_page = AsyncMock(return_value=fake_page)
        sess.run = lambda coro, timeout=60: asyncio.run(coro)

        with patch.object(browser_control._registry, "get", return_value=sess), patch.object(
            browser_control._registry, "pop_native_url", return_value=""
        ):
            res = browser_control.browser_control({
                "action": "type",
                "text": 'printf("ok");',
            })

        self.assertEqual(res, "Text typed.")
        fake_el.clear.assert_not_awaited()
        fake_el.type.assert_not_awaited()
        fake_keyboard.insert_text.assert_awaited_once_with('printf("ok");')

    def test_browser_replace_line_focuses_line_and_inserts_text(self):
        fake_keyboard = SimpleNamespace(
            insert_text=AsyncMock(),
            press=AsyncMock(),
        )
        fake_page = SimpleNamespace(
            url="https://example.org/compiler",
            is_closed=Mock(return_value=False),
            title=AsyncMock(return_value="Online Compiler"),
            keyboard=fake_keyboard,
            evaluate=AsyncMock(return_value="monaco:8:15"),
        )
        sess = browser_control._BrowserSession("chrome")
        sess._page = fake_page
        sess._get_page = AsyncMock(return_value=fake_page)
        sess.run = lambda coro, timeout=60: asyncio.run(coro)

        with patch.object(browser_control._registry, "get", return_value=sess), patch.object(
            browser_control._registry, "pop_native_url", return_value=""
        ):
            res = browser_control.browser_control({
                "action": "replace_line",
                "line": 8,
                "text": "return 0;",
            })

        self.assertIn("Replaced line 8", res)
        fake_page.evaluate.assert_awaited_once()
        fake_keyboard.insert_text.assert_awaited_once_with("return 0;")
