"""Desktop views for SIERRA's existing account and service setup routes."""

from dataclasses import dataclass
from math import sin, cos, tau
from threading import Thread

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap,
    QPolygonF, QRadialGradient,
)
from PyQt6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QStackedWidget, QVBoxLayout, QWidget,
)

_CONNECTED = "#f4f4f4"
_DISCONNECTED = "#626262"
_MUTED = "#a8a8a8"
_BUTTON_STYLE = """
    QPushButton { color: #f4f4f4; background: #121212; border: 1px solid #3d3d3d;
                  border-radius: 8px; padding: 5px 12px; }
    QPushButton:hover, QPushButton:focus { border-color: #a0a0a0; background: #232323; }
    QPushButton:disabled { color: #888888; }
"""
_PICKER_STYLE = """
    QComboBox { color: #f4f4f4; background: #121212; border: 1px solid #3d3d3d;
                border-radius: 7px; padding: 5px 8px; }
    QComboBox QAbstractItemView { color: #f4f4f4; background: #121212;
                               selection-background-color: #383838; }
"""
_NODE_STYLE = """
    QPushButton { background: transparent; border: 1px solid transparent; border-radius: %dpx; }
    QPushButton:hover, QPushButton:focus { background: rgba(255, 255, 255, 24);
                                         border-color: #d4d4d4; }
    QPushButton:pressed { background: rgba(255, 255, 255, 48); }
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


def _label(text, size, color=_CONNECTED):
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


def _service_icon(entry, connected):
    """Draw monochrome service symbols at a resolution suitable for Retina displays."""
    image = QPixmap(72, 72)
    image.setDevicePixelRatio(2)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.scale(1.5, 1.5)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink = QColor(_CONNECTED if connected else "#a0a0a0")
    painter.setPen(QPen(ink, 1.5, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

    def outline(*points):
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))

    service = entry.key.removeprefix("google:") if entry.key.startswith("google:") else ""
    if service == "gmail":
        painter.drawRoundedRect(QRectF(2.5, 5, 19, 14), 2, 2)
        outline((3, 7), (12, 13), (21, 7))
    elif service == "drive":
        outline((9, 3), (15, 3), (22, 15), (19, 20), (5, 20), (2, 15), (9, 3))
        outline((9, 3), (16, 15), (22, 15))
        outline((15, 3), (8, 15), (5, 20))
        outline((2, 15), (16, 15), (19, 20))
    elif service == "calendar":
        painter.drawRoundedRect(QRectF(3, 5, 18, 16), 2, 2)
        outline((3, 10), (21, 10))
        outline((8, 3), (8, 7))
        outline((16, 3), (16, 7))
        painter.setFont(QFont("Arial", 7, QFont.Weight.Bold))
        painter.drawText(QRectF(3, 10, 18, 11), Qt.AlignmentFlag.AlignCenter, "31")
    elif service in {"docs", "sheets", "slides", "forms"}:
        outline((15, 3), (19, 7), (19, 21), (5, 21), (5, 3), (15, 3), (15, 7), (19, 7))
        if service == "sheets":
            painter.drawRect(QRectF(8, 11, 8, 6))
            outline((12, 11), (12, 17))
            outline((8, 14), (16, 14))
        elif service == "slides":
            painter.drawRect(QRectF(8, 11, 8, 6))
        else:
            for y in (11, 14, 17):
                x = 10 if service == "forms" else 8
                outline((x, y), (16, y))
                if service == "forms":
                    painter.drawPoint(QPointF(8, y))
    elif service == "tasks":
        painter.drawArc(QRectF(3.5, 3.5, 17, 17), 55 * 16, 305 * 16)
        outline((8, 12), (11, 15), (21, 5))
    elif service == "contacts":
        painter.drawEllipse(QRectF(8.5, 3, 7, 7))
        painter.drawRoundedRect(QRectF(4.5, 12.5, 15, 8), 3, 3)
    elif service == "meet":
        painter.drawRoundedRect(QRectF(2.5, 6, 13, 12), 2, 2)
        outline((15.5, 10), (21.5, 6.5), (21.5, 17.5), (15.5, 14))
    elif service == "chat":
        outline((5, 15), (3, 19), (3, 5), (18, 5), (18, 15), (5, 15))
        outline((21, 9), (21, 21), (17, 18), (9, 18))
    elif service == "youtube":
        painter.drawRoundedRect(QRectF(2.5, 5.5, 19, 13), 3, 3)
        painter.setBrush(ink)
        painter.drawPolygon(QPolygonF([QPointF(10, 8.5), QPointF(16, 12), QPointF(10, 15.5)]))
    else:
        mark = "".join(word[0] for word in entry.short.split()[:2]).upper()
        painter.setFont(QFont("Arial", 11, QFont.Weight.DemiBold))
        painter.drawText(QRectF(0, 0, 24, 24), Qt.AlignmentFlag.AlignCenter, mark)
    painter.end()
    return QIcon(image)


class ConnectionGraph(QWidget):
    def __init__(self, select, logo=None):
        super().__init__()
        self.setMinimumHeight(290)
        self.setAccessibleName("SIERRA connection network")
        self.setProperty("workspaceBackdrop", True)
        self._select = select
        self._logo = logo if logo is not None else QIcon()
        self._nodes = []
        self._statuses = {}

    def set_entries(self, entries):
        for _, button, _, _ in self._nodes:
            button.hide()
            button.deleteLater()
        self._nodes.clear()
        for entry in entries:
            button = QPushButton(self)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAccessibleName(entry.title)
            button.clicked.connect(lambda checked=False, key=entry.key: self._select(key))
            button.show()
            self._nodes.append((entry, button, _service_icon(entry, True), _service_icon(entry, False)))
        self.set_statuses(self._statuses)
        self._layout_nodes()

    def set_statuses(self, statuses):
        self._statuses = statuses
        for entry, button, connected_icon, disconnected_icon in self._nodes:
            status = statuses.get(entry.key, Status())
            button.setIcon(connected_icon if status.connected else disconnected_icon)
            button.setToolTip(f"{entry.title} · {status.text}")
            button.setAccessibleDescription(status.text)
        self.update()

    def _layout_nodes(self):
        center = QRectF(self.rect()).center()
        radius = min(33, max(16, min(self.height(), self.width()) // 20))
        diameter = radius * 2
        self._label_width = min(128, max(76, self.width() // 7))
        radius_x = max(0, (self.width() - self._label_width) / 2 - 5)
        radius_y = max(0, (self.height() - diameter) / 2 - 23)
        count = len(self._nodes)
        for index, (_, button, _, _) in enumerate(self._nodes):
            angle = (index + .5) * tau / count
            x = center.x() + sin(angle) * radius_x
            y = center.y() - cos(angle) * radius_y
            button.setGeometry(round(x - diameter / 2), round(y - diameter / 2), diameter, diameter)
            button.setIconSize(QSize(diameter * 3 // 5, diameter * 3 // 5))
            button.setStyleSheet(_NODE_STYLE % radius)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_nodes()

    def _paint_hub(self, painter, center, diameter):
        radius = diameter / 2
        rect = QRectF(center.x() - radius, center.y() - radius, diameter, diameter)
        painter.setPen(QPen(QColor("#cccccc"), 2))
        painter.setBrush(QColor("#111111"))
        painter.drawEllipse(rect)
        if not self._logo.isNull():
            inner = rect.adjusted(2, 2, -2, -2)
            clip = QPainterPath()
            clip.addEllipse(inner)
            painter.save()
            painter.setClipPath(clip)
            self._logo.paint(painter, inner.toRect())
            painter.restore()

        font = QFont("Courier New")
        font.setPixelSize(max(8, round(diameter * .15)))
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5)
        painter.setFont(font)
        painter.setPen(QColor(_CONNECTED))
        painter.drawText(rect.adjusted(0, diameter * .61, 0, -diameter * .15),
                         Qt.AlignmentFlag.AlignCenter, "SIERRA")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QRectF(self.rect()).center()

        nodes = [(entry, QRectF(button.geometry()), self._statuses.get(entry.key, Status()).connected)
                 for entry, button, _, _ in self._nodes]
        for _, rect, connected in nodes:
            if connected:
                painter.setPen(QPen(QColor(255, 255, 255, 28), 8))
                painter.drawLine(center, rect.center())
                painter.setPen(QPen(QColor(255, 255, 255, 44), 4))
                painter.drawLine(center, rect.center())
            else:
                painter.setPen(QPen(QColor("#121212"), 3))
                painter.drawLine(center, rect.center())
            painter.setPen(QPen(QColor(_CONNECTED if connected else _DISCONNECTED), 1.8 if connected else 1.35))
            painter.drawLine(center, rect.center())

        font = QFont("Arial")
        font.setPixelSize(13 if self.width() >= 650 else 11)
        painter.setFont(font)
        for entry, rect, connected in nodes:
            pos = rect.center()
            radius = rect.width() / 2
            if connected:
                halo = QRadialGradient(pos, radius + 10)
                halo.setColorAt(0, QColor(255, 255, 255, 0))
                halo.setColorAt(radius / (radius + 10), QColor(255, 255, 255, 65))
                halo.setColorAt(1, QColor(255, 255, 255, 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(halo)
                painter.drawEllipse(pos, radius + 10, radius + 10)

            fill = QRadialGradient(rect.topLeft(), rect.width())
            fill.setColorAt(0, QColor("#383838" if connected else "#252525"))
            fill.setColorAt(1, QColor("#121212"))
            painter.setBrush(fill)
            painter.setPen(QPen(QColor(_CONNECTED if connected else _DISCONNECTED), 1.5))
            painter.drawEllipse(rect.adjusted(1, 1, -1, -1))

            label = QRectF(pos.x() - self._label_width / 2, rect.bottom() + 4, self._label_width, 17)
            text = painter.fontMetrics().elidedText(entry.short, Qt.TextElideMode.ElideRight, self._label_width)
            painter.setPen(QColor(_CONNECTED if connected else _MUTED))
            painter.drawText(label, Qt.AlignmentFlag.AlignCenter, text)

        self._paint_hub(painter, center, min(94, max(60, self.height() * .17)))


class ConnectionCard(QWidget):
    def __init__(self, entry, open_entry):
        super().__init__()
        self.setObjectName("ConnectionCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumHeight(88)
        self._entry = entry
        self._connected = None

        content = QVBoxLayout(self)
        content.setContentsMargins(10, 5, 10, 5)
        content.setSpacing(3)

        header = QHBoxLayout()
        header.setSpacing(8)
        self._icon = QLabel()
        self._icon.setFixedSize(28, 28)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._icon)
        identity = QVBoxLayout()
        identity.setSpacing(0)
        title = QLabel(entry.title)
        title.setObjectName("ConnectionTitle")
        self._status = QLabel()
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setObjectName("ConnectionState")
        identity.addWidget(title)
        identity.addWidget(self._status)
        header.addLayout(identity, 1)
        content.addLayout(header)

        detail = QLabel(entry.detail)
        detail.setObjectName("ConnectionDetail")
        detail.setWordWrap(True)
        content.addWidget(detail)
        content.addStretch()

        action = "Open browser" if entry.key.startswith("web:") else "Connection setup"
        self.setup_button = QPushButton(action)
        self.setup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setup_button.setAccessibleName(f"{action} · {entry.title}")
        self.setup_button.setFixedHeight(24)
        self.setup_button.clicked.connect(lambda: open_entry(entry))
        content.addWidget(self.setup_button, alignment=Qt.AlignmentFlag.AlignLeft)

    def set_status(self, status):
        self._status.setText(("● " if status.connected else "○ ") + status.text)
        if status.connected == self._connected:
            return
        self._connected = status.connected
        self._icon.setPixmap(_service_icon(self._entry, status.connected).pixmap(QSize(26, 26)))

        if status.connected:
            edge, face, border = "rgba(39, 39, 39, 222)", "rgba(20, 20, 20, 180)", "#565656"
            title, text, action = _CONNECTED, "#bcbcbc", _CONNECTED
        else:
            edge, face, border = "rgba(25, 25, 25, 222)", "rgba(16, 16, 16, 196)", "#333333"
            title, text, action = "#adadad", "#a8a8a8", "#c5c5c5"
        self.setStyleSheet(f"""
            QWidget#ConnectionCard {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 {edge}, stop:0.20 {face}, stop:0.82 {face}, stop:1 {edge});
                border: 1px solid {border};
                border-radius: 10px;
            }}
            QLabel {{ background: transparent; }}
            QLabel#ConnectionTitle {{ color: {title}; font-size: 15px; font-weight: 600; }}
            QLabel#ConnectionState, QLabel#ConnectionDetail {{ color: {text}; font-size: 12px; }}
            QPushButton {{
                color: {action}; background: #1b1b1b; border: 1px solid {border};
                border-radius: 6px; padding: 2px 10px; font-size: 12px;
            }}
            QPushButton:hover, QPushButton:focus {{ color: #ffffff; background: #292929; border-color: #999999; }}
            QPushButton:pressed {{ background: #333333; }}
        """)


class ConnectionsWorkspace(QWidget):
    """Both views share a single status snapshot and the same setup actions."""

    _loaded = pyqtSignal(object, int)
    view_changed = pyqtSignal(str)

    def __init__(self, macos, open_entry, open_tools, *, logo=None):
        super().__init__()
        self.setProperty("workspaceBackdrop", True)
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
        self._group.setMinimumWidth(156)
        self._group.currentTextChanged.connect(self._change_group)
        row.addWidget(self._group)
        self._refresh = _button("Refresh status", self.refresh)
        row.addWidget(self._refresh)
        layout.addLayout(row)

        self._summary = _label("", 12, _MUTED)
        layout.addWidget(self._summary)
        self._page = QStackedWidget()
        self._page.setProperty("workspaceBackdrop", True)
        self._graph = ConnectionGraph(lambda key: self.show_view("Connections", key), logo)
        self._page.addWidget(self._graph)
        self._catalog = QScrollArea()
        self._catalog.setProperty("workspaceBackdrop", True)
        self._catalog.viewport().setProperty("workspaceBackdrop", True)
        self._catalog.viewport().setAutoFillBackground(False)
        self._catalog.setWidgetResizable(True)
        self._catalog.setStyleSheet("""
            QScrollArea { border: none; }
            QScrollBar:vertical { background: #111111; width: 8px; border: none; }
            QScrollBar::handle:vertical { background: #595959; min-height: 26px; border-radius: 4px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)
        self._page.addWidget(self._catalog)
        layout.addWidget(self._page, 1)

        footer = QHBoxLayout()
        footer.addWidget(_label("● Connected", 12, _CONNECTED))
        footer.addSpacing(12)
        footer.addWidget(_label("○ Disconnected or unverified", 12, _MUTED))
        footer.addStretch()
        self._tools = _button("More integrations", open_tools)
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
            card = self._cards[key]
            QTimer.singleShot(0, lambda: self._reveal(key, card))

    def show_feedback(self, message):
        self._summary.setText(message)

    def _reveal(self, key, card):
        if self._cards.get(key) is card:
            self._catalog.ensureWidgetVisible(card, 12, 12)
            card.setup_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _change_group(self, *_):
        entries = self._groups[self._group.currentText()]
        self._graph.set_entries(entries)
        body = QWidget()
        body.setProperty("workspaceBackdrop", True)
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 4, 4)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self._cards = {}
        for index, entry in enumerate(entries):
            card = ConnectionCard(entry, self._open_entry)
            grid.addWidget(card, index // 2, index % 2)
            self._cards[entry.key] = card
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch((len(entries) + 1) // 2, 1)
        self._catalog.setWidget(body)
        body.setAutoFillBackground(False)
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
        for key, card in self._cards.items():
            status = self._statuses.get(key, Status("Checking status…" if self._loading else "Not connected"))
            connected += int(status.connected)
            card.set_status(status)
        self._summary.setText(f"{connected} of {len(self._cards)} connected")
