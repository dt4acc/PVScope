"""Changing many setpoints at once, and comparing the twin with a saved file."""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

from PyQt5.QtCore import QLocale, Qt
from PyQt5.QtGui import QBrush, QColor, QDoubleValidator
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..model import Device
from ..setpoints import Snapshot, differs, is_state, settable
from .writes import add_row, table, text

MODES = [("set to", "set"), ("add", "add"), ("multiply by", "scale")]


class BulkDialog(QDialog):
    """Which channel of the devices to change, and how."""

    def __init__(self, devices: List[Device], parent=None):
        super().__init__(parent)
        self.devices = devices
        self.setWindowTitle(f"Change {len(devices)} device{'s' if len(devices) != 1 else ''}")
        self.role = QComboBox()
        # as Jive's multiple test: only what all of them have
        sets = [{c.role for c in d.channels if c.settable} for d in devices]
        common = set.intersection(*sets) if sets else set()
        first = devices[0].channels if devices else []
        self.role.addItems(list(dict.fromkeys(c.role for c in first if c.role in common)))
        self.mode = QComboBox()
        self.value = QLineEdit()
        v = QDoubleValidator(self)
        plain = QLocale.c()
        plain.setNumberOptions(QLocale.RejectGroupSeparator)  # "1,5" is not 15
        v.setLocale(plain)
        self.value.setValidator(v)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: gray")
        form = QFormLayout(self)
        form.addRow("channel", self.role)
        line = QHBoxLayout()
        line.addWidget(self.mode)
        line.addWidget(self.value, 1)
        form.addRow("change", line)
        form.addRow(self.note)
        box = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = box.addButton("Continue …", QDialogButtonBox.AcceptRole)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        form.addRow(box)
        self.role.currentTextChanged.connect(self._on_role)
        self.value.textChanged.connect(self._check)
        self._on_role()
        self._check()

    def _on_role(self) -> None:
        chans = settable(self.devices, self.role.currentText())
        relative = bool(chans) and all(is_state(c) for c in chans)
        self.mode.clear()
        for label, mode in MODES if relative else MODES[:1]:
            self.mode.addItem(label, mode)
        n = f"{len(chans)} PV{'s' if len(chans) != 1 else ''}. The next step shows old and new values."
        self.note.setText(
            n if relative else n + " Only 'set to': this PV of the twin need not show the magnet's present state."
        )

    def _check(self) -> None:
        self.ok.setEnabled(bool(self.role.currentText()) and self.value.hasAcceptableInput())

    def change(self):
        """(role, mode, number)"""
        return self.role.currentText(), self.mode.currentData(), float(self.value.text())


class CompareWindow(QDialog):
    """A saved file against the twin as it is; writes the saved values back."""

    HEADERS = ["PV", "Saved", "Now", "Now − saved", "State"]

    def __init__(self, snapshot: Snapshot, name: str, known: Callable[[str], bool],
                 read: Callable, restore: Callable[[Dict[str, float]], None], writable: bool, remark: str = "", parent=None):
        super().__init__(parent)
        self.snapshot, self._known, self._read, self._restore = snapshot, known, read, restore
        self._writable = writable
        self.now: Dict[str, Optional[float]] = {}
        self.setWindowTitle(f"Setpoints: {name}")
        self.resize(860, 560)
        head = QLabel(
            f"{snapshot.what} · {snapshot.facility} · saved {snapshot.saved_at} from '{snapshot.prefix}'"
            + (f"\n{remark}" if remark else "")
            + "\nSupply setpoints only: a magnet changed through the twin's own PVs (Cm:set …) does not show here."
        )
        head.setTextFormat(Qt.PlainText)
        head.setWordWrap(True)
        self.count = QLabel("reading …")
        self.only = QCheckBox("only differences")
        self.only.setChecked(True)
        self.only.toggled.connect(self._fill)
        self.table = table(self.HEADERS)
        self.table.setColumnWidth(0, 290)
        self.table.setColumnWidth(3, 120)
        self.table.itemSelectionChanged.connect(self._buttons)
        refresh = QPushButton("Read again")
        refresh.clicked.connect(self.refresh)
        self.some_btn = QPushButton("Restore selected …")
        self.some_btn.clicked.connect(lambda: self._write(self.selected()))
        self.all_btn = QPushButton("Restore all differences …")
        self.all_btn.clicked.connect(lambda: self._write(self.different()))
        for b in (refresh, self.some_btn, self.all_btn):
            b.setAutoDefault(False)
        top, bottom = QHBoxLayout(), QHBoxLayout()
        top.addWidget(self.count, 1)
        top.addWidget(self.only)
        for b in (refresh, self.some_btn, self.all_btn):
            bottom.addWidget(b)
        lay = QVBoxLayout(self)
        lay.addWidget(head)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addLayout(bottom)
        self._buttons()
        self.refresh()

    def refresh(self) -> None:
        self._read([pv for pv in self.snapshot.values if self._known(pv)], self._on_values)

    def _on_values(self, now: Dict[str, Optional[float]]) -> None:
        self.now = now
        self._fill()

    def different(self) -> List[str]:
        return [pv for pv, v in self.snapshot.values.items() if differs(v, self.now.get(pv))]

    def selected(self) -> List[str]:
        rows = {i.row() for i in self.table.selectedIndexes()}
        chosen = {self.table.item(r, 0).text() for r in rows}
        return [pv for pv in self.different() if pv in chosen]

    def _fill(self) -> None:
        diff = set(self.different())
        self.table.setRowCount(0)
        lost = 0
        for pv, saved in self.snapshot.values.items():
            now = self.now.get(pv)
            lost += now is None
            state = "differs" if pv in diff else "same" if now is not None else (
                "no answer" if self._known(pv) else "not in this catalog")
            if self.only.isChecked() and state == "same":
                continue
            r = add_row(self.table, [pv, text(saved), text(now), "" if now is None else f"{now - saved:+.4g}", state])
            if pv in diff:
                self.table.item(r, 3).setBackground(QBrush(QColor(255, 200, 150)))
        msg = f"{len(diff)} of {len(self.snapshot.values)} differ"
        self.count.setText(f"<b>{msg}</b>" + (f", {lost} could not be read" if lost else ""))
        self._buttons()

    def _buttons(self) -> None:
        self.some_btn.setEnabled(self._writable and bool(self.selected()))
        self.all_btn.setEnabled(self._writable and bool(self.different()))

    def _write(self, pvs: List[str]) -> None:
        self._restore({pv: self.snapshot.values[pv] for pv in pvs})
