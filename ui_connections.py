"""Desktop views for SIERRA's existing account and service setup routes."""

from dataclasses import dataclass
from math import sin, cos, tau
from threading import Thread

from PyQt6.QtCore import QPointF, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QStackedWidget, QVBoxLayout, QWidget,
)

_GREEN = "#6ee3ae"
_MUTED = "#a1abba"
_BUTTON_STYLE = """
    QPushButton { color: #eff3f7; background: #17202a; border: 1px solid #3b4755;
                  border-radius: 8px; padding: 5px 12px; }
    QPushButton:hover, QPushButton:focus { border-color: #a5b9cb; background: #202d39; }
    QPushButton:disabled { color: #84909e; }
"""
_PICKER_STYLE = """
    QComboBox { color: #eff3f7; background: #17202a; border: 1px solid #3b4755;
                border-radius: 7px; padding: 5px 8px; }
    QComboBox QAbstractItemView { color: #eff3f7; background: #17202a;
                               selection-background-color: #304459; }
"""


@dataclass(frozen=True)
class Entry:
    key: str
    title: str
    short: str
    detail: str


@dataclass(frozen=True)
class Status:
    text: str = "Not connected"
    connected: bool = False


_GOOGLE = {
    "gmail": ("Gmail", "Read or send email from your Google account."),
    "drive": ("Drive", "Find files, upload documents, and manage sharing."),
    "calendar": ("Calendar", "Read your schedule and manage events."),
    "docs": ("Docs", "Read and edit Google documents."),
    "sheets": ("Sheets", "Work with spreadsheet data and formulas."),
    "slides": ("Slides", "Create and edit presentations."),
    "tasks": ("Tasks", "Find, create, and complete tasks."),
    "contacts": ("Contacts", "Look up and manage Google contacts."),
    "forms": ("Forms", "Build forms and read responses."),
    "meet": ("Meet", "Create meeting spaces and retrieve meeting details."),
    "chat": ("Chat", "Work with authorized Google Chat spaces."),
    "youtube": ("YouTube", "Find videos and manage playlists."),
}
_PROVIDERS = {
    "notion": ("Notion", "Connect an integration token to work with shared pages."),
    "todoist": ("Todoist", "Manage projects and tasks with a Todoist token."),
    "groq": ("Groq", "Configure a Groq key for text requests."),
    "openrouter": ("OpenRouter", "Configure an OpenRouter key for text requests."),
    "hugging_face": ("Hugging Face", "Configure a token for hosted text models."),
    "openrouteservice": ("OpenRouteService", "Configure a key for routes and distances."),
    "alpha_vantage": ("Alpha Vantage", "Configure a key for market and economic data."),
    "finnhub": ("Finnhub", "Configure a key for quotes and market news."),
    "coingecko": ("CoinGecko", "Configure a demo key for cryptocurrency data."),
    "fred": ("FRED", "Configure a key for economic series."),
    "nasa": ("NASA", "Configure a key for NASA data tools."),
}


def catalog(macos):
    from actions.open_app import SOCIAL_WEB_APPS
    from core.google_services.registry import SERVICES

    google = tuple(Entry(f"google:{key}", service.label, *_GOOGLE[key])
                   for key, service in SERVICES.items() if key in _GOOGLE)
    providers = tuple(Entry(f"token:{key}", name, "Route Service" if key == "openrouteservice" else name, detail)
                      for key, (name, detail) in _PROVIDERS.items())
    accounts = [
        Entry("fyers", "FYERS", "FYERS", "Connect a Non-Trading market data session."),
        Entry("telegram", "Telegram Bot", "Telegram Bot", "Pair a private chat for Telegram Bot messages."),
    ]
    if macos:
        accounts.extend((
            Entry("whatsapp", "WhatsApp Personal", "WhatsApp", "Use the WhatsApp desktop app."),
            Entry("x", "X Personal", "X Personal", "Use an isolated browser profile for X."),
        ))
    accounts.extend(Entry(f"web:{name}", name, name, "Open the service and sign in through your browser.")
                    for name in SOCIAL_WEB_APPS if not (macos and name in {"WhatsApp", "X"}))
    return {"Google": google, "API integrations": providers, "Desktop & browser": tuple(accounts)}


