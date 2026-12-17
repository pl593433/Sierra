"""Compact, read-only view of SIERRA task milestones."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

_ACTIVE = {"waiting", "queued", "running", "paused", "cancelling"}
_LABELS = {"done": "Complete", "failed": "Failed", "cancelled": "Cancelled", "incomplete": "Incomplete"}


class TaskProgressCard(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("TaskProgressCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet("""
            QWidget#TaskProgressCard { background: #0d0d0d; border: 1px solid #474747; border-radius: 10px; }
            QLabel { color: #eeeeee; background: transparent; }
            QComboBox, QPushButton { color: #eeeeee; background: #151515; border: 1px solid #595959;
                                     border-radius: 5px; padding: 3px 7px; }
            QPushButton:hover { border-color: #aaaaaa; }
            QProgressBar { background: #262626; border: none; border-radius: 3px; }
            QProgressBar::chunk { background: #dddddd; border-radius: 3px; }
        """)
        self._tasks = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 7, 12, 8)
        layout.setSpacing(5)
        header = QHBoxLayout()
        header.addWidget(QLabel("Task progress"))
        self._picker = QComboBox()
        self._picker.setAccessibleName("Task to track")
        self._picker.setMinimumContentsLength(14)
        self._picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._picker.currentIndexChanged.connect(self._render)
        header.addWidget(self._picker, 1)
        self._value = QLabel()
        self._value.setMinimumWidth(42)
        self._value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self._value)
        self._dismiss = QPushButton("×")
        self._dismiss.setToolTip("Dismiss finished task")
        self._dismiss.setAccessibleName("Dismiss finished task")
        self._dismiss.clicked.connect(self._dismiss_task)
        header.addWidget(self._dismiss)
        layout.addLayout(header)
        self._line = QProgressBar()
        self._line.setRange(0, 100)
        self._line.setTextVisible(False)
        self._line.setFixedHeight(6)
        self._line.setAccessibleName("Task completion percentage")
        self._line.setToolTip("Progress estimates follow completed task stages.")
        layout.addWidget(self._line)
        self._stage = QLabel()
        self._stage.setTextFormat(Qt.TextFormat.PlainText)
        self._stage.setWordWrap(True)
        layout.addWidget(self._stage)
        self.hide()

    def update_task(self, task):
        if task.status == "delegated":
            self._remove(task.id)
            return
        selected = self._tasks.get(self._picker.currentData())
        new = task.id not in self._tasks
        self._tasks[task.id] = task
        if new:
            title = " ".join(task.title.split())[:65]
            self._picker.addItem(f"#{task.id} · {title}", task.id)
        if selected is None or (new and selected.status not in _ACTIVE):
            self._picker.setCurrentIndex(self._picker.findData(task.id))
        while len(self._tasks) > 12:
            oldest = next((i for i, entry in self._tasks.items()
                           if entry.status not in _ACTIVE and i != self._picker.currentData()), None)
            if oldest is None:
                break
            self._remove(oldest)
        self._render()

    def _remove(self, identifier):
        if self._tasks.pop(identifier, None) is not None:
            self._picker.removeItem(self._picker.findData(identifier))
        self._render()

    def _dismiss_task(self):
        task = self._tasks.get(self._picker.currentData())
        if task is not None and task.status not in _ACTIVE:
            self._remove(task.id)

    def _render(self):
        task = self._tasks.get(self._picker.currentData())
        self.setVisible(task is not None)
        if task is None:
            return
        self._line.setValue(task.percent)
        self._value.setText(f"{task.percent}%")
        label = _LABELS.get(task.status, task.status.capitalize())
        stage = " ".join(task.stage.split())[:125]
        self._stage.setText(f"{label} · {stage}")
        self._dismiss.setVisible(task.status not in _ACTIVE)
