"""A group's devices as rows, with live values; twin and machine compared.

One row per device. For each role shown: the twin's value, the machine's, and their
difference (twin - machine) when both are read. A difference beyond the tolerance is
marked, except for a PV that is the twin's own version of the machine's ("similar"):
its units or meaning may differ, so its difference is shown in grey, for information.

The table only reads: the main window subscribes and feeds the updates in.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple

from PyQt5.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QDoubleValidator
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QAction,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..compare import Group, beyond, default_roles, difference, roles_of
from ..model import Channel, Device, _natural_key

SORT_ROLE = Qt.UserRole + 1
_GREY = QColor(150, 150, 150)
_BEYOND = QColor(255, 200, 150)
_SEVERITY_ORDER = {"NO_ALARM": 0, "MINOR": 1, "MAJOR": 2, "INVALID": 3}
_ALARM_COLOR = {"MINOR": QColor(255, 230, 150), "MAJOR": QColor(255, 180, 180), "INVALID": QColor(230, 200, 255)}

PvOf = Callable[[Channel], Optional[str]]


class FamilyModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.devices: List[Device] = []
        #: (kind, role): kind is device, sector, supply, twin, machine, diff or alarm
        self.columns: List[Tuple[str, str]] = []
        self.rel, self.absolute = 0.01, 0.0
        self.timed_out = False
        self._data: Dict[str, dict] = {}
        self._channels: List[Dict[str, Channel]] = []
        self._twin: PvOf = lambda c: None
        self._machine: PvOf = lambda c: None
        self._units: Dict[str, str] = {}

    def show(self, devices: List[Device], roles: List[str], twin: PvOf, machine: PvOf, has_twin: bool, has_machine: bool) -> None:
        self.beginResetModel()
        self.devices, self._twin, self._machine = devices, twin, machine
        self._data, self.timed_out = {}, False
        self._channels = [{r: c for r in roles if (c := d.channel(r)) is not None} for d in devices]
        self.columns = [("device", ""), ("sector", "")]
        if any(d.supply for d in devices):
            self.columns.append(("supply", ""))
        for r in roles:
            if has_twin or not has_machine:
                self.columns.append(("twin", r))
            if has_machine:
                self.columns.append(("machine", r))
            if has_twin and has_machine:
                self.columns.append(("diff", r))
        self.columns.append(("alarm", ""))
        self._units = {}
        for r in roles:
            units = {ch[r].units for ch in self._channels if r in ch}
            # in the header only if all agree; else each value carries its own
            self._units[r] = (units.pop() or "") if len(units) == 1 else ""
        self.endResetModel()

    def pvs(self) -> List[Tuple[Channel, str]]:
        """The PVs the shown columns need, each once (magnets on one supply share them)."""
        kinds = {k for k, _ in self.columns}
        out: Dict[str, Channel] = {}
        for chans in self._channels:
            for c in chans.values():
                for kind, pv_of in (("twin", self._twin), ("machine", self._machine)):
                    pv = pv_of(c) if kind in kinds else None
                    if pv:
                        out.setdefault(pv, c)
        return [(c, pv) for pv, c in out.items()]

    def store(self, pv: str, data: dict) -> None:
        if not data.get("connected") and pv not in self._data:
            return  # p4p reports "disconnected" before the first connection: still searching
        self._data[pv] = data

    def refresh(self) -> None:
        """Repaint every value (the proxy keeps the row order)."""
        if self.devices:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))

    # --- one cell ------------------------------------------------------------------

    def _pv(self, row: int, kind: str, role: str) -> Optional[str]:
        c = self._channels[row].get(role)
        return None if c is None else (self._twin if kind == "twin" else self._machine)(c)

    def _raw(self, row: int, kind: str, role: str):
        d = self._data.get(self._pv(row, kind, role) or "", {})
        return d.get("raw") if d.get("connected") else None

    def diff(self, row: int, role: str) -> Optional[float]:
        return difference(self._raw(row, "twin", role), self._raw(row, "machine", role))

    def is_beyond(self, row: int, role: str) -> bool:
        c = self._channels[row].get(role)
        if c is None or c.exists_on == "similar":
            return False
        return beyond(self.diff(row, role), self._raw(row, "machine", role), self.rel, self.absolute)

    def compared(self) -> Tuple[int, int]:
        """(devices with a difference beyond the tolerance, devices compared)."""
        roles = [r for k, r in self.columns if k == "diff"]
        n = bad = 0
        for row, chans in enumerate(self._channels):
            mine = [r for r in roles if r in chans and chans[r].exists_on != "similar" and self.diff(row, r) is not None]
            n += bool(mine)
            bad += any(self.is_beyond(row, r) for r in mine)
        return bad, n

    def _alarm(self, row: int) -> str:
        """The worst severity among the row's shown values."""
        worst = ""
        for kind, role in self.columns:
            if kind in ("twin", "machine"):
                d = self._data.get(self._pv(row, kind, role) or "", {})
                s = d.get("severity", "") if d.get("connected") else ""
                if _SEVERITY_ORDER.get(s, 0) > _SEVERITY_ORDER.get(worst, 0):
                    worst = s
        return worst

    def _text(self, row: int, kind: str, role: str) -> str:
        d = self.devices[row]
        if kind == "device":
            return d.name
        if kind == "sector":
            return d.sector or ""
        if kind == "supply":
            return d.supply or ""
        if kind == "alarm":
            return self._alarm(row)
        c = self._channels[row].get(role)
        if c is None:
            return ""
        if kind == "diff":
            x = self.diff(row, role)
            return "" if x is None else (f"{x:+.4g}" if x else "0")
        pv = self._pv(row, kind, role)
        if pv is None:
            return "n/a" if kind == "machine" else ""
        data = self._data.get(pv)
        if data is None:
            return "not found" if self.timed_out else "…"
        if not data.get("connected"):
            return "disconnected"
        own_unit = f" {c.units}" if c.units and not self._units.get(role) else ""
        return str(data.get("value", "")) + own_unit

    # --- Qt's model interface ------------------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.devices)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal or not 0 <= section < len(self.columns):
            return None
        kind, r = self.columns[section]
        if role == Qt.ToolTipRole and kind == "diff":
            return "twin − machine; sorts by size"
        if role != Qt.DisplayRole:
            return None
        if not r:
            return kind.capitalize()
        unit = f" [{self._units[r]}]" if self._units.get(r) else ""
        return f"Δ {r}\n{unit.strip()}" if kind == "diff" else f"{r}\n{kind}{unit}"

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        kind, r = self.columns[index.column()]
        if role == Qt.DisplayRole:
            return self._text(row, kind, r)
        if role == SORT_ROLE:
            return self._sort_key(row, kind, r)
        if role == Qt.TextAlignmentRole and kind in ("twin", "machine", "diff"):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.BackgroundRole:
            if kind == "diff" and self.is_beyond(row, r):
                return QBrush(_BEYOND)
            if kind == "alarm" and self._alarm(row) in _ALARM_COLOR:
                return QBrush(_ALARM_COLOR[self._alarm(row)])
        if role == Qt.ForegroundRole:
            if kind == "diff" and self._channels[row].get(r) and self._channels[row][r].exists_on == "similar":
                return QBrush(_GREY)
            if kind in ("twin", "machine") and not self._data.get(self._pv(row, kind, r) or "", {}).get("connected"):
                return QBrush(_GREY)
        if role == Qt.ToolTipRole:
            if kind in ("twin", "machine"):
                return self._pv(row, kind, r)
            if kind == "diff" and self._channels[row].get(r) and self._channels[row][r].exists_on == "similar":
                return "the twin's own version of this PV: units or meaning may differ, so it is not marked"
        return None

    def _sort_key(self, row: int, kind: str, role: str):
        if kind == "diff":
            x = self.diff(row, role)
            return None if x is None else abs(x)
        if kind in ("twin", "machine"):
            x = self._raw(row, kind, role)
            return x if isinstance(x, float) and x == x else None
        if kind == "alarm":
            return float(_SEVERITY_ORDER.get(self._alarm(row), 0))
        return _natural_key(self._text(row, kind, role))