def google_statuses(state):
    from core.google_services import registry

    granted = set(state.get("granted", ()))
    modes = registry.modes()
    result = {}
    for key, service in registry.SERVICES.items():
        mode = modes.get(key, "off")
        if not state:
            status = Status("Status unavailable")
        elif mode == "off":
            status = Status("Disabled")
        elif not state.get("subject"):
            status = Status()
        elif not registry.scopes_for(service, mode) <= granted:
            status = Status("Permission needed")
        else:
            check = state.get("checks", {}).get(key, "")
            status = (Status("API check failed") if check and
                      not check.startswith(("API read verified", "Scopes granted"))
                      else Status("Connected", True))
        result[f"google:{key}"] = status
    return result


def _fyers_status():
    from core.fyers_credentials import get_session
    from core.trading_alerts import FyersMarketData

    session = get_session()
    if not session:
        return Status()
    symbol = "NSE:NIFTY50-INDEX"
    try:
        quote = FyersMarketData(session).quotes({"symbols": symbol})
        verified = quote.get("s") == "ok" and any(
            entry.get("n") == symbol and entry.get("s") == "ok" for entry in quote.get("d", [])
        )
    except Exception:
        verified = False
    return Status("Connected", True) if verified else Status("Session could not be verified")


def _telegram_status():
    import json
    from core.telegram import ACCOUNT, SERVICE, TOKEN_PATTERN, credential_store

    try:
        saved = credential_store().get_password(SERVICE, ACCOUNT)
        if not saved:
            return Status()
        token, chat_id, username = json.loads(saved)
        if TOKEN_PATTERN.fullmatch(token) and type(chat_id) is int and isinstance(username, str):
            return Status("Paired", True)
    except Exception:
        pass
    return Status("Pairing could not be read")


def _whatsapp_status(app):
    if app.get("account") == "linked interface visible":
        return Status("Connected", True)
    return Status("Open WhatsApp to verify" if app.get("installed") else "App not installed")


def _snapshot(groups, *, verify_fyers=False):
    from core.google_services import registry
    from core.integration_tokens import token_status

    try:
        result = google_statuses(registry.service_status())
    except Exception:
        result = google_statuses({})
    for entry in groups["API integrations"]:
        try:
            configured, verified = token_status(entry.key.split(":", 1)[1])
            result[entry.key] = (Status("Connected", True) if verified else
                                 Status("Key saved · verify in setup") if configured else Status())
        except Exception:
            result[entry.key] = Status("Keychain unavailable")
    if verify_fyers:
        result["fyers"] = _fyers_status()
    result["telegram"] = _telegram_status()
    for entry in groups["Desktop & browser"]:
        if entry.key.startswith("web:") or entry.key == "x":
            result[entry.key] = Status("Browser sign-in")
    if any(entry.key == "whatsapp" for entry in groups["Desktop & browser"]):
        try:
            from core.whatsapp_desktop import application_status

            result["whatsapp"] = _whatsapp_status(application_status())
        except Exception:
            result["whatsapp"] = Status("Status unavailable")
    return result


def _label(text, size, color="#eff3f7"):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setStyleSheet(f"background: transparent; color: {color}; font-size: {size}px;")
    return label


def _button(text, action):
    button = QPushButton(text)
    button.setStyleSheet(_BUTTON_STYLE)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(action)
    return button


