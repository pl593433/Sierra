from __future__ import annotations

import json
import math
import os
import platform
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

if platform.system() == "Windows":
    _WIN_HIDE: dict = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE: dict = {}

from PyQt6.QtCore import (
    QMimeData, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, pyqtSignal,
)
from PyQt6.QtGui import (
    QAction, QColor, QDragEnterEvent, QDropEvent, QFont, QIcon,
    QFontDatabase, QImage, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap, QShortcut, QTextCursor,
)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QMainWindow, QMenu, QPushButton, QScrollArea, QSizePolicy, QSlider, QSplitter,
    QStackedWidget, QTextEdit, QVBoxLayout, QWidget, QWidgetAction, QProgressBar, QSystemTrayIcon, QMessageBox,
)

def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR   = _base_dir()
CONFIG_DIR = BASE_DIR / "config"
API_FILE   = CONFIG_DIR / "api_keys.json"
PARTICLE_PORTRAIT = CONFIG_DIR / "sierra-particles.png"
SIERRA_ICON = CONFIG_DIR / "sierra.ico"
SIERRA_LOGO = BASE_DIR / "Sierra Logo.jpg"


def _sierra_icon() -> QIcon:
    path = SIERRA_ICON if SIERRA_ICON.is_file() else CONFIG_DIR / "sierra-reactor.ico"
    return QIcon(str(path))


def _read_full_config() -> dict:
    """Read api_keys.json config dict. Returns {} on any error."""
    try:
        return json.loads(API_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


# Single source of truth for the release name — the window title, the header
# profile and the readme must never disagree again.
APP_VERSION  = "Vedant"

_DEFAULT_W, _DEFAULT_H = 1280, 800
_MIN_W,     _MIN_H     = 820, 580
_LEFT_W  = 218
_RIGHT_W = 390

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"


class C:
    BG        = "#000000"
    PANEL     = "#000000"
    PANEL2    = "#000000"
    BORDER    = "#000000"
    BORDER_B  = "#000000"
    BORDER_A  = "#000000"
    PRI       = "#ffffff"
    PRI_DIM   = "#ffffff"
    PRI_GHO   = "#000000"
    ACC       = "#ffffff"
    ACC2      = "#ffffff"
    GREEN     = "#ffffff"
    GREEN_D   = "#ffffff"
    RED       = "#ffffff"
    MUTED_C   = "#ffffff"
    TEXT      = "#ffffff"
    TEXT_DIM  = "#ffffff"
    TEXT_MED  = "#ffffff"
    WHITE     = "#ffffff"
    DARK      = "#000000"
    BAR_BG    = "#000000"


_PANEL_GRAY = "#242424"
_FIELD_GRAY = "#2c2c2c"
_POPUP_GRAY = "#2a2a2a"
_BUTTON_GRAY = "#343434"
_BUTTON_HOVER_GRAY = "#424242"


_STYLE_DECLARATION = re.compile(
    r"(?P<property>[\w-]+)\s*:\s*(?P<value>[^;{}]+)(?=[;}])"
)


def _ui_font(size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    if size <= 10:
        size += 3
    elif size <= 20:
        size += 2
    return QFont("Courier New", size, weight)


def _button_finish(selector: str) -> str:
    return f"""
        {selector} {{
            border: none;
            border-radius: 7px;
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #515151, stop:0.46 {_BUTTON_GRAY}, stop:1 #2a2a2a);
            color: white;
        }}
        {selector}:hover, {selector}:focus {{
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #616161, stop:1 {_BUTTON_HOVER_GRAY});
        }}
        {selector}:pressed {{ background: {_BUTTON_GRAY}; }}
    """


def _set_plain_style(widget, style: str, *, surface: str | None = None) -> None:
    """Keep layout declarations while enforcing the monochrome palette."""
    is_button = isinstance(widget, QPushButton)
    if surface is None:
        popup = isinstance(widget, QMenu) or (
            isinstance(widget, QWidget)
            and (widget.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)
                 or widget.objectName() == "QuickDrawer")
        )
        surface = _POPUP_GRAY if popup else "#000000"

    def monochrome(match):
        prop = match["property"]
        value = match["value"].strip()
        if prop.startswith("border") or prop == "outline":
            return "border: none"
        if prop == "selection-background-color":
            return f"{prop}: #ffffff; selection-color: #000000"
        if prop in ("background", "background-color"):
            background = _BUTTON_GRAY if is_button else surface
            if value == "transparent" and not is_button:
                background = "transparent"
            return f"{prop}: {background}"
        if prop == "color":
            return "color: #ffffff"
        return match[0]

    # Declarations outside a selector block are also legal Qt stylesheets.
    if style.strip() and not style.rstrip().endswith((";", "}")):
        style += ";"
    style = _STYLE_DECLARATION.sub(monochrome, style)
    if is_button:
        style = (style if "{" in style else f"QPushButton {{ {style} }}")
        style += _button_finish("QPushButton")
    widget.setStyleSheet(style)


# ── Windows GPU via NVML DLL (no subprocess, no console window) ──────────────
_nvml_lib: object = None   # cached ctypes DLL
_nvml_ok:  object = None   # None=untested, True=works, False=unavailable


def _nvml_gpu_windows() -> float:
    """Return NVIDIA GPU utilisation % using nvml.dll directly — zero subprocess."""
    global _nvml_lib, _nvml_ok
    if _nvml_ok is False:
        return -1.0
    try:
        import ctypes

        class _Util(ctypes.Structure):
            _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

        if _nvml_lib is None:
            for dll_name in ("nvml", r"C:\Windows\System32\nvml.dll"):
                try:
                    lib = ctypes.WinDLL(dll_name)
                    lib.nvmlInit_v2()
                    _nvml_lib = lib
                    break
                except Exception:
                    continue

        if _nvml_lib is None:
            import pynvml  # type: ignore
            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            _nvml_ok = True
            return float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)

        dev = ctypes.c_void_p()
        _nvml_lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
        util = _Util()
        _nvml_lib.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(util))
        _nvml_ok = True
        return float(util.gpu)
    except Exception:
        _nvml_ok = False
        return -1.0


class _SysMetrics:
    def __init__(self):
        self.cpu  = 0.0
        self.mem  = 0.0
        self.net  = 0.0   
        self.gpu  = -1.0  
        self.tmp  = -1.0  
        self._lock = threading.Lock()
        self._last_net = psutil.net_io_counters()
        self._last_net_t = time.time()
        self._running = True
        # Probe caches — GPU (NVML) and temperature (WMI) are the expensive
        # queries; initialise their handles once and reuse them instead of
        # rebuilding a connection on every poll.
        self._slow_tick = 0            # gpu/temp refreshed every 3rd cycle
        self._pynvml    = None         # cached pynvml module + device handle
        self._pynvml_h  = None
        self._pynvml_ok = None         # None=untested, False=unavailable here
        self._nv_unix   = None         # cached (lib, dev) for Linux/macOS NVML
        self._wmi_conn  = None         # cached WMI connection (creating one is slow)
        self._wmi_ok    = None         # None=untested, False=unavailable here
        t = threading.Thread(target=self._loop, daemon=True)
        t.start()

    def _loop(self):
        while self._running:
            try:
                self._update()
            except Exception:
                pass
            time.sleep(2.0)

    def _update(self):
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory().percent

        nc  = psutil.net_io_counters()
        now = time.time()
        dt  = now - self._last_net_t
        if dt > 0:
            sent = (nc.bytes_sent - self._last_net.bytes_sent) / dt
            recv = (nc.bytes_recv - self._last_net.bytes_recv) / dt
            net  = (sent + recv) / (1024 * 1024)
        else:
            net = 0.0
        self._last_net   = nc
        self._last_net_t = now

        # GPU and temperature change slowly and are the most expensive probes
        # (NVML / WMI) — refresh them every 3rd cycle (~6 s) instead of every
        # cycle, reusing the previous reading in between.
        self._slow_tick = (self._slow_tick + 1) % 3
        if self._slow_tick == 1:
            gpu = self._get_gpu()
            tmp = self._get_temp()
        else:
            gpu = self.gpu
            tmp = self.tmp

        with self._lock:
            self.cpu = cpu
            self.mem = mem
            self.net = net
            self.gpu = gpu
            self.tmp = tmp

    def _get_gpu(self) -> float:
        # pynvml — subprocess-free; initialise once and reuse the handle.
        # Re-initialising NVML on every poll is slow, so cache it and stop
        # retrying pynvml entirely once it proves unavailable here.
        if self._pynvml_ok is not False:
            try:
                if self._pynvml_h is None:
                    import pynvml  # type: ignore
                    pynvml.nvmlInit()
                    self._pynvml    = pynvml
                    self._pynvml_h  = pynvml.nvmlDeviceGetHandleByIndex(0)
                    self._pynvml_ok = True
                return float(self._pynvml.nvmlDeviceGetUtilizationRates(self._pynvml_h).gpu)
            except Exception:
                self._pynvml_ok = False

        # Windows: nvml.dll via ctypes (already cached in _nvml_gpu_windows)
        if _OS == "Windows":
            return _nvml_gpu_windows()

        # Linux / macOS: libnvidia-ml shared lib via ctypes — init once, reuse
        try:
            import ctypes

            class _Util(ctypes.Structure):
                _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

            if self._nv_unix is None:
                _lib = "libnvidia-ml.so.1" if _OS == "Linux" else "libnvidia-ml.dylib"
                nv = ctypes.CDLL(_lib)
                nv.nvmlInit_v2()
                dev = ctypes.c_void_p()
                nv.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
                self._nv_unix = (nv, dev)

            nv, dev = self._nv_unix
            u = _Util()
            nv.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(u))
            return float(u.gpu)
        except Exception:
            pass

        return -1.0   # N/A — zero subprocess on all platforms

    def _get_temp(self) -> float:
        # psutil — works on Linux; occasionally Windows with driver support
        try:
            temps = psutil.sensors_temperatures()
            for name in ["coretemp", "k10temp", "cpu_thermal", "acpitz",
                         "cpu-thermal", "zenpower", "it8688"]:
                if name in temps and temps[name]:
                    return temps[name][0].current
            for entries in temps.values():
                if entries:
                    return entries[0].current
        except Exception:
            pass

        # Windows: wmi module (pure Python COM, zero subprocess). Reuse a single
        # connection — building a fresh wmi.WMI() on every poll spins up a COM
        # connection each time and is very slow. Give up after one failure.
        if _OS == "Windows" and self._wmi_ok is not False:
            try:
                if self._wmi_conn is None:
                    import wmi  # type: ignore
                    self._wmi_conn = wmi.WMI(namespace="root/wmi")
                tz = self._wmi_conn.MSAcpi_ThermalZoneTemperature()
                if tz:
                    return (tz[0].CurrentTemperature / 10.0) - 273.15
            except Exception:
                self._wmi_ok   = False
                self._wmi_conn = None

        return -1.0   # N/A — zero subprocess on all platforms

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "cpu": self.cpu,
                "mem": self.mem,
                "net": self.net,
                "gpu": self.gpu,
                "tmp": self.tmp,
            }


_metrics = _SysMetrics()

_DASH_BUTTON = """
    QPushButton {
        background: #080808; color: #f5f5f5;
        border: 1px solid #626262; border-radius: 10px; padding: 0 8px;
    }
    QPushButton:hover, QPushButton:focus { background: #191919; border-color: #aaaaaa; }
    QPushButton:pressed, QPushButton:checked { background: #242424; border-color: #eeeeee; }
"""
_DASH_INPUT = """
    QLineEdit {
        background: #080808; color: #f5f5f5;
        border: 1px solid #626262; border-radius: 10px; padding: 0 10px;
    }
    QLineEdit:focus { border-color: #eeeeee; }
"""


_GLASS = (
    "qlineargradient(x1:0, y1:0, x2:1, y2:1, "
    "stop:0 #242424, stop:0.46 #101010, stop:0.8 #090909, stop:1 #141414)"
)
_RAIL_BUTTON = _DASH_BUTTON.replace("10px", "19px").replace("0 8px", "0").replace("#080808", _GLASS)
_RAIL_BUTTON += 'QPushButton[compact="true"] { border-radius: 15px; }'


def _dash_card(name: str, border: str = "#505050", background: str = "#000000") -> QWidget:
    card = QWidget()
    card.setObjectName(name)
    card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    card.setStyleSheet(
        f"QWidget#{name} {{ background: {background}; border: 1px solid {border}; border-radius: 14px; }}"
    )
    return card


def _dash_label(text: str, size: int = 11, color: str = "#f2f2f2") -> QLabel:
    label = QLabel(text)
    label.setFont(QFont("Courier New", size))
    label.setStyleSheet(f"color: {color}; background: transparent;")
    return label


def _dash_button(text, action, height=36, description=""):
    button = QPushButton(text)
    button.setFont(QFont("Courier New", 11))
    button.setFixedHeight(height)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setStyleSheet(_DASH_BUTTON)
    if description:
        button.setToolTip(description)
        button.setAccessibleName(description)
    if action is not None:
        button.clicked.connect(action)
    return button


def _dash_icon(name: str) -> QIcon:
    pixmap = QPixmap(44, 44)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#eeeeee"), 1.35, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

    def line(*points):
        path = QPainterPath(QPointF(*points[0]))
        for point in points[1:]:
            path.lineTo(QPointF(*point))
        painter.drawPath(path)

    if name == "alerts":
        bell = QPainterPath(QPointF(4, 16))
        bell.cubicTo(7, 14, 6, 11, 7, 8)
        bell.cubicTo(8, 3, 14, 3, 15, 8)
        bell.cubicTo(16, 11, 15, 14, 18, 16)
        bell.closeSubpath()
        painter.drawPath(bell)
        painter.drawArc(QRectF(8, 14, 6, 6), 180 * 16, 180 * 16)
        line((11, 4), (11, 2))
    elif name == "fullscreen":
        line((4, 9), (4, 4), (9, 4))
        line((13, 4), (18, 4), (18, 9))
        line((18, 13), (18, 18), (13, 18))
        line((9, 18), (4, 18), (4, 13))
    elif name == "audio":
        for x, length in ((3, 4), (7, 10), (11, 16), (15, 10), (19, 4)):
            line((x, 11 - length / 2), (x, 11 + length / 2))
    elif name in ("camera", "camera_off"):
        painter.drawRoundedRect(QRectF(3, 7, 13, 11), 2, 2)
        line((16, 10), (20, 8), (20, 17), (16, 15))
        if name == "camera_off":
            line((2, 3), (20, 21))
    elif name in ("screen", "screen_off"):
        painter.drawRoundedRect(QRectF(2, 4, 18, 12), 2, 2)
        line((11, 16), (11, 20))
        line((7, 20), (15, 20))
        if name == "screen_off":
            line((2, 2), (20, 21))
    elif name == "find":
        painter.drawEllipse(QRectF(3, 3, 11, 11))
        line((12.5, 12.5), (19, 19))
    elif name == "copy":
        painter.drawRoundedRect(QRectF(8, 7, 10, 13), 1.5, 1.5)
        line((5, 16), (4, 16), (4, 3), (14, 3), (14, 4))
    elif name == "clear":
        line((3.5, 6), (18.5, 6))
        line((8, 6), (8, 3), (14, 3), (14, 6))
        line((6, 6), (7, 19), (15, 19), (16, 6))
        line((10, 9), (10, 16))
        line((12, 9), (12, 16))
    elif name in ("mic", "mic_off"):
        painter.drawRoundedRect(QRectF(8, 2, 6, 12), 3, 3)
        painter.drawArc(QRectF(5, 5, 12, 12), 180 * 16, 180 * 16)
        line((11, 17), (11, 20))
        line((8, 20), (14, 20))
        if name == "mic_off":
            line((2, 2), (20, 21))
    elif name == "dashboard":
        painter.drawRoundedRect(QRectF(2, 4, 18, 14), 2, 2)
        line((2, 8), (20, 8))
        line((8, 8), (8, 18))
    elif name == "network":
        painter.drawEllipse(QRectF(2.5, 2.5, 17, 17))
        painter.drawEllipse(QRectF(7, 2.5, 8, 17))
        line((3, 11), (19, 11))
    elif name == "connections":
        painter.save()
        painter.translate(11, 11)
        painter.rotate(-45)
        painter.drawRoundedRect(QRectF(-9.5, -3.5, 10, 7), 3, 3)
        painter.drawRoundedRect(QRectF(-.5, -3.5, 10, 7), 3, 3)
        line((-4, 0), (4, 0))
        painter.restore()
    elif name == "log":
        line((3, 6), (7, 10), (3, 14))
        line((10, 15), (19, 15))
    elif name == "trading":
        line((3, 17), (8, 11), (12, 13), (19, 5))
        line((14, 5), (19, 5), (19, 10))
    elif name == "settings":
        for y, x in ((5, 8), (11, 14), (17, 9)):
            line((3, y), (x - 2, y))
            line((x + 2, y), (19, y))
            line((x, y - 2), (x, y + 2))
    elif name == "restart":
        painter.drawArc(QRectF(4, 4, 14, 14), 35 * 16, 310 * 16)
        line((18, 3), (18, 8), (13, 8))
    elif name == "power":
        painter.drawArc(QRectF(4, 4, 14, 15), 120 * 16, 300 * 16)
        line((11, 2), (11, 10))
    elif name == "attach":
        clip = QPainterPath(QPointF(8, 14))
        clip.lineTo(14, 8)
        clip.quadTo(16, 6, 17, 8)
        clip.quadTo(18, 9, 16, 11)
        clip.lineTo(9, 18)
        clip.quadTo(6, 21, 3.5, 18)
        clip.quadTo(1.5, 16, 4.5, 13)
        clip.lineTo(13, 4.5)
        clip.quadTo(16, 1.5, 19, 4)
        clip.quadTo(22, 7, 19, 10)
        clip.lineTo(12, 17)
        painter.drawPath(clip)
    elif name == "send":
        line((18, 5), (18, 12), (4, 12))
        line((8, 8), (4, 12), (8, 16))
    elif name == "calendar":
        painter.drawRoundedRect(QRectF(3, 5, 16, 14), 2, 2)
        line((3, 9), (19, 9))
        line((7, 3), (7, 7))
        line((15, 3), (15, 7))
        line((9, 12), (13, 12), (11, 16))
    painter.end()
    return QIcon(pixmap)