class _Sorter(QSortFilterProxyModel):
    """Numbers by value, names naturally (Q2 before Q10), cells without a value last."""

    def lessThan(self, a, b) -> bool:
        x, y = a.data(SORT_ROLE), b.data(SORT_ROLE)
        if x is None or y is None:
            ascending = self.sortOrder() == Qt.AscendingOrder
            return (y is None and x is not None) if ascending else (x is None and y is not None)
        try:
            return x < y
        except TypeError:  # a name starting with a digit against one with a letter
            return str(x) < str(y)


class FamilyTable(QWidget):
    #: a device's (or supply's) name: double clicked
    open_device = pyqtSignal(str)
    #: other roles were chosen: the main window has to subscribe afresh
    roles_changed = pyqtSignal()
    #: the selected devices: change them together
    write_requested = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.group: Optional[Group] = None
        #: the roles chosen by hand, per set of roles on offer
        self._chosen: Dict[Tuple[str, ...], List[str]] = {}
        self._dirty = False

        self.title = QLabel("")
        self.title.setTextFormat(Qt.RichText)
        self.roles_btn = QToolButton()
        self.roles_btn.setText("Columns")
        self.roles_btn.setPopupMode(QToolButton.InstantPopup)
        self.menu = QMenu(self)
        self.roles_btn.setMenu(self.menu)

        self.rel_box = QDoubleSpinBox()
        self.rel_box.setRange(0, 1000)
        self.rel_box.setDecimals(3)
        self.rel_box.setLocale(self._c_locale())
        self.rel_box.setSuffix(" %")
        self.rel_box.setValue(1.0)
        self.abs_edit = QLineEdit("0")
        self.abs_edit.setMaximumWidth(80)
        validator = QDoubleValidator(0.0, 1e12, 12, self)
        validator.setLocale(self._c_locale())
        self.abs_edit.setValidator(validator)
        tip = (
            "a difference is marked if |twin − machine| > absolute + relative × |machine|\n"
            "the absolute part is in each column's own units; it matters for values near zero (steerers, orbit)"
        )
        self.tolerance = QWidget()
        tl = QHBoxLayout(self.tolerance)
        tl.setContentsMargins(0, 0, 0, 0)
        for w in (QLabel("mark Δ beyond"), self.rel_box, QLabel("+ absolute"), self.abs_edit):
            w.setToolTip(tip)
            tl.addWidget(w)
        self.rel_box.valueChanged.connect(self._on_tolerance)
        self.abs_edit.textChanged.connect(self._on_tolerance)
        self.count = QLabel("")

        self.model = FamilyModel(self)
        self.sorter = _Sorter(self)
        self.sorter.setSourceModel(self.model)
        # live values must not make rows jump: a click on a header sorts, once
        self.sorter.setDynamicSortFilter(False)
        self.view = QTableView()
        self.view.setModel(self.sorter)
        self.view.setSortingEnabled(True)
        self.view.verticalHeader().setVisible(False)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.view.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.view.doubleClicked.connect(self._on_double_click)

        bar = QHBoxLayout()
        bar.addWidget(self.title)
        bar.addStretch(1)
        bar.addWidget(self.count)
        bar.addWidget(self.tolerance)
        bar.addWidget(self.roles_btn)
        self.write_btn = QPushButton("Write …")
        self.write_btn.setToolTip("change a setpoint of the selected rows, in the twin")
        self.write_btn.clicked.connect(lambda: self.write_requested.emit(self.selected()))
        bar.addWidget(self.write_btn)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.view, 1)

        # a family can bring hundreds of updates a second: repaint a few times a second
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._flush)

    @staticmethod
    def _c_locale():
        from PyQt5.QtCore import QLocale

        return QLocale.c()  # a decimal point, whatever the desktop's locale

    def show_group(self, group: Group, twin: PvOf, machine: PvOf, has_twin: bool, has_machine: bool) -> List[Tuple[Channel, str]]:
        """Fill the table; returns the (channel, PV) pairs to subscribe to."""
        self.group = group
        offer = roles_of(group.devices)
        shown = self._chosen.get(tuple(offer), default_roles(group.devices))
        self._fill_menu(offer, shown)
        self.model.show(group.devices, shown, twin, machine, has_twin, has_machine)
        self.view.sortByColumn(0, Qt.AscendingOrder)
        self.title.setText(f"<span style='font-size:15pt'><b>{group.title}</b></span> · {len(group.devices)} devices")
        self.tolerance.setVisible(has_twin and has_machine)
        self.count.setText("")
        for c, (kind, _) in enumerate(self.model.columns):
            width = {"device": 170, "sector": 80, "supply": 150, "alarm": 90}.get(kind, 100)
            self.view.setColumnWidth(c, max(width, self.view.horizontalHeader().sectionSizeHint(c)))
        self._timer.start()
        return self.model.pvs()

    def stop(self) -> None:
        self.group = None
        self._timer.stop()

    def feed(self, pv: str, data: dict) -> None:
        self.model.store(pv, data)
        self._dirty = True

    def mark_not_found(self) -> None:
        self.model.timed_out = True
        self._dirty = True

    def _flush(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        self.model.refresh()
        self._update_count()

    def _update_count(self) -> None:
        bad, n = self.model.compared()
        self.count.setText(f"<b>{bad}</b> of {n} compared beyond tolerance" if n else "")

    def _on_tolerance(self) -> None:
        self.model.rel = self.rel_box.value() / 100
        try:
            self.model.absolute = float(self.abs_edit.text() or 0)
        except ValueError:  # half typed: 1e
            return
        self.model.refresh()
        self._update_count()

    def _fill_menu(self, offer: List[str], shown: List[str]) -> None:
        self.menu.clear()
        for r in offer:
            a = QAction(r, self.menu)
            a.setCheckable(True)
            a.setChecked(r in shown)
            a.toggled.connect(lambda _on, offer=offer: self._on_roles(offer))
            self.menu.addAction(a)

    def _on_roles(self, offer: List[str]) -> None:
        self._chosen[tuple(offer)] = [a.text() for a in self.menu.actions() if a.isChecked()]
        # after the menu has closed: showing the group again refills it
        QTimer.singleShot(0, self.roles_changed.emit)

    def selected(self) -> List[Device]:
        rows = self.view.selectionModel().selectedRows()
        return [self.model.devices[self.sorter.mapToSource(i).row()] for i in rows]

    def at(self, pos) -> Tuple[Optional[Device], Optional[Channel]]:
        """The device and, on a value, the channel under a point of the table."""
        i = self.sorter.mapToSource(self.view.indexAt(pos))
        if not i.isValid():
            return None, None
        return self.model.devices[i.row()], self.model._channels[i.row()].get(self.model.columns[i.column()][1])

    def _on_double_click(self, index) -> None:
        i = self.sorter.mapToSource(index)
        d = self.model.devices[i.row()]
        kind, _ = self.model.columns[i.column()]
        self.open_device.emit(d.supply if kind == "supply" and d.supply else d.name)