class ConnectionGraph(QWidget):
    def __init__(self, select):
        super().__init__()
        self.setMinimumHeight(290)
        self.setAccessibleName("SIERRA connection network")
        self._select = select
        self._nodes = []
        self._statuses = {}

    def set_entries(self, entries):
        for _, button in self._nodes:
            button.hide()
            button.deleteLater()
        self._nodes.clear()
        for entry in entries:
            button = _button(entry.short, lambda checked=False, key=entry.key: self._select(key))
            button.setParent(self)
            button.setAccessibleName(entry.title)
            button.show()
            self._nodes.append((entry, button))
        self.set_statuses(self._statuses)
        self._layout_nodes()

    def set_statuses(self, statuses):
        self._statuses = statuses
        for entry, button in self._nodes:
            status = statuses.get(entry.key, Status())
            color = _GREEN if status.connected else "#5e6977"
            button.setStyleSheet(_BUTTON_STYLE + f"QPushButton {{ border-color: {color}; padding: 3px; }}")
            button.setToolTip(f"{entry.title} · {status.text}")
            button.setAccessibleDescription(status.text)
        self.update()

    def _layout_nodes(self):
        center = self.rect().center()
        width = min(112, max(86, self.width() // 6))
        radius_x = max(0, (self.width() - width) / 2 - 12)
        radius_y = max(0, (self.height() - 38) / 2 - 12)
        count = len(self._nodes)
        for index, (_, button) in enumerate(self._nodes):
            angle = (index + 0.5) * tau / count
            x = center.x() + sin(angle) * radius_x
            y = center.y() - cos(angle) * radius_y
            button.setGeometry(round(x - width / 2), round(y - 17), width, 34)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_nodes()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#344250"), 1))
        painter.setBrush(QColor("#101820"))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 14, 14)
        center = QPointF(self.rect().center())
        painter.setPen(QPen(QColor("#233240"), 1, Qt.PenStyle.DotLine))
        for ratio in (0.24, 0.49, 0.74):
            painter.drawEllipse(center, self.width() * ratio / 2, self.height() * ratio / 2)
        for entry, button in self._nodes:
            online = self._statuses.get(entry.key, Status()).connected
            painter.setPen(QPen(QColor(_GREEN if online else "#526070"), 1.7 if online else 1,
                               Qt.PenStyle.SolidLine if online else Qt.PenStyle.DashLine))
            painter.drawLine(center, QPointF(button.geometry().center()))
        hub = QPainterPath(QPointF(center.x(), center.y() - 44))
        hub.lineTo(center.x() + 64, center.y())
        hub.lineTo(center.x(), center.y() + 44)
        hub.lineTo(center.x() - 64, center.y())
        hub.closeSubpath()
        painter.setPen(QPen(QColor("#a6bbcf"), 1.5))
        painter.setBrush(QColor("#182735"))
        painter.drawPath(hub)
        painter.setPen(QColor("#f1f6fc"))
        painter.drawText(QRect(round(center.x()) - 55, round(center.y()) - 18, 110, 36),
                         Qt.AlignmentFlag.AlignCenter, "S I E R R A")


class ConnectionsWorkspace(QWidget):
    """Both views share a single status snapshot and the same setup actions."""

    _loaded = pyqtSignal(object, int)
    view_changed = pyqtSignal(str)

    def __init__(self, macos, open_entry, open_tools):
        super().__init__()
        self._groups = catalog(macos)
        self._open_entry = open_entry
        self._statuses = {}
        self._google_checks = {}
        self._revision = 0
        self._loading = False
        self._refresh_pending = False
        self._loaded.connect(self._set_snapshot)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        row = QHBoxLayout()
        self._heading = _label("Network", 23)
        row.addWidget(self._heading, 1)
        self._group = QComboBox()
        self._group.setAccessibleName("Connection category")
        self._group.addItems(self._groups)
        self._group.setStyleSheet(_PICKER_STYLE)
        self._group.currentTextChanged.connect(self._change_group)
        row.addWidget(self._group)
        self._refresh = _button("Refresh status", self.refresh)
        row.addWidget(self._refresh)
        layout.addLayout(row)

        self._summary = _label("", 12, _MUTED)
        layout.addWidget(self._summary)
        self._page = QStackedWidget()
        self._graph = ConnectionGraph(lambda key: self.show_view("Connections", key))
        self._page.addWidget(self._graph)
        self._catalog = QScrollArea()
        self._catalog.setWidgetResizable(True)
        self._catalog.setStyleSheet("""
            QScrollArea { border: none; }
            QScrollBar:vertical { background: #111820; width: 8px; border: none; }
            QScrollBar::handle:vertical { background: #536478; min-height: 26px; border-radius: 4px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)
        self._page.addWidget(self._catalog)
        layout.addWidget(self._page, 1)

        footer = QHBoxLayout()
        footer.addWidget(_label("● Connected", 12, _GREEN))
        footer.addSpacing(12)
        footer.addWidget(_label("○ Disconnected or unverified", 12, _MUTED))
        footer.addStretch()
        self._tools = _button("More integration tools", open_tools)
        footer.addWidget(self._tools)
        layout.addLayout(footer)
        self._cards = {}
        self._change_group()

    def show_view(self, view, key=None):
        if key:
            group = next(name for name, entries in self._groups.items() if any(e.key == key for e in entries))
            self._group.setCurrentText(group)
        self._heading.setText(view)
        self.view_changed.emit(view)
        self._page.setCurrentIndex(int(view == "Connections"))
        self._tools.setVisible(view == "Connections")
        if key in self._cards:
            card, _ = self._cards[key]
            QTimer.singleShot(0, lambda: self._reveal(key, card))

    def show_feedback(self, message):
        self._summary.setText(message)

    def _reveal(self, key, card):
        if key in self._cards and self._cards[key][0] is card:
            self._catalog.ensureWidgetVisible(card, 12, 12)
            card.findChild(QPushButton).setFocus(Qt.FocusReason.OtherFocusReason)

    def _change_group(self, *_):
        entries = self._groups[self._group.currentText()]
        self._graph.set_entries(entries)
        body = QWidget()
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 8, 6)
        grid.setSpacing(10)
        self._cards = {}
        for index, entry in enumerate(entries):
            card = QWidget()
            card.setObjectName("ConnectionCard")
            card.setStyleSheet(
                "QWidget#ConnectionCard { background: #141c25; border: 1px solid #334150; border-radius: 10px; }"
            )
            card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            content = QVBoxLayout(card)
            content.setContentsMargins(12, 10, 12, 10)
            content.setSpacing(5)
            content.addWidget(_label(entry.title, 16))
            status = _label("", 12, _MUTED)
            content.addWidget(status)
            detail = _label(entry.detail, 12, _MUTED)
            detail.setWordWrap(True)
            content.addWidget(detail)
            content.addStretch()
            action = "Open browser" if entry.key.startswith("web:") else "Connection setup"
            button = _button(action, lambda checked=False, item=entry: self._open_entry(item))
            button.setAccessibleName(f"{action} · {entry.title}")
            content.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(card, index // 2, index % 2)
            self._cards[entry.key] = (card, status)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch((len(entries) + 1) // 2, 1)
        self._catalog.setWidget(body)
        self._paint_statuses()
        if self.isVisible() and self._group.currentText() == "Desktop & browser":
            self.refresh()

    def refresh(self):
        if self._loading:
            self._refresh_pending = True
            return
        self._loading = True
        self._refresh.setEnabled(False)
        self._refresh.setText("Checking…")
        revision = self._revision
        verify_fyers = self._group.currentText() == "Desktop & browser"

        def worker():
            statuses = _snapshot(self._groups, verify_fyers=verify_fyers)
            try:
                self._loaded.emit(statuses, revision)
            except RuntimeError:
                # The main window closed during the status check.
                return

        Thread(target=worker, daemon=True, name="SierraConnectionStatus").start()

    def update_google(self, state):
        self._revision += 1
        statuses = google_statuses(state)
        self._google_checks = {key: status for key, status in statuses.items()
                               if status.text == "API check failed"}
        self._statuses.update(statuses)
        self._paint_statuses()

    def update_whatsapp(self, app):
        self._revision += 1
        self._statuses["whatsapp"] = _whatsapp_status(app)
        self._paint_statuses()

    def _set_snapshot(self, statuses, revision):
        self._loading = False
        self._refresh.setEnabled(True)
        self._refresh.setText("Refresh status")
        if revision != self._revision:
            self._refresh_pending = True
        else:
            # An explicit refresh rereads account settings. Failed live probes
            # remain gray until Google runs a fresh check or changes access.
            for key, status in self._google_checks.items():
                if statuses.get(key, Status()).connected:
                    statuses[key] = status
            self._statuses.update(statuses)
            self._paint_statuses()
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh()

    def _paint_statuses(self):
        self._graph.set_statuses(self._statuses)
        connected = 0
        for key, (_, label) in self._cards.items():
            status = self._statuses.get(key, Status("Checking status…" if self._loading else "Not connected"))
            connected += int(status.connected)
            label.setText(("● " if status.connected else "○ ") + status.text)
            label.setStyleSheet(f"background: transparent; font-size: 12px; color: {_GREEN if status.connected else _MUTED};")
        self._summary.setText(f"{connected} of {len(self._cards)} connected")