class WorkspaceBackground(QWidget):
    """Paint the portrait once behind the header and all workspace pages."""

    def __init__(self, portrait: QPixmap):
        super().__init__()
        self._portrait = portrait
        self.setStyleSheet('QWidget[workspaceBackdrop="true"] { background: transparent; }')

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), Qt.GlobalColor.black)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._portrait.isNull():
            width = self._portrait.width()
            source = QRectF(width * .27, 0, width * .46, self._portrait.height())
            scale = min(self.width() / source.width(), self.height() * .92 / source.height())
            width, height = source.width() * scale, source.height() * scale
            target = QRectF((self.width() - width) / 2, self.height() * .53 - height / 2, width, height)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.setOpacity(.86)
            painter.drawPixmap(target, self._portrait, source)
            painter.setOpacity(1)

        painter.setPen(QColor("#202020"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 14, 14)


class SierraStatus(QWidget):
    def __init__(self, parent=None, *, show_wave=True):
        super().__init__(parent)
        self.setMinimumSize(160, 120)
        self.setProperty("workspaceBackdrop", True)
        self._show_wave = show_wave
        self._wave = QPixmap()
        self._state = _dash_label("Initialising", 24)
        self._state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint = _dash_label('Listening for "Wake up" or "Turn on"...', 11, "#bdbdbd")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setWordWrap(True)
        self._hint.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(5)
        layout.addStretch(4)
        layout.addWidget(self._state)
        layout.addWidget(self._hint)
        layout.addStretch(1)

    def set_state(self, state: str):
        self._state.setText(state.replace("_", " ").capitalize())
        self._hint.setVisible(state.upper() == "SLEEPING")

    def _render_wave(self):
        width = self.width()
        ratio = self.devicePixelRatioF()
        self._wave = QPixmap(QSize(width, 116) * ratio)
        self._wave.setDevicePixelRatio(ratio)
        self._wave.fill(Qt.GlobalColor.transparent)
        painter = QPainter(self._wave)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for band in range(3):
            for strand in range(28):
                depth = strand / 27
                gradient = QLinearGradient(0, 0, width, 0)
                alpha = int(14 + 142 * (1 - depth) ** 3)
                gradient.setColorAt(0, QColor(255, 255, 255, 0))
                gradient.setColorAt(.22, QColor(255, 255, 255, alpha))
                gradient.setColorAt(.72, QColor(255, 255, 255, alpha))
                gradient.setColorAt(1, QColor(255, 255, 255, 0))
                painter.setPen(QPen(gradient, .65))
                curve = QPainterPath()
                for step in range(121):
                    t = step / 120
                    phase = t * 8.6 + band * 2.2
                    y = (50 + 21 * math.sin(phase)
                         + 8 * math.sin(t * 15 + band)
                         + depth * (5 + 29 * math.sin(phase + .9) ** 2))
                    point = QPointF(t * width, y)
                    if step == 0:
                        curve.moveTo(point)
                    else:
                        curve.lineTo(point)
                painter.drawPath(curve)
        painter.end()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._show_wave:
            return
        size = self._wave.deviceIndependentSize()
        if int(round(size.width())) != self.width() or self._wave.devicePixelRatioF() != self.devicePixelRatioF():
            self._render_wave()
        painter = QPainter(self)
        painter.drawPixmap(0, max(0, int(self.height() * .54) - 45), self._wave)


class MetricBar(QWidget):
    def __init__(self, label: str, icon: str, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(_dash_label(icon, 15))
        column = QVBoxLayout()
        column.setSpacing(5)
        layout.addLayout(column, 1)
        row = QHBoxLayout()
        row.addWidget(_dash_label(label))
        row.addStretch()
        self._value = _dash_label("—")
        row.addWidget(self._value)
        column.addLayout(row)
        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setTextVisible(False)
        self._progress.setFixedHeight(5)
        self._progress.setAccessibleName(label)
        self._progress.setStyleSheet("""
            QProgressBar { background: #222222; border: none; border-radius: 2px; }
            QProgressBar::chunk { background: #e8e8e8; border-radius: 2px; }
        """)
        column.addWidget(self._progress)

    def set_value(self, pct: float, text: str):
        self._value.setText(text)
        self._progress.setValue(round(max(0, min(100, pct))))


class LogWidget(QTextEdit):
    _sig = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        # Cap scrollback so an hours-long session can't grow the document
        # without bound — keeps memory flat and every insert cheap. Oldest
        # lines drop off the top automatically.
        self.document().setMaximumBlockCount(600)
        self.setFont(QFont("Courier New", 11))
        self.setStyleSheet("""
            QTextEdit {
                background: #090909; color: #ededed; border: 1px solid #303030;
                border-radius: 10px; padding: 6px; selection-background-color: #555555;
            }
            QScrollBar:vertical { background: #111111; width: 6px; margin: 2px 0; }
            QScrollBar::handle:vertical { background: #777777; border-radius: 3px; min-height: 20px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)
        self._sig.connect(self._append_line)

    def append_log(self, text: str):
        self._sig.emit(text)

    def _append_line(self, text: str):
        scrollbar = self.verticalScrollBar()
        follow = scrollbar.value() == scrollbar.maximum() and not self.textCursor().hasSelection()
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(f"[{time.strftime('%H:%M:%S')}] {text}\n")
        if follow:
            self.setTextCursor(cursor)
            self.ensureCursorVisible()


def _fmt_size(size: int) -> str:
    if   size < 1024:    return f"{size} B"
    elif size < 1024**2: return f"{size/1024:.1f} KB"
    elif size < 1024**3: return f"{size/1024**2:.1f} MB"
    else:                return f"{size/1024**3:.1f} GB"


class FileDropZone(QWidget):
    file_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(88)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Browse for a file")
        self._current_file: str | None = None
        self._hovering  = False
        self._drag_over = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._canvas = _DropCanvas(self)
        layout.addWidget(self._canvas)

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._drag_over = True; self._canvas.update()

    def dragLeaveEvent(self, e):
        self._drag_over = False; self._canvas.update()

    def dropEvent(self, e: QDropEvent):
        self._drag_over = False
        urls = e.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            if Path(path).is_file():
                self._set_file(path)
                e.acceptProposedAction()
        self._canvas.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._browse()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._browse()
        else:
            super().keyPressEvent(event)

    def enterEvent(self, e):
        self._hovering = True; self._canvas.update()

    def leaveEvent(self, e):
        self._hovering = False; self._canvas.update()

    def current_file(self) -> str | None:
        return self._current_file

    def clear_file(self):
        self._current_file = None
        self._canvas.update()
        self.file_selected.emit("")

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select a file for SIERRA", str(Path.home()),
            "All Files (*.*);;"
            "Images (*.jpg *.jpeg *.png *.gif *.webp *.bmp *.svg);;"
            "Documents (*.pdf *.docx *.txt *.md *.pptx);;"
            "Data (*.csv *.xlsx *.json *.xml);;"
            "Code (*.py *.js *.ts *.html *.css *.java *.cpp *.go);;"
            "Audio (*.mp3 *.wav *.ogg *.m4a *.aac *.flac);;"
            "Video (*.mp4 *.avi *.mov *.mkv *.wmv *.webm);;"
            "Archives (*.zip *.rar *.tar *.gz *.7z)",
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if path:
            self._set_file(path)

    def _set_file(self, path: str):
        self._current_file = path
        self._canvas.update()
        self.file_selected.emit(path)


class _DropCanvas(QWidget):
    def __init__(self, zone: FileDropZone):
        super().__init__(zone)
        self._z = zone

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self._z._drag_over or self._z._hovering or self._z.hasFocus()
        painter.setBrush(QColor("#151515" if active else "#090909"))
        painter.setPen(QPen(QColor("#dddddd" if active else "#777777"), 1, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        painter.setPen(QColor("#f0f0f0"))
        painter.setFont(QFont("Courier New", 11))
        path = self._z.current_file()
        if path:
            text = painter.fontMetrics().elidedText(Path(path).name, Qt.TextElideMode.ElideMiddle,
                                                     max(0, self.width() - 58))
            painter.drawText(self.rect().adjusted(8, 0, -34, 0),
                             Qt.AlignmentFlag.AlignCenter, text)
            painter.drawText(self.rect().adjusted(self.width() - 34, 0, 0, 0),
                             Qt.AlignmentFlag.AlignCenter, "×")
        else:
            x = self.width() / 2
            icon = QPainterPath(QPointF(x - 10, 27))
            icon.lineTo(x - 10, 34)
            icon.lineTo(x + 10, 34)
            icon.lineTo(x + 10, 27)
            icon.moveTo(x, 29)
            icon.lineTo(x, 15)
            icon.moveTo(x - 5, 20)
            icon.lineTo(x, 15)
            icon.lineTo(x + 5, 20)
            painter.drawPath(icon)
            text = "Release to load" if self._z._drag_over else "Drop a file or click to browse"
            painter.drawText(self.rect().adjusted(4, 34, -4, -20), Qt.AlignmentFlag.AlignCenter, text)
            painter.setFont(QFont("Courier New", 9))
            painter.setPen(QColor("#a8a8a8"))
            painter.drawText(self.rect().adjusted(4, 59, -4, -5), Qt.AlignmentFlag.AlignCenter,
                             "Documents, images, audio, video and more")

    def mousePressEvent(self, e):
        z = self._z
        if z._current_file and e.pos().x() > self.width() - 34:
            z.clear_file()
        else:
            z.mousePressEvent(e)




class SetupOverlay(QWidget):
    done = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _set_plain_style(self, f"""
            SetupOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)

        from config import get_os

        self._detected_os = get_os()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 22, 30, 22)
        layout.setSpacing(8)

        def _lbl(txt, font_size=9, bold=False, color=C.PRI,
                 align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt)
            w.setAlignment(align)
            w.setFont(_ui_font(font_size,
                            QFont.Weight.Bold if bold else QFont.Weight.Normal))
            _set_plain_style(w, f"color: {color}; background: transparent;")
            return w

        layout.addWidget(_lbl("◈  INITIALISATION REQUIRED", 13, True))
        layout.addWidget(_lbl("Configure Sierra. before first boot.", 9, color=C.PRI_DIM))
        layout.addSpacing(6)

        layout.addSpacing(4)

        layout.addWidget(_lbl("GEMINI API KEY", 8, color=C.TEXT_DIM,
                               align=Qt.AlignmentFlag.AlignLeft))
        self._key_input = QLineEdit()
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setPlaceholderText("AIza…")
        self._key_input.setFont(_ui_font(10))
        self._key_input.setFixedHeight(32)
        _set_plain_style(self._key_input, f"""
            QLineEdit {{
                background: #000d12; color: {C.TEXT};
                border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px;
            }}
            QLineEdit:focus {{ border: 1px solid {C.PRI}; }}
        """)
        layout.addWidget(self._key_input)
        layout.addSpacing(12)

        layout.addSpacing(4)

        layout.addWidget(_lbl("OPERATING SYSTEM", 8, color=C.TEXT_DIM,
                               align=Qt.AlignmentFlag.AlignLeft))
        det_name = {"windows": "Windows", "mac": "macOS", "linux": "Linux"}[self._detected_os]
        layout.addWidget(_lbl(f"Auto-detected: {det_name}", 8, color=C.ACC2,
                               align=Qt.AlignmentFlag.AlignLeft))
        layout.addSpacing(12)

        init_btn = QPushButton("▸  INITIALISE SYSTEMS")
        init_btn.setFont(_ui_font(10, QFont.Weight.Bold))
        init_btn.setFixedHeight(36)
        init_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_plain_style(init_btn, f"""
            QPushButton {{
                background: transparent; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px;
            }}
            QPushButton:hover {{
                background: {C.PRI_GHO}; border: 1px solid {C.PRI};
            }}
        """)
        init_btn.clicked.connect(self._submit)
        layout.addWidget(init_btn)

    def _submit(self):
        key = self._key_input.text().strip()
        if not key:
            _set_plain_style(self._key_input,
                self._key_input.styleSheet() +
                f" QLineEdit {{ border: 1px solid {C.RED}; }}"
            )
            return
        self.done.emit(key, self._detected_os)


_SETTINGS_SCROLL = """
    QScrollArea { background: #080808; border: 1px solid #343434; border-radius: 9px; }
    QScrollBar:vertical { background: #111111; width: 7px; margin: 2px; }
    QScrollBar::handle:vertical { background: #717171; border-radius: 3px; min-height: 20px; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""
_SETTINGS_COMBO = """
    QComboBox {
        background: #080808; color: #f5f5f5; border: 1px solid #626262;
        border-radius: 8px; padding: 3px 10px;
    }
    QComboBox:hover, QComboBox:focus { border-color: #dddddd; }
    QComboBox::drop-down { border: none; width: 22px; }
    QComboBox QAbstractItemView {
        background: #101010; color: #f5f5f5; border: 1px solid #626262;
        selection-background-color: #343434; selection-color: white;
        outline: none; padding: 4px;
    }
"""
_SETTINGS_MENU = """
    QMenu { background: #101010; color: #f5f5f5; border: 1px solid #626262; padding: 5px; }
    QMenu::item { padding: 7px 15px 7px 28px; border-radius: 5px; }
    QMenu::item:selected { background: #292929; }
"""


def _style_settings_surface(widget):
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    widget.setObjectName(type(widget).__name__)
    widget.setStyleSheet(
        f"QWidget#{widget.objectName()} {{ background: #0b0b0b; "
        "border: 1px solid #626262; border-radius: 14px; }"
    )


def _style_settings_button(button, *, active=False, row=False, compact=False):
    style = _DASH_BUTTON
    if active:
        style = style.replace("#080808", "#252525").replace("#626262", "#ababab")
    if row:
        style += "QPushButton { text-align: left; padding: 0 10px; }"
    if compact:
        style += "QPushButton { padding: 0; border-radius: 5px; }"
    style += "QPushButton:disabled { background: #101010; color: #999999; border-color: #383838; }"
    button.setStyleSheet(style)


def _style_settings_label(label, *, muted=False):
    color = "#b9b9b9" if muted else "#f2f2f2"
    label.setStyleSheet(f"color: {color}; background: transparent;")


class CustomizeOverlay(QWidget):
    """Floating overlay for assistant name and voice."""

    saved = pyqtSignal(str, str, str)   # assistant_name, voice, delivery style
    _OW = 450

    def __init__(self, assistant_name="SIERRA", voice="", parent=None, *, voice_style="natural"):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _style_settings_surface(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 18)
        lay.setSpacing(8)

        lay.addWidget(_dash_label("Customise Assistant", 17))


        lay.addWidget(_dash_label("Assistant name", 11, "#b9b9b9"))
        self._name_input = QLineEdit(assistant_name)
        self._name_input.setFont(_ui_font(10))
        self._name_input.setFixedHeight(32)
        self._name_input.setStyleSheet(_DASH_INPUT)
        lay.addWidget(self._name_input)

        lay.addSpacing(4)
        lay.addWidget(_dash_label("Form of address", 11, "#b9b9b9"))
        self._user_input = QLineEdit("Sir")
        self._user_input.setReadOnly(True)
        self._user_input.setFont(_ui_font(10))
        self._user_input.setFixedHeight(32)
        self._user_input.setStyleSheet(_DASH_INPUT)
        lay.addWidget(self._user_input)

        # ── Assistant voice — Gemini prebuilt voices ─────────────────────────
        # Names are language-neutral proper nouns, so the row reads the same in
        # every locale. Selecting one and applying rebuilds the Live session.
        from memory.config_manager import AVAILABLE_VOICES, DEFAULT_VOICE
        lay.addSpacing(4)
        lay.addWidget(_dash_label("Assistant voice", 11, "#b9b9b9"))
        self._sel_voice   = (voice or DEFAULT_VOICE)
        if self._sel_voice not in AVAILABLE_VOICES:
            self._sel_voice = DEFAULT_VOICE
        self._voice_btns: dict[str, QPushButton] = {}
        voice_row = QGridLayout()
        voice_row.setSpacing(6)
        for index, _v in enumerate(AVAILABLE_VOICES):
            b = QPushButton(_v)
            b.setCheckable(True)
            b.setFixedHeight(28)
            b.setFont(_ui_font(8, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, name=_v: self._on_voice_pick(name))
            self._voice_btns[_v] = b
            voice_row.addWidget(b, index // 4, index % 4)
        lay.addLayout(voice_row)
        self._refresh_voice_btns()
        from core.speech_delivery import VOICE_STYLES

        lay.addWidget(_dash_label("Voice delivery", 11, "#b9b9b9"))
        self._voice_style = QComboBox()
        self._voice_style.setAccessibleName("Voice delivery")
        self._voice_style.setStyleSheet(_SETTINGS_COMBO)
        for value, label in VOICE_STYLES.items():
            self._voice_style.addItem(label, value)
        self._voice_style.setCurrentIndex(max(0, self._voice_style.findData(voice_style)))
        lay.addWidget(self._voice_style)

        # ── Voice Expression & Softness Preferences (collapsible, reversible) ─
        from memory.config_manager import VOICE_PREFERENCE_DEFAULTS, get_voice_preferences

        prefs = get_voice_preferences()
        self._expr_enabled = QCheckBox("Humanized voice expression & softness")
        self._expr_enabled.setChecked(bool(prefs.get("enhancement_enabled", True)))
        self._expr_enabled.setStyleSheet("color: #d6dde8; font-size: 11px;")
        lay.addWidget(self._expr_enabled)

        self._expr_toggle_btn = QPushButton("▸  Fine-tune expression & pauses")
        self._expr_toggle_btn.setFixedHeight(26)
        self._expr_toggle_btn.setFont(_ui_font(8))
        self._expr_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(self._expr_toggle_btn)
        lay.addWidget(self._expr_toggle_btn)

        self._expr_panel = QFrame()
        self._expr_panel.setVisible(False)
        ep_lay = QVBoxLayout(self._expr_panel)
        ep_lay.setContentsMargins(6, 4, 6, 4)
        ep_lay.setSpacing(4)

        self._adaptive_emotion_cb = QCheckBox("Adaptive emotional tone (context & mood)")
        self._adaptive_emotion_cb.setChecked(bool(prefs.get("adaptive_emotion", True)))
        self._adaptive_emotion_cb.setStyleSheet("color: #b9b9b9; font-size: 10px;")
        ep_lay.addWidget(self._adaptive_emotion_cb)

        self._nonverbal_cb = QCheckBox("Subtle natural warmth cues (when appropriate)")
        self._nonverbal_cb.setChecked(bool(prefs.get("nonverbal_expressions", True)))
        self._nonverbal_cb.setStyleSheet("color: #b9b9b9; font-size: 10px;")
        ep_lay.addWidget(self._nonverbal_cb)

        self._expr_sliders: dict[str, QSlider] = {}
        slider_specs = (
            ("softness", "Softness"),
            ("warmth", "Warmth"),
            ("expressiveness", "Expressive"),
            ("speaking_speed", "Pace"),
            ("natural_pauses", "Pauses"),
            ("vocal_energy", "Energy"),
            ("humor", "Humor"),
        )
        sl_grid = QGridLayout()
        sl_grid.setSpacing(4)
        for row_idx, (key, title) in enumerate(slider_specs):
            lbl = _dash_label(title, 10, "#b9b9b9")
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(0, 100)
            sl.setValue(int(round(float(prefs.get(key, VOICE_PREFERENCE_DEFAULTS[key])) * 100)))
            sl.setAccessibleName(title)
            val_lbl = _dash_label(f"{sl.value()}%", 9, "#8fa4c4")
            sl.valueChanged.connect(lambda v, out=val_lbl: out.setText(f"{v}%"))
            sl_grid.addWidget(lbl, row_idx, 0)
            sl_grid.addWidget(sl, row_idx, 1)
            sl_grid.addWidget(val_lbl, row_idx, 2)
            self._expr_sliders[key] = sl
        ep_lay.addLayout(sl_grid)

        reset_expr_btn = QPushButton("Restore Default Expression")
        reset_expr_btn.setFixedHeight(24)
        reset_expr_btn.setFont(_ui_font(8))
        reset_expr_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(reset_expr_btn)
        reset_expr_btn.clicked.connect(self._reset_expression_defaults)
        ep_lay.addWidget(reset_expr_btn)
        lay.addWidget(self._expr_panel)

        self._expr_toggle_btn.clicked.connect(self._toggle_expression_panel)
        self._expr_enabled.toggled.connect(self._sync_expression_controls_enabled)
        self._sync_expression_controls_enabled(self._expr_enabled.isChecked())

        # ── Cognitive Awareness & Autonomy Preferences (collapsible, reversible)
        from memory.config_manager import COGNITIVE_PREFERENCE_DEFAULTS, get_cognitive_preferences

        c_prefs = get_cognitive_preferences()
        self._cog_enabled = QCheckBox("Adaptive judgment, awareness & autonomy")
        self._cog_enabled.setChecked(bool(c_prefs.get("enhancement_enabled", True)))
        self._cog_enabled.setStyleSheet("color: #d6dde8; font-size: 11px;")
        lay.addWidget(self._cog_enabled)

        self._cog_toggle_btn = QPushButton("▸  Judgment & autonomy controls")
        self._cog_toggle_btn.setFixedHeight(26)
        self._cog_toggle_btn.setFont(_ui_font(8))
        self._cog_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(self._cog_toggle_btn)
        lay.addWidget(self._cog_toggle_btn)

        self._cog_panel = QFrame()
        self._cog_panel.setVisible(False)
        cg_lay = QVBoxLayout(self._cog_panel)
        cg_lay.setContentsMargins(6, 4, 6, 4)
        cg_lay.setSpacing(4)

        self._cog_cbs: dict[str, QCheckBox] = {}
        for key, label in (
            ("situational_awareness", "Situational & risk awareness"),
            ("independent_judgment", "Independent non-sycophantic judgment"),
            ("proactive_suggestions", "Proactive suggestions & deadline hints"),
            ("ambient_awareness", "Ambient background awareness"),
            ("activity_suggestions", "Activity-based suggestions (coding/work)"),
            ("conversational_momentum", "Conversational momentum & follow-ups"),
            ("memory_continuation", "Continue unfinished previous discussions"),
            ("independent_topics", "Generate independent conversation topics"),
            ("independent_corrections", "Independent error & calculation corrections"),
            ("focus_mode", "Professional focus mode (suppress casual chat)"),
            ("trading_mode", "Trading analysis mode (read-only discipline)"),
            ("trading_suggestions_enabled", "Trade suggestions (read-only setups & lifecycle)"),
            ("trading_awareness_enabled", "Trading awareness (10D market/risk/contradictions)"),
            ("trading_proactive_alerts_enabled", "Proactive trading alerts (risk/setup notices)"),
            ("trading_behavioral_awareness_enabled", "Behavioral awareness (tentative bias/FOMO cues)"),
            ("quiet_hours_enabled", "Quiet hours (23:00–07:00 non-critical mute)"),
            ("learning_from_outcomes", "Learn from verified task outcomes"),
            ("background_tasks_allowed", "Allow authorized background tasks"),
        ):
            cb = QCheckBox(label)
            cb.setChecked(bool(c_prefs.get(key, COGNITIVE_PREFERENCE_DEFAULTS[key])))
            cb.setStyleSheet("color: #b9b9b9; font-size: 10px;")
            cg_lay.addWidget(cb)
            self._cog_cbs[key] = cb

        notify_row = QHBoxLayout()
        notify_row.addWidget(_dash_label("Proactive channel", 10, "#b9b9b9"))
        self._cog_notify_mode = QComboBox()
        self._cog_notify_mode.setStyleSheet(_SETTINGS_COMBO)
        for val, lbl in (("voice", "Voice + Log"), ("auto", "Auto (silent in focus)"), ("silent", "Silent HUD only")):
            self._cog_notify_mode.addItem(lbl, val)
        self._cog_notify_mode.setCurrentIndex(max(0, self._cog_notify_mode.findData(c_prefs.get("notification_mode", "voice"))))
        notify_row.addWidget(self._cog_notify_mode)
        cg_lay.addLayout(notify_row)

        depth_row = QHBoxLayout()
        depth_row.addWidget(_dash_label("Reasoning depth", 10, "#b9b9b9"))
        self._cog_depth = QComboBox()
        self._cog_depth.setStyleSheet(_SETTINGS_COMBO)
        for val, lbl in (("adaptive", "Adaptive"), ("concise", "Concise"), ("deep", "Deep")):
            self._cog_depth.addItem(lbl, val)
        self._cog_depth.setCurrentIndex(max(0, self._cog_depth.findData(c_prefs.get("decision_depth", "adaptive"))))
        depth_row.addWidget(self._cog_depth)
        cg_lay.addLayout(depth_row)

        auto_row = QHBoxLayout()
        auto_row.addWidget(_dash_label("Autonomy max", 10, "#b9b9b9"))
        self._cog_autonomy = QComboBox()
        self._cog_autonomy.setStyleSheet(_SETTINGS_COMBO)
        for val, lbl in (
            (0, "L0: Observe only"),
            (1, "L1: Advise only"),
            (2, "L2: Low-risk authorized"),
            (3, "L3: Multi-step delegated"),
        ):
            self._cog_autonomy.addItem(lbl, val)
        self._cog_autonomy.setCurrentIndex(max(0, self._cog_autonomy.findData(int(c_prefs.get("autonomy_level", 2)))))
        auto_row.addWidget(self._cog_autonomy)
        cg_lay.addLayout(auto_row)

        cg_lay.addWidget(_dash_label("L4 high-impact & live finance always require confirmation.", 9, "#7f93b0"))

        self._cog_sliders: dict[str, QSlider] = {}
        cg_grid = QGridLayout()
        cg_grid.setSpacing(4)
        for row_idx, (key, title) in enumerate((
            ("innocence_nature", "Innocent warmth"),
            ("spontaneous_initiative", "Spontaneous chat"),
            ("talkativeness", "Talkative nature"),
            ("curiosity", "Curiosity"),
            ("playfulness", "Playfulness"),
            ("professional_discipline", "Work discipline"),
            ("risk_sensitivity", "Risk sensitivity"),
            ("notification_frequency", "Proactive freq"),
            ("reflection_frequency", "Reflection freq"),
        )):
            lbl = _dash_label(title, 10, "#b9b9b9")
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(0, 100)
            sl.setValue(int(round(float(c_prefs.get(key, COGNITIVE_PREFERENCE_DEFAULTS[key])) * 100)))
            val_lbl = _dash_label(f"{sl.value()}%", 9, "#8fa4c4")
            sl.valueChanged.connect(lambda v, out=val_lbl: out.setText(f"{v}%"))
            cg_grid.addWidget(lbl, row_idx, 0)
            cg_grid.addWidget(sl, row_idx, 1)
            cg_grid.addWidget(val_lbl, row_idx, 2)
            self._cog_sliders[key] = sl
        cg_lay.addLayout(cg_grid)

        reset_cog_btn = QPushButton("Restore Default Autonomy")
        reset_cog_btn.setFixedHeight(24)
        reset_cog_btn.setFont(_ui_font(8))
        reset_cog_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(reset_cog_btn)
        reset_cog_btn.clicked.connect(self._reset_cognitive_defaults)
        cg_lay.addWidget(reset_cog_btn)
        lay.addWidget(self._cog_panel)

        lay.addWidget(_dash_label("Camera & Vision", 11, "#b9b9b9"))
        note = _dash_label("When the camera is on, asking Sierra to analyze it can send one full frame to Gemini.", 10, "#b9b9b9")
        note.setWordWrap(True)
        lay.addWidget(note)

        self._cog_toggle_btn.clicked.connect(self._toggle_cognitive_panel)
        self._cog_enabled.toggled.connect(self._sync_cognitive_controls_enabled)
        self._sync_cognitive_controls_enabled(self._cog_enabled.isChecked())

        lay.addSpacing(6)
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)

        save_btn = QPushButton("▸  APPLY CHANGES")
        save_btn.setFixedHeight(34)
        save_btn.setFont(_ui_font(9, QFont.Weight.Bold))
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(save_btn, active=True)
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)

        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFixedHeight(34)
        cancel_btn.setFont(_ui_font(9))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(cancel_btn)
        cancel_btn.clicked.connect(self._cancel)
        btn_row.addWidget(cancel_btn)
        lay.addLayout(btn_row)

    # ── voice selection ──────────────────────────────────────────────────────
    def _on_voice_pick(self, name: str):
        self._sel_voice = name
        self._refresh_voice_btns()

    def _refresh_voice_btns(self):
        """Highlight the selected voice pill; dim the rest."""
        for name, b in self._voice_btns.items():
            on = (name == self._sel_voice)
            b.setChecked(on)
            _style_settings_button(b)

    def _toggle_expression_panel(self):
        opening = not self._expr_panel.isVisible()
        self._expr_panel.setVisible(opening)
        self._expr_toggle_btn.setText(
            ("▾" if opening else "▸") + "  Fine-tune expression & pauses"
        )
        self.adjustSize()

    def _sync_expression_controls_enabled(self, enabled: bool):
        self._adaptive_emotion_cb.setEnabled(enabled)
        self._nonverbal_cb.setEnabled(enabled)
        for sl in self._expr_sliders.values():
            sl.setEnabled(enabled)

    def _reset_expression_defaults(self):
        from memory.config_manager import VOICE_PREFERENCE_DEFAULTS

        self._expr_enabled.setChecked(bool(VOICE_PREFERENCE_DEFAULTS["enhancement_enabled"]))
        self._adaptive_emotion_cb.setChecked(bool(VOICE_PREFERENCE_DEFAULTS["adaptive_emotion"]))
        self._nonverbal_cb.setChecked(bool(VOICE_PREFERENCE_DEFAULTS["nonverbal_expressions"]))
        for key, sl in self._expr_sliders.items():
            sl.setValue(int(round(float(VOICE_PREFERENCE_DEFAULTS[key]) * 100)))

    def voice_preferences(self) -> dict[str, object]:
        out: dict[str, object] = {
            "enhancement_enabled": self._expr_enabled.isChecked(),
            "adaptive_emotion": self._adaptive_emotion_cb.isChecked(),
            "nonverbal_expressions": self._nonverbal_cb.isChecked(),
        }
        for key, sl in self._expr_sliders.items():
            out[key] = round(sl.value() / 100.0, 3)
        return out

    def _toggle_cognitive_panel(self):
        opening = not self._cog_panel.isVisible()
        self._cog_panel.setVisible(opening)
        self._cog_toggle_btn.setText(
            ("▾" if opening else "▸") + "  Judgment & autonomy controls"
        )
        self.adjustSize()

    def _sync_cognitive_controls_enabled(self, enabled: bool):
        for cb in self._cog_cbs.values():
            cb.setEnabled(enabled)
        self._cog_depth.setEnabled(enabled)
        self._cog_autonomy.setEnabled(enabled)
        self._cog_notify_mode.setEnabled(enabled)
        for sl in self._cog_sliders.values():
            sl.setEnabled(enabled)

    def _reset_cognitive_defaults(self):
        from memory.config_manager import COGNITIVE_PREFERENCE_DEFAULTS

        self._cog_enabled.setChecked(bool(COGNITIVE_PREFERENCE_DEFAULTS["enhancement_enabled"]))
        for key, cb in self._cog_cbs.items():
            cb.setChecked(bool(COGNITIVE_PREFERENCE_DEFAULTS[key]))
        self._cog_depth.setCurrentIndex(max(0, self._cog_depth.findData(COGNITIVE_PREFERENCE_DEFAULTS["decision_depth"])))
        self._cog_autonomy.setCurrentIndex(max(0, self._cog_autonomy.findData(int(COGNITIVE_PREFERENCE_DEFAULTS["autonomy_level"]))))
        self._cog_notify_mode.setCurrentIndex(max(0, self._cog_notify_mode.findData(COGNITIVE_PREFERENCE_DEFAULTS["notification_mode"])))
        for key, sl in self._cog_sliders.items():
            sl.setValue(int(round(float(COGNITIVE_PREFERENCE_DEFAULTS[key]) * 100)))

    def cognitive_preferences(self) -> dict[str, object]:
        from memory.config_manager import get_cognitive_preferences

        out = dict(get_cognitive_preferences())
        out.update({
            "enhancement_enabled": self._cog_enabled.isChecked(),
            "decision_depth": str(self._cog_depth.currentData() or "adaptive"),
            "autonomy_level": int(self._cog_autonomy.currentData() if self._cog_autonomy.currentData() is not None else 2),
            "notification_mode": str(self._cog_notify_mode.currentData() or "voice"),
            "confirm_high_impact": True,
        })
        for key, cb in self._cog_cbs.items():
            out[key] = cb.isChecked()
        for key, sl in self._cog_sliders.items():
            out[key] = round(sl.value() / 100.0, 3)
        return out


    def _cancel(self):
        self.hide()

    def _save(self):
        name = self._name_input.text().strip() or "SIERRA"
        self.saved.emit(name, self._sel_voice, self._voice_style.currentData())
        self.hide()


class PluginManagerOverlay(QWidget):
    """Floating overlay — lists discovered plugins with per-plugin ON/OFF toggles."""

    _OW = 420

    def __init__(self, plugins: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _style_settings_surface(self)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        hdr = _dash_label("Plugin Manager", 17)
        lay.addWidget(hdr)


        if not plugins:
            empty = QLabel("No plugins found in /plugins.")
            empty.setFont(_ui_font(8))
            _style_settings_label(empty, muted=True)
            lay.addWidget(empty)

        if plugins:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(min(340, 39 * len(plugins) + 10))
            scroll.setStyleSheet(_SETTINGS_SCROLL)
            inner = QWidget()
            rows = QVBoxLayout(inner)
            rows.setContentsMargins(8, 7, 8, 7)
            rows.setSpacing(5)
            for plugin in plugins:
                rows.addLayout(self._build_row(plugin))
            rows.addStretch()
            scroll.setWidget(inner)
            lay.addWidget(scroll)

        lay.addSpacing(4)
        close_btn = QPushButton("CLOSE")
        close_btn.setFixedHeight(30)
        close_btn.setFont(_ui_font(9))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(close_btn)
        close_btn.clicked.connect(self.hide)
        lay.addWidget(close_btn)
        self.adjustSize()

    def _build_row(self, p: dict) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(6)

        label_text = p["name"] if p["valid"] else f"{p['name']}  (Unavailable: {p['file']})"
        lbl = QLabel(label_text)
        lbl.setFont(_ui_font(8))
        _style_settings_label(lbl, muted=True)
        lbl.setToolTip(p["description"] if p["valid"] else p["error"])
        lbl.setWordWrap(True)
        row.addWidget(lbl, stretch=1)

        btn = QPushButton()
        btn.setFixedSize(80, 28)
        btn.setFont(_ui_font(7, QFont.Weight.Bold))
        if not p["valid"]:
            btn.setText("BROKEN")
            btn.setEnabled(False)
            _style_settings_button(btn)
        else:
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._style_toggle(btn, p["enabled"])
            btn.clicked.connect(lambda _, name=p["name"], b=btn: self._toggle(name, b))
        row.addWidget(btn)
        return row

    def _style_toggle(self, btn: QPushButton, enabled: bool):
        btn.setText("ON" if enabled else "OFF")
        _style_settings_button(btn, active=enabled)

    def _toggle(self, name: str, btn: QPushButton):
        from memory.config_manager import get_plugin_enabled, save_plugin_enabled
        new_val = not get_plugin_enabled(name)
        save_plugin_enabled(name, new_val)
        self._style_toggle(btn, new_val)


class _HudOverlay(QWidget):
    """Base for the floating panels placed by hand over the HUD.

    They are children of the central widget but sit in no layout, so Qt never
    invalidates the region they occupy when they hide or shrink: the HUD keeps
    painting around them and their last frame stays on screen as a ghost. Any
    overlay positioned with _centre_overlay needs this."""

    def hideEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            # Repaint exactly what we were covering, before we stop covering it.
            p.update(self.geometry())
        super().hideEvent(e)

    def closeEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            p.update(self.geometry())
        super().closeEvent(e)


class IntegrationsOverlay(_HudOverlay):
    _OW = 460

    def __init__(self, open_google, open_whatsapp, open_x, open_token, open_reference, parent=None):
        super().__init__(parent)
        from actions.open_app import SOCIAL_WEB_APPS

        _style_settings_surface(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 13, 16, 13)
        header = QHBoxLayout()
        header.addWidget(_dash_label("Integrations", 17), 1)
        header.addWidget(_dash_button("Close", self.hide, 30))
        outer.addLayout(header)
        scroll = QScrollArea(self)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self._body = QWidget()
        layout = QVBoxLayout(self._body)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(self._body)
        outer.addWidget(scroll)
        search = QHBoxLayout()
        search.addWidget(_dash_button("Google", open_google, 34))
        search.addWidget(_dash_button("DuckDuckGo", lambda: open_reference("DuckDuckGo"), 34))
        search.addWidget(_dash_button("Whisper", lambda: open_reference("Whisper"), 34))
        search.addWidget(_dash_button("Piper", lambda: open_reference("Piper"), 34))
        layout.addLayout(search)
        text_providers = QHBoxLayout()
        text_providers.addWidget(_dash_button("Groq", lambda: open_token("Groq", "groq"), 34))
        text_providers.addWidget(_dash_button("OpenRouter", lambda: open_token("OpenRouter", "openrouter"), 34))
        text_providers.addWidget(_dash_button("Hugging Face", lambda: open_token("Hugging Face", "hugging_face"), 34))
        layout.addLayout(text_providers)
        indexes = QHBoxLayout()
        indexes.addWidget(_dash_button("ChromaDB", lambda: open_reference("ChromaDB"), 34))
        indexes.addWidget(_dash_button("Qdrant", lambda: open_reference("Qdrant"), 34))
        layout.addLayout(indexes)
        geography = QHBoxLayout()
        geography.addWidget(_dash_button("Open-Meteo", lambda: open_reference("Open-Meteo"), 34))
        geography.addWidget(_dash_button("OpenStreetMap", lambda: open_reference("OpenStreetMap"), 34))
        geography.addWidget(_dash_button("Nominatim", lambda: open_reference("Nominatim"), 34))
        layout.addLayout(geography)
        travel = QHBoxLayout()
        travel.addWidget(_dash_button("OpenRouteService", lambda: open_token("OpenRouteService", "openrouteservice"), 34))
        travel.addWidget(_dash_button("Nager.Date", lambda: open_reference("Nager.Date"), 34))
        travel.addWidget(_dash_button("Spotify", lambda: open_reference("Spotify"), 34))
        layout.addLayout(travel)
        market = QHBoxLayout()
        market.addWidget(_dash_button("Alpha Vantage", lambda: open_token("Alpha Vantage", "alpha_vantage"), 34))
        market.addWidget(_dash_button("Finnhub", lambda: open_token("Finnhub", "finnhub"), 34))
        market.addWidget(_dash_button("CoinGecko", lambda: open_token("CoinGecko", "coingecko"), 34))
        layout.addLayout(market)
        economics = QHBoxLayout()
        economics.addWidget(_dash_button("FRED", lambda: open_token("FRED", "fred"), 34))
        economics.addWidget(_dash_button("World Bank", lambda: open_reference("World Bank"), 34))
        economics.addWidget(_dash_button("Frankfurter", lambda: open_reference("Frankfurter"), 34))
        economics.addWidget(_dash_button("SEC EDGAR", lambda: open_reference("SEC EDGAR"), 34))
        layout.addLayout(economics)
        projects = QHBoxLayout()
        projects.addWidget(_dash_button("Notion", lambda: open_token("Notion", "notion"), 34))
        projects.addWidget(_dash_button("Hacker News", lambda: open_reference("Hacker News"), 34))
        projects.addWidget(_dash_button("GDELT", lambda: open_reference("GDELT"), 34))
        layout.addLayout(projects)
        books = QHBoxLayout()
        books.addWidget(_dash_button("Todoist", lambda: open_token("Todoist", "todoist"), 34))
        books.addWidget(_dash_button("Open Library", lambda: open_reference("Open Library"), 34))
        books.addWidget(_dash_button("RSS Feeds", lambda: open_reference("RSS Feeds"), 34))
        layout.addLayout(books)
        references = QHBoxLayout()
        references.addWidget(_dash_button("Wikipedia", lambda: open_reference("Wikipedia"), 34))
        references.addWidget(_dash_button("Wikidata", lambda: open_reference("Wikidata"), 34))
        references.addWidget(_dash_button("arXiv", lambda: open_reference("arXiv"), 34))
        references.addWidget(_dash_button("NASA", lambda: open_reference("NASA"), 34))
        layout.addLayout(references)
        if _OS == "Darwin":
            layout.addWidget(_dash_button("WhatsApp Personal", open_whatsapp, 34))
        if _OS == "Darwin":
            layout.addWidget(_dash_button("X Personal", open_x, 34))
        for name in SOCIAL_WEB_APPS:
            if name == "X" and _OS == "Darwin":
                continue
            layout.addWidget(_dash_button(
                name, lambda _checked=False, app=name: self._open_social(app), 34,
                f"Open {name} in your browser",
            ))
        self._status = _dash_label("", 10, "#bdbdbd")
        self._status.setWordWrap(True)
        self._status.setMinimumHeight(self._status.fontMetrics().lineSpacing() * 3)
        layout.addWidget(self._status)

    def sizeHint(self):
        return QSize(self._OW, self._body.sizeHint().height() + 70)

    def _open_social(self, name):
        from actions.open_app import open_app

        self._status.setText(open_app({"app_name": name, "web": True}))


class IntegrationTokenOverlay(_HudOverlay):
    _OW = 420
    _finished = pyqtSignal(str)
    connection_changed = pyqtSignal()
    _parents_loaded = pyqtSignal(object)

    def __init__(self, name, account, open_integrations, parent=None):
        super().__init__(parent)
        self._account = account
        self._name = name
        self._has_token = False
        self._is_text_provider = account in {"groq", "openrouter", "hugging_face"}
        self._uses_api_key = self._is_text_provider or account in {
            "alpha_vantage", "finnhub", "coingecko", "fred", "openrouteservice", "nasa",
        }
        _style_settings_surface(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 13, 16, 13)
        heading = QHBoxLayout()
        heading.addWidget(_dash_label(name, 17), 1)
        heading.addWidget(_dash_button("Back", open_integrations, 30))
        layout.addLayout(heading)

        self._token = QLineEdit()
        self._token.setEchoMode(QLineEdit.EchoMode.Password)
        credential_label = {"coingecko": "Demo API key", "notion": "Integration token",
                            "hugging_face": "Hugging Face access token"}.get(
            account, "API key" if self._uses_api_key else "API token",
        )
        label = _dash_label(credential_label, 11)
        label.setBuddy(self._token)
        self._token.setAccessibleName(label.text())
        self._token.returnPressed.connect(self._save)
        layout.addWidget(label)
        layout.addWidget(self._token)

        buttons = QHBoxLayout()
        self._save_button = _dash_button("Save key" if self._uses_api_key else "Save token", self._save)
        buttons.addWidget(self._save_button)
        self._remove_button = _dash_button("Remove key" if self._uses_api_key else "Remove token", self._remove)
        buttons.addWidget(self._remove_button)
        layout.addLayout(buttons)
        self._check_button = _dash_button("Check connection", self._check_connection)
        layout.addWidget(self._check_button)
        if account == "todoist":
            self._create_button = _dash_button("Add Inbox task", self._add_task)
        elif self._is_text_provider:
            self._create_button = _dash_button(f"Ask {self._name}", self._ask_text_provider)
        elif account == "openrouteservice":
            self._create_button = _dash_button("Find a route", self._find_route)
        elif account == "nasa":
            self._create_button = _dash_button("Look up near-Earth objects", self._nasa_objects)
        elif self._uses_api_key:
            label = {"coingecko": "Look up crypto price", "fred": "Look up economic series"}.get(account, "Look up stock quote")
            self._create_button = _dash_button(label, self._market_quote)
        else:
            self._create_button = _dash_button("Create project", self._create_project)
        layout.addWidget(self._create_button)
        self._search_button = None
        if account == "hugging_face":
            self._search_button = _dash_button("Search Hub models", self._search_hugging_face)
            layout.addWidget(self._search_button)
        self._status = _dash_label("", 11)
        self._status.setWordWrap(True)
        self._status.setMinimumHeight(self._status.fontMetrics().lineSpacing() * 2)
        layout.addWidget(self._status)
        self._set_token_actions_enabled(False)
        self._finished.connect(self._show_operation_result)
        self._parents_loaded.connect(self._choose_project_parent)
        self._load_status()

    def _set_token_actions_enabled(self, enabled):
        self._remove_button.setEnabled(enabled)
        self._check_button.setEnabled(enabled)
        self._create_button.setEnabled(enabled)

    def _load_status(self):
        from core.integration_tokens import token_status

        try:
            saved, verified = token_status(self._account)
        except Exception:
            self._status.setText("Could not read the system credential vault.")
            return
        self._set_token_actions_enabled(saved)
        self._has_token = saved
        self._status.setText("Connection verified." if verified else
                             "Token saved on this device." if saved else "No token saved.")

    def _save(self):
        from core.integration_tokens import save_token

        token = self._token.text().strip()
        if not token or any(char.isspace() for char in token):
            self._status.setText("Enter an API token without spaces.")
            return
        try:
            save_token(self._account, token)
        except Exception:
            self._status.setText("Could not save to the system credential vault.")
            return
        self._token.clear()
        self._has_token = True
        self.connection_changed.emit()
        self._check_connection()

    def _remove(self):
        from core.integration_tokens import remove_token

        try:
            remove_token(self._account)
        except Exception:
            self._status.setText("Could not remove the token from the system credential vault.")
            return
        self._token.clear()
        self._has_token = False
        self._set_token_actions_enabled(False)
        self._status.setText("Token removed.")
        self.connection_changed.emit()

    def _check_connection(self):
        from core.integration_tokens import get_token, record_verification
        from core.productivity_integrations import check_connection

        account = self._account

        def probe():
            if self._is_text_provider:
                return self._text_provider().check_connection()
            if account == "openrouteservice":
                from actions.openrouteservice import check_connection as check_route

                return check_route()
            if account == "nasa":
                from actions.nasa import check_connection as check_nasa

                return check_nasa()
            if self._uses_api_key:
                return self._market_provider().check_connection()
            return check_connection(account)

        def check():
            try:
                token = get_token(account)
            except Exception:
                return "Could not read the system credential vault."
            if not token:
                return "Save a key before checking the connection."
            try:
                verified, message = probe()
            except Exception:
                verified, message = False, "Could not verify the connection."
            try:
                if not record_verification(account, token, bool(verified)):
                    return "The saved key changed. Check the connection again."
            except Exception:
                return "Could not save the verification result to the system credential vault."
            return message if verified else f"Token saved. {message}"

        self._run_operation("Checking connection…", check, connection_check=True)

    def _nasa_objects(self):
        from actions.nasa import lookup

        day, accepted = QInputDialog.getText(self, "NASA NeoWs", "Date YYYY-MM-DD (blank for today)")
        if not accepted:
            return
        content = self.window()._content_sig

        def look_up():
            result = lookup({"mode": "asteroids", "date": day.strip()})
            if result["status"] != "ok":
                return result["message"]
            lines = [f"{result['start_date']} · {result['total_approaches']} recorded approaches"]
            lines.extend(f"{item['name']} · Miss distance {item['miss_distance_km']:,} km"
                         for item in result["objects"])
            if result["total_approaches"] > len(result["objects"]):
                lines.append("Showing the 10 closest approaches.")
            lines.append(result["source_url"])
            content.emit("NASA NeoWs", "\n".join(lines))
            return "Near-Earth objects are in the content panel."

        self._run_operation("Loading NASA objects…", look_up)

    def _find_route(self):
        from actions.openrouteservice import PROFILES, lookup

        start, accepted = QInputDialog.getText(self, self._name, "Start place or latitude, longitude")
        if not accepted or not start.strip():
            return
        destination, accepted = QInputDialog.getText(self, self._name, "Destination or latitude, longitude")
        if not accepted or not destination.strip():
            return
        mode, accepted = QInputDialog.getItem(self, self._name, "Travel mode", list(PROFILES), editable=False)
        if not accepted:
            return
        content = self.window()._content_sig

        def route():
            result = lookup({"start": start, "destination": destination, "profile": PROFILES[mode]})
            if result["status"] != "ok":
                return result["message"]
            first, last = result["start"], result["destination"]
            lines = [f"{mode} · {result['distance_km']} km · about {result['estimated_minutes']} minutes",
                     f"Start: {first['name']}\n{first['map_url']}",
                     f"Destination: {last['name']}\n{last['map_url']}"]
            if result["steps"]:
                lines.append("\n".join(f"{number}. {step}" for number, step in enumerate(result["steps"], 1)))
            if result["steps_truncated"]:
                lines.append("Showing the first 20 directions.")
            lines.append(result["source"])
            content.emit(self._name, "\n\n".join(lines))
            return "Route is in the content panel."

        self._run_operation("Calculating route…", route)

    def _text_provider(self):
        from actions import groq_chat, hugging_face, openrouter_chat

        return {"groq": groq_chat, "hugging_face": hugging_face, "openrouter": openrouter_chat}[self._account]

    def _ask_text_provider(self):
        provider = self._text_provider()
        name = self._name
        prompt, accepted = QInputDialog.getMultiLineText(self, f"Ask {name}", f"Prompt to send to {name}")
        if not accepted or not prompt.strip():
            return
        content = self.window()._content_sig

        def ask():
            result = provider.chat({"prompt": prompt})
            if result["status"] != "ok":
                return result["message"]
            content.emit(name, result["answer"])
            return f"{name} response is in the content panel."

        self._run_operation(f"Waiting for {name}…", ask)

    def _search_hugging_face(self):
        from actions.hugging_face import search

        query, accepted = QInputDialog.getText(self, "Hugging Face", "Model name or keyword")
        if not accepted or not query.strip():
            return
        content = self.window()._content_sig

        def lookup():
            result = search({"query": query})
            if result["status"] != "ok":
                return result["message"]
            if not result["models"]:
                return "No matching Hub models found."
            content.emit("Hugging Face", "\n\n".join(
                f"{model['id']}\n{model['task'] or 'Task unspecified'}\n{model['url']}"
                for model in result["models"]
            ))
            return "Hub search results are in the content panel."

        self._run_operation("Searching the Hub…", lookup)

    def _market_provider(self):
        from actions import alpha_vantage, coingecko, finnhub, fred

        return {"alpha_vantage": alpha_vantage, "coingecko": coingecko, "finnhub": finnhub, "fred": fred}[self._account]

    def _market_quote(self):
        provider = self._market_provider()
        prompt = {"coingecko": "CoinGecko coin ID (e.g. bitcoin)", "fred": "FRED series ID (e.g. FEDFUNDS)"}.get(
            self._account, "Stock ticker",
        )
        symbol, accepted = QInputDialog.getText(self, self._name, prompt)
        if not accepted or not symbol.strip():
            return

        def get_quote():
            if self._account == "fred":
                result = provider.lookup({"mode": "observations", "query": symbol, "count": 5})
                if result["status"] != "ok":
                    return result["message"]
                series = result["series"]
                lines = [series["title"], series["units"] or "", series["url"]]
                lines.extend(
                    f"{item['date']}: {item['value'] if item['value'] is not None else 'Unavailable'}"
                    for item in result["observations"]
                )
                return "\n".join(line for line in lines if line)
            result = provider.lookup({"mode": "quote", "query": symbol})
            if result["status"] != "ok":
                return result["message"]
            quote = result["quote"]
            if "currency" in quote:
                updated = quote["as_of_utc"] or "unavailable"
                return f"{quote['symbol']}: {quote['price']} {quote['currency']}\nAs of: {updated}"
            if "as_of_utc" in quote:
                return f"{quote['symbol']} quote: {quote['price']}\nAs of: {quote['as_of_utc']}"
            return f"{quote['symbol']} closing quote: {quote['price']}\nTrading date: {quote['trading_date'] or 'unavailable'}"

        self._run_operation("Loading data…", get_quote)

    def _add_task(self):
        from core.productivity_integrations import add_inbox_task

        content, accepted = QInputDialog.getText(self, "Add Todoist task", "Task name")
        if accepted and content.strip():
            self._run_operation("Adding task…", lambda: add_inbox_task(content)[1])

    def _create_project(self):
        from core.productivity_integrations import run

        self._set_operation_busy("Loading Notion pages…")

        def worker():
            result = run("notion_list_project_destinations", {})
            try:
                self._parents_loaded.emit(result)
            except RuntimeError:
                pass  # The user navigated away from this panel.

        threading.Thread(target=worker, daemon=True, name="NotionParentPages").start()

    def _choose_project_parent(self, result):
        from core.productivity_integrations import create_notion_project

        if result["status"] != "ok":
            self._show_operation_result(result["message"])
            return
        pages = result["items"]
        if not pages:
            self._show_operation_result("No pages shared. In Notion, open the parent page and add your integration under ••• → Connections.")
            return
        self._show_operation_result("Choose a parent page for the project.")
        choices = {
            f"{index}. {page['title'] or 'Untitled'}" + (" (table)" if page["kind"] == "data_source" else ""): page["id"]
            for index, page in enumerate(pages, 1)
        }
        manual = "Enter another page name or link…"
        choice, accepted = QInputDialog.getItem(
            self, "Create Notion project", "Destination page or table", [*choices, manual], editable=False,
        )
        if not accepted:
            return
        if choice == manual:
            parent, accepted = QInputDialog.getText(self, "Create Notion project", "Parent page name or link")
        else:
            parent = choices[choice]
        if not accepted or not parent.strip():
            return
        title, accepted = QInputDialog.getText(self, "Create Notion project", "New project name")
        if accepted and title.strip():
            self._run_operation("Creating project…", lambda: create_notion_project(parent, title))

    def _set_operation_busy(self, status):
        self._token.setEnabled(False)
        self._save_button.setEnabled(False)
        self._set_token_actions_enabled(False)
        if self._search_button is not None:
            self._search_button.setEnabled(False)
        self._status.setText(status)

    def _run_operation(self, status, action, *, connection_check=False):
        self._set_operation_busy(status)

        def worker():
            message = action()
            try:
                self._finished.emit(message)
                if connection_check:
                    self.connection_changed.emit()
            except RuntimeError:
                pass  # The user navigated away from this panel.

        threading.Thread(target=worker, daemon=True, name="IntegrationOperation").start()

    def _show_operation_result(self, message):
        self._token.setEnabled(True)
        self._save_button.setEnabled(True)
        self._set_token_actions_enabled(self._has_token)
        if self._search_button is not None:
            self._search_button.setEnabled(True)
        self._status.setText(message)


class XIntegrationsOverlay(_HudOverlay):
    _OW = 420

    def __init__(self, run, parent=None):
        super().__init__(parent)
        _style_settings_surface(self)
        layout = QVBoxLayout(self)
        heading = QHBoxLayout()
        heading.addWidget(_dash_label("X Personal", 17), 1)
        heading.addWidget(_dash_button("Close", self.hide, 28))
        layout.addLayout(heading)
        layout.addWidget(_dash_label("Browser-based · manual account access", 10))
        selected = QComboBox()
        selected.addItems(["hybrid", "background", "foreground"])
        from actions.x_personal import BROWSERS, browser_choice, mode
        selected.setCurrentText(mode())
        selected.currentTextChanged.connect(lambda value: show({"action": "set_mode", "mode": value}))
        layout.addWidget(selected)
        browsers = QComboBox()
        for key, label in BROWSERS.items():
            browsers.addItem(label, key)
        browsers.setCurrentIndex(browsers.findData(browser_choice()))
        browsers.currentIndexChanged.connect(lambda index: show({"action": "set_browser", "browser": browsers.itemData(index)}))
        layout.addWidget(browsers)
        self._output = QTextEdit()
        self._output.setReadOnly(True)

        def show(args):
            answer = run(args)
            lines = [answer.get("message", "")]
            if answer.get("info"):
                info = answer["info"]
                lines += [f"Browser: {BROWSERS[answer['browser']]}",
                          f"Isolated Chrome profile exists: {info['profile_created']}", info["authentication"]]
            if answer.get("capabilities"):
                lines += [f"{key}: {value}" for key, value in sorted(answer["capabilities"].items())]
            self._output.setPlainText("\n".join(lines))

        for label, args in (
            ("Connect or reauthenticate", {"action": "open", "page": "login"}),
            ("Open X", {"action": "open", "page": "home"}),
            ("Bring X forward", {"action": "open_foreground", "page": "home"}),
            ("Open manual sign-out", {"action": "open", "page": "logout"}),
            ("Check local profile", {"action": "status"}),
            ("Research watchlists", {"action": "watchlist_list"}),
            ("Research tasks", {"action": "tasks"}),
            ("Capabilities", {"action": "capabilities"}),
        ):
            layout.addWidget(_dash_button(label, lambda _checked=False, data=args: show(data), 28))
        layout.addWidget(self._output)
        show({"action": "status"})


class WhatsAppIntegrationsOverlay(_HudOverlay):
    _OW = 450
    _done = pyqtSignal(object)
    connection_changed = pyqtSignal(object)

    def __init__(self, run, parent=None):
        super().__init__(parent)
        self._run = run
        _style_settings_surface(self)
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(_dash_label("WhatsApp Personal", 17), 1)
        header.addWidget(_dash_button("Close", self.hide, 30))
        layout.addLayout(header)

        from actions.whatsapp_personal import settings
        config = settings()
        self._mode = QComboBox()
        self._mode.addItems(["hybrid", "background", "foreground"])
        self._mode.setCurrentText(config["mode"])
        self._mode.currentTextChanged.connect(lambda value: self._request("set_mode", mode=value))
        layout.addWidget(self._mode)
        for label, operation in (
            ("Check connection", "status"), ("Launch in background", "launch_background"),
            ("Open or link WhatsApp", "open_app"),
            ("Capabilities", "capabilities"), ("Recent tasks", "task_status"),
            ("Pending confirmations", "pending_confirmations"), ("Resume postponed confirmation", "resume_confirmation"),
        ):
            layout.addWidget(_dash_button(label, lambda _checked=False, op=operation: self._request(op), 30))
        self._monitor = _dash_button("Incoming alerts " + ("on" if config["monitor"] else "off"), self._toggle_monitor, 30)
        layout.addWidget(self._monitor)
        from PyQt6.QtWidgets import QCheckBox
        dnd = QCheckBox("Do not disturb for WhatsApp alerts")
        dnd.setChecked(config["dnd"])
        from actions.whatsapp_personal import configure
        dnd.toggled.connect(lambda enabled: configure(dnd=enabled))
        layout.addWidget(dnd)
        self._response = QTextEdit()
        self._response.setReadOnly(True)
        self._response.setMinimumHeight(90)
        layout.addWidget(self._response)
        self._done.connect(self._render)
        self._request("status")

    def _toggle_monitor(self):
        from actions.whatsapp_personal import settings
        self._request("monitor_stop" if settings()["monitor"] else "monitor_start")

    def _request(self, action, **args):
        request = {"action": action, **args}
        def worker():
            try:
                self._done.emit(self._run(request))
            except RuntimeError:
                pass
        threading.Thread(target=worker, daemon=True, name="WhatsAppSettings").start()

    def _render(self, result):
        if not isinstance(result, dict):
            return
        lines = [result.get("message", "")]
        app = result.get("application", {})
        if app:
            self.connection_changed.emit(app)
            lines += [f"Installed: {app.get('installed')} · Version: {app.get('version') or 'unknown'}",
                      f"Running: {app.get('running')} · Accessible windows: {app.get('windows')}",
                      f"Account: {app.get('account')} · Accessibility: {app.get('accessibility')}"]
            if not app.get("accessibility"):
                lines.append("Enable Sierra in macOS Privacy & Security → Accessibility.")
        if result.get("capabilities") and not app:
            lines += [f"{operation}: {value}" for operation, value in sorted(result["capabilities"].items())]
        if result.get("confirmations"):
            data = result["confirmations"]
            lines.append(f"Active: {data.get('active') or 'none'} · Queued: {data.get('queued')} · Postponed: {data.get('postponed')}")
        if result.get("settings"):
            self._monitor.setText("Incoming alerts " + ("on" if result["settings"]["monitor"] else "off"))
        self._response.setPlainText("\n".join(lines))


class GoogleIntegrationsOverlay(_HudOverlay):
    """Manage Google services without putting OAuth data in the model tools."""

    _OW = 630
    _finished = pyqtSignal(str, object)
    changed = pyqtSignal()
    status_changed = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        from core.google_services import registry

        self._google = registry
        _style_settings_surface(self)
        self._finished.connect(self._show_state)
        self._rows = {}
        self._buttons = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 13, 16, 13)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(_dash_label("Integrations · Google", 17), 1)
        head.addWidget(_dash_button("Close", self.hide, 30))
        layout.addLayout(head)
        self._account = _dash_label("Checking the Google connection…", 11)
        layout.addWidget(self._account)

        controls = QHBoxLayout()
        for title, callback in (
            ("Import OAuth JSON", self._import_client),
            ("Connect Google Account", self._connect),
            ("Test connection", self._test),
            ("Disconnect", self._disconnect),
        ):
            button = _dash_button(title, callback, 31)
            self._buttons.append(button)
            controls.addWidget(button)
        self._connect_button = self._buttons[1]
        layout.addLayout(controls)

        scroll = QScrollArea()
        scroll.setMinimumHeight(170)
        scroll.setWidgetResizable(True)
        self._service_scroll = scroll
        scroll.setStyleSheet(_SETTINGS_SCROLL)
        rows = QWidget()
        body = QGridLayout(rows)
        body.setContentsMargins(9, 7, 9, 7)
        body.setHorizontalSpacing(8)
        body.setVerticalSpacing(5)
        body.setColumnStretch(2, 1)
        saved = registry.modes()
        for row, (key, service) in enumerate(registry.SERVICES.items()):
            picker = QComboBox()
            picker.setAccessibleName(f"{service.label} access")
            picker.setStyleSheet(_SETTINGS_COMBO)
            for label, value in (("Disabled", "off"), ("Read only", "read"), ("Read and write", "write")):
                picker.addItem(label, value)
            if key == "drive":
                picker.addItem("Manage entire Drive", "manage")
            picker.setCurrentIndex(max(0, picker.findData(saved.get(key, "off"))))
            status = _dash_label("", 9, "#bdbdbd")
            status.setWordWrap(True)
            body.addWidget(_dash_label(service.label, 11), row, 0)
            body.addWidget(picker, row, 1)
            body.addWidget(status, row, 2)
            self._rows[key] = (picker, status)
        scroll.setWidget(rows)
        layout.addWidget(scroll, 1)

        self._message = _dash_label("", 10, "#bdbdbd")
        self._message.setWordWrap(True)
        layout.addWidget(self._message)
        apply = _dash_button("Apply service access", self._apply, 33)
        self._buttons.append(apply)
        layout.addWidget(apply, alignment=Qt.AlignmentFlag.AlignRight)
        self._work(None)

    def _work(self, action, done=""):
        import threading

        for button in self._buttons:
            button.setEnabled(False)
        for picker, _ in self._rows.values():
            picker.setEnabled(False)
        self._message.setText("Working with Google…")

        def worker():
            message = done
            state = {}
            checks = None
            try:
                if action is not None:
                    checks = action()
            except Exception as error:
                message = self._google.error_message(error)
            try:
                state = self._google.service_status()
                if isinstance(checks, dict):
                    state["checks"] = checks
            except Exception:
                message = "Could not open the system credential vault. Verify that keyring is installed and the vault is unlocked."
            try:
                self._finished.emit(message, state)
            except RuntimeError:
                # The dashboard may have closed while the browser was open.
                return

        threading.Thread(target=worker, daemon=True, name="SierraGoogleSettings").start()

    def focus_service(self, key):
        row = self._rows.get(key)
        if row:
            picker, _ = row
            self._service_scroll.ensureWidgetVisible(picker, 12, 24)
            picker.setFocus(Qt.FocusReason.OtherFocusReason)

    def _show_state(self, message, state):
        self.status_changed.emit({key: value for key, value in state.items()
                                  if key in {"subject", "granted", "checks"}})
        for button in self._buttons:
            button.setEnabled(True)
        for picker, _ in self._rows.values():
            picker.setEnabled(True)
        email = state.get("email")
        self._account.setText(f"Connected · {email}" if email else "No Google account connected")
        self._connect_button.setText("Reconnect" if email else "Connect Google Account")
        self._connect_button.setEnabled(bool(state.get("imported") or state.get("default_client")))
        self._buttons[2].setEnabled(bool(email))
        self._buttons[3].setEnabled(bool(email))
        self._message.setText(message or ("OAuth client imported." if state.get("imported")
                                         else "Default OAuth JSON found. Connect to import it into Keychain."
                                         if state.get("default_client")
                                         else "OAuth JSON not found at ~/.sierra/credentials/google_oauth.json. Import the downloaded JSON."))
        saved = self._google.modes()
        granted = set(state.get("granted", []))
        for key, (_, label) in self._rows.items():
            mode = saved.get(key, "off")
            scopes = self._google.scopes_for(self._google.SERVICES[key], mode)
            status = ("Disabled" if mode == "off" else "Connect account" if not email
                      else "Permission granted" if scopes <= granted else "Reconnect for permissions")
            status = state.get("checks", {}).get(key, status)
            synced = state.get("last_sync", {}).get(key)
            if synced and mode != "off":
                from datetime import datetime
                when = datetime.fromisoformat(synced).astimezone().strftime("%d %b %H:%M")
                status += f" · Last sync {when}"
            label.setText(status)

    def _selection(self):
        return {key: picker.currentData() for key, (picker, _) in self._rows.items()}

    def _save_selection(self):
        try:
            self._google.configure(self._selection())
        except (OSError, ValueError) as error:
            self._message.setText(self._google.error_message(error))
            return False
        self.changed.emit()
        return True

    def _apply(self):
        if self._save_selection():
            self._work(None, "Service access updated. Reconnect if a service needs additional permissions.")

    def _import_client(self):
        from core.google_services.auth import DEFAULT_CLIENT

        directory = DEFAULT_CLIENT.parent if DEFAULT_CLIENT.parent.is_dir() else Path.home() / "Downloads"
        path, _ = QFileDialog.getOpenFileName(self, "Import Google Desktop OAuth JSON", str(directory),
                                              "Google OAuth JSON (*.json)")
        if path:
            self._work(lambda: self._google.auth.import_client(path), "Google Desktop OAuth credentials imported.")

    def _connect(self):
        if self._save_selection():
            scopes = self._google.required_scopes()
            self._work(lambda: self._google.auth.connect(scopes), "Google account connected.")

    def _test(self):
        self._work(self._google.test_connection, "Google account verified. See each service for its API status.")

    def _disconnect(self):
        self._work(self._google.auth.disconnect, "Google account disconnected from SIERRA.")


class ConfirmBanner(_HudOverlay):
    """The gate in front of an action that cannot be taken back.

    The old confirmation was a tool parameter the model filled in itself, which
    means it confirmed its own shutdown requests. This is the interface asking,
    and the answer travels from a human finger to core/confirm.py without the
    model in the loop. Nothing blocks while it is up: the assistant keeps
    talking, so this costs no latency — unlike the old gate, which spent two
    tool round trips on every power command."""

    answered = pyqtSignal(bool)
    _OW = 430

    def __init__(self, title: str, detail: str, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _set_plain_style(self, f"""
            ConfirmBanner {{
                background: rgba(14, 3, 0, 250);
                border: 1px solid {C.ACC};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)

        hdr = QLabel("CONFIRM")
        hdr.setFont(_ui_font(11, QFont.Weight.Bold))
        _set_plain_style(hdr, f"color: {C.ACC}; background: transparent;")
        lay.addWidget(hdr)

        ttl = QLabel(title)
        ttl.setWordWrap(True)
        ttl.setFont(_ui_font(10, QFont.Weight.Bold))
        _set_plain_style(ttl, f"color: {C.TEXT}; background: transparent;")
        lay.addWidget(ttl)

        if detail:
            details = QTextEdit()
            details.setReadOnly(True)
            details.setPlainText(detail)
            details.setFont(_ui_font(8))
            details.setFixedHeight(min(245, max(60, 24 * (len(detail) // 52 + detail.count("\n") + 1))))
            details.setStyleSheet(_SETTINGS_SCROLL + """
                QTextEdit { background: #080808; color: white; border: 1px solid #626262; border-radius: 8px; }
            """)
            lay.addWidget(details)

        row = QHBoxLayout(); row.setSpacing(8)

        yes = QPushButton("▸  CONFIRM")
        yes.setFixedHeight(32)
        yes.setFont(_ui_font(9, QFont.Weight.Bold))
        yes.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_plain_style(yes, f"""
            QPushButton {{ background: transparent; color: {C.ACC};
                border: 1px solid {C.ACC}; border-radius: 3px; }}
            QPushButton:hover {{ background: rgba(255,107,0,40); }}
        """)
        yes.clicked.connect(lambda: self.answered.emit(True))
        row.addWidget(yes)

        no = QPushButton("CANCEL")
        no.setFixedHeight(32)
        no.setFont(_ui_font(9))
        no.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_plain_style(no, f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        no.clicked.connect(lambda: self.answered.emit(False))
        row.addWidget(no)
        lay.addLayout(row)

        # Default focus on CANCEL: if someone hits Enter without reading, the
        # safe answer wins.
        no.setDefault(True)
        no.setFocus()


class AudioDeviceOverlay(_HudOverlay):
    """Choose which microphone SIERRA listens to and which speakers it uses.

    Both audio streams used to open with no `device=` at all, so they always
    took the OS default — which on Windows moves by itself the moment a headset
    is plugged in. 'SIERRA can't hear me' is usually 'SIERRA is listening to the
    webcam'."""

    picked = pyqtSignal()      # emitted after Apply, when something changed
    _OW = 460

    def __init__(self, parent=None):
        super().__init__(parent)
        from core.audio_devices import list_devices, DEFAULT_LABEL
        from memory.config_manager import get_input_device, get_output_device

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _style_settings_surface(self)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        hdr = _dash_label("Audio Devices", 17)
        lay.addWidget(hdr)


        def _row(label: str, kind: str, current: str) -> QComboBox:
            cap = QLabel(label)
            cap.setFont(_ui_font(8))
            _style_settings_label(cap, muted=True)
            lay.addWidget(cap)

            box = QComboBox()
            box.setFont(_ui_font(9))
            box.setFixedHeight(30)
            box.setStyleSheet(_SETTINGS_COMBO)
            # The list is served from a cache warmed on a background thread at
            # startup, so opening this panel never blocks the Qt thread on the
            # host audio API.
            box.addItem(DEFAULT_LABEL, "")
            for name in list_devices(kind):
                box.addItem(name, name)
            idx = box.findData(current) if current else 0
            box.setCurrentIndex(idx if idx >= 0 else 0)
            if current and idx < 0:
                # Saved device is not plugged in right now. Show it rather than
                # silently resetting the user's choice to default.
                box.addItem(f"{current}  (not connected)", current)
                box.setCurrentIndex(box.count() - 1)
            lay.addWidget(box)
            return box

        self._in_box  = _row("MICROPHONE — what SIERRA hears you with",
                             "input", get_input_device())
        lay.addSpacing(4)
        self._out_box = _row("SPEAKERS — what SIERRA talks through",
                             "output", get_output_device())

        note = QLabel("Applying reconnects the session. Your conversation is kept.")
        note.setWordWrap(True)
        note.setFont(_ui_font(7))
        _style_settings_label(note, muted=True)
        lay.addSpacing(6)
        lay.addWidget(note)

        row = QHBoxLayout(); row.setSpacing(8)
        ok = QPushButton("▸  APPLY")
        ok.setFixedHeight(32)
        ok.setFont(_ui_font(9, QFont.Weight.Bold))
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(ok, active=True)
        ok.clicked.connect(self._apply)
        row.addWidget(ok)

        cancel = QPushButton("CLOSE")
        cancel.setFixedHeight(32)
        cancel.setFont(_ui_font(9))
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(cancel)
        cancel.clicked.connect(self.hide)
        row.addWidget(cancel)
        lay.addLayout(row)

    def _apply(self):
        from memory.config_manager import (
            get_input_device, get_output_device,
            save_input_device, save_output_device,
        )
        new_in  = self._in_box.currentData()  or ""
        new_out = self._out_box.currentData() or ""
        changed = (new_in != get_input_device()) or (new_out != get_output_device())
        save_input_device(new_in)
        save_output_device(new_out)
        self.hide()
        # Only rebuild the session if something actually moved — a no-op Apply
        # should not cost a reconnect.
        if changed:
            self.picked.emit()


class MemoryOverlay(_HudOverlay):
    """Everything SIERRA has stored about you, and when it learned it.

    Memory used to be a 2200-character store that deleted its oldest entries
    when full and mentioned it only on stdout. The cap is gone; this panel is
    the other half of that change — a memory you cannot inspect is a memory you
    cannot trust, and 'delete' has to be something the person can do."""

    _OW = 520

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _style_settings_surface(self)
        self.setFixedWidth(self._OW)

        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(20, 16, 20, 16)
        self._lay.setSpacing(5)
        self._rebuild()

    def _clear_layout(self):
        """Take every item out of the layout and detach it from the widget tree
        in this call.

        deleteLater() on its own is not enough: it queues destruction for the
        next event-loop pass, and until then the old rows are still children of
        this widget and still paint — which is what drew half of the previous
        panel over the new one. setParent(None) removes them from the tree now;
        deleteLater() then frees them safely."""
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None:
                # hide() stops it painting in this frame; deleteLater() frees it
                # safely afterwards. setParent(None) would also stop the paint,
                # but it turns the widget into a top-level window for the moment
                # between the two calls, which is not something to leave lying
                # around inside a click handler.
                w.hide()
                w.deleteLater()
                continue
            sub = item.layout()
            if sub is not None:
                while sub.count():
                    si = sub.takeAt(0)
                    sw = si.widget()
                    if sw is not None:
                        sw.hide()
                        sw.deleteLater()
                sub.deleteLater()

    def _settle(self, before):
        """Size the panel to its content, re-centre it, and repaint what the old
        size covered.

        The re-size has to happen here rather than at the end of _rebuild
        because Qt has not polished the freshly-created children at that point,
        so the size hint it would read is the empty-layout one. Measured: a
        first adjustSize() returned 32 px for a panel whose content needed 155,
        and a second call — after the same widgets had been through the event
        loop — returned 155. So this runs twice: once now, once on the next
        turn, from _rebuild.

        The re-centre and the repaint are needed because the overlay is placed
        by hand and is in no layout: shrinking it leaves it off-centre and
        leaves its former pixels on screen, since nothing tells the parent that
        region changed. The repaint has to cover the union of the old and new
        rectangles."""
        self._lay.invalidate()
        self._lay.activate()
        self.updateGeometry()
        self.adjustSize()

        p = self.parentWidget()
        if p is None:
            self.update()
            return
        self.move(max(0, (p.width()  - self.width())  // 2),
                  max(0, (p.height() - self.height()) // 2))
        p.update(before.united(self.geometry()))
        self.update()

    def _rebuild(self):
        before = self.geometry()
        self._clear_layout()

        from memory.memory_manager import all_entries_for_ui

        hdr = _dash_label("What Sierra Remembers", 17)
        self._lay.addWidget(hdr)

        rows = all_entries_for_ui()

        cap = QLabel(f"{len(rows)} stored facts — newest first. "
                     "Saved in Desktop/Sierra Data/Memory. Sierra uses "
                     "remembered facts to personalize Gemini responses.")
        cap.setWordWrap(True)
        cap.setFont(_ui_font(7))
        _style_settings_label(cap, muted=True)
        self._lay.addWidget(cap)

        if not rows:
            empty = QLabel("Nothing stored yet.")
            empty.setFont(_ui_font(9))
            _style_settings_label(empty, muted=True)
            self._lay.addWidget(empty)
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(min(360, 34 * len(rows) + 10))
            scroll.setStyleSheet(_SETTINGS_SCROLL)
            inner = QWidget()
            ilay  = QVBoxLayout(inner)
            ilay.setContentsMargins(6, 6, 6, 6)
            ilay.setSpacing(3)

            for r in rows:
                line = QHBoxLayout(); line.setSpacing(6)
                txt = QLabel(f"<b>{r['key'].replace('_', ' ')}</b> "
                             f"<span style='color:{C.TEXT_MED}'>— {r['value']}</span>")
                txt.setWordWrap(True)
                txt.setFont(_ui_font(8))
                _style_settings_label(txt)
                line.addWidget(txt, 1)

                meta = QLabel(f"{r['category'][:4]} · {r['updated'] or '—'}")
                meta.setFont(_ui_font(7))
                _style_settings_label(meta, muted=True)
                line.addWidget(meta)

                rm = QPushButton("✕")
                rm.setFixedSize(20, 20)
                rm.setFont(_ui_font(8, QFont.Weight.Bold))
                rm.setCursor(Qt.CursorShape.PointingHandCursor)
                rm.setToolTip("Forget this")
                _style_settings_button(rm, compact=True)
                rm.clicked.connect(
                    lambda _=False, c=r["category"], k=r["key"]: self._forget(c, k))
                line.addWidget(rm)

                holder = QWidget()
                holder.setLayout(line)
                ilay.addWidget(holder)

            ilay.addStretch()
            scroll.setWidget(inner)
            self._lay.addWidget(scroll)

        close = QPushButton("CLOSE")
        close.setFixedHeight(30)
        close.setFont(_ui_font(9))
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(close)
        close.clicked.connect(self.hide)
        self._lay.addWidget(close)

        self._settle(before)
        # …and again once Qt has polished the new children, because the size
        # hint is not final until then. Harmless when the first pass already
        # got it right: _settle is idempotent.
        QTimer.singleShot(0, lambda g=before: self._settle(g))

    def _forget(self, category: str, key: str):
        from memory.memory_manager import forget
        forget(key, category)
        # Rebuild on the NEXT event-loop turn, not inside this click handler.
        # The rebuild destroys the very ✕ button that emitted this signal, and
        # Qt is entitled to touch the sender after a slot returns; tearing it
        # down mid-emission is how a widget ends up half-alive on screen.
        QTimer.singleShot(0, self._rebuild)


class ClipboardPanel(QWidget):
    """Floating panel shown when text is copied — offers quick Sierra actions."""

    action_requested = pyqtSignal(str)
    _W, _H = 326, 112

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _set_plain_style(self, f"""
            ClipboardPanel {{
                background: rgba(0, 8, 14, 248);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._W)
        self._clip_text = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 7)
        lay.setSpacing(4)

        hdr = QHBoxLayout(); hdr.setSpacing(4)
        icon_lbl = QLabel("◈  CLIPBOARD DETECTED")
        icon_lbl.setFont(_ui_font(7, QFont.Weight.Bold))
        _set_plain_style(icon_lbl, f"color: {C.ACC2}; background: transparent;")
        hdr.addWidget(icon_lbl); hdr.addStretch()
        x_btn = QPushButton("✕")
        x_btn.setFixedSize(16, 16)
        x_btn.setFont(_ui_font(8))
        _set_plain_style(x_btn, f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        x_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        x_btn.clicked.connect(self.hide)
        hdr.addWidget(x_btn)
        lay.addLayout(hdr)

        self._preview = QLabel()
        self._preview.setFont(_ui_font(8))
        _set_plain_style(self._preview, f"""
            color: {C.TEXT}; background: {C.PANEL2};
            border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 6px;
        """)
        self._preview.setWordWrap(False)
        self._preview.setFixedHeight(28)
        lay.addWidget(self._preview)

        btn_row = QHBoxLayout(); btn_row.setSpacing(4)
        _bs = (f"QPushButton {{ background: {C.PANEL2}; color: {C.TEXT_MED}; "
               f"border: 1px solid {C.BORDER}; border-radius: 2px; }}"
               f"QPushButton:hover {{ color: {C.PRI}; border-color: {C.BORDER_B}; }}")
        for label, cmd_fmt in [
            ("TRANSLATE", "Translate this text to English: {text}"),
            ("SUMMARISE", "Summarise this: {text}"),
            ("EXPLAIN",   "Explain this: {text}"),
            ("FIX",       "Fix grammar and spelling: {text}"),
        ]:
            b = QPushButton(label)
            b.setFixedHeight(22)
            b.setFont(_ui_font(7, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            _set_plain_style(b, _bs)
            b.clicked.connect(lambda _, c=cmd_fmt: self._trigger(c))
            btn_row.addWidget(b)
        lay.addLayout(btn_row)

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.hide)
        self.hide()

    def _trigger(self, cmd_fmt: str):
        if self._clip_text:
            self.action_requested.emit(cmd_fmt.format(text=self._clip_text[:800]))
        self.hide()

    def show_clipboard(self, text: str):
        self._clip_text = text
        preview = text[:58].replace('\n', ' ')
        if len(text) > 58:
            preview += "…"
        self._preview.setText(f'"{preview}"')
        self.show(); self.raise_()
        self._dismiss_timer.start(8000)


class PluginSettingsOverlay(QWidget):
    """Floating overlay — renders per-plugin settings forms.

    Fully generic: it iterates the settings schemas a plugin declared via its
    PLUGIN_SETTINGS constant (delivered by PluginRegistry.settings_schemas) and
    builds a form for each. It knows NOTHING about any specific plugin, so the
    core stays clean and plugins remain pure drop-in — install a plugin that
    declares fields (e.g. the 3D-printer suite) and its section appears here;
    install none and this panel simply says there's nothing to configure.
    """

    _test_done = pyqtSignal(str, bool, str)   # namespace, ok, message
    _OW = 460

    def __init__(self, sections: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _style_settings_surface(self)
        self._sections = sections or []
        self._widgets: dict[tuple, object] = {}    # (namespace, key) -> input widget
        self._types:   dict[tuple, str]    = {}     # (namespace, key) -> field type
        self._status_labels: dict[str, QLabel] = {} # namespace -> status QLabel
        self._test_done.connect(self._on_test_done)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 16, 22, 16)
        root.setSpacing(8)

        root.addWidget(_dash_label("Plugin Settings", 17))


        if not self._sections:
            root.addWidget(self._lbl(
                "No configurable plugins are installed.\nDrop a plugin that needs "
                "settings (like the 3D-printer suite) into the plugins folder and "
                "it will show up here.", 9, color=C.TEXT_DIM))
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setStyleSheet(_SETTINGS_SCROLL)
            inner = QWidget()
            inner.setStyleSheet("background: #080808;")
            form = QVBoxLayout(inner)
            form.setContentsMargins(0, 0, 6, 0)
            form.setSpacing(6)
            for sec in self._sections:
                self._build_section(form, sec)
            form.addStretch(1)
            scroll.setWidget(inner)
            root.addWidget(scroll, 1)

        # ── bottom buttons ───────────────────────────────────────────────────
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)
        if self._sections:
            save_btn = QPushButton("▸  SAVE")
            save_btn.setFixedHeight(34)
            save_btn.setFont(_ui_font(9, QFont.Weight.Bold))
            save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            _style_settings_button(save_btn, active=True)
            save_btn.clicked.connect(self._save_all)
            btn_row.addWidget(save_btn)

        close_btn = QPushButton("CLOSE")
        close_btn.setFixedHeight(34)
        close_btn.setFont(_ui_font(9))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(close_btn)
        close_btn.clicked.connect(self.hide)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

    # ── helpers ───────────────────────────────────────────────────────────────
    def _lbl(self, txt, fs=9, bold=False, color=C.PRI,
             align=Qt.AlignmentFlag.AlignLeft):
        w = QLabel(txt); w.setAlignment(align); w.setWordWrap(True)
        w.setFont(_ui_font(fs,
                        QFont.Weight.Bold if bold else QFont.Weight.Normal))
        _style_settings_label(w)
        return w

    def _build_section(self, form: QVBoxLayout, sec: dict):
        ns     = sec.get("namespace") or sec.get("plugin") or "plugin"
        title  = sec.get("title") or ns
        fields = sec.get("fields") or []
        values = sec.get("values") or {}

        form.addSpacing(4)
        form.addWidget(self._lbl(title, 10, True, C.PRI))

        for field in fields:
            if not isinstance(field, dict) or not field.get("key"):
                continue
            key   = field["key"]
            ftype = (field.get("type") or "text").lower()
            label = field.get("label") or key
            default = field.get("default")
            stored  = values.get(key, default)

            form.addWidget(self._lbl(label.upper(), 8, color=C.TEXT_DIM))

            if ftype == "choice":
                w = QComboBox()
                w.addItems([str(o) for o in field.get("options", [])])
                w.setFont(_ui_font(9))
                w.setFixedHeight(30)
                w.setStyleSheet(_SETTINGS_COMBO)
                if stored is not None:
                    w.setCurrentText(str(stored))
            elif ftype == "toggle":
                w = QPushButton()
                w.setCheckable(True)
                w.setChecked(bool(stored))
                w.setFixedHeight(28)
                w.setFont(_ui_font(8, QFont.Weight.Bold))
                w.setCursor(Qt.CursorShape.PointingHandCursor)
                self._style_toggle(w)
                w.toggled.connect(lambda _=False, b=w: self._style_toggle(b))
            else:  # text / password
                w = QLineEdit("" if stored is None else str(stored))
                w.setFont(_ui_font(10))
                w.setFixedHeight(30)
                w.setStyleSheet(_DASH_INPUT)
                if field.get("placeholder"):
                    w.setPlaceholderText(str(field["placeholder"]))
                if ftype == "password":
                    w.setEchoMode(QLineEdit.EchoMode.Password)

            self._widgets[(ns, key)] = w
            self._types[(ns, key)]   = ftype
            form.addWidget(w)

        # optional test/connect action button + status line
        action = sec.get("action")
        if isinstance(action, dict) and callable(action.get("run")):
            form.addSpacing(2)
            ab = QPushButton(str(action.get("label") or "TEST"))
            ab.setFixedHeight(30)
            ab.setFont(_ui_font(8, QFont.Weight.Bold))
            ab.setCursor(Qt.CursorShape.PointingHandCursor)
            _style_settings_button(ab, active=True)
            ab.clicked.connect(lambda _=False, n=ns: self._run_action(n))
            form.addWidget(ab)

        status = self._lbl("", 8, color=C.TEXT_DIM)
        self._status_labels[ns] = status
        form.addWidget(status)


    def _style_toggle(self, btn: QPushButton):
        on = btn.isChecked()
        btn.setText("ON" if on else "OFF")
        _style_settings_button(btn)

    def _gather(self, ns: str) -> dict:
        out = {}
        for (n, key), w in self._widgets.items():
            if n != ns:
                continue
            t = self._types.get((n, key), "text")
            if t == "choice":
                out[key] = w.currentText()
            elif t == "toggle":
                out[key] = w.isChecked()
            else:
                out[key] = w.text().strip()
        return out

    def _save_ns(self, ns: str):
        from memory.config_manager import save_plugin_config
        save_plugin_config(ns, self._gather(ns))

    def _save_all(self):
        for sec in self._sections:
            ns = sec.get("namespace") or sec.get("plugin")
            if ns:
                self._save_ns(ns)
                lbl = self._status_labels.get(ns)
                if lbl:
                    lbl.setText("Saved ✓")
                    _style_settings_label(lbl)

    def _run_action(self, ns: str):
        sec = next((s for s in self._sections
                    if (s.get("namespace") or s.get("plugin")) == ns), None)
        if not sec:
            return
        run_fn = (sec.get("action") or {}).get("run")
        if not callable(run_fn):
            return
        self._save_ns(ns)                 # persist what the user typed before testing
        values = self._gather(ns)
        lbl = self._status_labels.get(ns)
        if lbl:
            lbl.setText("Testing…")
            _style_settings_label(lbl, muted=True)

        def worker():
            try:
                res = run_fn(values)
                if isinstance(res, tuple) and len(res) == 2:
                    ok, msg = bool(res[0]), str(res[1])
                else:
                    ok, msg = bool(res), str(res)
            except Exception as e:
                ok, msg = False, str(e)
            try:
                self._test_done.emit(ns, ok, msg)
            except RuntimeError:
                # Another settings panel may have replaced this form during the test.
                return

        threading.Thread(target=worker, daemon=True).start()

    def _on_test_done(self, ns: str, ok: bool, msg: str):
        lbl = self._status_labels.get(ns)
        if not lbl:
            return
        lbl.setText(msg if ok else f"Test failed — {msg}")
        _style_settings_label(lbl)


def _join_mac_spaces(widget):
    if sys.platform != "darwin" or QApplication.platformName() != "cocoa":
        return

    try:
        import AppKit
        import objc
    except ImportError:
        return

    # The Cocoa Qt backend returns an NSView pointer from winId().
    view = objc.objc_object(c_void_p=int(widget.winId()))
    window = view.window()
    if window is None:
        return

    # Qt's tool and popup windows default to MoveToActiveSpace, which is
    # mutually exclusive with CanJoinAllSpaces.
    behavior = window.collectionBehavior()
    behavior &= ~(AppKit.NSWindowCollectionBehaviorMoveToActiveSpace
                  | AppKit.NSWindowCollectionBehaviorFullScreenPrimary
                  | AppKit.NSWindowCollectionBehaviorFullScreenNone)
    behavior |= (AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                 | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary)
    if AppKit.NSAppKitVersionNumber >= AppKit.NSAppKitVersionNumber13_0:
        join_apps = getattr(AppKit, "NSWindowCollectionBehaviorCanJoinAllApplications", 0)
        if join_apps:
            behavior &= ~(AppKit.NSWindowCollectionBehaviorPrimary | AppKit.NSWindowCollectionBehaviorAuxiliary)
            behavior |= join_apps
    window.setCollectionBehavior_(behavior)


class _FloatingControlsMenu(QMenu):
    def showEvent(self, event):
        _join_mac_spaces(self)
        super().showEvent(event)


class MiniAssistantIcon(QWidget):
    """Floating shortcut to Sierra's privacy controls and dashboard."""

    _SIZE = 48

    def __init__(self, window: "MainWindow"):
        super().__init__(None)
        self._window = window
        self._state = "SLEEPING"
        self._drag_offset = None
        self._press_pos = None
        self._dragged = False
        self._logo = window.windowIcon()
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(self._SIZE, self._SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Sierra quick controls")

        self._move_to_corner()

    def _move_to_corner(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(area.right() - self._SIZE - 20,
                  area.bottom() - self._SIZE - 20)

    def set_state(self, state: str):
        self._state = str(state or "LISTENING").upper()
        self.setVisible(self._window._ready)
        self.setToolTip(f"SIERRA · {self._state} · click for quick controls")

    def showEvent(self, event):
        _join_mac_spaces(self)
        super().showEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.GlobalColor.black)
        painter.setPen(QPen(QColor("#737373"), 1.0))
        painter.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        self._logo.paint(painter, self.rect().adjusted(8, 8, -8, -8))

    def _show_quick_controls(self):
        menu = self._new_menu()
        row = QWidget(menu)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        row.setStyleSheet(
            "QPushButton { background: #191919; border: 1px solid #555; border-radius: 9px; }"
            "QPushButton:hover, QPushButton:focus { background: #333; border-color: #aaa; }"
            "QPushButton:checked { border-color: #5fd18a; }"
            "QPushButton#quickMute:checked { border-color: #f2ad55; }"
        )
        for label, button, unchecked, checked in (
            ("Mute microphone", self._window._header_mic, "mic", "mic_off"),
            ("Camera", self._window._header_camera, "camera_off", "camera"),
            ("Screen sharing", self._window._header_screen, "screen_off", "screen"),
            ("Open Sierra dashboard", None, "dashboard", "dashboard"),
        ):
            control = QPushButton(row)
            control.setFixedSize(38, 38)
            control.setIconSize(QSize(22, 22))
            control.setAccessibleName(label)
            control.setToolTip(button.toolTip() if button is not None else label)
            control.setCursor(Qt.CursorShape.PointingHandCursor)
            control.setIcon(_dash_icon(unchecked))
            if button is None:
                control.clicked.connect(menu.close)
                control.clicked.connect(self._open_controls)
            else:
                if button is self._window._header_mic:
                    control.setObjectName("quickMute")
                off_icon, on_icon = _dash_icon(unchecked), _dash_icon(checked)
                control.setCheckable(True)
                control.toggled.connect(
                    lambda active, item=control, off=off_icon, on=on_icon: item.setIcon(on if active else off)
                )
                control.setChecked(button.isChecked())
                control.setEnabled(button.isEnabled())
                button.toggled.connect(control.setChecked)
                control.clicked.connect(button.click)
                control.clicked.connect(menu.close)
            layout.addWidget(control)

        action = QWidgetAction(menu)
        action.setDefaultWidget(row)
        menu.addAction(action)
        size = menu.sizeHint()
        anchor = self.mapToGlobal(QPoint(self.width() - size.width(), -size.height() - 6))
        menu.exec(anchor)
        menu.deleteLater()

    def _open_controls(self):
        self._window.showNormal()
        self._window.raise_()
        self._window.activateWindow()

    def _open_settings(self):
        self._window.showNormal()
        self._window.raise_()
        self._window.activateWindow()
        QTimer.singleShot(0, lambda: self._window._toggle_drawer(True))

    def _new_menu(self):
        menu = _FloatingControlsMenu(self)
        _set_plain_style(menu,
            f"QMenu {{ background: {C.PANEL}; color: {C.TEXT}; "
            f"border: 1px solid {C.BORDER_B}; padding: 5px; }}"
            f"QMenu::item {{ padding: 7px 20px; }}"
            f"QMenu::item:selected {{ background: {C.PRI_GHO}; color: {C.PRI}; }}"
        )
        return menu

    def _show_menu(self, pos):
        menu = self._new_menu()
        menu.addAction("Open SIERRA controls", self._open_controls)
        menu.addAction("Settings", self._open_settings)

        wake_state = self._window.wake_get_state() if self._window.wake_get_state else {}
        menu.addAction(
            "Sleep SIERRA" if wake_state.get("awake", True) else "Wake SIERRA",
            self._window._tap_wake_manual,
        )

        if self._window.isVisible():
            menu.addAction("Hide large window", self._window.hide)

        menu.addSeparator()
        menu.addAction("Exit SIERRA", QApplication.quit)
        menu.exec(pos)
        menu.deleteLater()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self._show_menu(event.globalPosition().toPoint())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._drag_offset = self._press_pos - self.frameGeometry().topLeft()
            self._dragged = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if (event.globalPosition().toPoint() - self._press_pos).manhattanLength() > QApplication.startDragDistance():
                self._dragged = True
            if self._dragged:
                self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            clicked = self._press_pos is not None and not self._dragged
            self._drag_offset = None
            self._press_pos = None
            if clicked:
                self._show_quick_controls()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class MainWindow(QMainWindow):
    _quit_sig = pyqtSignal()
    _local_alert_sig = pyqtSignal(str, str)
    _log_sig        = pyqtSignal(str)
    _state_sig      = pyqtSignal(str)
    _task_progress_sig = pyqtSignal(object)
    _notice_sig = pyqtSignal(object, object)
    _content_sig    = pyqtSignal(str, str)   # (title, text) — thread-safe content display
    _trading_refresh_sig = pyqtSignal(str)
    _trading_screen_sig = pyqtSignal(object, object)
    _reconfig_sig   = pyqtSignal()           # trigger setup overlay from any thread
    _cam_upload_sig = pyqtSignal(bool)
    _clipboard_sig  = pyqtSignal(str)        # clipboard text changed (thread-safe)
    _confirm_sig    = pyqtSignal(str, str, object)   # (title, detail) — irreversible-action gate
    _confirm_hide_sig = pyqtSignal()
    _screen_privacy_clear_sig = pyqtSignal(object)
    _wake_dl_sig    = pyqtSignal(bool, str)  # wake-word install finished (ok, message)
    _quiz_sig       = pyqtSignal(str, object, object)  # (topic, questions, grader)
    _quiz_hide_sig  = pyqtSignal()
    _review_sig     = pyqtSignal(str, str, object, object)  # document review payload

    def __init__(self, face_path: str):
        super().__init__()
        self._face_path = face_path
        self._mini_icon: MiniAssistantIcon | None = None

        # Load customization from config
        _cfg = _read_full_config()
        self._assistant_name: str = (_cfg.get("assistant_name") or "SIERRA").strip()
        _display = self._assistant_name.upper()

        self.setWindowTitle(f"{_display} — {APP_VERSION}")
        self.setWindowIcon(_sierra_icon())
        self.setMinimumSize(_MIN_W, _MIN_H)
        self.resize(_DEFAULT_W, _DEFAULT_H)

        screen = QApplication.primaryScreen().availableGeometry()
        self.move(
            (screen.width()  - _DEFAULT_W) // 2,
            (screen.height() - _DEFAULT_H) // 2,
        )

        self.on_action_history = None
        self.on_undo_last = None
        self.on_text_command   = None
        self.on_voice_change   = None   # callable: () -> None — rebuild session with new voice
        self.on_camera_toggle  = None   # callable: (enabled: bool) -> None
        self.on_screen_toggle = None
        self.on_google_integrations_change = None
        self.on_whatsapp_integrations = None
        self.on_x_integrations = None
        self.on_audio_device_change = None  # callable: () -> None — reopen audio streams
        self._confirm_overlay  = None   # live ConfirmBanner, if one is on screen
        self.get_plugins       = None   # callable: () -> list[dict], set by SierraLive
        self.get_plugin_settings = None # callable: () -> list[dict] settings schemas, set by SierraLive
        self.on_wake_toggle    = None   # callable: (enable: bool) -> str, set by SierraLive
        self.on_wake_manual    = None   # callable: () -> None — manual sleep/wake
        self.on_push_to_talk   = None   # callable: (enable: bool) -> str scope
        self.ptt_hold          = None   # callable: (held: bool) -> None — windowed chord
        self.wake_get_state    = None   # callable: () -> dict {enabled, awake, ready}
        self._muted            = False
        self._current_file: str | None = None
        self._settings_overlay: QWidget | None = None

        central = QWidget()
        _set_plain_style(central, f"background: {C.BG};")
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        portrait = QPixmap(str(PARTICLE_PORTRAIT))
        shell = WorkspaceBackground(portrait)
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(14, 12, 14, 10)
        shell_layout.setSpacing(14)
        shell_layout.addWidget(self._build_header())

        columns = QHBoxLayout()
        columns.setSpacing(10)
        shell_layout.addLayout(columns, 1)
        self._left_panel = self._build_left_panel()
        columns.addWidget(self._left_panel)
        workspace = QVBoxLayout()
        workspace.setSpacing(8)
        columns.addLayout(workspace, 1)
        self._tool_rail = self._build_tool_rail()
        columns.addWidget(self._tool_rail)
        from ui_task_progress import TaskProgressCard

        self._task_progress = TaskProgressCard()
        self._task_progress_sig.connect(self._task_progress.update_task)
        workspace.addWidget(self._task_progress)
        self._workspace_pages = QStackedWidget()
        self._workspace_pages.setProperty("workspaceBackdrop", True)
        self._dashboard_page = QWidget()
        self._dashboard_page.setProperty("workspaceBackdrop", True)
        self._dashboard_layout = QHBoxLayout(self._dashboard_page)
        self._dashboard_layout.setSpacing(10)
        dashboard_center = QVBoxLayout()
        dashboard_center.setSpacing(8)
        self._dashboard_layout.addLayout(dashboard_center, 1)

        # Center column: HUD + resizable content panel via QSplitter
        self.hud = SierraStatus(show_wave=portrait.isNull())
        self.hud.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._content_panel = self._build_content_panel()
        self._quiz_panel = self._build_quiz_panel()

        preview = _dash_card("CameraPreview")
        preview_layout = QVBoxLayout(preview)
        preview_header = QHBoxLayout()
        preview_header.addWidget(_dash_label("◈  CAMERA FEED", 11))
        preview_header.addStretch()
        self._camera_analyze_btn = _dash_button(
            "Analyze with Gemini", self._request_camera_analysis, 28,
            "Send one full camera frame to Gemini for analysis",
        )
        self._camera_analyze_btn.setEnabled(False)
        preview_header.addWidget(self._camera_analyze_btn)
        preview_header.addWidget(_dash_button("×  Close", self.stop_camera_stream, 28))
        preview_layout.addLayout(preview_header)
        self._camera_image = _dash_label("Waiting for camera frames…", 11, "#bdbdbd")
        self._camera_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._camera_image.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        preview_layout.addWidget(self._camera_image, 1)
        self._camera_stack = QStackedWidget()
        self._camera_stack.setProperty("workspaceBackdrop", True)
        self._camera_stack.addWidget(self.hud)
        self._camera_stack.addWidget(preview)
        self._preview_sample = None

        self._center_split = QSplitter(Qt.Orientation.Vertical)
        self._center_split.setProperty("workspaceBackdrop", True)
        self._center_split.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        _set_plain_style(self._center_split, f"""
            QSplitter::handle {{
                background: {C.BORDER};
                height: 4px;
            }}
            QSplitter::handle:hover {{
                background: {C.PRI_DIM};
            }}
        """)
        self._center_split.addWidget(self._camera_stack)
        self._center_split.addWidget(self._content_panel)
        self._center_split.addWidget(self._quiz_panel)
        self._center_split.setStretchFactor(0, 3)
        self._center_split.setStretchFactor(1, 1)
        self._center_split.setCollapsible(0, False)
        dashboard_center.addWidget(self._center_split, 1)

        self._right_panel = self._build_right_panel()
        self._dashboard_layout.addWidget(self._right_panel)
        self._command_bar = self._build_command_bar()
        command_row = QHBoxLayout()
        command_row.addStretch(1)
        command_row.addWidget(self._command_bar, 100)
        command_row.addStretch(1)
        dashboard_center.addLayout(command_row)
        self._set_dashboard_drawer(None)

        from ui_connections import ConnectionsWorkspace

        self._connections_workspace = ConnectionsWorkspace(
            _OS == "Darwin", self._open_connection_entry, self._open_integration_tools,
            logo=self.windowIcon(),
        )
        self._workspace_pages.addWidget(self._dashboard_page)
        self._workspace_pages.addWidget(self._connections_workspace)
        self._connections_workspace.view_changed.connect(self._select_workspace_button)
        workspace.addWidget(self._workspace_pages, 1)
        root.addWidget(shell, 1)
        root.addWidget(self._build_footer())

        # Quick-access drawer (floating overlay, built after central widget layout is done)
        self._quick_drawer = self._build_quick_drawer()
        self._update_autostart_btn(self._check_autostart())
        from memory.config_manager import get_brief_enabled as _gbe
        self._update_brief_btn(_gbe())

        self._clock_tmr = QTimer(self)
        self._clock_tmr.timeout.connect(self._tick_clock)
        self._clock_tmr.start(1000)
        self._tick_clock()

        # Metric update timer
        self._metric_tmr = QTimer(self)
        self._metric_tmr.timeout.connect(self._update_metrics)
        self._metric_tmr.start(2000)
        self._update_metrics()

        self._log_sig.connect(self._log.append_log)
        self._notice_sig.connect(self._accept_notice)
        self._local_alert_sig.connect(self._show_local_notification)
        self._state_sig.connect(self._apply_state)
        self._content_sig.connect(self._show_content)
        self._trading_refresh_sig.connect(self._refresh_trading_intelligence)
        self._trading_screen_sig.connect(self._show_trading_screen)
        self._screen_privacy_clear_sig.connect(self._clear_private_screen_content)
        self._reconfig_sig.connect(self._show_setup)
        self._confirm_sig.connect(self._show_confirm_banner)
        self._confirm_hide_sig.connect(self._hide_confirm_banner)
        self._cam_upload_sig.connect(self._camera_upload_status)
        self._clipboard_sig.connect(self._show_clipboard_panel)
        self._wake_dl_sig.connect(self._on_wake_install_done)
        self._quiz_sig.connect(self._show_quiz)
        self._quiz_hide_sig.connect(self._hide_quiz)
        self._review_sig.connect(self._show_review)
        self._cam_status_timer = QTimer(self)
        self._cam_status_timer.timeout.connect(self._sync_camera_status)

        # Clipboard panel (child of central widget, bottom-center)
        self._clipboard_panel = ClipboardPanel(self.centralWidget())
        self._clipboard_panel.action_requested.connect(self._on_clipboard_action)
        QApplication.clipboard().dataChanged.connect(self._on_clipboard_changed)

        self._overlay: SetupOverlay | None = None
        self._ready = self._check_config()
        if not self._ready:
            self._show_setup()
        else:
            from memory.config_manager import (
                get_autostart_initialized, save_autostart_initialized,
            )
            if not get_autostart_initialized():
                # Apply the requested first-run startup behavior once. Later
                # changes from the AUTO-START button are respected.
                if not self._check_autostart():
                    self._toggle_autostart()
                else:
                    save_autostart_initialized()
            self._repair_windows_autostart()

        sc_mute = QShortcut(QKeySequence("F4"), self)
        sc_mute.activated.connect(self._toggle_mute)
        sc_full = QShortcut(QKeySequence("F11"), self)
        sc_full.activated.connect(self._toggle_fullscreen)

    def stop_camera_stream(self) -> None:
        from core.camera_service import camera_service

        def on_revoked():
            self._cam_status_timer.stop()
            self._camera_stack.setCurrentIndex(0)
            self._camera_image.clear()
            self._camera_analyze_btn.setEnabled(False)
            self._preview_sample = None
            self._update_camera_button(False)
            if self.on_camera_toggle:
                self.on_camera_toggle(False)

        camera_service.stop(on_revoked)

    def _sync_camera_status(self):
        from core.camera_service import camera_service

        if not camera_service.active:
            self.stop_camera_stream()
            if camera_service.error:
                self._log.append_log(f"SYS: {camera_service.error}")
                self._header_camera.setToolTip(camera_service.error)
            return
        sample = camera_service.preview()
        self._camera_analyze_btn.setEnabled(sample is not None)
        if sample is None:
            self._preview_sample = None
            self._camera_image.setText("Waiting for a fresh camera frame…")
            return
        stamp, frame = sample
        size = self._camera_image.size()
        if self._preview_sample == (stamp, size) or not self.isVisible() or self.isMinimized():
            return
        self._preview_sample = (stamp, size)
        height, width = frame.shape[:2]
        image = QImage(frame.data, width, height, frame.strides[0], QImage.Format.Format_BGR888)
        self._camera_image.setPixmap(QPixmap.fromImage(image).scaled(
            size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
        ))

    def _request_camera_analysis(self):
        if self.on_text_command:
            threading.Thread(
                target=self.on_text_command, args=("/camera analyze",),
                kwargs={"manual": True}, daemon=True,
            ).start()

    def _camera_upload_status(self, sending):
        from core.camera_service import camera_service

        self._update_camera_button(camera_service.active)
        if sending and camera_service.active:
            self._header_camera.setStyleSheet(
                _RAIL_BUTTON + " QPushButton:checked { border-color: #f2ad55; }"
            )
            self._header_camera.setToolTip("Sending one full camera frame to Gemini")

    def _update_camera_button(self, enabled: bool) -> None:
        button = getattr(self, "_header_camera", None)
        if button is None:
            return
        button.setChecked(bool(enabled))
        button.setIcon(_dash_icon("camera" if enabled else "camera_off"))
        button.setStyleSheet(_RAIL_BUTTON + " QPushButton:checked { border-color: #5fd18a; }"
                             if enabled else _RAIL_BUTTON)
        button.setToolTip("Camera on — visual analysis requests can send one frame to Gemini"
                          if enabled else "Camera off — click to enable")

    def _toggle_camera(self) -> None:
        if not self._header_camera.isChecked():
            self.stop_camera_stream()
            return
        from core.camera_service import camera_service

        try:
            camera_service.enable_from_toggle()
        except Exception as exc:
            self._log.append_log(f"SYS: Camera unavailable — {exc}")
        self._update_camera_button(camera_service.active)
        if camera_service.active:
            if self._workspace_pages.currentWidget() is not self._dashboard_page:
                self._show_workspace("Dashboard")
            self._camera_image.setText("Waiting for camera frames…")
            self._camera_stack.setCurrentIndex(1)
            self._cam_status_timer.start(67)

    def _toggle_screen_sharing(self):
        from core.screen_privacy import access

        enabled = self._header_screen.isChecked()
        access.set_from_dashboard(enabled)
        self._trading_screen_identity = None
        if not enabled and self._content_title_lbl.text() == "TRADING SCREEN":
            self._content_display.clear()
            self._dismiss_content()
        self._header_screen.setIcon(_dash_icon("screen" if enabled else "screen_off"))
        self._header_screen.setToolTip(
            "Screen sharing ON · visible desktop content may go to Gemini while awake"
            if enabled else "Screen sharing OFF · click to enable"
        )
        style = _RAIL_BUTTON
        if enabled:
            style += " QPushButton:checked { border-color: #5fd18a; }"
        self._header_screen.setStyleSheet(style)
        self._log.append_log("SYS: Screen sharing enabled. Visible desktop content may be sent to Gemini."
                             if enabled else "SYS: Screen sharing disabled.")
        if self.on_screen_toggle:
            self.on_screen_toggle(enabled)

    @staticmethod
    def _build_sierra_icon(out_path: Path) -> bool:
        """Package the supplied portrait as a multi-resolution desktop icon."""
        try:
            from PIL import Image, ImageDraw, ImageOps
        except ImportError:
            return False

        try:
            with Image.open(SIERRA_LOGO) as source:
                frame = ImageOps.fit(ImageOps.exif_transpose(source), (512, 512),
                                     Image.Resampling.LANCZOS, bleed=.06, centering=(.5, .43))
            alpha = Image.new("L", frame.size)
            ImageDraw.Draw(alpha).rounded_rectangle((0, 0, 511, 511), radius=99, fill=255)
            frame.putalpha(alpha)
            frame.save(out_path, format="ICO",
                       sizes=[(size, size) for size in (16, 24, 32, 48, 64, 128, 256)])
        except OSError as exc:
            print(f"[Shortcut] Icon generation failed: {exc}")
            return False
        return True

    @staticmethod
    def _create_lnk_windows(lnk: str, target: str, args: str,
                             work_dir: str, icon_loc: str) -> None:
        """
        Create a Windows .lnk shortcut WITHOUT launching PowerShell or cmd.
        Tries win32com (pywin32) first; falls back to wscript.exe + VBScript.
        wscript.exe is a GUI-mode host — it never opens a console window.
        """
        # ── Option 1: pywin32 (pure Python COM, zero subprocess) ──────────
        try:
            from win32com.client import Dispatch   # type: ignore
            sh = Dispatch("WScript.Shell")
            sc = sh.CreateShortCut(lnk)
            sc.TargetPath       = target
            sc.Arguments        = f'"{args}"'
            sc.WorkingDirectory = work_dir
            sc.Description      = "Sierra AI Assistant"
            sc.IconLocation     = icon_loc
            sc.save()
            return
        except ImportError:
            pass

        # ── Option 2: wscript.exe + VBScript (always available on Windows,
        #    GUI-mode executable — never opens a console window) ────────────
        vbs = "\n".join([
            'Set ws = CreateObject("WScript.Shell")',
            f'Set sc = ws.CreateShortcut("{lnk}")',
            f'sc.TargetPath = "{target}"',
            f'sc.Arguments = Chr(34) & "{args}" & Chr(34)',
            f'sc.WorkingDirectory = "{work_dir}"',
            'sc.Description = "Sierra AI Assistant"',
            f'sc.IconLocation = "{icon_loc}"',
            'sc.Save',
        ])
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".vbs")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(vbs)
            proc = subprocess.Popen(
                ["wscript.exe", "/nologo", tmp],
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW,
            )
            proc.wait(timeout=10)
        finally:
            try:
                os.unlink(tmp)
            except Exception:
                pass

    @staticmethod
    def _get_desktop_dir() -> Path:
        """
        Resolve the user's REAL desktop directory instead of assuming
        ~/Desktop, which breaks when:
          • OneDrive "Known Folder Move" relocates the desktop
            (C:/Users/x/OneDrive/Desktop) — very common on Win 10/11;
          • the XDG desktop is localized on Linux (~/Masaüstü,
            ~/Schreibtisch, ~/Bureau, …).
        Falls back to ~/Desktop only as a last resort.
        """
        home = Path.home()
        _os = platform.system()

        if _os == "Windows":
            # ── 1) SHGetKnownFolderPath(FOLDERID_Desktop) — the canonical
            #       answer; follows OneDrive redirection. No dependencies. ──
            try:
                import ctypes
                from ctypes import wintypes

                class _GUID(ctypes.Structure):
                    _fields_ = [("Data1", wintypes.DWORD),
                                ("Data2", wintypes.WORD),
                                ("Data3", wintypes.WORD),
                                ("Data4", ctypes.c_ubyte * 8)]

                # FOLDERID_Desktop {B4BFCC3A-DB2C-424C-B029-7FE99A87C641}
                fid = _GUID(0xB4BFCC3A, 0xDB2C, 0x424C,
                            (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9,
                                                 0x9A, 0x87, 0xC6, 0x41))
                buf = ctypes.c_wchar_p()
                if ctypes.windll.shell32.SHGetKnownFolderPath(
                        ctypes.byref(fid), 0, None, ctypes.byref(buf)) == 0:
                    p = Path(buf.value)
                    ctypes.windll.ole32.CoTaskMemFree(buf)
                    if p.is_dir():
                        return p
            except Exception:
                pass

            # ── 2) Registry: User Shell Folders (may contain %VARS%) ──────
            try:
                import winreg
                with winreg.OpenKey(
                        winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion"
                        r"\Explorer\User Shell Folders") as key:
                    val, _t = winreg.QueryValueEx(key, "Desktop")
                p = Path(os.path.expandvars(val))
                if p.is_dir():
                    return p
            except Exception:
                pass

        elif _os == "Linux":
            # ── xdg-user-dir honours localized names (~/Masaüstü, …) ──────
            try:
                out = subprocess.run(["xdg-user-dir", "DESKTOP"],
                                     capture_output=True, text=True, timeout=5)
                p = Path(out.stdout.strip())
                if out.stdout.strip() and p != home and p.is_dir():
                    return p
            except Exception:
                pass
            try:
                cfg = home / ".config" / "user-dirs.dirs"
                for line in cfg.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line.startswith("XDG_DESKTOP_DIR"):
                        val = line.split("=", 1)[1].strip().strip('"')
                        p = Path(val.replace("$HOME", str(home)))
                        if p != home and p.is_dir():
                            return p
            except Exception:
                pass

        # macOS: ~/Desktop is always the real path (localization is
        # display-only). Everything else lands here as a last resort.
        return home / "Desktop"

    def _create_desktop_shortcut(self):
        """
        Create a desktop shortcut on Windows / macOS / Linux.
        Never opens a terminal, console, or PowerShell window on any platform.
        """
        import stat as _stat
        script  = Path(__file__).resolve().parent / "main.py"
        python  = Path(sys.executable)
        desktop = self._get_desktop_dir()

        ico_path = SIERRA_ICON
        if not ico_path.exists():
            self._build_sierra_icon(ico_path)

        try:
            _os = platform.system()

            # ── Windows ───────────────────────────────────────────────────────
            if _os == "Windows":
                pythonw  = python.parent / "pythonw.exe"
                if not pythonw.exists():
                    raise FileNotFoundError(
                        "pythonw.exe is required to create a shortcut without a console."
                    )
                target   = str(pythonw)
                lnk      = str(desktop / "Sierra.lnk")
                icon_loc = str(ico_path) if ico_path.exists() else f"{target},0"
                self._create_lnk_windows(lnk, target, str(script),
                                         str(script.parent), icon_loc)

            # ── macOS — proper .app bundle (no Terminal window) ───────────────
            elif _os == "Darwin":
                app     = desktop / "Sierra.app"
                mac_dir = app / "Contents" / "MacOS"
                res_dir = app / "Contents" / "Resources"
                mac_dir.mkdir(parents=True, exist_ok=True)
                res_dir.mkdir(exist_ok=True)

                # Launcher executable (bash — runs as background process,
                # macOS does NOT open Terminal for executables inside .app bundles)
                launcher = mac_dir / "SIERRA"
                launcher.write_text(
                    "#!/usr/bin/env bash\n"
                    f'cd "{script.parent}"\n'
                    f'exec "{python}" "{script}"\n'
                )
                launcher.chmod(launcher.stat().st_mode
                               | _stat.S_IEXEC | _stat.S_IXGRP | _stat.S_IXOTH)

                # Minimal Info.plist (required for .app recognition)
                (app / "Contents" / "Info.plist").write_text(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                    '<plist version="1.0"><dict>\n'
                    '  <key>CFBundleExecutable</key><string>SIERRA</string>\n'
                    '  <key>CFBundleIdentifier</key>'
                    '<string>com.sierra.assistant</string>\n'
                    '  <key>CFBundleName</key><string>Sierra</string>\n'
                    '  <key>CFBundlePackageType</key><string>APPL</string>\n'
                    '  <key>CFBundleVersion</key><string>1.0</string>\n'
                    '</dict></plist>\n'
                )

                # Optional: copy icon as .icns (skip silently if Pillow is missing)
                try:
                    import PIL.Image
                    icns = res_dir / "AppIcon.icns"
                    PIL.Image.open(ico_path).save(icns, format="ICNS")
                    # Inject icon reference into plist
                    plist = app / "Contents" / "Info.plist"
                    txt = plist.read_text()
                    plist.write_text(
                        txt.replace(
                            '</dict></plist>',
                            '  <key>CFBundleIconFile</key>'
                            '<string>AppIcon</string>\n</dict></plist>\n',
                        )
                    )
                except Exception:
                    pass  # icon is optional

            # ── Linux — .desktop file (Terminal=false, no console) ────────────
            else:
                # Export .ico → .png for better desktop integration
                png_path = ico_path.with_suffix(".png")
                if not png_path.exists() and ico_path.exists():
                    try:
                        import PIL.Image
                        PIL.Image.open(ico_path).resize(
                            (256, 256), PIL.Image.LANCZOS
                        ).save(png_path, format="PNG")
                    except Exception:
                        png_path = ico_path  # fallback to .ico

                icon_line = f"Icon={png_path}\n" if png_path.exists() else ""
                desk = desktop / "Sierra.desktop"
                desk.write_text(
                    "[Desktop Entry]\n"
                    "Name=Sierra\n"
                    f"Exec={python} {script}\n"
                    f"Path={script.parent}\n"
                    "Type=Application\n"
                    "Terminal=false\n"
                    "Categories=Utility;\n"
                    + icon_line
                )
                desk.chmod(desk.stat().st_mode | 0o755)

            self._log.append_log("SYS: Desktop shortcut created.")
        except Exception as e:
            self._log.append_log(f"ERR: Shortcut failed — {e}")

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "_clipboard_panel"):
            return
        self._update_dashboard_layout()
        cw = self.centralWidget()
        if self._overlay and self._overlay.isVisible():
            ow, oh = 460, 390
            self._overlay.setGeometry(
                (cw.width()  - ow) // 2,
                (cw.height() - oh) // 2,
                ow, oh,
            )
        if self._settings_overlay and self._settings_overlay.isVisible():
            self._position_settings_overlay(self._settings_overlay)
        # Clipboard panel — bottom-center
        if hasattr(self, '_clipboard_panel') and self._clipboard_panel.isVisible():
            self._position_clipboard_panel()
        # Quick drawer — reposition if open
        if hasattr(self, '_quick_drawer') and self._quick_drawer.isVisible():
            self._position_quick_drawer()

    def _update_metrics(self):
        snap = _metrics.snapshot()

        # CPU
        cpu = snap["cpu"]
        self._bar_cpu.set_value(cpu, f"{cpu:.0f}%")

        # MEM
        mem = snap["mem"]
        self._bar_mem.set_value(mem, f"{mem:.0f}%")

        # NET
        net = snap["net"]
        if net < 1.0:
            net_str = f"{net*1024:.0f} KB/s"
        else:
            net_str = f"{net:.1f} MB/s"
        net_pct = min(100, net * 10)  # 10 MB/s = %100
        self._bar_net.set_value(net_pct, net_str)

        # GPU
        gpu = snap["gpu"]
        if gpu >= 0:
            self._bar_gpu.set_value(gpu, f"{gpu:.0f}%")
        else:
            self._bar_gpu.set_value(0, "—")

        # TMP
        tmp = snap["tmp"]
        if tmp >= 0:
            tmp_pct = min(100, (tmp / 100) * 100)
            self._bar_tmp.set_value(tmp_pct, f"{tmp:.0f}°C")
        else:
            self._bar_tmp.set_value(0, "—")

        try:
            boot_t  = psutil.boot_time()
            elapsed = time.time() - boot_t
            h = int(elapsed // 3600)
            m = int((elapsed % 3600) // 60)
            self._uptime_lbl.setText(f"{h:02d}:{m:02d}")
        except Exception:
            self._uptime_lbl.setText("—")

        try:
            proc_count = len(psutil.pids())
            self._proc_lbl.setText(str(proc_count))
        except Exception:
            self._proc_lbl.setText("—")


    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setProperty("workspaceBackdrop", True)
        header.setFixedHeight(62)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(self._build_profile())

        brand = QVBoxLayout()
        brand.setSpacing(2)
        brand.addStretch()
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self._title_lbl = _dash_label(self._assistant_name.upper(), 24)
        self._title_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._title_lbl.setMinimumWidth(146)
        self._title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_font = self._title_lbl.font()
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 4)
        self._title_lbl.setFont(title_font)
        for side in ("left", "right"):
            rule = QFrame()
            rule.setFixedHeight(1)
            near, far = ("#050505", "#aaaaaa") if side == "left" else ("#aaaaaa", "#050505")
            rule.setStyleSheet(f"background: qlineargradient(x1:0, x2:1, stop:0 {near}, stop:1 {far});")
            title_row.addWidget(rule, 1)
            if side == "left":
                title_row.addWidget(self._title_lbl, 2)
        brand.addLayout(title_row)
        self._sub_lbl = _dash_label("", 12)
        self._update_subtitle()
        self._sub_lbl.setMinimumWidth(0)
        self._sub_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand.addWidget(self._sub_lbl)
        brand.addStretch()
        layout.addLayout(brand, 1)

        self._clock_lbl = _dash_label("", 16, "#bdbdbd")
        self._clock_lbl.setFixedWidth(_LEFT_W)
        self._clock_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self._clock_lbl)
        return header

    def _build_tool_rail(self) -> QWidget:
        rail = QWidget()
        self._tool_layout = QVBoxLayout(rail)
        self._tool_layout.setContentsMargins(0, 0, 0, 0)
        self._tool_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self._rail_buttons = []
        self._workspace_buttons = {}

        def add(icon, action, name, checkable=False):
            button = _dash_button("", action, 38, name)
            button.setIcon(_dash_icon(icon))
            button.setCheckable(checkable)
            button.setStyleSheet(_RAIL_BUTTON)
            self._tool_layout.addWidget(button)
            self._rail_buttons.append(button)
            return button

        def divider():
            rule = QFrame()
            rule.setFixedSize(22, 1)
            rule.setStyleSheet("background: #343434;")
            self._tool_layout.addWidget(rule, alignment=Qt.AlignmentFlag.AlignHCenter)

        add("alerts", self._open_alert_settings, "Alert settings")
        add("fullscreen", self._toggle_fullscreen, "Toggle fullscreen [F11]")
        self._header_mic = add("mic", self._toggle_mute, "Mute microphone", True)
        self._header_camera = add("camera_off", self._toggle_camera, "Camera", True)
        self._header_screen = add("screen_off", self._toggle_screen_sharing, "Screen sharing", True)
        self._update_camera_button(False)
        self._header_screen.setToolTip("Screen sharing OFF · click to enable")
        divider()

        for icon, name in (("dashboard", "Dashboard"), ("network", "Network"), ("connections", "Connections")):
            button = add(icon, lambda checked=False, view=name: self._show_workspace(view), name, True)
            self._workspace_buttons[name] = button
        self._select_workspace_button("Dashboard")
        divider()

        self._activity_button = add("log", self._toggle_activity_log, "Activity Log", True)
        add("trading", self._open_trading_intelligence, "Trading Intelligence")
        self._drawer_btn = add("settings", self._toggle_drawer, "Settings", True)
        add("restart", self._restart_sierra, "Restart Sierra")
        add("power", self._shutdown_sierra, "Shutdown Sierra")
        return rail

    def _update_subtitle(self):
        name = self._assistant_name.upper()
        self._sub_lbl.setText("A Friendly Assistant" if name in ("SIERRA", "E.L.A")
                              else "Personal AI Assistant")

    def _tick_clock(self):
        self._clock_lbl.setText(time.strftime("%a %d %b %H:%M"))

    def _build_profile(self) -> QWidget:
        panel = QWidget()
        panel.setFixedWidth(_LEFT_W)
        profile = QHBoxLayout(panel)
        profile.setContentsMargins(8, 0, 0, 0)
        avatar = _dash_label(APP_VERSION[0], 17)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setFixedSize(38, 38)
        avatar.setStyleSheet("color: white; background: #090909; border: 1px solid #7a7a7a; border-radius: 6px;")
        profile.addWidget(avatar)
        identity = QVBoxLayout()
        identity.setSpacing(2)
        identity.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        identity.addWidget(_dash_label(APP_VERSION, 13))
        workspace_label = _dash_label("Personal Workspace", 10, "#bdbdbd")
        workspace_label.setFont(QApplication.font())
        font = workspace_label.font()
        font.setPointSize(9)
        workspace_label.setFont(font)
        identity.addWidget(workspace_label)
        profile.addLayout(identity, 1)
        return panel

    def _build_left_panel(self) -> QWidget:
        monitor = QScrollArea()
        monitor.setFrameShape(QFrame.Shape.NoFrame)
        monitor.setWidgetResizable(True)
        monitor.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        monitor.setStyleSheet("""
            QScrollArea { border: 0; }
            QScrollBar:vertical { background: #151515; width: 5px; border: 0; }
            QScrollBar::handle:vertical { background: #686868; border-radius: 2px; min-height: 16px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)
        monitor_contents = QWidget()
        monitor_layout = QVBoxLayout(monitor_contents)
        monitor_layout.setContentsMargins(0, 0, 0, 0)
        monitor_layout.setSpacing(7)
        monitor.setFixedWidth(_LEFT_W)
        metrics = _dash_card("SystemMonitor", "#434343", _GLASS)
        metrics_layout = QVBoxLayout(metrics)
        metrics_layout.setContentsMargins(11, 10, 11, 10)
        metrics_layout.setSpacing(7)
        metrics_layout.addWidget(_dash_label("SYSTEM MONITOR", 10, "#bdbdbd"))

        self._bar_cpu = MetricBar("CPU", "⊕")
        self._bar_mem = MetricBar("Memory", "▤")
        self._bar_net = MetricBar("Network", "◇")
        self._bar_gpu = MetricBar("GPU", "▣")
        self._bar_tmp = MetricBar("Temp", "♨")
        for bar in (self._bar_cpu, self._bar_mem, self._bar_net, self._bar_gpu, self._bar_tmp):
            metrics_layout.addWidget(bar)
        monitor_layout.addWidget(metrics)

        info = _dash_card("SystemDetails", "#434343", _GLASS)
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(9, 8, 9, 8)
        info_layout.setSpacing(6)
        self._uptime_lbl = _dash_label("—")
        self._proc_lbl = _dash_label("—")
        os_name = {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux"}.get(_OS, _OS)
        for name, value in (("◷ Uptime", self._uptime_lbl),
                            ("▣ Processes", self._proc_lbl),
                            ("◈ OS", _dash_label(os_name))):
            row = QHBoxLayout()
            row.addWidget(_dash_label(name))
            row.addStretch()
            row.addWidget(value)
            info_layout.addLayout(row)
        monitor_layout.addWidget(info)
        monitor_layout.addStretch()

        monitor.setWidget(monitor_contents)
        return monitor

    def _toggle_settings(self):
        self._drawer_btn.click()

    def _update_dashboard_layout(self):
        compact = self.height() < 704
        size = 30 if compact else 38
        self._tool_rail.setFixedWidth(size)
        self._tool_layout.setSpacing(3 if compact else 5)
        for button in self._rail_buttons:
            if button.property("compact") != compact:
                button.setProperty("compact", compact)
                button.style().unpolish(button)
                button.style().polish(button)
                button.setFixedSize(size, size)
                button.setIconSize(QSize(18, 18) if compact else QSize(21, 21))

        self._right_panel.setFixedWidth(min(_RIGHT_W, max(240, round(self.width() * .29))))
        # Center the status and composer between the window edges when the drawer is closed.
        balance = 0 if self._dashboard_drawer else _LEFT_W - size
        self._dashboard_layout.setContentsMargins(0, 0, balance, 0)

    def _build_right_panel(self) -> QWidget:
        panel = QStackedWidget()
        activity = _dash_card("Activity")
        activity_layout = QVBoxLayout(activity)
        activity_layout.setContentsMargins(9, 8, 9, 9)
        activity_layout.setSpacing(6)
        log_header = QHBoxLayout()
        log_header.addWidget(_dash_label("Activity Log", 11))
        log_header.addStretch()
        self._log = LogWidget()
        self._log_search = QLineEdit()
        self._log_search.setPlaceholderText("Find in activity log…")
        self._log_search.setAccessibleName("Find in activity log")
        self._log_search.setStyleSheet(_DASH_INPUT)
        self._log_search.setFixedHeight(28)
        self._log_search.returnPressed.connect(self._find_log_text)
        self._log_search.hide()
        for icon, tip, action in (
            ("find", "Find in activity log", self._toggle_log_search),
            ("copy", "Copy activity log", self._copy_log),
            ("clear", "Clear activity log", self._log.clear),
        ):
            btn = _dash_button("", action, 26, tip)
            btn.setFixedWidth(29)
            btn.setIcon(_dash_icon(icon))
            btn.setIconSize(QSize(18, 18))
            btn.setStyleSheet(_DASH_BUTTON + "QPushButton { border-color: transparent; padding: 0; }")
            log_header.addWidget(btn)
        activity_layout.addLayout(log_header)
        activity_layout.addWidget(self._log_search)
        activity_layout.addWidget(self._log, 1)

        upload = _dash_card("Upload")
        upload_layout = QVBoxLayout(upload)
        upload_layout.setContentsMargins(9, 8, 9, 9)
        upload_layout.setSpacing(7)
        upload_layout.addWidget(_dash_label("File Upload", 11))
        self._drop_zone = FileDropZone()
        self._drop_zone.file_selected.connect(self._on_file_selected)
        upload_layout.addWidget(self._drop_zone)
        self._file_hint = _dash_label("", 10, "#bdbdbd")
        self._file_hint.setWordWrap(True)
        self._file_hint.hide()
        upload_layout.addWidget(self._file_hint)

        upload_page = QWidget()
        upload_page_layout = QVBoxLayout(upload_page)
        upload_page_layout.setContentsMargins(0, 0, 0, 0)
        upload_page_layout.addWidget(upload)
        upload_page_layout.addStretch()

        panel.addWidget(activity)
        panel.addWidget(upload_page)
        self._activity_section = activity
        self._upload_section = upload_page
        return panel

    def _toggle_activity_log(self):
        self._show_workspace("Dashboard")
        self._set_dashboard_drawer(
            None if self._dashboard_drawer is self._activity_section else self._activity_section
        )

    def _toggle_upload_panel(self):
        self._set_dashboard_drawer(
            None if self._dashboard_drawer is self._upload_section else self._upload_section
        )

    def _set_dashboard_drawer(self, section):
        self._dashboard_drawer = section
        if section is not None:
            self._right_panel.setCurrentWidget(section)
        self._right_panel.setVisible(section is not None)
        self._activity_button.setChecked(section is self._activity_section)
        self._attach_button.setChecked(section is self._upload_section)
        self._update_dashboard_layout()

    def _open_trading_intelligence(self):
        self._show_workspace("Dashboard")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=("Trading intelligence",),
                             kwargs={"manual": True}, daemon=True).start()

    def _toggle_log_search(self):
        show = self._log_search.isHidden()
        self._log_search.setVisible(show)
        if show:
            self._log_search.setFocus()
            self._log_search.selectAll()

    def _find_log_text(self):
        query = self._log_search.text().strip()
        if not query:
            return
        cursor = self._log.textCursor()
        if not self._log.find(query):
            self._log.moveCursor(QTextCursor.MoveOperation.Start)
            if not self._log.find(query):
                self._log.setTextCursor(cursor)

    def _copy_log(self):
        mime = QMimeData()
        mime.setText(self._log.toPlainText())
        mime.setData("application/x-sierra-activity-log", b"1")
        QApplication.clipboard().setMimeData(mime)

    def _show_local_notification(self, title: str, message: str):
        if self._tray_icon is not None and QSystemTrayIcon.supportsMessages():
            self._tray_icon.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 7000)

    def _accept_notice(self, row, receipt):
        if not receipt.set_running_or_notify_cancel():
            return
        try:
            if row["channel"] == "dashboard":
                self._log.append_log(f"SYS: {row['title']} · {row['body'][:240]}")
            elif self._tray_icon is not None and QSystemTrayIcon.supportsMessages():
                self._show_local_notification(row["title"], row["body"][:240])
            else:
                receipt.set_result(False)
                return
            receipt.set_result(True)
        except Exception as error:
            receipt.set_exception(error)

    def _open_activity(self):
        from ui_activity import ActivityDialog
        ActivityDialog(self, self.activity_runtime).show()

    def _open_alert_settings(self):
        from memory.config_manager import get_local_alert, save_local_alert

        menu = QMenu(self)
        menu.setFont(QFont("Courier New", 11))
        menu.setStyleSheet(_SETTINGS_MENU)
        if getattr(self, "activity_runtime", None):
            menu.addAction("Tasks and alerts…", self._open_activity)
            menu.addSeparator()
        labels = {"battery": "Low battery", "tasks": "Task completion"}
        if _OS == "Darwin":
            labels["calendar"] = "Apple Calendar (10 min before)"
        for key, title in labels.items():
            item = menu.addAction(title)
            item.setCheckable(True)
            item.setChecked(get_local_alert(key))
            item.toggled.connect(lambda on, kind=key: save_local_alert(kind, on))
        button = self.sender() or self._alert_btn
        rect = button.rect()
        anchor = rect.topRight() if button is self._alert_btn else rect.bottomLeft()
        menu.exec(button.mapToGlobal(anchor))
        menu.deleteLater()

    def _open_action_history(self):
        if self.on_action_history:
            self.on_action_history()
        self._toggle_drawer(False)
        self._drawer_btn.setChecked(False)

    def _shutdown_sierra(self) -> None:
        answer = QMessageBox.question(
            self, "Shutdown Sierra", "Shutdown Sierra completely?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.stop_camera_stream()
        self._toggle_drawer(False)
        QApplication.quit()

    def _restart_sierra(self) -> None:
        answer = QMessageBox.question(
            self, "Restart Sierra", "Restart Sierra now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.stop_camera_stream()
        self._toggle_drawer(False)
        if getattr(sys, "frozen", False):
            argv = [sys.executable, *sys.argv[1:]]
        else:
            argv = [sys.executable, str(BASE_DIR / "main.py"), *sys.argv[1:]]
        os.execv(sys.executable, argv)

    def _undo_last_change(self):
        if self.on_undo_last:
            threading.Thread(target=self.on_undo_last, daemon=True).start()
        self._toggle_drawer(False)
        self._drawer_btn.setChecked(False)

    def _build_quick_drawer(self) -> QWidget:
        drawer = _dash_card("QuickDrawer", "#6d6d6d")
        drawer.setParent(self.centralWidget())
        drawer.hide()
        layout = QVBoxLayout(drawer)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.addWidget(_dash_label("Settings", 18))
        header.addStretch()
        close = _dash_button("×", self._toggle_settings, 29, "Close settings")
        close.setFixedWidth(31)
        header.addWidget(close)
        layout.addLayout(header)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        def section(title, row, column, entries):
            card = _dash_card(title.replace(" ", "") + "Settings", "#363636")
            items = QVBoxLayout(card)
            items.setContentsMargins(9, 8, 9, 9)
            items.setSpacing(5)
            items.addWidget(_dash_label(title, 11, "#bdbdbd"))
            for text, action, attr in entries:
                button = _dash_button(text, action, 29)
                button.setFont(QFont("Courier New", 10))
                _style_settings_button(button, row=True)
                items.addWidget(button)
                if attr:
                    setattr(self, attr, button)
            items.addStretch()
            grid.addWidget(card, row, column)

        section("Assistant", 0, 0, (
            ("Customise assistant", self._open_customize, ""),
            ("Startup greeting", self._toggle_brief, "_brief_btn"),
            ("Wake word", self._toggle_wake_word, "_wake_btn"),
            ("Sleep now", self._tap_wake_manual, "_wake_sleep_btn"),
            ("Push-to-talk", self._toggle_ptt, "_ptt_btn"),
            ("Audio devices", self._open_audio_devices, ""),
        ))
        section("Workspace", 0, 1, (
            ("Fullscreen [F11]", self._toggle_fullscreen, ""),
            ("Create desktop shortcut", self._create_desktop_shortcut, ""),
            ("Auto-start", self._toggle_autostart, "_autostart_btn"),
            ("Alert settings", self._open_alert_settings, "_alert_btn"),
            ("Restart Sierra", self._restart_sierra, ""),
            ("Shutdown Sierra", self._shutdown_sierra, ""),
        ))
        section("Data", 1, 0, (
            ("Memory", self._open_memory_panel, ""),
            ("Action history", self._open_action_history, ""),
            ("Undo last", self._undo_last_change, ""),
        ))
        section("Plugins", 1, 1, (
            ("Plugin manager", self._open_plugin_manager, ""),
            ("Plugin settings", self._open_plugin_settings, ""),
        ))
        self._wake_sleep_btn.hide()
        self._refresh_talk_btns()
        return drawer

    def _toggle_drawer(self, checked: bool):
        if checked:
            if self._settings_overlay is not None:
                self._settings_overlay.hide()
            self._refresh_wake_btns()   # resolve wake state on open (lazy)
            self._position_quick_drawer()
            self._quick_drawer.show()
            self._quick_drawer.raise_()
        else:
            self._quick_drawer.hide()

    def _position_quick_drawer(self):
        if not hasattr(self, '_quick_drawer'):
            return
        drawer = self._quick_drawer
        drawer.setFixedWidth(490)
        drawer.adjustSize()
        height = drawer.sizeHint().height()
        point = self._drawer_btn.mapTo(self.centralWidget(), self._drawer_btn.rect().topLeft())
        x = min(max(8, point.x() - drawer.width() + self._drawer_btn.width()),
                self.centralWidget().width() - drawer.width() - 8)
        drawer.move(x, max(8, point.y() - height - 5))

    def _build_command_bar(self) -> QWidget:
        bar = _dash_card("CommandBar", "#454545", _GLASS)
        bar.setMaximumWidth(560)
        bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(bar)
        row.setContentsMargins(7, 4, 7, 4)
        row.setSpacing(8)
        button_style = _DASH_BUTTON + """
            QPushButton { background: transparent; border-color: transparent; padding: 0; }
            QPushButton:hover, QPushButton:focus, QPushButton:checked {
                background: #212121; border-color: #626262;
            }
        """
        self._attach_button = _dash_button("", self._toggle_upload_panel, 32, "File Upload")
        self._attach_button.setFixedWidth(32)
        self._attach_button.setIcon(_dash_icon("attach"))
        self._attach_button.setIconSize(QSize(21, 21))
        self._attach_button.setCheckable(True)
        self._attach_button.setStyleSheet(button_style)
        row.addWidget(self._attach_button)

        divider = QFrame()
        divider.setFixedSize(1, 20)
        divider.setStyleSheet("background: #3a3a3a;")
        row.addWidget(divider)

        prompt = QLabel()
        prompt.setStyleSheet("background: transparent;")
        prompt.setPixmap(_dash_icon("log").pixmap(18, 18))
        row.addWidget(prompt)
        self._input = QLineEdit()
        self._input.setPlaceholderText("Enter command…")
        self._input.setAccessibleName("Command input")
        self._input.setFont(QFont("Courier New", 11))
        self._input.setMinimumWidth(0)
        self._input.setFixedHeight(32)
        self._input.setStyleSheet("color: #f5f5f5; background: transparent; border: none;")
        self._input.returnPressed.connect(self._send)
        row.addWidget(self._input, 1)

        send = _dash_button("", self._send, 32, "Send command")
        send.setFixedWidth(32)
        send.setIcon(_dash_icon("send"))
        send.setIconSize(QSize(21, 21))
        send.setStyleSheet(button_style)
        row.addWidget(send)
        return bar

    def _build_content_panel(self) -> QWidget:
        """
        Collapsible panel below the HUD — shows search results, news, briefings.
        Hidden by default; appears when show_content() is called.
        """
        w = _dash_card("ContentPanel")
        w.hide()

        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 7, 12, 8)
        lay.setSpacing(5)

        # ── header row ───────────────────────────────────────────────────────
        hdr = QHBoxLayout(); hdr.setSpacing(6)

        dot = QLabel("◈")
        dot.setFont(_ui_font(9, QFont.Weight.Bold))
        _set_plain_style(dot, f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(dot)

        self._content_title_lbl = QLabel("BRIEFING")
        self._content_title_lbl.setFont(_ui_font(8, QFont.Weight.Bold))
        _set_plain_style(self._content_title_lbl,
            f"color: {C.PRI}; background: transparent; letter-spacing: 1px;"
        )
        hdr.addWidget(self._content_title_lbl)
        hdr.addStretch()

        self._content_ts_lbl = QLabel("")
        self._content_ts_lbl.setFont(_ui_font(7))
        _set_plain_style(self._content_ts_lbl, f"color: {C.TEXT_DIM}; background: transparent;")
        hdr.addWidget(self._content_ts_lbl)

        dismiss = QPushButton("DISMISS  ✕")
        dismiss.setFont(_ui_font(7))
        dismiss.setFixedHeight(24)
        dismiss.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_settings_button(dismiss)
        dismiss.clicked.connect(self._dismiss_content)
        hdr.addWidget(dismiss)
        lay.addLayout(hdr)

        # ── trading intelligence toggles (shown only on Trading Intelligence panel) ──
        self._trading_toggle_bar = QWidget()
        self._trading_toggle_bar.hide()
        tt_lay = QHBoxLayout(self._trading_toggle_bar)
        tt_lay.setContentsMargins(2, 0, 2, 2)
        tt_lay.setSpacing(10)
        self._trading_panel_cbs: dict[str, QCheckBox] = {}
        for key, label in (
            ("trading_suggestions_enabled", "Trade Suggestions"),
            ("trading_awareness_enabled", "Trading Awareness"),
            ("trading_proactive_alerts_enabled", "Proactive Trading Alerts"),
            ("trading_behavioral_awareness_enabled", "Behavioral Awareness"),
        ):
            cb = QCheckBox(label)
            cb.setStyleSheet("color: #c8c8c8; font-size: 9px;")
            cb.clicked.connect(lambda checked, pref_key=key: self._on_trading_toggle_clicked(pref_key, checked))
            tt_lay.addWidget(cb)
            self._trading_panel_cbs[key] = cb
        tt_lay.addStretch()
        lay.addWidget(self._trading_toggle_bar)

        # ── text display ──────────────────────────────────────────────────────
        self._content_display = QTextEdit()
        self._content_display.setReadOnly(True)
        self._content_display.setFont(_ui_font(8))
        self._content_display.setMinimumHeight(60)
        self._content_display.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._content_display.setStyleSheet(_SETTINGS_SCROLL + """
            QTextEdit { background: #080808; color: #ededed; border: 1px solid #343434;
                        border-radius: 9px; padding: 6px; selection-background-color: #555555; }
        """)
        lay.addWidget(self._content_display)

        return w

    def _clear_private_screen_content(self, completed):
        try:
            if getattr(self, "_telegram_private_panel", False):
                self._dismiss_content()
        finally:
            completed.set()

    def _sync_trading_toggle_bar(self, visible: bool) -> None:
        bar = getattr(self, "_trading_toggle_bar", None)
        if bar is None:
            return
        if visible:
            try:
                from memory.config_manager import COGNITIVE_PREFERENCE_DEFAULTS, get_cognitive_preferences
                prefs = get_cognitive_preferences()
            except Exception:
                prefs, COGNITIVE_PREFERENCE_DEFAULTS = {}, {}
            for key, cb in self._trading_panel_cbs.items():
                cb.setChecked(bool(prefs.get(key, COGNITIVE_PREFERENCE_DEFAULTS.get(key, True))))
            bar.show()
        else:
            bar.hide()

    def _on_trading_toggle_clicked(self, key: str, checked: bool) -> None:
        try:
            from memory.config_manager import get_cognitive_preferences, save_cognitive_preferences
            prefs = get_cognitive_preferences()
            prefs[key] = bool(checked)
            save_cognitive_preferences(prefs)
        except Exception:
            return
        if self.on_text_command and self._content_panel.isVisible() and self._content_title_lbl.text().startswith("TRADING INTELLIGENCE"):
            threading.Thread(
                target=self.on_text_command,
                args=("Trading intelligence",),
                kwargs={"manual": True},
                daemon=True,
            ).start()

    def _dismiss_content(self):
        self._content_panel.hide()
        if hasattr(self, "_trading_toggle_bar"):
            self._trading_toggle_bar.hide()
        if getattr(self, "_telegram_private_panel", False):
            self._content_display.clear()
            self._telegram_private_panel = False

    def _refresh_trading_intelligence(self, text):
        if self._content_panel.isVisible() and self._content_title_lbl.text() == "TRADING INTELLIGENCE":
            scrollbar = self._content_display.verticalScrollBar()
            previous = scrollbar.value()
            self._content_display.setPlainText(text)
            scrollbar.setValue(previous)

    def _show_trading_screen(self, result, ticket):
        from core.screen_privacy import access

        if not access.permits(ticket):
            return
        visual = result["visual"]
        lines = [visual["source"], result.get("confidence", "visual identity unverified"),
                 result.get("ocr_status", "OCR status unavailable")]
        identity = tuple((visual[key] or {}).get("value") for key in ("symbol", "timeframe"))
        previous = getattr(self, "_trading_screen_identity", None)
        if all(identity) and previous and previous[0] == ticket and previous[1] != identity:
            lines.append(f"Chart labels changed · {' / '.join(previous[1])} → {' / '.join(identity)}")
        if all(identity):
            self._trading_screen_identity = (ticket, identity)
        geometry = visual.get("geometry", {})
        if geometry:
            lines.append(geometry["status"])
        for index, panel in enumerate(geometry.get("panels", []), 1):
            lines.append(f"Panel {index} · {panel['candle_count']} candle candidates · {panel['confidence']} confidence")
            lines.append(f"  Axes {len(panel['axis_candidates'])} candidates · {panel['axis_prices']} · "
                         f"horizontal levels {len(panel['horizontal_candidates'])} · "
                         f"trendlines {len(panel['trendline_candidates'])} · "
                         f"volume panel candidate {'yes' if panel['volume_panel_candidate'] else 'unverified'}")
            flags = [key.replace("_candidate", "").replace("_", " ") for key, value in panel["geometry"].items()
                     if key.endswith("_candidate") and value]
            if flags:
                lines.append("  Pixel patterns · " + ", ".join(flags))
            for label, key in (("Price ticks", "price_tick_labels"), ("Time ticks", "time_tick_labels")):
                if panel.get(key):
                    lines.append(f"  {label} · " + ", ".join(panel[key]))
        for label, key in (("Instrument", "symbol"), ("Timeframe", "timeframe"), ("Chart", "chart_type"),
                           ("Labelled close", "closed_price")):
            item = visual[key]
            lines.append(f"{label} · {item['value']} · OCR {item['ocr_confidence']:.0%}"
                         if item else f"{label} · unavailable")
        if visual["indicators"]:
            lines.append("Indicator labels · " + ", ".join(visual["indicators"]))
        lines.extend(f"Discrepancy · {row['field']} · screen {row['visual']} · market data {row['structured']}"
                     for row in result["discrepancies"])
        lines.append(result["price_comparison_requires"])
        self._show_content("Trading Screen", "\n".join(lines))

    def _show_content(self, title: str, text: str):
        """Slot — runs on Qt main thread. Updates and shows the content panel."""
        import time as _time
        private = title in {"Trading Intelligence", "Trading Screen", "Trading Validation"} or title.startswith(
            ("Telegram Personal", "WhatsApp ·", "X Personal ·"))
        if private:
            self._telegram_private_panel = True
        if (private or title.startswith(("RESEARCH", "FILE ANALYSIS", "WORKFLOW"))) and not self.isVisible():
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.show()
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self._content_title_lbl.setText(title.upper()[:48])
        self._content_ts_lbl.setText(_time.strftime("%H:%M:%S"))
        self._sync_trading_toggle_bar(title == "Trading Intelligence")
        self._content_display.setPlainText(text)
        self._telegram_private_panel = private
        self._content_display.moveCursor(
            self._content_display.textCursor().MoveOperation.Start
        )
        first_show = not self._content_panel.isVisible()
        self._content_panel.show()
        if first_show:
            total = self._center_split.height()
            self._center_split.setSizes([max(total - 220, 120), 220])

    # ── document review ──────────────────────────────────────────────────────
    # Rendered as rich text into the content panel that already exists, rather
    # than into a panel of its own. A review is read, not clicked, so QTextEdit
    # gives scrolling, selection and copy for nothing, and the HUD gains no
    # widget it has to lay out. Severity decides colour and order here because
    # that is presentation; the plugin supplies no styling and knows no palette,
    # which is also what lets a re-theme repaint a review correctly.

    # Severity is marked by a symbol and a colour, not by a word. The findings
    # themselves are in the user's language, and "[SERIOUS]" sitting inside a
    # Turkish sentence is the kind of seam this project tries not to have —
    # while translating the tag would mean a table per language, which is worse.
    # A shape carries it in every language, and shape plus colour still reads
    # for someone who cannot separate red from amber. What the marks mean
    # arrives the way everything else does: SIERRA says it out loud.
    _REVIEW_MARKS = {"serious": ("RED", "▲"), "caution": ("ACC2", "●"), "note": ("PRI_DIM", "·")}

    @staticmethod
    def _esc(s) -> str:
        return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("\n", "<br>"))

    def _show_review(self, title: str, summary: str, findings, unclear):
        """Slot — Qt main thread. Lays a document review into the content panel."""
        e = self._esc
        parts = [f'<div style="color:{C.TEXT}; font-family:Courier New;">']

        if summary:
            parts.append(
                f'<div style="color:{C.WHITE}; border-left:2px solid {C.PRI};'
                f' padding-left:8px; margin-bottom:10px;">{e(summary)}</div>')

        for f in (findings or []):
            key, mark = self._REVIEW_MARKS.get(f.get("severity"), ("PRI_DIM", "·"))
            colour = getattr(C, key)
            parts.append(f'<div style="margin-bottom:11px;">')
            parts.append(
                f'<span style="color:{colour}; font-weight:bold;">{mark}</span> '
                f'<span style="color:{C.WHITE}; font-weight:bold;">'
                f'{e(f.get("heading"))}</span>')
            if f.get("detail"):
                parts.append(f'<div style="margin-left:12px;">{e(f["detail"])}</div>')
            if f.get("quote"):
                # The document's own wording, visually separated from the
                # explanation so the two are never mistaken for each other.
                parts.append(
                    f'<div style="margin-left:12px; color:{C.TEXT_DIM};'
                    f' border-left:1px solid {C.BORDER}; padding-left:7px;">'
                    f'&ldquo;{e(f["quote"])}&rdquo;</div>')
            if f.get("suggestion"):
                parts.append(
                    f'<div style="margin-left:12px; color:{C.PRI};">'
                    f'&rarr; {e(f["suggestion"])}</div>')
            parts.append('</div>')

        if unclear:
            parts.append(
                f'<div style="margin-top:6px;'
                f' padding-top:7px; color:{C.TEXT_MED};">'
                'The document does not settle:</div>')
            for u in unclear:
                parts.append(
                    f'<div style="margin-left:12px; color:{C.TEXT_MED};">'
                    f'&middot; {e(u)}</div>')
        parts.append('</div>')

        import time as _time
        # Left as written, not upper-cased. The other content-panel titles are
        # the app's own English labels, but this one is the document's name in
        # the user's language, and str.upper() applies English casing rules to
        # it: Turkish "Sözleşmesi" comes back "SÖZLEŞMESI", having lost the
        # dotted capital İ. Python has no locale-aware upper to reach for, and
        # imposing one language's rules on all of them is the bug, not the fix.
        self._content_title_lbl.setText((title or "Document")[:48])
        self._content_ts_lbl.setText(_time.strftime("%H:%M:%S"))
        self._content_display.setHtml("".join(parts))
        self._telegram_private_panel = False
        self._content_display.moveCursor(
            self._content_display.textCursor().MoveOperation.Start)
        first_show = not self._content_panel.isVisible()
        self._content_panel.show()
        if first_show:
            total = self._center_split.height()
            self._center_split.setSizes([max(total - 260, 120), 260, 0])

    # ── quiz panel ───────────────────────────────────────────────────────────
    # An interactive twin of the content panel. The plugin only ever hands over
    # questions; everything about asking, marking and reporting happens here,
    # and the finished result is pushed back into the conversation the same way
    # a dropped file is — as a message SIERRA reads and responds to. That keeps
    # the tool call short (it returns the moment the board is up) and leaves the
    # talking to the assistant, in the user's own language.

    def _quiz_btn(self, text: str, primary: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setFont(_ui_font(8))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setMinimumHeight(24)
        edge = C.BORDER_B if primary else C.BORDER
        col = C.PRI if primary else C.TEXT_MED
        _set_plain_style(b, f"""
            QPushButton {{
                background: {C.PANEL2}; color: {col};
                border: 1px solid {edge}; border-radius: 2px;
                padding: 3px 9px; text-align: left;
            }}
            QPushButton:hover {{ color: {C.WHITE}; border-color: {C.PRI_DIM}; }}
            QPushButton:disabled {{ color: {C.TEXT_DIM}; border-color: {C.BORDER}; }}
        """)
        return b

    def _build_quiz_panel(self) -> QWidget:
        w = QWidget()
        w.setObjectName("QuizPanel")
        _set_plain_style(w, f"""
            QWidget#QuizPanel {{
                background: {C.PANEL};
                border-top: 1px solid {C.BORDER_B};
            }}
        """)
        w.hide()

        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 7, 12, 8)
        lay.setSpacing(6)

        hdr = QHBoxLayout(); hdr.setSpacing(6)
        dot = QLabel("◈")
        dot.setFont(_ui_font(9, QFont.Weight.Bold))
        _set_plain_style(dot, f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(dot)

        self._quiz_title_lbl = QLabel("QUIZ")
        self._quiz_title_lbl.setFont(_ui_font(8, QFont.Weight.Bold))
        _set_plain_style(self._quiz_title_lbl,
            f"color: {C.PRI}; background: transparent; letter-spacing: 1px;")
        hdr.addWidget(self._quiz_title_lbl)
        hdr.addStretch()

        self._quiz_count_lbl = QLabel("")
        self._quiz_count_lbl.setFont(_ui_font(7))
        _set_plain_style(self._quiz_count_lbl, f"color: {C.TEXT_DIM}; background: transparent;")
        hdr.addWidget(self._quiz_count_lbl)

        quit_btn = QPushButton("DISMISS  ✕")
        quit_btn.setFont(_ui_font(7))
        quit_btn.setFixedHeight(24)
        quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_plain_style(quit_btn, f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_DIM};
                border: 1px solid {C.BORDER}; border-radius: 2px; padding: 0 5px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        quit_btn.clicked.connect(self._hide_quiz)
        hdr.addWidget(quit_btn)
        lay.addLayout(hdr)


        self._quiz_q_lbl = QLabel("")
        self._quiz_q_lbl.setWordWrap(True)
        self._quiz_q_lbl.setFont(_ui_font(9))
        _set_plain_style(self._quiz_q_lbl, f"color: {C.WHITE}; background: transparent;")
        lay.addWidget(self._quiz_q_lbl)

        self._quiz_answers = QWidget()
        _set_plain_style(self._quiz_answers, "background: transparent;")
        self._quiz_answers_lay = QVBoxLayout(self._quiz_answers)
        self._quiz_answers_lay.setContentsMargins(0, 2, 0, 0)
        self._quiz_answers_lay.setSpacing(4)
        lay.addWidget(self._quiz_answers)

        self._quiz_note_lbl = QLabel("")
        self._quiz_note_lbl.setWordWrap(True)
        self._quiz_note_lbl.setFont(_ui_font(8))
        _set_plain_style(self._quiz_note_lbl, f"color: {C.TEXT_MED}; background: transparent;")
        self._quiz_note_lbl.hide()
        lay.addWidget(self._quiz_note_lbl)

        foot = QHBoxLayout()
        foot.addStretch()
        self._quiz_next_btn = self._quiz_btn("NEXT  →", primary=True)
        self._quiz_next_btn.setFixedWidth(110)
        self._quiz_next_btn.clicked.connect(self._quiz_next)
        self._quiz_next_btn.hide()
        foot.addWidget(self._quiz_next_btn)
        lay.addLayout(foot)

        self._quiz = None
        return w

    def _show_quiz(self, topic: str, questions, grader=None):
        """Slot — Qt main thread. Puts a fresh quiz on the board."""
        if not questions:
            return
        self._quiz = {
            "topic": topic or "",
            "questions": list(questions),
            "grader": grader,
            "i": 0,
            "results": [],
            "answered": False,
        }
        self._quiz_title_lbl.setText((topic or "quiz").upper()[:48])
        first_show = not self._quiz_panel.isVisible()
        self._quiz_panel.show()
        if first_show:
            total = self._center_split.height()
            self._center_split.setSizes([max(total - 250, 120), 0, 250])
        self._quiz_render()

    def _hide_quiz(self):
        self._quiz = None
        self._quiz_panel.hide()

    def _quiz_clear_answers(self):
        while self._quiz_answers_lay.count():
            item = self._quiz_answers_lay.takeAt(0)
            child = item.widget()
            if child is not None:
                child.setParent(None)
                child.deleteLater()

    def _quiz_render(self):
        q = self._quiz["questions"][self._quiz["i"]]
        n, total = self._quiz["i"] + 1, len(self._quiz["questions"])
        self._quiz_count_lbl.setText(f"{n} / {total}")
        self._quiz_q_lbl.setText(q.get("question", ""))
        self._quiz_note_lbl.hide()
        self._quiz_next_btn.hide()
        self._quiz["answered"] = False
        self._quiz_clear_answers()

        opts = q.get("options") or []
        if opts:
            for text in opts:
                b = self._quiz_btn("   " + text)
                b.clicked.connect(lambda _=False, t=text: self._quiz_submit(t))
                self._quiz_answers_lay.addWidget(b)
        else:
            row = QWidget(); _set_plain_style(row, "background: transparent;")
            h = QHBoxLayout(row); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(6)
            field = QLineEdit()
            field.setFont(_ui_font(9))
            field.setPlaceholderText("your answer")
            _set_plain_style(field, f"""
                QLineEdit {{
                    background: {C.PANEL2}; color: {C.WHITE};
                    border: 1px solid {C.BORDER}; border-radius: 2px; padding: 4px 7px;
                }}
                QLineEdit:focus {{ border-color: {C.PRI_DIM}; }}
            """)
            send = self._quiz_btn("ANSWER", primary=True)
            send.setFixedWidth(90)
            field.returnPressed.connect(lambda: self._quiz_submit(field.text()))
            send.clicked.connect(lambda: self._quiz_submit(field.text()))
            h.addWidget(field, stretch=1)
            h.addWidget(send)
            self._quiz_answers_lay.addWidget(row)
            field.setFocus()

    def _quiz_submit(self, given: str):
        if self._quiz is None or self._quiz["answered"]:
            return
        self._quiz["answered"] = True
        q = self._quiz["questions"][self._quiz["i"]]
        grader = self._quiz.get("grader")
        verdict = None
        if callable(grader):
            try:
                verdict = grader(q, given)
            except Exception:
                verdict = None
        self._quiz["results"].append({
            "question": q.get("question", ""),
            "type": q.get("type", ""),
            "given": str(given or "").strip(),
            "answer": q.get("answer", ""),
            "correct": verdict,
        })

        for i in range(self._quiz_answers_lay.count()):
            wdg = self._quiz_answers_lay.itemAt(i).widget()
            if wdg is not None:
                wdg.setEnabled(False)

        if verdict is True:
            mark, colour = "✓  correct", C.GREEN
        elif verdict is False:
            mark, colour = "✕  " + str(q.get("answer", "")), C.RED
        else:
            # Open answers and near-miss gap-fills are SIERRA's to judge. Saying
            # so is honest; marking it wrong here would be a guess.
            mark, colour = "…  noted — I'll go over this one with you", C.ACC2
        note = q.get("note") or ""
        self._quiz_note_lbl.setText(mark + (("\n" + note) if note else ""))
        _set_plain_style(self._quiz_note_lbl, f"color: {colour}; background: transparent;")
        self._quiz_note_lbl.show()

        last = self._quiz["i"] >= len(self._quiz["questions"]) - 1
        self._quiz_next_btn.setText("FINISH  →" if last else "NEXT  →")
        self._quiz_next_btn.show()
        self._quiz_next_btn.setFocus()

    def _quiz_next(self):
        if self._quiz is None:
            return
        if self._quiz["i"] >= len(self._quiz["questions"]) - 1:
            self._quiz_finish()
        else:
            self._quiz["i"] += 1
            self._quiz_render()

    def _quiz_finish(self):
        if self._quiz is None:
            return
        topic = self._quiz["topic"]
        results = self._quiz["results"]
        right = sum(1 for r in results if r["correct"] is True)
        unsure = sum(1 for r in results if r["correct"] is None)
        total = len(results)
        self._quiz_panel.hide()
        self._quiz = None

        self._log.append_log(f"QUIZ: {topic or 'quiz'} — {right}/{total} correct")

        # Hand it back to SIERRA as a message, not as a tool return: the tool
        # call ended minutes ago. This is the same channel a dropped file uses.
        lines = [f"[QUIZ_DONE] topic={topic or 'general'} | "
                 f"auto-marked {right}/{total} correct"
                 + (f", {unsure} still need your marking" if unsure else "")]
        for i, r in enumerate(results, 1):
            state = ("correct" if r["correct"] is True
                     else "wrong" if r["correct"] is False else "NEEDS MARKING")
            lines.append(
                f"{i}. [{r['type']}] {r['question']} | they answered: "
                f"{r['given'] or '(blank)'} | expected: {r['answer']} | {state}")
        lines.append(
            "Mark every question flagged NEEDS MARKING yourself — accept an answer "
            "that means the same thing. Then tell them how they did in their own "
            "language: the score, what they got wrong and why, in a couple of "
            "sentences. Offer another round only if it fits. "
            "Remember something only if it would still matter next week — that they "
            "are working through a subject, or keep missing the same thing. A score "
            "from one session is not worth a memory, and a memory per quiz would "
            "bury the things that are.")
        msg = "\n".join(lines)
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(msg,), daemon=True).start()

    def _build_footer(self) -> QWidget:
        w = QWidget()
        w.setFixedHeight(34)
        w.setStyleSheet("background: #050505;")
        lay = QHBoxLayout(w); lay.setContentsMargins(14, 0, 14, 0)

        def _fl(txt, color=C.TEXT_MED):
            l = QLabel(txt); l.setFont(QFont("Courier New", 10))
            _set_plain_style(l, f"color: {color}; background: transparent;")
            return l

        lay.addWidget(_fl("[F4] Mute  ·  [F11] Fullscreen"))
        lay.addStretch()
        lay.addWidget(_fl("By Vedant", C.PRI_DIM))
        return w

    def _on_file_selected(self, path: str):
        self._current_file = path or None
        self._file_hint.setVisible(bool(path))
        if not path:
            self._file_hint.clear()
            return
        p    = Path(path)
        size = _fmt_size(p.stat().st_size)
        self._file_hint.setText(f"{p.name}  ·  {size}  ·  Tell {self._assistant_name} what to do with it")
        self._log.append_log(f"FILE: {p.name} ({size}) loaded")
        if self.on_text_command:
            msg = (
                f"[FILE_UPLOADED] path={path} | name={p.name} | "
                f"type={p.suffix.lstrip('.')} | size={size} | "
                f"Briefly tell the user you can see the file '{p.name}' "
                f"({size}) has been uploaded and ask what they'd like to do with it."
            )
            threading.Thread(target=self.on_text_command, args=(msg,), daemon=True).start()

    # ── Auto-start ──────────────────────────────────────────────────────────────

    def _check_autostart(self) -> bool:
        """Returns True if auto-start is currently registered on this OS."""
        try:
            if _OS == "Windows":
                import winreg
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ)
                try:
                    winreg.QueryValueEx(key, "SIERRA_AI")
                    return True
                except FileNotFoundError:
                    return False
                finally:
                    winreg.CloseKey(key)
            elif _OS == "Darwin":
                return (Path.home() / "Library" / "LaunchAgents"
                        / "com.sierra.assistant.plist").exists()
            else:
                return (Path.home() / ".config" / "autostart" / "sierra.desktop").exists()
        except Exception:
            return False

    def _repair_windows_autostart(self) -> None:
        """Ensure opted-in Windows installs start hidden at every sign-in.

        This also repairs old installs whose config incorrectly said setup had
        completed even though the Run entry was never written.
        """
        if _OS != "Windows":
            return
        from memory.config_manager import get_autostart_enabled
        if not get_autostart_enabled():
            return
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if not pythonw.exists():
            return
        run_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        script = Path(__file__).resolve().parent / "main.py"
        expected = f'"{pythonw}" "{script}"'
        key = None
        try:
            import winreg
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, run_path, 0,
                                     winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE)
            try:
                current, _kind = winreg.QueryValueEx(key, "SIERRA_AI")
            except FileNotFoundError:
                current = ""
            if str(current).strip() != expected:
                winreg.SetValueEx(key, "SIERRA_AI", 0, winreg.REG_SZ, expected)
                print("[SIERRA] Auto-start is ready; Sierra will launch hidden at sign-in.")

            # The per-user Startup folder is a second Windows-native launch
            # path.  It covers PCs where a security suite has disabled Run-key
            # startup items.  The single-instance mutex in main.py makes the
            # duplicate trigger harmless: exactly one Sierra keeps the microphone.
            appdata = os.environ.get("APPDATA")
            if appdata:
                startup = (Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
                           / "Programs" / "Startup")
                startup.mkdir(parents=True, exist_ok=True)
                launcher = startup / "Sierra Assistant.vbs"
                vbs_command = expected.replace('"', '""')
                launcher.write_text(
                    'Set shell = CreateObject("WScript.Shell")\n'
                    f'shell.Run "{vbs_command}", 0, False\n',
                    encoding="utf-8",
                )
        except Exception as e:
            print(f"[SIERRA] Could not update hidden auto-start: {e}")
        finally:
            if key is not None:
                try:
                    import winreg
                    winreg.CloseKey(key)
                except Exception:
                    pass

    def _toggle_autostart(self):
        currently_on = self._check_autostart()
        try:
            script = str(Path(__file__).resolve().parent / "main.py")
            if _OS == "Windows":
                import winreg
                reg = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_ALL_ACCESS)
                if currently_on:
                    winreg.DeleteValue(reg, "SIERRA_AI")
                    appdata = os.environ.get("APPDATA")
                    if appdata:
                        launcher = (Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
                                    / "Programs" / "Startup" / "Sierra Assistant.vbs")
                        launcher.unlink(missing_ok=True)
                else:
                    pythonw = Path(sys.executable).parent / "pythonw.exe"
                    if not pythonw.exists():
                        raise FileNotFoundError(
                            "pythonw.exe is required for a hidden Windows auto-start."
                        )
                    exe = str(pythonw)
                    winreg.SetValueEx(reg, "SIERRA_AI", 0, winreg.REG_SZ,
                                      f'"{exe}" "{script}"')
                winreg.CloseKey(reg)
            elif _OS == "Darwin":
                plist_dir = Path.home() / "Library" / "LaunchAgents"
                plist_dir.mkdir(parents=True, exist_ok=True)
                plist = plist_dir / "com.sierra.assistant.plist"
                if currently_on:
                    plist.unlink(missing_ok=True)
                else:
                    plist.write_text(
                        '<?xml version="1.0" encoding="UTF-8"?>\n'
                        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                        '<plist version="1.0"><dict>\n'
                        '  <key>Label</key><string>com.sierra.assistant</string>\n'
                        '  <key>ProgramArguments</key><array>\n'
                        f'    <string>{sys.executable}</string>\n'
                        f'    <string>{script}</string>\n'
                        '  </array>\n'
                        '  <key>RunAtLoad</key><true/>\n'
                        '</dict></plist>\n'
                    )
            else:
                desk_dir = Path.home() / ".config" / "autostart"
                desk_dir.mkdir(parents=True, exist_ok=True)
                desk = desk_dir / "sierra.desktop"
                if currently_on:
                    desk.unlink(missing_ok=True)
                else:
                    desk.write_text(
                        "[Desktop Entry]\n"
                        f"Name={self._assistant_name}\n"
                        f"Exec={sys.executable} {script}\n"
                        "Type=Application\nTerminal=false\n"
                        "X-GNOME-Autostart-enabled=true\n"
                    )
            enabled = not currently_on
            self._update_autostart_btn(enabled)
            from memory.config_manager import save_autostart_enabled, save_autostart_initialized
            save_autostart_enabled(enabled)
            save_autostart_initialized()
            self._log.append_log(
                f"SYS: Auto-start {'enabled' if enabled else 'disabled'}.")
        except Exception as e:
            self._log.append_log(f"ERR: Auto-start failed — {e}")

    def _update_autostart_btn(self, enabled: bool):
        self._autostart_btn.setText(f"Auto-start: {'On' if enabled else 'Off'}")
        _style_settings_button(self._autostart_btn, active=enabled, row=True)

    def _toggle_brief(self):
        from memory.config_manager import get_brief_enabled, save_brief_enabled
        new_val = not get_brief_enabled()
        save_brief_enabled(new_val)
        self._update_brief_btn(new_val)

    # ── Wake word settings ───────────────────────────────────────────────────

    def _wake_state(self) -> dict:
        """Combined state for the two wake-word buttons. Readiness is a cheap,
        deterministic on-disk check now (see core.wake_word.is_ready), so there
        is nothing to cache — the button never flickers to a stale value."""
        if self.wake_get_state:
            try:
                s = self.wake_get_state()
                return {"ready": bool(s.get("ready")),
                        "enabled": bool(s.get("enabled")),
                        "awake": bool(s.get("awake"))}
            except Exception:
                pass
        # Before SierraLive has wired its callback (drawer built at startup).
        ready, enabled = False, False
        try:
            from core.wake_word import is_ready
            from memory.config_manager import get_wake_word_enabled
            ready, enabled = is_ready(), get_wake_word_enabled()
        except Exception:
            pass
        return {"ready": ready, "enabled": enabled, "awake": True}

    def _refresh_wake_btns(self):
        if not hasattr(self, '_wake_btn'):
            return
        st = self._wake_state()
        self._wake_btn.setEnabled(True)
        active = st["ready"] and st["enabled"]
        if not st["ready"]:
            self._wake_btn.setText("Wake word: Download")
        else:
            self._wake_btn.setText(f"Wake word: {'On' if active else 'Off'}")
        _style_settings_button(self._wake_btn, active=active, row=True)
        self._wake_sleep_btn.setVisible(active)
        self._wake_sleep_btn.setText("Sleep now" if st["awake"] else "Wake now")
        if self._quick_drawer.isVisible():
            self._position_quick_drawer()

    def _refresh_talk_btns(self):
        """Repaint the push-to-talk row from the saved setting."""
        if not hasattr(self, "_ptt_btn"):
            return
        from core.hotkey import chord_label
        from memory.config_manager import get_push_to_talk_enabled
        ptt = get_push_to_talk_enabled()
        self._ptt_btn.setText(f"Push-to-talk: {chord_label()}" if ptt
                              else "Push-to-talk: Off")
        _style_settings_button(self._ptt_btn, active=ptt, row=True)
        self._ptt_btn.setToolTip(
            "Microphone stays closed until you hold the key — nothing is sent "
            "while you are not holding it." if ptt
            else "Hold a key to talk instead of streaming the mic continuously.")


    def _toggle_ptt(self):
        from memory.config_manager import (get_push_to_talk_enabled,
                                           save_push_to_talk_enabled)
        want = not get_push_to_talk_enabled()
        save_push_to_talk_enabled(want)
        scope = None
        if self.on_push_to_talk:
            try:
                scope = self.on_push_to_talk(want)
            except Exception as e:
                self._log.append_log(f"ERR: Push-to-talk failed — {e}")
                save_push_to_talk_enabled(False)
                want = False
        self._apply_ptt_shortcut(want and scope != "global")
        self._refresh_talk_btns()

    def _apply_ptt_shortcut(self, needed: bool):
        """Bind the chord inside the window when no global hook is available.

        On macOS and Linux there is no dependency-free way to read global key
        state, so the chord is at least live whenever this window has focus.
        Qt gives no key-release for a QShortcut, so a press latches the mic open
        and a short timer closes it; held down, auto-repeat keeps pushing that
        timer out, which behaves like holding a key.
        """
        from PyQt6.QtGui import QKeySequence, QShortcut
        from core.hotkey import qt_sequence

        if not needed:
            sc = getattr(self, "_ptt_sc", None)
            if sc is not None:
                sc.setEnabled(False)
                self._ptt_sc = None
            self._ptt_hold(False)
            return
        if getattr(self, "_ptt_sc", None) is not None:
            return

        self._ptt_release = QTimer(self)
        self._ptt_release.setSingleShot(True)
        self._ptt_release.setInterval(420)
        self._ptt_release.timeout.connect(lambda: self._ptt_hold(False))

        def _press():
            self._ptt_hold(True)
            self._ptt_release.start()

        self._ptt_sc = QShortcut(QKeySequence(qt_sequence()), self)
        self._ptt_sc.setAutoRepeat(True)
        self._ptt_sc.activated.connect(_press)

    def _ptt_hold(self, held: bool):
        """Report a windowed press/release to whoever owns the microphone."""
        cb = getattr(self, "ptt_hold", None)
        if cb:
            try:
                cb(bool(held))
            except Exception:
                pass

    def _toggle_wake_word(self):
        st = self._wake_state()
        if not st["ready"]:
            # First time: install the local keyword spotter and model in a worker thread.
            self._wake_btn.setText("Downloading wake word…")
            self._wake_btn.setEnabled(False)
            def _work():
                try:
                    from core.wake_word import install_and_download
                    ok, msg = install_and_download(
                        logger=lambda m: self._log_sig.emit(f"SYS: {m}"))
                except Exception as e:
                    ok, msg = False, str(e)
                if ok and self.on_wake_toggle:
                    try:
                        self.on_wake_toggle(True)   # auto-enable after a successful download
                    except Exception:
                        pass
                self._wake_dl_sig.emit(ok, msg)
            threading.Thread(target=_work, daemon=True).start()
            return
        # Already downloaded → just flip enabled/disabled through SierraLive.
        if self.on_wake_toggle:
            try:
                self.on_wake_toggle(not st["enabled"])
            except Exception:
                pass
        self._refresh_wake_btns()

    def _on_wake_install_done(self, ok: bool, msg: str):
        self._log_sig.emit(f"SYS: {'Wake word ready.' if ok else 'Wake word setup failed: ' + msg}")
        self._refresh_wake_btns()

    def _tap_wake_manual(self):
        if self.on_wake_manual:
            try:
                self.on_wake_manual()
            except Exception:
                pass
        self._refresh_wake_btns()

    def _update_brief_btn(self, enabled: bool):
        self._brief_btn.setText(f"Startup greeting: {'On' if enabled else 'Off'}")
        _style_settings_button(self._brief_btn, active=enabled, row=True)

    # ── Customization ────────────────────────────────────────────────────────────

    def _open_customize(self):
        cfg = _read_full_config()
        ov = CustomizeOverlay(
            cfg.get("assistant_name", "SIERRA") or "SIERRA",
            cfg.get("voice_name", ""),
            parent=self.centralWidget(),
            voice_style=cfg.get("voice_style", "natural"),
        )
        self._customize_ov = ov
        ov.saved.connect(self._apply_name_update)
        self._show_settings_overlay(ov)

    def _apply_name_update(self, name: str, voice: str = "", voice_style: str = ""):
        self._assistant_name = name.strip() or "SIERRA"
        display = self._assistant_name.upper()
        self.setWindowTitle(f"{display} — {APP_VERSION}")
        self._title_lbl.setText(display)
        self._update_subtitle()
        # Voice change → persist and, if it actually changed, rebuild the Live
        # session so the new voice takes effect (it's fixed at connect time).
        voice_changed = False
        style_changed = False
        prefs_changed = False
        if voice:
            from memory.config_manager import get_voice, save_voice
            if voice != get_voice():
                save_voice(voice)
                voice_changed = True

        from memory.config_manager import (
            get_cognitive_preferences, get_voice_preferences,
            save_cognitive_preferences, save_voice_preferences,
        )

        old_prefs = get_voice_preferences()
        new_prefs = old_prefs
        old_cog = get_cognitive_preferences()
        new_cog = old_cog
        cog_changed = False
        ov = getattr(self, "_customize_ov", None)
        if ov is not None and hasattr(ov, "voice_preferences"):
            new_prefs = ov.voice_preferences()
            prefs_changed = new_prefs != old_prefs
        if ov is not None and hasattr(ov, "cognitive_preferences"):
            new_cog = ov.cognitive_preferences()
            cog_changed = new_cog != old_cog

        try:
            data = _read_full_config()
            data["assistant_name"] = self._assistant_name
            if voice_style in ("natural", "gentle", "expressive"):
                style_changed = voice_style != data.get("voice_style", "natural")
                data["voice_style"] = voice_style
            API_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")
            if prefs_changed:
                save_voice_preferences(new_prefs)
            if cog_changed:
                save_cognitive_preferences(new_cog)
            self._log.append_log(f"SYS: Identity updated — {display}")
            if voice_changed:
                self._log.append_log(f"SYS: Voice set — {voice}")
            if style_changed:
                self._log.append_log(f"SYS: Voice delivery set — {voice_style}")
            if prefs_changed:
                state_txt = "enabled" if new_prefs.get("enhancement_enabled", True) else "bypassed (original)"
                self._log.append_log(f"SYS: Voice expression — {state_txt}")
            if cog_changed:
                cog_txt = "enabled" if new_cog.get("enhancement_enabled", True) else "disabled (baseline)"
                self._log.append_log(f"SYS: Judgment & autonomy — {cog_txt} (L{new_cog.get('autonomy_level', 2)})")
        except Exception as e:
            self._log.append_log(f"ERR: Config save failed — {e}")

        if (voice_changed or style_changed or prefs_changed or cog_changed) and self.on_voice_change:
            self.on_voice_change()

    def _centre_overlay(self, ov) -> None:
        """Place a floating overlay in the middle of the HUD and show it."""
        cw = self.centralWidget()
        ov.adjustSize()
        ov.setGeometry(
            max(0, (cw.width()  - ov.width())  // 2),
            max(0, (cw.height() - ov.height()) // 2),
            ov.width(), ov.height(),
        )
        ov.show()
        ov.raise_()

    def _position_settings_overlay(self, overlay):
        area = self.centralWidget()
        preferred = overlay.sizeHint()
        height = min(preferred.height(), area.height() - 16)
        if isinstance(overlay, GoogleIntegrationsOverlay):
            height = min(550, area.height() - 16)
        elif isinstance(overlay, PluginSettingsOverlay) and overlay._sections:
            height = min(560, area.height() - 16)
        width = overlay._OW
        overlay.setGeometry((area.width() - width) // 2, (area.height() - height) // 2,
                            width, height)

    def _show_settings_overlay(self, overlay):
        self._drawer_btn.setChecked(False)
        self._toggle_drawer(False)
        if self._settings_overlay is not None:
            self._settings_overlay.hide()
            self._settings_overlay.deleteLater()
        self._settings_overlay = overlay
        self._position_settings_overlay(overlay)
        overlay.show()
        overlay.raise_()

    # ── Audio devices ────────────────────────────────────────────────────────

    def _open_audio_devices(self):
        ov = AudioDeviceOverlay(parent=self.centralWidget())
        ov.picked.connect(self._on_audio_devices_applied)
        self._show_settings_overlay(ov)

    def _on_audio_devices_applied(self):
        self._log.append_log("SYS: Audio devices updated.")
        if self.on_audio_device_change:
            self.on_audio_device_change()

    # ── Memory panel ─────────────────────────────────────────────────────────

    def _open_memory_panel(self):
        ov = MemoryOverlay(parent=self.centralWidget())
        self._show_settings_overlay(ov)

    # ── Irreversible-action confirmation ─────────────────────────────────────

    def _show_confirm_banner(self, title: str, detail: str, ticket):
        from core.confirm import TIMEOUT_SECONDS, pending_ticket

        if ticket is None or pending_ticket() != ticket:
            return
        self._hide_confirm_banner()
        if not self.isVisible():
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.show()
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self._telegram_private_confirm = title.startswith(("Telegram Personal", "WhatsApp ·", "X Personal ·"))
        ov = ConfirmBanner(title, detail, parent=self.centralWidget())
        ov.answered.connect(lambda accepted: self._on_confirm_answered(accepted, ticket))
        if title.startswith("WhatsApp ·"):
            from core.confirm import postpone

            button = _dash_button("Postpone", lambda: postpone(ticket), 28)
            ov.layout().addWidget(button)
        self._centre_overlay(ov)
        self._confirm_overlay = ov

        def expire():
            if self._confirm_overlay is ov:
                self._on_confirm_answered(False, ticket)

        QTimer.singleShot(round(TIMEOUT_SECONDS * 1000), expire)

    def _hide_confirm_banner(self):
        ov = getattr(self, "_confirm_overlay", None)
        if ov is not None:
            ov.hide()
            ov.deleteLater()
            self._confirm_overlay = None
        self._telegram_private_confirm = False

    def _on_confirm_answered(self, accepted: bool, ticket):
        if ticket is None:
            return
        try:
            from core.confirm import resolve
            resolve(bool(accepted), ticket=ticket)
        except Exception as e:
            self._log.append_log(f"ERR: Confirmation failed — {e}")

    def _open_plugin_manager(self):
        plugins = self.get_plugins() if self.get_plugins else []
        ov = PluginManagerOverlay(plugins, parent=self.centralWidget())
        self._show_settings_overlay(ov)

    def _select_workspace_button(self, view):
        for name, button in self._workspace_buttons.items():
            button.setChecked(name == view)

    def _show_workspace(self, view):
        if self._settings_overlay is not None:
            self._settings_overlay.hide()
        self._select_workspace_button(view)
        if view == "Dashboard":
            self._workspace_pages.setCurrentWidget(self._dashboard_page)
        else:
            self._workspace_pages.setCurrentWidget(self._connections_workspace)
            self._connections_workspace.show_view(view)
            self._connections_workspace.refresh()

    def _open_integrations(self):
        self._show_workspace("Connections")

    def _open_connection_entry(self, entry):
        kind, _, key = entry.key.partition(":")
        if kind == "google":
            self._open_google_integrations(key)
        elif kind == "token":
            self._open_integration_token(entry.title, key)
        elif kind == "whatsapp":
            self._open_whatsapp_integrations()
        elif kind == "x":
            self._open_x_integrations()
        elif kind == "web":
            from actions.open_app import open_app

            message = open_app({"app_name": key, "web": True})
            self._log.append_log(message)
            self._connections_workspace.show_feedback(message)
        elif kind == "fyers":
            self._connections_workspace.refresh()
            QMessageBox.information(self, "Connect FYERS",
                                    "Open Connect_FYERS.command from the SIERRA project folder to sign in. "
                                    "The Connections page checks your saved session with a read-only quote.")
        elif kind == "telegram":
            QMessageBox.information(self, "Pair Telegram",
                                    "Open Connect_Telegram.command from the SIERRA project folder "
                                    "and follow the prompts to pair a private chat.")

    def _open_integration_tools(self):
        self._show_workspace("Dashboard")
        overlay = IntegrationsOverlay(
            self._open_google_integrations, self._open_whatsapp_integrations,
            self._open_x_integrations, self._open_integration_token, self._open_reference, self.centralWidget(),
        )
        self._show_settings_overlay(overlay)

    def _open_reference(self, service):
        if service == "Spotify":
            self._open_spotify()
            return
        if service == "NASA":
            self._open_nasa()
            return
        if service == "Nager.Date":
            self._open_nager_date()
            return
        if service in {"OpenStreetMap", "Nominatim"}:
            self._open_geocoder(service)
            return
        if service == "Open-Meteo":
            self._open_open_meteo()
            return
        if service in {"ChromaDB", "Qdrant"}:
            self._open_document_index(service)
            return
        if service == "Piper":
            self._open_piper()
            return
        if service == "Whisper":
            self._open_whisper()
            return
        if service == "RSS Feeds":
            self._open_rss_feeds()
            return
        if service == "World Bank":
            self._open_world_bank()
            return
        if service == "Frankfurter":
            self._open_frankfurter()
            return
        if service == "SEC EDGAR":
            self._open_sec_edgar()
            return
        from actions import arxiv_search, gdelt, hacker_news, open_library, open_library_read, web_search, wikidata, wikidata_sparql, wikipedia

        is_wikipedia = service == "Wikipedia"
        mode = "Entity lookup"
        if service == "Wikidata":
            mode, accepted = QInputDialog.getItem(
                self, service, "Lookup mode", ["Entity lookup", "SPARQL query"], editable=False,
            )
            if not accepted:
                return
        elif service == "Open Library":
            mode, accepted = QInputDialog.getItem(
                self, service, "Book lookup", ["Search catalog", "Read public ebook"], editable=False,
            )
            if not accepted:
                return
        elif service == "Hacker News":
            mode, accepted = QInputDialog.getItem(
                self, service, "Browse Hacker News", ["Top stories", "Search stories", "Discussion preview"], editable=False,
            )
            if not accepted:
                return
        elif service == "GDELT":
            mode, accepted = QInputDialog.getItem(
                self, service, "Search the past 7 days", ["News articles", "Coverage by day"], editable=False,
            )
            if not accepted:
                return
        if mode == "Top stories":
            topic, accepted = "", True
        elif mode == "Discussion preview":
            topic, accepted = QInputDialog.getText(self, service, "Numeric story ID")
        elif mode == "SPARQL query":
            topic, accepted = QInputDialog.getMultiLineText(self, service, "SPARQL SELECT or ASK query")
        elif mode == "Read public ebook":
            topic, accepted = QInputDialog.getText(self, service, "Internet Archive edition ID")
        else:
            prompt = {"Wikipedia": "Topic or article title", "Wikidata": "Entity name or QID",
                      "DuckDuckGo": "Search query", "arXiv": "Research topic or arXiv ID",
                      "Open Library": "Book title, author, or ISBN", "Hacker News": "Story keywords",
                      "GDELT": "News topic or GDELT query"}[service]
            topic, accepted = QInputDialog.getText(self, service, prompt)
        if not accepted or (mode != "Top stories" and not topic.strip()):
            return
        self._settings_overlay.hide()
        self._show_content(service, f"Searching {service}…")

        def worker():
            if service == "DuckDuckGo":
                self._content_sig.emit(service, web_search.search_duckduckgo(topic))
                return
            if service == "GDELT":
                result = gdelt.lookup({"query": topic, "mode": "coverage" if mode == "Coverage by day" else "articles"})
                entries = [
                    "\n".join(filter(None, [item["title"], " · ".join(filter(None, [item["domain"], item["source_country"], item.get("published_at_utc") or item["seen_at_utc"]])),
                                           item["url"]]))
                    for item in result.get("articles", [])
                ]
                entries.extend(f"{day['date_utc']} UTC: {day['count']} matched articles"
                               for day in result.get("daily_article_counts", []))
                if entries and result.get("message"):
                    entries.insert(0, result["message"])
                if result.get("source"):
                    if entries:
                        entries.append(result["source"])
                    else:
                        result["message"] = (result.get("message") or "No matching GDELT coverage found.") + "\n" + result["source"]
            elif service == "Hacker News":
                lookup_mode = {"Top stories": "top", "Search stories": "search", "Discussion preview": "discussion"}[mode]
                result = hacker_news.lookup({"mode": lookup_mode, "query": topic, "story_id": topic.strip()})
                entries = []
                for story in result.get("stories", []):
                    counts = [f"{story['points']} points" if story["points"] is not None else "",
                              f"{story['comment_count']} comments" if story["comment_count"] is not None else ""]
                    entries.append("\n".join(filter(None, [story["title"], " · ".join(filter(None, counts)),
                                                           story["url"], story["discussion_url"] if story["url"] != story["discussion_url"] else ""])))
                if result.get("story_text"):
                    entries.append(result["story_text"])
                if result.get("comments"):
                    entries.append("Discussion preview")
                    entries.extend(f"{comment['author'] or 'Unknown'}\n{comment['text']}\n{comment['url']}"
                                   for comment in result["comments"])
            elif service == "Open Library":
                if mode == "Read public ebook":
                    result = open_library_read.read({"archive_id": topic.strip()})
                    if result["status"] == "ok":
                        entries = [result["title"], result["text"], result["reader_url"]]
                        if result["next_offset"] is not None:
                            entries.append("Showing the opening excerpt. Open the reader for the full edition.")
                    else:
                        entries = []
                        if result.get("reader_url"):
                            result["message"] += "\n" + result["reader_url"]
                else:
                    result = open_library.lookup({"query": topic})
                    entries = []
                    for book in result.get("books", []):
                        lines = [book["title"]]
                        if book["authors"]:
                            lines.append(", ".join(book["authors"]))
                        if book["first_published"]:
                            lines.append(f"First published {book['first_published']}")
                        if book["edition_count"]:
                            lines.append(f"Editions: {book['edition_count']}")
                        lines.append(book["ebook_access"])
                        if book["public_text_candidates"]:
                            lines.append("Internet Archive edition IDs: " + ", ".join(book["public_text_candidates"]))
                        lines.append(book["url"])
                        entries.append("\n".join(lines))
            elif service == "arXiv":
                result = arxiv_search.search({"query": topic})
                entries = [
                    f"{paper['title']}\n{', '.join(paper['authors'])} · {paper['published']}\n"
                    f"{paper['abstract']}\n{paper['url']}\nPDF: {paper['pdf_url']}"
                    for paper in result.get("papers", [])
                ]
            elif is_wikipedia:
                result = wikipedia.lookup({"query": topic})
                entries = [
                    f"{article['title']}\n{article['summary']}\n{article['url']}" for article in result["articles"]
                ] if result["status"] == "ok" else []
            elif mode == "SPARQL query":
                result = wikidata_sparql.query_wikidata({"query": topic})
                if "answer" in result:
                    entries = ["Yes" if result["answer"] else "No"]
                else:
                    entries = [
                        "\n".join(f"{key}: {value}" for key, value in row.items())
                        for row in result.get("rows", [])
                    ]
                if result.get("truncated"):
                    entries.append("Showing the first 50 rows.")
            else:
                result = wikidata.lookup({"query": topic})
                entries = []
                for item in result.get("items", []):
                    lines = [f"{item['label']} ({item['id']})", item["description"], item["url"]]
                    for fact in item.get("facts", []):
                        value = fact["value"]
                        if isinstance(value, dict):
                            value = value.get("label") or value.get("id") or json.dumps(value, ensure_ascii=False)
                        lines.append(f"{fact['property']}: {value}")
                    entries.append("\n".join(lines))
            message = result.get("message") or "\n\n".join(entries) or f"No matching {service} results found."
            self._content_sig.emit(service, message)

        threading.Thread(target=worker, daemon=True, name=f"{service}Lookup").start()

    def _open_spotify(self):
        from actions import spotify

        modes = {"Connect account": "connect", "Search tracks": "search", "Playback status": "status",
                 "Resume": "play", "Pause": "pause", "Disconnect": "disconnect"}
        choice, accepted = QInputDialog.getItem(self, "Spotify", "Spotify action", list(modes), editable=False)
        if not accepted:
            return
        mode = modes[choice]
        value = ""
        if mode == "connect":
            value, accepted = QInputDialog.getText(
                self, "Connect Spotify", f"Add {spotify.REDIRECT_URI} to your Spotify app’s redirect URIs, then enter its Client ID.",
            )
        elif mode == "search":
            value, accepted = QInputDialog.getText(self, "Spotify", "Track or artist name")
        if not accepted or (mode in {"connect", "search"} and not value.strip()):
            return
        self._settings_overlay.hide()
        self._show_content("Spotify", "Complete Spotify sign-in in the browser…" if mode == "connect" else "Contacting Spotify…")

        def worker():
            if mode == "connect":
                message = spotify.connect(value)
            elif mode == "disconnect":
                message = spotify.disconnect()
            else:
                result = spotify.run({"mode": mode, "query": value})
                lines = [result.get("message", "")]
                if mode == "search" and result["status"] == "ok":
                    lines.extend(f"{track['title']} · {', '.join(track['artists'])}\n{track['url']}"
                                 for track in result.get("tracks", []))
                    if not result.get("tracks"):
                        lines.append("No matching tracks.")
                if mode == "status" and result.get("track"):
                    track = result["track"]
                    state = "Playing" if result.get("playing") else "Paused"
                    lines.append(f"{state}: {track['title']} · {', '.join(track['artists'])}")
                    if result.get("device"):
                        lines.append(f"Device: {result['device']}")
                message = "\n\n".join(filter(None, lines))
            self._content_sig.emit("Spotify", message)

        threading.Thread(target=worker, daemon=True, name="SpotifyIntegration").start()

    def _open_nasa(self):
        from actions.nasa import lookup

        choices = ["Astronomy Picture of the Day", "Search NASA images", "Configure API key"]
        choice, accepted = QInputDialog.getItem(self, "NASA", "Browse NASA", choices, editable=False)
        if not accepted:
            return
        if choice == choices[2]:
            self._open_integration_token("NASA", "nasa")
            return
        apod = choice == choices[0]
        prompt = "Date YYYY-MM-DD (blank for latest)" if apod else "Image topic or mission name"
        value, accepted = QInputDialog.getText(self, "NASA", prompt)
        if not accepted or (not apod and not value.strip()):
            return
        self._settings_overlay.hide()
        self._show_content("NASA", "Loading NASA results…")
        options = {"mode": "apod", "date": value.strip()} if apod else {"mode": "images", "query": value}

        def worker():
            result = lookup(options)
            if result["status"] == "error":
                message = result["message"]
            elif apod:
                item = result["item"]
                message = "\n\n".join(filter(None, [item["title"], item["date"], item["explanation"],
                                                      item["credit"], item["url"], item["image_url"]]))
            else:
                message = "\n\n".join(
                    "\n".join(filter(None, [item["title"], item["date"], item["description"], item["url"]]))
                    for item in result["images"]
                ) or "No matching NASA images."
            self._content_sig.emit("NASA", message)

        threading.Thread(target=worker, daemon=True, name="NasaLookup").start()

    def _open_nager_date(self):
        from datetime import date
        from actions.nager_date import lookup

        country, accepted = QInputDialog.getText(self, "Nager.Date", "Two-letter country code (e.g. US)")
        if not accepted or not country.strip():
            return
        year, accepted = QInputDialog.getInt(self, "Nager.Date", "Calendar year", date.today().year, 1900, 2100)
        if not accepted:
            return
        self._settings_overlay.hide()
        self._show_content("Nager.Date", "Loading public holidays…")

        def worker():
            result = lookup({"country": country, "year": year})
            if result["status"] == "error":
                message = result["message"]
            else:
                lines = [f"{result['country']} · {result['year']}"]
                for item in result["holidays"]:
                    scope = "Nationwide" if item["national"] else (", ".join(item["subdivisions"]) or "Regional")
                    lines.append(f"{item['date']} · {item['name']} ({scope})")
                if not result["holidays"]:
                    lines.append("No matching public holidays.")
                lines.append(result["source"])
                message = "\n".join(lines)
            self._content_sig.emit("Nager.Date", message)

        threading.Thread(target=worker, daemon=True, name="NagerDateHolidays").start()

    def _open_geocoder(self, service):
        from actions import nominatim, openstreetmap

        lookup = openstreetmap.lookup
        if service == "Nominatim":
            lookup = nominatim.lookup
            choices = ["Find a place", "Configure endpoint"]
            choice, accepted = QInputDialog.getItem(self, service, "Nominatim", choices, editable=False)
            if not accepted:
                return
            if choice == choices[1]:
                self._configure_nominatim()
                return
        value, accepted = QInputDialog.getText(
            self, service, "Place, address, or latitude and longitude (19.076, 72.878)",
        )
        if not accepted or not value.strip():
            return
        coordinates = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)\s*", value)
        options = {"mode": "search", "query": value}
        if coordinates:
            options = {"mode": "reverse", "latitude": float(coordinates[1]), "longitude": float(coordinates[2])}
        self._settings_overlay.hide()
        self._show_content(service, "Finding places…")

        def worker():
            result = lookup(options)
            if result["status"] != "ok":
                message = result["message"]
            else:
                entries = [
                    "\n".join(filter(None, [place["name"], place["address"],
                                           f"{place['latitude']}, {place['longitude']}", place["map_url"]]))
                    for place in result["places"]
                ]
                message = "\n\n".join(entries or ["No matching places found."])
                message += f"\n\n{result['attribution']}\n{result['source']}"
            self._content_sig.emit(service, message)

        threading.Thread(target=worker, daemon=True, name=f"{service}Lookup").start()

    def _configure_nominatim(self):
        from actions.nominatim import configure
        from memory.config_manager import get_plugin_setting

        previous = get_plugin_setting("nominatim", "endpoint", "")
        endpoint, accepted = QInputDialog.getText(
            self, "Nominatim", "Self-hosted or third-party Nominatim endpoint", text=previous,
        )
        if not accepted or not endpoint.strip():
            return
        self._settings_overlay.hide()
        self._show_content("Nominatim", "Checking endpoint…")

        def worker():
            self._content_sig.emit("Nominatim", configure(endpoint))

        threading.Thread(target=worker, daemon=True, name="NominatimSettings").start()

    def _open_open_meteo(self):
        from actions.weather_report import weather_action

        city, accepted = QInputDialog.getText(self, "Open-Meteo", "City (e.g. Mumbai, IN)")
        if not accepted or not city.strip():
            return
        self._settings_overlay.hide()
        self._show_content("Open-Meteo", "Loading forecast…")

        def worker():
            self._content_sig.emit("Open-Meteo", weather_action({"city": city, "days": 5}))

        threading.Thread(target=worker, daemon=True, name="OpenMeteoForecast").start()

    def _open_document_index(self, service):
        from actions import chroma_search, qdrant_search

        run = qdrant_search.run if service == "Qdrant" else chroma_search.run
        backend = "local"
        if service == "Qdrant":
            target, accepted = QInputDialog.getItem(
                self, service, "Index location", ["Local Qdrant", "Qdrant Cloud"], editable=False,
            )
            if not accepted:
                return
            if target == "Qdrant Cloud":
                service, backend = target, "cloud"
        modes = {"Search documents": "search", "Index a document": "index", "Remove from index": "remove"}
        if backend == "cloud":
            modes = {
                "Configure Cloud": "configure", "Check Cloud connection": "check",
                **modes, "Remove saved Cloud credentials": "disconnect",
            }
        choice, accepted = QInputDialog.getItem(self, service, "Document search", list(modes), editable=False)
        if not accepted:
            return
        mode = modes[choice]
        if mode in {"configure", "check", "disconnect"}:
            self._configure_qdrant_cloud(mode)
            return
        if mode == "index":
            title = "Upload document text to Qdrant Cloud" if backend == "cloud" else "Index document"
            value, _ = QFileDialog.getOpenFileName(self, title, "", "Documents (*.txt *.md *.pdf)")
        elif mode == "remove":
            value, accepted = QInputDialog.getText(self, service, "Path of the indexed document")
        else:
            value, accepted = QInputDialog.getText(self, service, "Search indexed documents")
        if not accepted or not value.strip():
            return
        self._settings_overlay.hide()
        status = "Working with Qdrant Cloud…" if backend == "cloud" else "Working locally…"
        self._show_content(service, status)
        options = {"mode": mode, "query" if mode == "search" else "file_path": value}
        if backend == "cloud":
            options["backend"] = backend

        def worker():
            result = run(options)
            lines = [
                f"{Path(hit['file']).name} · Passage {hit['passage']}\n{hit['text']}\n{hit['file']}"
                for hit in result.get("matches", [])
            ]
            message = result.get("message") or "\n\n".join(lines) or "No matching passages."
            self._content_sig.emit(service, message)

        threading.Thread(target=worker, daemon=True, name=f"{service}Documents").start()

    def _configure_qdrant_cloud(self, mode):
        from actions import qdrant_search

        if mode == "configure":
            url, accepted = QInputDialog.getText(self, "Qdrant Cloud", "HTTPS cluster endpoint")
            if not accepted or not url.strip():
                return
            key, accepted = QInputDialog.getText(self, "Qdrant Cloud", "Database API key", QLineEdit.EchoMode.Password)
            if not accepted or not key.strip():
                return
            def action():
                return qdrant_search.configure_cloud(url, key)
        else:
            action = qdrant_search.check_cloud if mode == "check" else qdrant_search.disconnect_cloud
        self._settings_overlay.hide()
        self._show_content("Qdrant Cloud", "Updating connection…" if mode != "check" else "Checking connection…")

        def worker():
            self._content_sig.emit("Qdrant Cloud", action())

        threading.Thread(target=worker, daemon=True, name="QdrantCloudSettings").start()

    def _open_piper(self):
        from core import piper_voice
        from core.tts import PiperTTSEngine

        current = "Piper" if piper_voice.enabled() else "Default"
        choices = ["Preview English voice", "Use Piper for offline replies", "Use default offline voice"]
        choice, accepted = QInputDialog.getItem(
            self, "Piper", f"Offline voice: {current}", choices, editable=False,
        )
        if not accepted:
            return
        self._settings_overlay.hide()
        self._show_content("Piper", "Preparing voice…")

        def worker():
            try:
                if choice == choices[0]:
                    PiperTTSEngine().speak("Hello. This is Sierra speaking with the Piper voice.")
                    message = "Piper preview complete."
                else:
                    use_piper = choice == choices[1]
                    if use_piper:
                        piper_voice.prepare()
                    piper_voice.set_enabled(use_piper)
                    name = "Piper" if use_piper else "the default voice"
                    message = f"Restart Sierra to use {name} for offline replies."
            except Exception:
                message = "Could not finish the Piper operation. Check the voice files and audio output, then try again."
            self._content_sig.emit("Piper", message)

        threading.Thread(target=worker, daemon=True, name="PiperSettings").start()

    def _open_whisper(self):
        from actions.file_processor import file_processor

        path, _ = QFileDialog.getOpenFileName(
            self, "Transcribe with Whisper", "", "Audio and video (*.wav *.mp3 *.ogg *.m4a *.aac *.flac *.mp4 *.mov *.mkv *.webm *.avi)",
        )
        if not path:
            return
        self._settings_overlay.hide()
        self._show_content("Whisper", "Transcribing locally… The first run downloads the Whisper model.")

        def worker():
            message = file_processor({"file_path": path, "action": "transcribe_whisper"})
            self._content_sig.emit("Whisper", message)

        threading.Thread(target=worker, daemon=True, name="WhisperTranscription").start()

    def _open_rss_feeds(self):
        from actions.rss_feeds import run

        modes = {"Read a feed URL": "read", "Save a feed URL": "save",
                 "Read a saved feed": "read", "Remove a saved feed": "remove"}
        choice, accepted = QInputDialog.getItem(self, "RSS Feeds", "Feed action", list(modes), editable=False)
        if not accepted:
            return
        if "saved feed" in choice:
            result = run({"mode": "list"})
            if not result.get("feeds"):
                self._settings_overlay.hide()
                self._show_content("RSS Feeds", result.get("message", "No saved feeds. Choose Save a feed URL to add one."))
                return
            feeds = {f"{index}. {feed['title']}": feed["url"] for index, feed in enumerate(result["feeds"], 1)}
            selected, accepted = QInputDialog.getItem(self, "RSS Feeds", "Saved feed", list(feeds), editable=False)
            if not accepted:
                return
            url = feeds[selected]
        else:
            url, accepted = QInputDialog.getText(self, "RSS Feeds", "RSS or Atom feed URL")
            if not accepted or not url.strip():
                return
        self._settings_overlay.hide()
        self._show_content("RSS Feeds", "Loading feed…")

        def worker():
            result = run({"mode": modes[choice], "url": url})
            lines = [result.get("message", "")]
            if "posts" in result:
                lines.append(result["title"])
                lines.extend("\n".join(filter(None, [post["title"], post["published"], post["summary"], post["url"]]))
                             for post in result["posts"])
                if not result["posts"]:
                    lines.append("No posts found.")
            self._content_sig.emit("RSS Feeds", "\n\n".join(filter(None, lines)))

        threading.Thread(target=worker, daemon=True, name="RSSFeeds").start()

    def _open_world_bank(self):
        from actions.world_bank import INDICATORS, lookup

        country, accepted = QInputDialog.getText(self, "World Bank", "Country or region code (e.g. IND)")
        if not accepted or not country.strip():
            return
        custom = "Enter another indicator code…"
        indicator, accepted = QInputDialog.getItem(
            self, "World Bank", "Indicator", [*INDICATORS, custom], editable=False,
        )
        if not accepted:
            return
        if indicator == custom:
            indicator, accepted = QInputDialog.getText(self, "World Bank", "Indicator code")
            if not accepted or not indicator.strip():
                return
        else:
            indicator = INDICATORS[indicator]
        self._settings_overlay.hide()
        self._show_content("World Bank", "Loading latest observations…")

        def worker():
            result = lookup({"country": country, "indicator": indicator})
            if result["status"] == "error":
                message = result["message"]
            else:
                lines = [f"{result['country']} · {result['indicator']}"]
                lines.extend(f"{item['year']}: {item['value']:,}" for item in result["observations"])
                if not result["observations"]:
                    lines.append("No published values for this period.")
                lines.append(result["source_url"])
                message = "\n".join(lines)
            self._content_sig.emit("World Bank", message)

        threading.Thread(target=worker, daemon=True, name="WorldBankLookup").start()

    def _open_frankfurter(self):
        from actions.frankfurter import convert

        text, accepted = QInputDialog.getText(
            self, "Frankfurter", "Amount, source, target, optional date (e.g. 100 USD INR)",
        )
        if not accepted:
            return
        parts = text.split()
        self._settings_overlay.hide()
        if len(parts) not in {3, 4}:
            self._show_content("Frankfurter", "Enter an amount and two currency codes. For example, 100 USD INR.")
            return
        amount, base, quote = parts[:3]
        params = {"amount": amount, "base": base, "quote": quote}
        if len(parts) == 4:
            params["date"] = parts[3]
        self._show_content("Frankfurter", "Loading exchange rate…")

        def worker():
            result = convert(params)
            if result["status"] == "error":
                message = result["message"]
            else:
                message = f"{result['amount']} {result['base']} ≈ {result['converted']} {result['quote']}"
                if result["rate_date"]:
                    message += f"\nReference rate: {result['rate']} · {result['rate_date']}"
                message += f"\n{result['source']}"
            self._content_sig.emit("Frankfurter", message)

        threading.Thread(target=worker, daemon=True, name="FrankfurterLookup").start()

    def _open_sec_edgar(self):
        from actions.sec_edgar import filings

        query, accepted = QInputDialog.getText(self, "SEC EDGAR", "US ticker or SEC CIK")
        if not accepted or not query.strip():
            return
        forms = ["All recent filings", "10-K", "10-Q", "8-K", "20-F", "6-K"]
        form, accepted = QInputDialog.getItem(self, "SEC EDGAR", "Filing type", forms, editable=False)
        if not accepted:
            return
        self._settings_overlay.hide()
        self._show_content("SEC EDGAR", "Loading filings…")

        def worker():
            result = filings({"query": query, "form": "" if form == forms[0] else form})
            if result["status"] == "ok":
                lines = [result["company"]]
                if result["filings"]:
                    lines.extend(f"{item['form']} · Filed {item['filing_date']}\n{item['filing_url']}"
                                 for item in result["filings"])
                else:
                    lines.append("No matching forms in the recent filings.")
            else:
                lines = [result["message"]]
            if result.get("source_url"):
                lines.append(result["source_url"])
            self._content_sig.emit("SEC EDGAR", "\n\n".join(lines))

        threading.Thread(target=worker, daemon=True, name="EdgarLookup").start()

    def _open_integration_token(self, name, account):
        overlay = IntegrationTokenOverlay(name, account, self._open_integrations, self.centralWidget())
        overlay.connection_changed.connect(self._connections_workspace.refresh)
        self._show_settings_overlay(overlay)

    def _open_x_integrations(self):
        from actions.x_personal import handle

        self._show_settings_overlay(XIntegrationsOverlay(self.on_x_integrations or handle, self.centralWidget()))

    def _open_whatsapp_integrations(self):
        from actions.whatsapp_personal import handle

        run = self.on_whatsapp_integrations or handle
        overlay = WhatsAppIntegrationsOverlay(run, self.centralWidget())
        overlay.connection_changed.connect(self._connections_workspace.update_whatsapp)
        self._show_settings_overlay(overlay)

    def _open_google_integrations(self, service_key=None):
        overlay = GoogleIntegrationsOverlay(self.centralWidget())
        overlay.status_changed.connect(self._connections_workspace.update_google)
        if self.on_google_integrations_change:
            overlay.changed.connect(self.on_google_integrations_change)
        self._show_settings_overlay(overlay)
        if service_key:
            overlay.focus_service(service_key)

    def _open_plugin_settings(self):
        sections = self.get_plugin_settings() if self.get_plugin_settings else []
        ov = PluginSettingsOverlay(sections, parent=self.centralWidget())
        self._show_settings_overlay(ov)

    # ── Clipboard intelligence ───────────────────────────────────────────────────

    def _on_clipboard_changed(self):
        try:
            clipboard = QApplication.clipboard()
            mime = clipboard.mimeData()
            if mime is None or mime.hasFormat("application/x-sierra-activity-log"):
                return
            text = clipboard.text().strip()
            if len(text) >= 10:
                self._clipboard_sig.emit(text)
        except Exception:
            pass

    def _show_clipboard_panel(self, text: str):
        self._clipboard_panel.show_clipboard(text)
        self._position_clipboard_panel()

    def _position_clipboard_panel(self):
        cw = self.centralWidget()
        pw = ClipboardPanel._W
        ph = self._clipboard_panel.sizeHint().height() or ClipboardPanel._H
        x = (cw.width() - pw) // 2
        bottom = self._command_bar.mapTo(cw, QPoint()).y() if self._command_bar.isVisible() else cw.height()
        y = bottom - ph - 6
        self._clipboard_panel.setGeometry(x, y, pw, ph)
        self._clipboard_panel.raise_()

    def _on_clipboard_action(self, cmd: str):
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(cmd,), daemon=True).start()

    # ────────────────────────────────────────────────────────────────────────────

    def _toggle_mute(self):
        self._muted = not self._muted
        self._style_mute_btn()
        if self._muted:
            self._apply_state("MUTED")
            self._log.append_log("SYS: Microphone muted.")
        else:
            self._apply_state("LISTENING")
            self._log.append_log("SYS: Microphone active.")

    def _style_mute_btn(self):
        self._header_mic.setChecked(self._muted)
        self._header_mic.setIcon(_dash_icon("mic_off" if self._muted else "mic"))
        self._header_mic.setToolTip("Unmute microphone [F4]" if self._muted else "Mute microphone [F4]")

    def _send(self):
        txt = self._input.text().strip()
        if not txt: return
        self._input.clear()
        self._log.append_log(f"You: {txt}")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(txt,), kwargs={"manual": True}, daemon=True).start()

    def _apply_state(self, state: str):
        self.hud.set_state(state)
        mini_state = state
        if state == "MUTED":
            try:
                wake = self.wake_get_state() if self.wake_get_state else {}
                asleep = wake.get("enabled", False) and not wake.get("awake", True)
                if asleep:
                    mini_state = "SLEEPING"
            except Exception:
                pass
        if self._mini_icon is not None:
            self._mini_icon.set_state(mini_state)
        tray = getattr(self, "_tray_icon", None)
        if tray is not None:
            tray.setToolTip(f"SIERRA — {str(mini_state or 'sleeping').lower()}")

    def hideEvent(self, event):
        self._screen_hud_visible = False
        # The hidden dashboard does not need a live clock, system polling, or
        # 60 Hz HUD animation while SIERRA waits in the tray.
        for name in ("_clock_tmr", "_metric_tmr"):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        self._screen_hud_visible = True
        super().showEvent(event)
        for name in ("_clock_tmr", "_metric_tmr"):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.start(1000 if name == "_clock_tmr" else 2000)

    def _check_config(self) -> bool:
        if not API_FILE.exists(): return False
        try:
            d = json.loads(API_FILE.read_text(encoding="utf-8"))
            return bool(d.get("gemini_api_key"))
        except Exception:
            return False

    def _show_setup(self):
        ov = SetupOverlay(self.centralWidget())
        cw = self.centralWidget()
        ow, oh = 460, 390
        ov.setGeometry(
            (cw.width()  - ow) // 2,
            (cw.height() - oh) // 2,
            ow, oh,
        )
        ov.done.connect(self._on_setup_done)
        ov.show()
        self._overlay = ov

    def _on_setup_done(self, key: str, os_name: str):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        API_FILE.write_text(
            json.dumps({"gemini_api_key": key, "os_system": os_name}, indent=4),
            encoding="utf-8",
        )
        self._ready = True
        if self._overlay:
            self._overlay.hide()
            self._overlay = None
        from memory.config_manager import get_wake_word_enabled
        initial_state = "SLEEPING" if get_wake_word_enabled() else "LISTENING"
        self._apply_state(initial_state)
        self._assistant_name = _read_full_config().get("assistant_name", "SIERRA") or "SIERRA"
        self._log.append_log(f"SYS: Initialised. OS={os_name.upper()}. {self._assistant_name} online.")
        if self._mini_icon is not None:
            self.hide()
            self._mini_icon.set_state(initial_state)
        from memory.config_manager import (
            get_autostart_initialized, save_autostart_initialized,
        )
        if not get_autostart_initialized():
            if not self._check_autostart():
                self._toggle_autostart()
            else:
                save_autostart_initialized()
        self._repair_windows_autostart()


class _RootShim:
    def __init__(self, app: QApplication):
        self._app = app
    def mainloop(self):
        self._app.exec()
    def protocol(self, *_):
        pass


class SierraUI:
    def __init__(self, face_path: str, size=None):
        self._app = QApplication.instance() or QApplication(sys.argv)
        if sys.platform == "darwin" and self._app.platformName() == "cocoa":
            try:
                from AppKit import NSApp, NSApplicationActivationPolicyAccessory
            except ImportError:
                pass
            else:
                # A regular Dock app's panels stay out of other apps' full-screen
                # Spaces. Accessory mode lets Sierra keep its controls there.
                NSApp.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
        self._app.setApplicationName("Sierra")
        self._app.setApplicationDisplayName("Sierra")
        self._app.setWindowIcon(_sierra_icon())
        self._app.setStyle("Fusion")
        self._app.setFont(_ui_font(9))
        palette = self._app.palette()
        for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Base,
                     QPalette.ColorRole.AlternateBase, QPalette.ColorRole.Button,
                     QPalette.ColorRole.ToolTipBase, QPalette.ColorRole.HighlightedText):
            palette.setColor(role, QColor("black"))
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                     QPalette.ColorRole.ButtonText, QPalette.ColorRole.ToolTipText,
                     QPalette.ColorRole.PlaceholderText, QPalette.ColorRole.Highlight):
            palette.setColor(role, QColor("white"))
        palette.setColor(QPalette.ColorRole.Button, QColor(_BUTTON_GRAY))
        self._app.setPalette(palette)
        self._app.setEffectEnabled(Qt.UIEffect.UI_General, False)
        _set_plain_style(self._app, """
            QWidget { background: black; color: white; border: none; }
            QPushButton:focus, QPushButton:hover, QPushButton:checked {
                font-weight: bold;
            }
            QLineEdit { placeholder-text-color: white; selection-background-color: white; }
            QSplitter::handle { background: black; border: none; }
            QToolTip { background: black; color: white; border: none; }
        """)
        self._app.setStyleSheet(
            self._app.styleSheet()
            + f"""
                QMenu, QDialog, QDialog QWidget,
                QComboBox QAbstractItemView, QToolTip {{
                    background: {_POPUP_GRAY}; color: white;
                }}
                QMenu::item:selected {{ background: {_BUTTON_HOVER_GRAY}; }}
            """
            + _button_finish("QPushButton")
            + _button_finish("QToolButton")
        )
        self._app.setQuitOnLastWindowClosed(False)
        self._win = MainWindow(face_path)
        self._app.aboutToQuit.connect(self._win.stop_camera_stream)
        self._win._quit_sig.connect(self._app.quit, Qt.ConnectionType.QueuedConnection)
        self._mini_icon = MiniAssistantIcon(self._win)
        self._win._mini_icon = self._mini_icon
        self.root = _RootShim(self._app)

        self._tray_icon = QSystemTrayIcon(self._win.windowIcon(), self._app)
        self._win._tray_icon = self._tray_icon
        self._tray_menu = QMenu()
        self._tray_open_action = QAction("Open SIERRA", self._tray_menu)
        self._tray_open_action.triggered.connect(self._show_controls)
        self._tray_menu.addAction(self._tray_open_action)
        self._tray_wake_action = QAction("Wake SIERRA", self._tray_menu)
        self._tray_wake_action.triggered.connect(self._toggle_wake_from_tray)
        self._tray_menu.addAction(self._tray_wake_action)
        self._tray_menu.addSeparator()
        self._tray_exit_action = QAction("Exit SIERRA", self._tray_menu)
        self._tray_exit_action.triggered.connect(self._app.quit)
        self._tray_menu.addAction(self._tray_exit_action)
        self._tray_menu.aboutToShow.connect(self._refresh_tray_menu)
        self._tray_icon.setContextMenu(self._tray_menu)
        self._tray_icon.activated.connect(self._on_tray_activated)
        self._tray_icon.setToolTip("SIERRA — starting")
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray_icon.show()

        # A configured desktop assistant starts unobtrusively: keep its
        # floating/tray presence available, but do not put the dashboard in
        # front of the user's work. The tray and quick controls can open it
        # on demand. A fresh installation still shows setup, because it needs
        # the API key before it can work in the background.
        if self._win._ready:
            self._win.hide()
        else:
            self._show_controls()
        try:
            from memory.config_manager import get_wake_word_enabled
            sleeping = get_wake_word_enabled()
        except Exception:
            sleeping = False
        self._mini_icon.set_state("SLEEPING" if sleeping else "LISTENING")

    def _show_controls(self, *_):
        self._win.showNormal()
        self._win.raise_()
        self._win.activateWindow()

    def _toggle_wake_from_tray(self, *_):
        if self._win.on_wake_manual:
            self._win.on_wake_manual()
        else:
            self._show_controls()

    def _refresh_tray_menu(self):
        state = self._win.wake_get_state() if self._win.wake_get_state else {}
        self._tray_wake_action.setText(
            "Sleep SIERRA" if state.get("awake", False) else "Wake SIERRA"
        )

    def _on_tray_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._show_controls()

    @property
    def muted(self) -> bool:
        return self._win._muted

    @muted.setter
    def muted(self, v: bool):
        if v != self._win._muted:
            self._win._toggle_mute()

    @property
    def current_file(self) -> str | None:
        return self._win._drop_zone.current_file()

    @property
    def on_text_command(self):
        return self._win.on_text_command

    @on_text_command.setter
    def on_text_command(self, cb):
        self._win.on_text_command = cb

    @property
    def on_voice_change(self):
        return self._win.on_voice_change

    @on_voice_change.setter
    def on_voice_change(self, cb):
        self._win.on_voice_change = cb

    @property
    def on_audio_device_change(self):
        return self._win.on_audio_device_change

    @on_audio_device_change.setter
    def on_audio_device_change(self, cb):
        self._win.on_audio_device_change = cb

    @property
    def on_camera_toggle(self):
        return self._win.on_camera_toggle

    @on_camera_toggle.setter
    def on_camera_toggle(self, cb):
        self._win.on_camera_toggle = cb

    @property
    def on_screen_toggle(self):
        return self._win.on_screen_toggle

    @on_screen_toggle.setter
    def on_screen_toggle(self, callback):
        self._win.on_screen_toggle = callback

    def set_x_integrations_callback(self, callback):
        self._win.on_x_integrations = callback

    def set_whatsapp_integrations_callback(self, callback):
        self._win.on_whatsapp_integrations = callback

    def set_google_integrations_callback(self, callback):
        self._win.on_google_integrations_change = callback

    def show_confirm(self, title: str, detail: str) -> None:
        """Thread-safe: raise the irreversible-action gate. Called from action
        handlers running in executor threads, so it goes through a signal."""
        title = str(title)
        limit = 12000 if title.startswith(("Telegram Personal", "WhatsApp ·", "X Personal ·")) else 300
        from core.confirm import pending_ticket
        self._win._confirm_sig.emit(title[:120], str(detail)[:limit], pending_ticket())

    def telegram_private_visible(self):
        return getattr(self._win, "_screen_hud_visible", False) and (
            getattr(self._win, "_telegram_private_panel", False)
            or getattr(self._win, "_telegram_private_confirm", False)
        )

    def clear_private_screen_content(self):
        if not self.telegram_private_visible():
            return True
        if getattr(self._win, "_telegram_private_confirm", False):
            return False
        completed = threading.Event()
        self._win._screen_privacy_clear_sig.emit(completed)
        return completed.wait(1) and not self.telegram_private_visible()

    def hide_confirm(self) -> None:
        """Thread-safe: take the gate down."""
        self._win._confirm_hide_sig.emit()

    @property
    def get_plugins(self):
        return self._win.get_plugins

    @get_plugins.setter
    def get_plugins(self, cb):
        self._win.get_plugins = cb

    @property
    def get_plugin_settings(self):
        return self._win.get_plugin_settings

    @get_plugin_settings.setter
    def get_plugin_settings(self, cb):
        self._win.get_plugin_settings = cb

    @property
    def on_wake_toggle(self):
        return self._win.on_wake_toggle

    @on_wake_toggle.setter
    def on_wake_toggle(self, cb):
        self._win.on_wake_toggle = cb

    @property
    def on_wake_manual(self):
        return self._win.on_wake_manual

    @on_wake_manual.setter
    def on_wake_manual(self, cb):
        self._win.on_wake_manual = cb

    @property
    def wake_get_state(self):
        return self._win.wake_get_state

    @wake_get_state.setter
    def wake_get_state(self, cb):
        self._win.wake_get_state = cb

    @property
    def ptt_hold(self):
        return self._win.ptt_hold

    @ptt_hold.setter
    def ptt_hold(self, cb):
        self._win.ptt_hold = cb

    @property
    def on_push_to_talk(self):
        return self._win.on_push_to_talk

    @on_push_to_talk.setter
    def on_push_to_talk(self, cb):
        self._win.on_push_to_talk = cb

    def set_state(self, state: str):
        self._win._state_sig.emit(state)

    @property
    def on_action_history(self):
        return self._win.on_action_history

    @on_action_history.setter
    def on_action_history(self, callback):
        self._win.on_action_history = callback

    @property
    def on_undo_last(self):
        return self._win.on_undo_last

    @on_undo_last.setter
    def on_undo_last(self, callback):
        self._win.on_undo_last = callback

    def request_quit(self):
        self._win._quit_sig.emit()

    @property
    def activity_runtime(self):
        return getattr(self._win, "activity_runtime", None)

    @activity_runtime.setter
    def activity_runtime(self, runtime):
        self._win.activity_runtime = runtime

    def deliver_notice(self, row):
        from concurrent.futures import Future
        receipt = Future()
        self._win._notice_sig.emit(row, receipt)
        return receipt

    def notify_local(self, title: str, message: str):
        self._win._local_alert_sig.emit(title, message)

    def write_log(self, text: str):
        self._win._log_sig.emit(text)

    def wait_for_api_key(self):
        while not self._win._ready:
            time.sleep(0.1)

    def show_task_progress(self, snapshot):
        self._win._task_progress_sig.emit(snapshot)

    def show_content(self, title: str, text: str):
        """Thread-safe: display content in the panel below the HUD."""
        full_text = title in {"Learning", "Trading Intelligence", "Trading Validation"} or title.startswith(("RESEARCH", "FILE ANALYSIS", "WORKFLOW", "Telegram Personal", "WhatsApp ·", "X Personal ·"))
        self._win._content_sig.emit(title[:48], text if full_text else text[:4000])

    def refresh_trading_intelligence(self, text):
        self._win._trading_refresh_sig.emit(text)

    def show_trading_screen(self, result, ticket):
        self._win._trading_screen_sig.emit(result, ticket)

    def show_quiz(self, topic: str, questions, grade=None) -> None:
        """Thread-safe: put an interactive quiz on the board.

        `grade(question, given)` decides each answer — the plugin supplies it so
        the marking rules live with the questions rather than being duplicated
        here. Returning None from it means "SIERRA should judge this one", which
        is how open answers and near-miss gap-fills are handled.

        Returns immediately: the user answers at their own pace and the finished
        result is delivered back through on_text_command.
        """
        self._win._quiz_sig.emit(str(topic or ""), list(questions or []), grade)

    def hide_quiz(self) -> None:
        """Thread-safe: clear any quiz currently on the board."""
        self._win._quiz_hide_sig.emit()

    def show_review(self, title: str, summary: str, findings, unclear=None) -> None:
        """Thread-safe: lay a document review into the panel below the HUD.

        `findings` is a list of {heading, detail, severity, quote, suggestion};
        severity is one of 'serious' / 'caution' / 'note' and decides colour and
        order here, so the caller supplies no styling of its own.
        """
        self._win._review_sig.emit(str(title or ""), str(summary or ""),
                                   list(findings or []), list(unclear or []))

    def prompt_reconfig(self):
        """Thread-safe: show the API key setup overlay (e.g. after an auth error)."""
        self._win._ready = False
        self._win._reconfig_sig.emit()

    def camera_upload_status(self, sending: bool) -> None:
        self._win._cam_upload_sig.emit(sending)

    @property
    def assistant_name(self) -> str:
        return self._win._assistant_name

    def start_speaking(self):
        self.set_state("SPEAKING")

    def stop_speaking(self):
        if not self.muted:
            self.set_state("LISTENING")
