"""Every write to a twin goes through here: one confirmation, one queue, one log."""

from __future__ import annotations

import csv
import time
from collections import deque
from typing import Callable, List, Optional

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..setpoints import Write

#: a twin that fails this often in a row is gone: do not wait for each of the others
MAX_FAILURES = 3


def text(x) -> str:
    return "?" if x is None else f"{x:.6g}" if isinstance(x, float) else str(x)


def table(headers: List[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def add_row(t: QTableWidget, cells: List[str]) -> int:
    r = t.rowCount()
    t.insertRow(r)
    for c, x in enumerate(cells):
        t.setItem(r, c, QTableWidgetItem(x))
    return r


class ConfirmDialog(QDialog):
    """The values about to be written, old and new; Cancel is the default."""

    def __init__(self, title: str, writes: List[Write], remark: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, min(260 + 28 * len(writes), 700))
        lay = QVBoxLayout(self)
        n = len(writes)
        lay.addWidget(QLabel(f"<b>Write {n} value{'s' if n != 1 else ''} to the twin?</b>"))
        if remark:
            label = QLabel(remark)
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            lay.addWidget(label)
        self.table = table(["PV", "Old", "New", "Change", "Note"])
        for w in writes:
            both = isinstance(w.old, float) and isinstance(w.value, float)
            add_row(self.table, [w.pv, text(w.old), text(w.value), f"{w.value - w.old:+.4g}" if both else "", w.note])
        self.table.setColumnWidth(0, 290)
        lay.addWidget(self.table, 1)
        box = QDialogButtonBox(QDialogButtonBox.Cancel)
        go = box.addButton("Write to the twin", QDialogButtonBox.AcceptRole)
        go.setAutoDefault(False)
        box.button(QDialogButtonBox.Cancel).setDefault(True)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)


def confirm(parent, title: str, writes: List[Write], remark: str = "") -> bool:
    return ConfirmDialog(title, writes, remark, parent).exec_() == QDialog.Accepted


class WriteLog(QDialog):
    """What this window wrote since it was opened. Kept in memory; can be saved."""

    HEADERS = ["Time", "PV", "Old", "New", "Result"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Write log")
        self.resize(820, 400)
        self.rows: List[List[str]] = []
        self.table = table(self.HEADERS)
        self.table.setColumnWidth(0, 160)
        self.table.setColumnWidth(1, 290)
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.addButton("Save as CSV …", QDialogButtonBox.ActionRole).clicked.connect(self._save)
        box.rejected.connect(self.close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.table, 1)
        lay.addWidget(box)

    def add(self, w: Write, ok: bool, result: str) -> None:
        # full precision in the log, unlike on the screen elsewhere
        old = "" if w.old is None else str(w.old)
        row = [time.strftime("%Y-%m-%d %H:%M:%S"), w.pv, old, str(w.value), result]
        self.rows.append(row)
        r = add_row(self.table, row)
        if not ok:
            self.table.item(r, 4).setBackground(QBrush(QColor(255, 180, 180)))
        self.table.scrollToBottom()

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save the write log", "pvscope_writes.csv", "CSV (*.csv)")
        if path:
            self.write_csv(path)

    def write_csv(self, path: str) -> None:
        with open(path, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([self.HEADERS, *self.rows])


class Writer(QObject):
    """Writes one value after the other, in order, and logs each result."""

    #: written, failed, not sent
    done = pyqtSignal(int, int, int)
    progress = pyqtSignal(str)

    def __init__(self, backends, allowed: Callable[[str], bool], log: WriteLog, parent=None):
        super().__init__(parent)
        self.allowed, self.log = allowed, log
        self._queue: deque = deque()
        self._now: Optional[Write] = None
        self._counts = [0, 0, 0]
        self._in_a_row = 0
        for b in backends:
            b.put_done.connect(lambda pv, ok, msg, b=b: self._on_done(b, pv, ok, msg))

    def submit(self, writes: List[Write]) -> None:
        """Queue the writes; none of them if one is not allowed."""
        bad = [w.pv for w in writes if not self.allowed(w.pv)]
        if bad:
            raise PermissionError(f"not a PV of the twin, or read only: {bad[0]}")
        self._queue.extend(writes)
        if self._now is None:
            self._next()

    def _next(self) -> None:
        if not self._queue:
            self._now = None
            counts, self._counts, self._in_a_row = self._counts, [0, 0, 0], 0
            self.done.emit(*counts)
            return
        self._now = self._queue.popleft()
        self.progress.emit(f"writing {self._now.pv} = {text(self._now.value)} … ({len(self._queue)} more)")
        self._now.backend.put(self._now.pv, self._now.value)

    def _on_done(self, backend, pv: str, ok: bool, msg: str) -> None:
        w = self._now
        if w is None or w.backend is not backend or w.pv != pv:
            return
        self.log.add(w, ok, "written" if ok else f"failed: {msg}")
        self._counts[0 if ok else 1] += 1
        self._in_a_row = 0 if ok else self._in_a_row + 1
        if self._in_a_row >= MAX_FAILURES:
            for rest in self._queue:
                self.log.add(rest, False, f"not sent: {MAX_FAILURES} writes in a row failed")
            self._counts[2] += len(self._queue)
            self._queue.clear()
        self._next()
