"""Tasks, monitor coverage and delivery receipts in the existing alerts menu."""
from datetime import datetime
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                             QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout)


def stamp(epoch):
    return datetime.fromtimestamp(epoch).strftime("%d %b %H:%M:%S")


class ActivityDialog(QDialog):
    def __init__(self, parent, runtime):
        super().__init__(parent)
        self.runtime = runtime
        self.setWindowTitle("SIERRA  ·  Tasks and alerts")
        self.resize(760, 460)
        self.setStyleSheet("""
            QTreeWidget, QPlainTextEdit {background:#111; border:1px solid #393939; border-radius:6px}
            QTreeWidget::item {padding:5px} QTreeWidget::item:selected {background:#414141}
            QHeaderView::section, QTabBar::tab {background:#252525; padding:7px}
            QTabBar::tab:selected {border-bottom:2px solid #ddd}
            QPushButton {padding:6px 10px} QPushButton:disabled {color:#777}
        """)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.detail = QPlainTextEdit(readOnly=True)
        self.detail.setMaximumHeight(100)
        layout.addWidget(self.detail)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.buttons = {}
        for name in ("Pause", "Resume", "Prioritize", "Cancel", "Acknowledge"):
            button = QPushButton(name)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _, action=name.lower(): self.apply(action))
            actions.addWidget(button)
            self.buttons[name.lower()] = button
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        for name, labels in (("Tasks", ["Task", "State", "Progress", "Stage"]),
                             ("Commitments", ["ID", "Status", "Condition", "Coverage"]),
                             ("Notifications", ["Created", "Event", "Delivery"])):
            tree = QTreeWidget()
            tree.setRootIsDecorated(False)
            tree.setHeaderLabels(labels)
            tree.setColumnWidth(0, 165)
            tree.setColumnWidth(1, 145)
            tree.setColumnWidth(2, 185)
            self.tabs.addTab(tree, name)
            tree.currentItemChanged.connect(self.select)
        self.tabs.currentChanged.connect(self.refresh)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1500)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.refresh()

    def entries(self):
        store = self.runtime.activity
        if self.tabs.currentIndex() == 0:
            for row in store.rows("SELECT * FROM jobs ORDER BY id DESC"):
                label = f"#{row['id']}  {row['kind']}"
                detail = f"{label} · {row['stage']} · priority {row['priority']} · dependencies {row['dependencies']}"
                result = self.runtime._background.local_result(row["id"])
                if result:
                    detail += "\n" + result
                yield row["id"], [label, row["state"], f"{row['percent']}%", row["stage"]], detail
        elif self.tabs.currentIndex() == 1:
            for row in store.pending():
                detail = f"{row['id']} · {row['trigger']} · {row['coverage']} · {row['policy']}"
                if row["expires"]:
                    detail += " · expires " + stamp(row["expires"])
                yield row["id"], [row[k] for k in ("id", "status", "trigger", "coverage")], detail
        else:
            for row in store.history():
                delivery = ("Acknowledged · " if row["ack"] else "") + row["delivery"].replace(
                    "desktop delivered", "desktop submitted")
                yield row["id"], [stamp(row["created"]), row["title"], delivery], row["body"] + "\n" + delivery

    def refresh(self):
        tree = self.tabs.currentWidget()
        rows = list(self.entries())
        if getattr(tree, "rows", None) == rows:
            if self.sender() is not self.timer:
                self.select()
            return
        tree.rows = rows
        current = tree.currentItem()
        prior = current.key if current else None
        scroll = tree.verticalScrollBar().value()
        tree.blockSignals(True)
        tree.clear()
        for key, values, detail in rows:
            item = QTreeWidgetItem(tree, values)
            item.key, item.detail = key, detail
            if key == prior:
                tree.setCurrentItem(item)
        tree.blockSignals(False)
        tree.verticalScrollBar().setValue(scroll)
        self.select()

    def select(self):
        item = self.tabs.currentWidget().currentItem()
        self.detail.setPlainText(item.detail if item else "Select a row for details.")
        allowed = set()
        if item and self.tabs.currentIndex() == 0:
            allowed = {"queued": {"pause", "cancel", "prioritize"}, "running": {"cancel"},
                       "waiting": {"resume", "cancel"}, "paused": {"resume", "cancel"}}.get(item.text(1), set())
            if item.text(1) == "running" and "web_search" in item.text(0):
                allowed.add("pause")
        elif item and self.tabs.currentIndex() == 1 and item.key.startswith("level:") and item.text(1) == "waiting":
            allowed.add("cancel")
        elif item and self.tabs.currentIndex() == 2 and not item.text(2).startswith("Acknowledged"):
            allowed.add("acknowledge")
        for action, button in self.buttons.items():
            button.setEnabled(action in allowed)

    def apply(self, action):
        item = self.tabs.currentWidget().currentItem()
        if not item or not self.buttons[action].isEnabled():
            return
        if self.tabs.currentIndex() == 1 and action == "cancel":
            from core import price_alerts, monitor_delivery
            if price_alerts.cancel_level(int(item.key.split(":")[1])):
                monitor_delivery.sync_levels(self.runtime.activity, error=self.runtime._price_error)
                self.status.setText("Price alert cancelled")
            else:
                self.status.setText("Price alert already closed")
        elif action == "acknowledge":
            self.runtime.activity.acknowledge(item.key)
            self.status.setText("Acknowledged")
        else:
            self.status.setText(self.runtime._background.command(action, item.key))
        self.refresh()
