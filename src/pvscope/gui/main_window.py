"""The browser window, after Jive: device trees on the left, the selected device on the right.

Right side: the device's channels with live values (twin and machine side by side), and
for the selected channel its record fields, its channel info, its full value (structures,
tables) and a write box. A type, family or sector shows all its devices in one table
instead (family_table).

Like Jive: names of related devices are links (a magnet's supply, the magnets a supply
drives); following one selects it in its tree, and back / forward walk the history
(Jive's NavManager).
"""

from __future__ import annotations

import os
import time
from dataclasses import replace
from typing import Callable, Dict, List, Optional, Tuple

from PyQt5.QtCore import QStringListModel, Qt, QTimer
from PyQt5.QtGui import QBrush, QColor, QFont, QKeySequence
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QShortcut,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..compare import Group
from ..live import RECORD_FIELDS, LiveCA
from ..live_pva import LivePVA
from ..model import Catalog, Channel, Device, matcher
from ..setpoints import Snapshot, Write, is_state, new_value, settable, split
from . import writes
from .family_table import FamilyTable
from .plot import PlotView, PlotWindow
from .setpoint_dialogs import BulkDialog, CompareWindow

_COLS = ["Role", "PV (machine name)", "Twin", "Machine", "Units", "Exists on", "Protocol", "Alarm"]
C_ROLE, C_PV, C_TWIN, C_MACHINE, C_UNITS, C_WHERE, C_PROTO, C_ALARM = range(len(_COLS))

_WHERE_TEXT = {"both": "machine + twin", "similar": "twin's version", "twin": "twin only", "unknown": ""}
_WHERE_COLOR = {"both": None, "similar": QColor(255, 244, 214), "twin": QColor(226, 238, 255)}
_SUPPLY_COLOR = QColor(232, 246, 232)
_ALARM_COLOR = {"MINOR": QColor(255, 230, 150), "MAJOR": QColor(255, 180, 180), "INVALID": QColor(230, 200, 255)}
_DISCONNECTED = QColor(150, 150, 150)
_PROTO_TEXT = {"ca": "CA", "pva": "PVA only", "ca+pva": "CA + PVA"}

_TYPE_LABEL = {
    "dipole": "dipoles",
    "quadrupole": "quadrupoles",
    "sextupole": "sextupoles",
    "octupole": "octupoles",
    "skew_quadrupole": "skew quadrupoles",
    "horizontal_steerer": "horizontal steerers",
    "vertical_steerer": "vertical steerers",
    "steerer": "steerers",
    "bpm": "BPMs",
    "rf": "RF",
    "beam_current": "beam current",
    "tune": "tune",
    "insertion_device": "insertion devices",
    "vacuum": "vacuum",
    "virtual": "virtual devices (twin)",
    "twin": "twin (beam, lattice, simulation)",
    "power_supply": "power supplies",
    "other": "other",
    "name": "PV names",
    "other": "other",
}


def _type_label(t: str) -> str:
    return _TYPE_LABEL.get(t, t)


class MainWindow(QMainWindow):
    def __init__(
        self,
        catalog: Catalog,
        twin_prefix: str = "",
        machine: bool = False,
        protocol: str = "CA",
        live: Optional[LiveCA] = None,
        live_pva: Optional[LivePVA] = None,
        served: Optional[set] = None,
        read_only: bool = False,
    ):
        super().__init__()
        self.catalog = catalog
        #: the names (without prefix) the twin serves, if it was discovered; None: offline
        #: (the catalog's names). They fill the Names tree.
        self.served = served
        #: devices made on the fly from the Names tree (a name and all PVs under it)
        self._adhoc: Dict[str, Device] = {}
        #: no writes at all, not to the twin either
        self.read_only = read_only
        #: PV -> the supply it belongs to
        self._supply_of = {c.pv: s.name for s in catalog.supplies.values() for c in s.channels}
        self._channel_info = {c.pv: c for d in catalog.devices for c in d.channels}
        self.ca = live or LiveCA()
        self.pva = live_pva or LivePVA()
        self.device: Optional[Device] = None
        #: the groups shown so far, by key (for the history)
        self._groups: Dict[str, Group] = {}
        #: full PV -> (row, column) in the channel table
        self._cells: Dict[str, Tuple[int, int]] = {}
        #: per tree, device name -> its item (to select it when following a link)
        self._items: Dict[QTreeWidget, Dict[str, QTreeWidgetItem]] = {}
        #: the last monitor update of each PV (for plots, image shapes)
        self._latest: Dict[str, dict] = {}
        self._plot_windows: List[PlotWindow] = []
        self._history: List[str] = []
        self._pos = -1
        self._navigating = False
        #: counts the views shown: a late timeout must not touch a newer one
        self._shown = 0

        self.setWindowTitle(f"PVScope – {catalog.facility}")
        self.resize(1450, 900)

        # --- top bar ---------------------------------------------------------------
        self.back_btn = QToolButton()
        self.back_btn.setArrowType(Qt.LeftArrow)
        self.back_btn.setToolTip("back (Alt+Left)")
        self.back_btn.clicked.connect(self.go_back)
        self.fwd_btn = QToolButton()
        self.fwd_btn.setArrowType(Qt.RightArrow)
        self.fwd_btn.setToolTip("forward (Alt+Right)")
        self.fwd_btn.clicked.connect(self.go_forward)
        QShortcut(QKeySequence("Alt+Left"), self, self.go_back)
        QShortcut(QKeySequence("Alt+Right"), self, self.go_forward)

        self.prefix_edit = QLineEdit(twin_prefix)
        self.prefix_edit.setPlaceholderText("twin PV prefix, e.g. MLS")
        self.prefix_edit.setMaximumWidth(160)
        self.prefix_edit.editingFinished.connect(self._reload_device)
        self.proto_box = QComboBox()
        self.proto_box.addItems(["CA", "PVA"])
        self.proto_box.setCurrentText(protocol.upper())
        self.proto_box.setToolTip(
            "how to read the twin's PVs that answer both; PVA-only PVs (structures) always use PVA"
        )
        self.proto_box.currentTextChanged.connect(self._reload_device)
        self.machine_box = QCheckBox("machine")
        self.machine_box.setChecked(machine)
        self.machine_box.setToolTip("also read the PVs as named on the machine (no prefix), over CA; read only")
        self.machine_box.toggled.connect(self._reload_device)
        self.search = QLineEdit()
        self.search.setPlaceholderText("search devices, families, supplies, PVs …")
        self.search.setToolTip("a part of a name, or a pattern for the whole name: Q1*K1*")
        self.search.textChanged.connect(self._fill_trees)
        self._searches = QStringListModel(self)
        completer = QCompleter(self._searches, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.search.setCompleter(completer)
        self.search.editingFinished.connect(self._remember_search)
        self.setpoints_btn = QToolButton()
        self.setpoints_btn.setText("Setpoints")
        self.setpoints_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self)
        menu.addAction("Save those shown …", lambda: self.save_setpoints(self._shown_devices()))
        menu.addAction("Save the whole twin …", lambda: self.save_setpoints(self.catalog.devices))
        menu.addAction("Compare with a file …", self.open_setpoints)
        menu.addSeparator()
        menu.addAction("Write log", lambda: (self.log.show(), self.log.raise_()))
        self.setpoints_btn.setMenu(menu)

        n_pvs = len(set(catalog.pvs()))
        served_txt = " · served by the twin" if served is not None else " · catalog (offline)"
        bar = QHBoxLayout()
        bar.addWidget(self.back_btn)
        bar.addWidget(self.fwd_btn)
        bar.addWidget(
            QLabel(
                f"<b>{catalog.facility}</b> · {len(catalog.devices)} devices · "
                f"{len(catalog.supplies)} supplies · {n_pvs} PVs{served_txt}"
            )
        )
        bar.addSpacing(16)
        bar.addWidget(QLabel("twin prefix:"))
        bar.addWidget(self.prefix_edit)
        bar.addWidget(QLabel("via"))
        bar.addWidget(self.proto_box)
        bar.addWidget(self.machine_box)
        bar.addSpacing(16)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.setpoints_btn)

        # --- left: trees -----------------------------------------------------------
        self.tree_type = self._make_tree(["Device", "Sector"])
        self.tree_sector = self._make_tree(["Device", "Family"])
        self.tree_supply = self._make_tree(["Supply / magnet", "Sector"])
        self.tree_names = self._make_tree(["Name", "PVs"])
        self.trees = QTabWidget()
        self.trees.addTab(self.tree_type, "Type / family")
        self.trees.addTab(self.tree_sector, "Sector")
        self.trees.addTab(self.tree_supply, "Supplies")
        self.trees.addTab(self.tree_names, "Names")

        # --- right: header, channel table, details ---------------------------------
        self.header = QLabel("Select a device")
        self.header.setTextFormat(Qt.RichText)
        self.header.setWordWrap(True)
        self.header.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.header.linkActivated.connect(self._on_link)

        self.table = QTableWidget(0, len(_COLS))
        self.table.setHorizontalHeaderLabels(_COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(C_PV, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._on_channel_selected)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_channel_menu)

        self.fields_table = self._kv_table()
        self.info_table = self._kv_table()
        self.value_table = QTableWidget(0, 0)
        self.value_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.value_label = QLabel("")
        vw = QWidget()
        vl = QVBoxLayout(vw)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.addWidget(self.value_label)
        vl.addWidget(self.value_table, 1)

        self.write_pv = QLabel("–")
        self.write_edit = QLineEdit()
        self.write_edit.setPlaceholderText("new value")
        self.write_edit.returnPressed.connect(self._write)
        self.write_btn = QPushButton("Write to twin")
        self.write_btn.clicked.connect(self._write)
        note = QLabel("Writes go to the twin only. Writing to the machine is disabled in this prototype.")
        note.setStyleSheet("color: gray")
        ww = QWidget()
        wl = QVBoxLayout(ww)
        row = QHBoxLayout()
        row.addWidget(self.write_edit, 1)
        row.addWidget(self.write_btn)
        wl.addWidget(self.write_pv)
        wl.addLayout(row)
        wl.addWidget(note)
        wl.addStretch(1)

        self.plot = PlotView()
        self.plot.detach.connect(self.open_plot_window)
        self.value_tab = vw

        self.details = QTabWidget()
        self.details.addTab(self.fields_table, "Record fields")
        self.details.addTab(self.info_table, "Channel info")
        self.details.addTab(self.plot, "Plot")
        self.details.addTab(vw, "Value / structure")
        self.details.addTab(ww, "Write")

        right = QSplitter(Qt.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.header)
        tl.addWidget(self.table, 1)
        right.addWidget(top)
        right.addWidget(self.details)
        right.setSizes([430, 470])

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.trees)
        self.family = FamilyTable()
        self.family.open_device.connect(self.goto)
        self.family.roles_changed.connect(self._reload_device)
        self.family.write_requested.connect(self.write_devices)
        self.family.write_btn.setEnabled(not read_only)
        self.family.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.family.view.customContextMenuRequested.connect(self._on_family_menu)
        self.device_panel = right
        self.right = QStackedWidget()
        self.right.addWidget(right)
        self.right.addWidget(self.family)
        split.addWidget(self.right)
        split.setSizes([400, 1050])

        central = QWidget()
        cl = QVBoxLayout(central)
        cl.addLayout(bar)
        cl.addWidget(split, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage("ready")

        for backend in (self.ca, self.pva):
            backend.update.connect(self._on_update)
            backend.info.connect(self._on_info)
            backend.fields.connect(self._on_fields)
            backend.values.connect(self._on_values)
        self.pva.structure.connect(self._on_structure)

        self.log = writes.WriteLog(self)
        self.writer = writes.Writer((self.ca, self.pva), self._may_write, self.log, self)
        self.writer.progress.connect(self.statusBar().showMessage)
        self.writer.done.connect(self._on_written)
        #: reads under way: token -> [answers to come, values, what to do with them]
        self._reads: Dict[int, list] = {}
        self._token = 0
        self._compare: List[CompareWindow] = []

        self._fill_trees()
        self._update_nav_buttons()

    # --- trees ---------------------------------------------------------------------

    def _make_tree(self, headers: List[str]) -> QTreeWidget:
        t = QTreeWidget()
        t.setHeaderLabels(headers)
        t.setUniformRowHeights(True)
        t.header().setSectionResizeMode(0, QHeaderView.Stretch)
        t.header().setStretchLastSection(False)
        t.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        # the selection, not the current item: a tree that gets the focus makes its first
        # item current by itself, which would open that group
        t.itemSelectionChanged.connect(lambda t=t: self._on_tree_item(next(iter(t.selectedItems()), None)))
        self._items[t] = {}
        return t

    def _fill_trees(self) -> None:
        text = self.search.text().strip()
        devices = self.catalog.search(text) if text else self.catalog.devices
        sub = Catalog(self.catalog.facility, devices)
        expand = bool(text) and len(devices) < 200
        for t in self._items:
            self._items[t] = {}

        self.tree_type.clear()
        for dtype, fams in sub.by_type().items():
            n = sum(len(v) for v in fams.values())
            ti = QTreeWidgetItem([f"{_type_label(dtype)} ({n})", ""])
            ti.setFont(0, _bold())
            self._group_item(self.tree_type, ti, dtype, _type_label(dtype), [d for v in fams.values() for d in v])
            for fam, devs in fams.items():
                fi = QTreeWidgetItem([f"{fam} ({len(devs)})", ""])
                self._group_item(self.tree_type, fi, f"{dtype}/{fam}", f"{fam} ({_type_label(dtype)})", devs)
                for d in devs:
                    fi.addChild(self._device_item(self.tree_type, d, d.sector or ""))
                ti.addChild(fi)
            self.tree_type.addTopLevelItem(ti)
            _expand(ti, expand)

        self.tree_sector.clear()
        for sector, types in sub.by_sector().items():
            n = sum(len(v) for v in types.values())
            si = QTreeWidgetItem([f"{sector} ({n})", ""])
            si.setFont(0, _bold())
            self._group_item(self.tree_sector, si, f"sector {sector}", f"sector {sector}", [d for v in types.values() for d in v])
            for dtype, devs in types.items():
                ti = QTreeWidgetItem([f"{_type_label(dtype)} ({len(devs)})", ""])
                self._group_item(self.tree_sector, ti, f"sector {sector}/{dtype}", f"{_type_label(dtype)}, sector {sector}", devs)
                for d in devs:
                    ti.addChild(self._device_item(self.tree_sector, d, d.family))
                si.addChild(ti)
            self.tree_sector.addTopLevelItem(si)
            _expand(si, expand)

        # supplies: a supply matches if its name matches or one of its magnets does
        self.tree_supply.clear()
        matched = None
        if text:
            hit = matcher(text)
            matched = devices + [m for s, mags in self.catalog.driven.items() if hit(s) for m in mags]
        for dtype, sups in self.catalog.supplies_by_type(matched).items():
            ti = QTreeWidgetItem([f"{_type_label(dtype)} supplies ({len(sups)})", ""])
            ti.setFont(0, _bold())
            self._group_item(self.tree_supply, ti, f"supplies/{dtype}", f"{_type_label(dtype)} supplies", sups)
            for s in sups:
                mags = self.catalog.driven.get(s.name, [])
                si = self._device_item(self.tree_supply, s, s.sector or "")
                si.setText(0, f"{s.name}  → {len(mags)} magnet{'s' if len(mags) != 1 else ''}")
                for m in mags:
                    mi = QTreeWidgetItem([m.name, m.sector or ""])
                    mi.setData(0, Qt.UserRole, m)
                    mi.setForeground(0, QBrush(QColor(60, 60, 140)))
                    si.addChild(mi)
                ti.addChild(si)
            self.tree_supply.addTopLevelItem(ti)
            ti.setExpanded(True if expand else len(self.catalog.supplies) < 30)
            if expand:
                for i in range(ti.childCount()):
                    ti.child(i).setExpanded(ti.childCount() < 10)

        self._fill_names(text)

        n_sup = sum(len(v) for v in self.catalog.supplies_by_type(matched).values()) if self.catalog.supplies else 0
        msg = f"{len(devices)} devices, {n_sup} supplies"
        self.statusBar().showMessage(msg + (f" match '{text}'" if text else ""))

    def _remember_search(self) -> None:
        text = self.search.text().strip()
        old = [s for s in self._searches.stringList() if s != text]
        if text:
            self._searches.setStringList([text] + old[:19])

    def _all_names(self) -> List[str]:
        return sorted(self.served if self.served is not None else set(self.catalog.pvs()))

    def _fill_names(self, text: str) -> None:
        """The PV names as a tree split at ':', straight from what is served."""
        t = self.tree_names
        t.clear()
        hit = matcher(text)
        names = [n for n in self._all_names() if hit(n)]
        nodes: Dict[str, QTreeWidgetItem] = {}
        counts: Dict[str, int] = {}
        for n in names:
            parts = n.split(":")
            for i in range(1, len(parts) + 1):
                path = ":".join(parts[:i])
                counts[path] = counts.get(path, 0) + 1
                if path in nodes:
                    continue
                it = QTreeWidgetItem([parts[i - 1], ""])
                it.setData(0, Qt.UserRole, path)
                if i == 1:
                    t.addTopLevelItem(it)
                else:
                    nodes[":".join(parts[: i - 1])].addChild(it)
                nodes[path] = it
        for path, it in nodes.items():
            if it.childCount():
                it.setText(1, str(counts[path]))
        if text and len(names) < 300:
            t.expandAll()

    def _names_device(self, path: str) -> Device:
        """A device made of a name and every PV under it (at most 1000)."""
        d = self._adhoc.get(path)
        if d is None:
            under = [n for n in self._all_names() if n == path or n.startswith(path + ":")][:1000]
            chans = []
            for n in under:
                known = self._channel_info.get(n)
                role = n[len(path) + 1 :] or n.rsplit(":", 1)[-1]
                chans.append(replace(known, role=role, via=None) if known else Channel(n, role, exists_on="unknown", protocol="ca+pva"))
            d = Device(name=path, type="name", family="", facility=self.catalog.facility, channels=chans, source="PV names")
            self._adhoc[path] = d
        return d

    def _device_item(self, tree: QTreeWidget, d: Device, second: str) -> QTreeWidgetItem:
        it = QTreeWidgetItem([d.name, second])
        it.setData(0, Qt.UserRole, d)
        self._items[tree].setdefault(d.name, it)
        return it

    def _group_item(self, tree: QTreeWidget, it: QTreeWidgetItem, path: str, title: str, devices: List[Device]) -> None:
        """Make a tree node show its devices in one table."""
        text = self.search.text().strip()
        if text:  # only the devices found: a group of its own in the history
            title += f", matching '{text}'"
        g = Group(f"group:{path}?{text}", title, devices)
        it.setData(0, Qt.UserRole, g)
        self._items[tree][g.key] = it

    def _on_tree_item(self, item: Optional[QTreeWidgetItem]) -> None:
        if self._navigating:
            return
        d = item.data(0, Qt.UserRole) if item is not None else None
        if isinstance(d, str):  # a node of the Names tree
            leaf = item.childCount() == 0
            dev = self._names_device(d.rsplit(":", 1)[0] if leaf and ":" in d else d)
            self.show_device(dev)
            if leaf:
                row = next((i for i, c in enumerate(dev.channels) if c.pv == d), None)
                if row is not None:
                    self.table.selectRow(row)
        elif isinstance(d, Device):
            self.show_device(d)
        elif isinstance(d, Group):
            self.show_group(d)

    # --- navigation (Jive's goToDeviceNode + NavManager) ---------------------------

    def goto(self, name: str, record: bool = True) -> None:
        """Show a device or supply by name and select it in a tree that has it:
        the current tree if it does, else the supply tree for a supply, else Type.
        A group already shown is found by its key (back / forward)."""
        group = self._groups.get(name)
        d = group or self.catalog.find(name) or self._adhoc.get(name)
        if d is None:
            self.statusBar().showMessage(f"{name}: not in the catalog")
            return
        current = self.trees.currentWidget()
        supply = group is None and d.type == "power_supply"
        order = [current, self.tree_supply if supply else self.tree_type, self.tree_sector, self.tree_supply]
        self._navigating = True
        try:
            for tree in order:
                item = self._items.get(tree, {}).get(name)
                if item is not None:
                    self.trees.setCurrentWidget(tree)
                    tree.setCurrentItem(item)
                    tree.scrollToItem(item)
                    break
        finally:
            self._navigating = False
        if group is not None:
            self.show_group(group, record=record)
        else:
            self.show_device(d, record=record)

    def _on_link(self, href: str) -> None:
        kind, _, name = href.partition(":")
        if kind == "dev":
            self.goto(name)

    def _on_cell_double_clicked(self, row: int, _col: int) -> None:
        """Double click: on a supply channel of a magnet, go to the supply; on any other
        channel, open its plot in a window (as Jive opens an attribute's chart)."""
        if self.device is None or row >= len(self.device.channels):
            return
        ch = self.device.channels[row]
        if ch.via and self.device.type != "power_supply":
            self.goto(ch.via)
            return
        pv = self._detail_pv(ch)
        if pv:
            self.open_plot_window(pv)

    def open_plot_window(self, pv: str, ch: Optional[Channel] = None) -> None:
        ch = ch or next((c for c in (self.device.channels if self.device else []) if self._detail_pv(c) == pv), None)
        backend = self._backend(ch, pv) if ch else self.ca
        shape = self._image_shape(pv)
        w = PlotWindow(pv, backend, label=ch.role if ch else "", x_label=_x_label(pv), shape=shape, first=self._latest.get(pv))
        self._plot_windows = [x for x in self._plot_windows if x.isVisible()] + [w]
        w.show()

    def _image_shape(self, pv: str):
        """(height, width) of an image PV from its siblings ``<pv>:height`` / ``<pv>:width``."""
        if not pv.endswith(":image"):
            return None
        h = (self._latest.get(pv + ":height") or {}).get("raw")
        w = (self._latest.get(pv + ":width") or {}).get("raw")
        return (int(h), int(w)) if isinstance(h, float) and isinstance(w, float) and h > 0 and w > 0 else None

    def go_back(self) -> None:
        if self._pos > 0:
            self._pos -= 1
            self.goto(self._history[self._pos], record=False)
        self._update_nav_buttons()

    def go_forward(self) -> None:
        if self._pos < len(self._history) - 1:
            self._pos += 1
            self.goto(self._history[self._pos], record=False)
        self._update_nav_buttons()

    def _record(self, name: str) -> None:
        if self._pos >= 0 and self._history[self._pos] == name:
            return
        del self._history[self._pos + 1 :]
        self._history.append(name)
        self._pos = len(self._history) - 1
        self._update_nav_buttons()

    def _update_nav_buttons(self) -> None:
        self.back_btn.setEnabled(self._pos > 0)
        self.fwd_btn.setEnabled(self._pos < len(self._history) - 1)

    # --- device panel --------------------------------------------------------------

    def twin_pv(self, ch: Channel) -> Optional[str]:
        p = self.prefix_edit.text().strip()
        return f"{p}:{ch.pv}" if p else None

    def machine_pv(self, ch: Channel) -> Optional[str]:
        if not self.machine_box.isChecked() or ch.exists_on == "twin" or ch.protocol == "pva":
            return None
        return ch.pv

    def _backend(self, ch: Channel, pv: str):
        """PVA for PVA-only channels, and for the twin's CA+PVA ones when PVA is chosen."""
        if pv == self.twin_pv(ch):
            if ch.protocol == "pva" or (ch.protocol == "ca+pva" and self.proto_box.currentText() == "PVA"):
                return self.pva
        return self.ca

    def _reload_device(self) -> None:
        if self.family.group is not None:
            self.show_group(self.family.group, record=False)
        elif self.device is not None:
            self.show_device(self.device, record=False)

    def _subscribe(self, subs: dict) -> None:
        """Monitor these PVs. One a plot window keeps monitored sends no first value
        again, so its last one is shown."""
        for backend, pvs in subs.items():
            backend.subscribe(pvs)
            for pv in pvs:
                if backend.pinned(pv) and pv in self._latest:
                    self._on_update(pv, self._latest[pv])

    def show_group(self, g: Group, record: bool = True) -> None:
        """All devices of a type, family or sector in one table."""
        self.device = None
        self._groups[g.key] = g
        if record:
            self._record(g.key)
        self.ca.unsubscribe_all()
        self.pva.unsubscribe_all()
        self._cells.clear()
        self.right.setCurrentWidget(self.family)
        pvs = self.family.show_group(
            g, self.twin_pv, self.machine_pv, bool(self.prefix_edit.text().strip()), self.machine_box.isChecked()
        )
        subs = {self.ca: [], self.pva: []}
        for ch, pv in pvs:
            subs[self._backend(ch, pv)].append(pv)
        self._subscribe(subs)
        self._shown += 1
        QTimer.singleShot(int(self.ca.timeout * 1500), lambda n=self._shown: self._group_timeout(n))
        if not pvs:
            self.statusBar().showMessage("give a twin prefix or tick 'machine' to see live values")

    def _group_timeout(self, n: int) -> None:
        if n == self._shown and self.family.group is not None:
            self.family.mark_not_found()

    def show_device(self, d: Device, record: bool = True) -> None:
        self.device = d
        self.family.stop()
        self.right.setCurrentWidget(self.device_panel)
        if record:
            self._record(d.name)
        self.ca.unsubscribe_all()
        self.pva.unsubscribe_all()
        self._cells.clear()
        self.header.setText(self._header_html(d))

        self.table.setRowCount(len(d.channels))
        subs = {self.ca: [], self.pva: []}
        for r, ch in enumerate(d.channels):
            twin, mach = self.twin_pv(ch), self.machine_pv(ch)
            role = f"{ch.role}  ⟵ supply {ch.via}" if ch.via and d.type != "power_supply" else ch.role
            proto = _PROTO_TEXT.get(ch.protocol, ch.protocol)
            if twin and ch.protocol != "pva":
                proto += f" (via {'PVA' if self._backend(ch, twin) is self.pva else 'CA'})"
            no_machine = self.machine_box.isChecked() and (ch.exists_on == "twin" or ch.protocol == "pva")
            twin_text = "…" if twin else ""
            cells = [
                role,
                ch.pv,
                twin_text,
                "…" if mach else ("n/a" if no_machine else ""),
                ch.units or "",
                _WHERE_TEXT.get(ch.exists_on, ch.exists_on),
                proto,
                "",
            ]
            bg = _SUPPLY_COLOR if ch.via and d.type != "power_supply" else _WHERE_COLOR.get(ch.exists_on)
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if bg is not None:
                    it.setBackground(QBrush(bg))
                if c == C_PV:
                    it.setFont(QFont("monospace"))
                    tip = [f"machine: {ch.pv}"] if ch.exists_on != "twin" else []
                    if twin:
                        tip.append(f"twin: {twin}")
                    if ch.range:
                        tip.append(f"MML range: {ch.range[0]} .. {ch.range[1]}")
                    if ch.via:
                        tip.append(f"double click: go to supply {ch.via}")
                    it.setToolTip("\n".join(tip))
                if c == C_ROLE and ch.via and d.type != "power_supply":
                    it.setToolTip(f"a channel of the supply {ch.via}; double click to go there")
                self.table.setItem(r, c, it)
            if twin:
                self._cells[twin] = (r, C_TWIN)
                subs[self._backend(ch, twin)].append(twin)
            if mach:
                self._cells[mach] = (r, C_MACHINE)
                subs[self.ca].append(mach)
        # long roles (a virtual device's descriptions) must not squeeze the PV column
        # nor long values (arrays, tables); the full text is in the tooltip / plot
        hh = self.table.horizontalHeader()
        for col, width in ((C_ROLE, 300), (C_TWIN, 300), (C_MACHINE, 300)):
            hh.setSectionResizeMode(col, QHeaderView.Interactive)
            self.table.setColumnWidth(col, width if col == C_ROLE else 220)
            self.table.resizeColumnToContents(col) if col == C_ROLE else None
            if self.table.columnWidth(col) > width:
                self.table.setColumnWidth(col, width)
        for r, ch in enumerate(d.channels):
            self.table.item(r, C_ROLE).setToolTip(self.table.item(r, C_ROLE).toolTip() or ch.role)
        self.table.setColumnHidden(C_TWIN, not self.prefix_edit.text().strip())
        self.table.setColumnHidden(C_MACHINE, not self.machine_box.isChecked())
        self._subscribe(subs)
        QTimer.singleShot(int(self.ca.timeout * 1500), lambda d=d: self._mark_not_found(d))
        if d.channels:
            # select row 0 afresh: if it was selected already, no selection change would fire
            self.table.clearSelection()
            self.table.selectRow(0)
            self._on_channel_selected()
        if not any(subs.values()):
            self.statusBar().showMessage("give a twin prefix or tick 'machine' to see live values")

    def _header_html(self, d: Device) -> str:
        title = f"<span style='font-size:15pt'><b>{d.name}</b></span>"
        bits = [f"{_type_label(d.type) if d.type == 'power_supply' else d.type}"]
        if d.type != "power_supply":
            bits[0] = f"type <b>{d.type}</b> · family <b>{d.family}</b>"
        else:
            bits[0] = f"<b>power supply</b> of {_type_label(d.family)}"
        if d.sector:
            bits.append(f"sector <b>{d.sector}</b>")
        if d.index:
            bits.append(f"MML device {list(d.index)}")
        if d.position is not None:
            bits.append(f"s = {d.position:.3f} m")
        lines = [title, " · ".join(bits)]

        if d.supply:
            mates = [m for m in self.catalog.driven.get(d.supply, []) if m is not d]
            line = f"supply {_link(d.supply)}"
            if mates:
                line += f", which also drives {len(mates)}: " + " ".join(_link(m.name) for m in mates[:24])
                if len(mates) > 24:
                    line += f" … (+{len(mates) - 24})"
            else:
                line += " (drives only this magnet)"
            lines.append(line)
        if d.type == "power_supply":
            mags = self.catalog.driven.get(d.name, [])
            lines.append(f"drives {len(mags)} magnet{'s' if len(mags) != 1 else ''}: " + " ".join(_link(m.name) for m in mags))

        extra = " · ".join(f"{k}: {v}" for k, v in d.info.items() if v and k != "drives")
        lines.append(f"<span style='color:gray'>{extra}{' · ' if extra else ''}source {d.source}</span>")
        return "<br>".join(lines)

    def _mark_not_found(self, d: Device) -> None:
        """Cells still waiting after the timeout: no server answered for that PV."""
        if d is not self.device:
            return
        for pv, (r, c) in self._cells.items():
            it = self.table.item(r, c)
            if it is not None and it.text() == "…":
                it.setText("not found")
                it.setForeground(QBrush(_DISCONNECTED))
                it.setToolTip(f"{pv}: no answer to the search")

    def _on_update(self, pv: str, data: dict) -> None:
        if data.get("connected"):
            self._latest[pv] = data
        else:
            self._latest.pop(pv, None)
        if self.family.group is not None:
            self.family.feed(pv, data)
            return
        self.plot.feed(pv, data)
        cell = self._cells.get(pv)
        if cell is None:
            return
        r, c = cell
        it = self.table.item(r, c)
        if it is None:
            return
        if not data.get("connected"):
            it.setText("disconnected")
            it.setForeground(QBrush(_DISCONNECTED))
            return
        it.setText(data["value"])
        it.setForeground(QBrush(QColor(0, 0, 0)))
        ts = data.get("timestamp")
        if ts:
            it.setToolTip(f"{pv}\n{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))}")
        sev = data.get("severity", "")
        if c == C_TWIN or self.table.isColumnHidden(C_TWIN):
            a = self.table.item(r, C_ALARM)
            a.setText("" if sev in ("NO_ALARM", "") else sev)
            a.setBackground(QBrush(_ALARM_COLOR.get(sev, QColor(255, 255, 255))))

    # --- selected channel: fields, info, value, write ------------------------------

    def _selected_channel(self) -> Optional[Channel]:
        rows = self.table.selectionModel().selectedRows() if self.device else []
        return self.device.channels[rows[0].row()] if rows else None

    def _detail_pv(self, ch: Channel) -> Optional[str]:
        """The twin's PV if there is a twin prefix, else the machine's."""
        return self.twin_pv(ch) or self.machine_pv(ch)

    def _on_channel_selected(self) -> None:
        ch = self._selected_channel()
        if ch is None:
            return
        pv = self._detail_pv(ch)
        self._fill_kv(self.fields_table, {f: "…" for f in RECORD_FIELDS} if pv else {})
        self._fill_kv(self.info_table, {"PV": pv or "(no twin prefix, machine off)"})
        self.value_label.setText("")
        self.value_table.setRowCount(0)
        self.value_table.setColumnCount(0)
        self.plot.set_target(pv, ch.role, _x_label(pv or ""), (lambda pv=pv: self._image_shape(pv)) if pv else None)
        if pv and pv in self._latest:
            self.plot.feed(pv, self._latest[pv])
        if pv and _plottable_shape(pv, ch, self._latest.get(pv)):
            self.details.setCurrentWidget(self.plot)
        twin = self.twin_pv(ch)
        self.write_pv.setText(f"<b>{twin}</b>" if twin else "no twin prefix: nothing to write to")
        self.write_btn.setEnabled(bool(twin) and not self.read_only)
        self.write_edit.setEnabled(bool(twin) and not self.read_only)
        if not pv:
            return
        backend = self._backend(ch, pv)
        backend.request_info(pv)
        if ch.protocol == "pva":
            self._fill_kv(self.fields_table, {"(PV Access only)": "a structure served by the twin's PVA server, no record"})
        else:
            backend.request_fields(pv)  # record fields as the value: CA, or PVA (QSRV serves record.FIELD)
        if backend is not self.pva and ch.protocol != "ca":
            self.pva.request_info(pv)  # for the structure view only

    def _on_fields(self, pv: str, values: dict) -> None:
        ch = self._selected_channel()
        if ch is not None and self._detail_pv(ch) == pv and values:
            self._fill_kv(self.fields_table, {f"{pv.split('.')[0]}.{k}": v for k, v in values.items()})

    def _on_info(self, pv: str, info: dict) -> None:
        ch = self._selected_channel()
        if ch is None or self._detail_pv(ch) != pv:
            return
        if self.sender() is self.pva and self._backend(ch, pv) is not self.pva:
            return  # the PVA read was only for the structure view
        self._fill_kv(self.info_table, {"PV": pv, **{k: str(v) for k, v in info.items()}})

    def _on_structure(self, pv: str, data: dict) -> None:
        ch = self._selected_channel()
        if ch is None or self._detail_pv(ch) != pv:
            return
        t = self.value_table
        if "columns" in data:
            cols = data["columns"]
            names = list(cols)
            n = max((len(v) for v in cols.values()), default=0)
            self.value_label.setText(f"<b>{pv}</b> · {data['id']} · {n} rows")
            t.setColumnCount(len(names))
            t.setHorizontalHeaderLabels(names)
            t.setRowCount(n)
            for c, name in enumerate(names):
                for r, x in enumerate(cols[name]):
                    t.setItem(r, c, QTableWidgetItem(f"{x:.6g}" if isinstance(x, float) else str(x)))
        else:
            leaves = data.get("fields", {})
            self.value_label.setText(f"<b>{pv}</b> · {data.get('id') or 'structure'}")
            t.setColumnCount(2)
            t.setHorizontalHeaderLabels(["Field", "Value"])
            t.setRowCount(len(leaves))
            for r, (k, v) in enumerate(leaves.items()):
                t.setItem(r, 0, QTableWidgetItem(k))
                t.setItem(r, 1, QTableWidgetItem(v))
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        t.horizontalHeader().setStretchLastSection(True)

    def _write(self) -> None:
        ch = self._selected_channel()
        pv = self.twin_pv(ch) if ch else None
        text = self.write_edit.text().strip()
        if not pv or not text:
            return
        try:
            value = float(text)
        except ValueError:
            value = text
        old = (self._latest.get(pv) or {}).get("raw")
        if not isinstance(old, float):
            cell = self._cells.get(pv)
            old = self.table.item(*cell).text() if cell else None
        self._confirm_and_write("Write to the twin", [Write(pv, value, old, self._write_note(ch.pv), self._backend(ch, pv))])

    # --- writes: all of them through one confirmation, one queue, one log -----------

    def _may_write(self, pv: str) -> bool:
        """The one rule: only names under the twin's prefix, never the machine's."""
        p = self.prefix_edit.text().strip()
        return not self.read_only and bool(p) and pv.startswith(p + ":")

    def _write_note(self, pv: str, chosen: Optional[set] = None) -> str:
        """For a supply's PV: how many magnets it drives, and how many were not chosen."""
        supply = self._supply_of.get(pv)
        mags = self.catalog.driven.get(supply, []) if supply else []
        if len(mags) < 2:
            return ""
        note = f"supply {supply} drives {len(mags)} magnets"
        others = sum(m.name not in chosen for m in mags) if chosen is not None and supply not in chosen else 0
        return note + (f", {others} of them not selected" if others else "")

    def _confirm_and_write(self, title: str, todo: List[Write], remark: str = "") -> None:
        if not todo:
            self.statusBar().showMessage(f"nothing to write. {remark}".strip())
            return
        if not writes.confirm(self, title, todo, remark):
            return
        try:
            self.writer.submit(todo)
        except PermissionError as e:
            QMessageBox.warning(self, title, str(e))

    def _on_written(self, ok: int, failed: int, unsent: int) -> None:
        msg = f"{ok} written" + (f", {failed} failed" if failed else "") + (f", {unsent} not sent" if unsent else "")
        self.statusBar().showMessage(msg)
        if failed or unsent:
            self.log.show()
        for w in self._compare:
            if w.isVisible():
                w.refresh()

    def read_now(self, pvs: List[str], then: Callable[[Dict[str, Optional[float]]], None]) -> None:
        """Read these PVs (machine names) from the twin, once, and call ``then`` with
        {name: number, or None}. Nothing is read without a twin prefix."""
        subs = {self.ca: {}, self.pva: {}}
        for pv in pvs:
            ch = self._channel_info[pv]
            twin = self.twin_pv(ch)
            if twin:
                subs[self._backend(ch, twin)][twin] = pv
        asked = [(b, names) for b, names in subs.items() if names]
        if not asked:
            then(dict.fromkeys(pvs))
            return
        self._token += 1
        self._reads[self._token] = [len(asked), dict.fromkeys(pvs), then, {t: pv for _, n in asked for t, pv in n.items()}]
        token = self._token
        for backend, names in asked:
            backend.request_values(token, list(names))

    def _on_values(self, token: int, got: dict) -> None:
        read = self._reads.get(token)
        if read is None:
            return
        read[0] -= 1
        read[1].update({read[3][t]: v for t, v in got.items()})
        if read[0] == 0:
            del self._reads[token]
            read[2](read[1])

    def write_devices(self, devices: List[Device]) -> None:
        """Change one setpoint of several devices together."""
        if not devices:
            self.statusBar().showMessage("select the rows to change first (Ctrl or Shift for several)")
            return
        if self.read_only or not self.prefix_edit.text().strip():
            self.statusBar().showMessage("read only" if self.read_only else "no twin prefix: nothing to write to")
            return
        dlg = BulkDialog(devices, self)
        if dlg.role.count() == 0:
            self.statusBar().showMessage("these devices have no settable channel in common")
            return
        if dlg.exec_() == QDialog.Accepted:
            self.change_devices(devices, *dlg.change())

    def change_devices(self, devices: List[Device], role: str, mode: str, x: float) -> None:
        chans = {c.pv: c for c in settable(devices, role)}
        chosen = {d.name for d in devices}

        def go(now: dict) -> None:
            new = {pv: new_value(now[pv], mode, x) if now[pv] is not None else None for pv in chans}
            todo = [self._write_to(pv, v, now[pv], self._write_note(pv, chosen)) for pv, v in new.items() if v is not None]
            lost = [pv for pv, v in new.items() if v is None]
            self._confirm_and_write(f"Change {role}", todo, f"Left out, could not be read: {', '.join(lost)}" if lost else "")

        self.read_now(list(chans), go)

    def _write_to(self, pv: str, value: float, old, note: str) -> Write:
        ch = self._channel_info[pv]
        twin = self.twin_pv(ch) or pv  # without a prefix the writer refuses it
        return Write(twin, value, old, note, self._backend(ch, twin))

    # --- setpoint files --------------------------------------------------------------

    def _shown_devices(self) -> List[Device]:
        if self.family.group is not None:
            return self.family.group.devices
        return [self.device] if self.device is not None else []

    def save_setpoints(self, devices: List[Device]) -> None:
        pvs = [c.pv for c in settable(devices) if is_state(c) and c.pv in self._channel_info]
        if not self.prefix_edit.text().strip() or not pvs:
            self.statusBar().showMessage("no setpoints to save here" if not pvs else "no twin prefix: nothing to save")
            return
        whole = devices is self.catalog.devices
        what = "whole twin" if whole else self.family.group.title if self.family.group else devices[0].name
        prefix = self.prefix_edit.text().strip()

        def go(now: dict) -> None:
            good, lost = split(now)
            if not good:
                QMessageBox.warning(self, "Save setpoints", "None of the setpoints could be read. Nothing was saved.")
                return
            name = f"{self.catalog.facility}_{time.strftime('%Y%m%d_%H%M%S')}.setpoints.json"
            path, _ = QFileDialog.getSaveFileName(self, f"Save {len(good)} setpoints", name, "Setpoints (*.json)")
            if not path:
                return
            try:
                Snapshot(self.catalog.facility, what, good, prefix).save(path)
            except OSError as e:
                QMessageBox.warning(self, "Save setpoints", str(e))
                return
            self.statusBar().showMessage(f"{len(good)} setpoints saved to {path}")
            if lost:
                QMessageBox.warning(self, "Save setpoints", f"{len(lost)} could not be read and are not in the file:\n" + "\n".join(lost[:20]))

        self.read_now(pvs, go)

    def open_setpoints(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Compare with setpoints", "", "Setpoints (*.json)")
        if path:
            self.compare_setpoints(path)

    def compare_setpoints(self, path: str) -> Optional[CompareWindow]:
        try:
            snap = Snapshot.load(path)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Compare setpoints", f"{path}\n\n{e}")
            return None
        remark = "" if snap.facility == self.catalog.facility else f"⚠ This file is from {snap.facility}, this window shows {self.catalog.facility}."
        # only PVs the catalog knows as setpoints: a file must not make others writable
        w = CompareWindow(
            snap, os.path.basename(path), lambda pv: pv in self._channel_info and is_state(self._channel_info[pv]),
            self.read_now, self.restore, not self.read_only, remark, self,
        )
        self._compare = [x for x in self._compare if x.isVisible()] + [w]
        w.show()
        return w

    def restore(self, values: Dict[str, float]) -> None:
        def go(now: dict) -> None:
            todo = [self._write_to(pv, v, now[pv], self._write_note(pv)) for pv, v in values.items() if now[pv] is not None]
            self._confirm_and_write("Restore setpoints", todo)

        self.read_now(list(values), go)

    # --- context menus ---------------------------------------------------------------

    def _menu(self, d: Device, ch: Optional[Channel]) -> QMenu:
        """What one can do with a device and, if given, one of its channels."""
        m = QMenu(self)
        copy = QApplication.clipboard().setText
        m.addAction("Copy device name", lambda: copy(d.name))
        if ch is not None:
            twin = self.twin_pv(ch)
            if twin:
                m.addAction("Copy twin PV", lambda: copy(twin))
            if ch.exists_on != "twin":
                m.addAction("Copy machine PV", lambda: copy(ch.pv))
            pv = self._detail_pv(ch)
            if pv:
                m.addAction("Open plot in a window", lambda: self.open_plot_window(pv, ch))
        m.addSeparator()
        if d is not self.device and self.catalog.find(d.name) is not None:
            m.addAction(f"Go to {d.name}", lambda: self.goto(d.name))
        if d.supply:
            m.addAction(f"Go to supply {d.supply}", lambda: self.goto(d.supply))
        return m

    def _on_channel_menu(self, pos) -> None:
        r = self.table.rowAt(pos.y())
        if self.device is not None and 0 <= r < len(self.device.channels):
            self._menu(self.device, self.device.channels[r]).exec_(self.table.viewport().mapToGlobal(pos))

    def _on_family_menu(self, pos) -> None:
        d, ch = self.family.at(pos)
        if d is not None:
            self._menu(d, ch).exec_(self.family.view.viewport().mapToGlobal(pos))

    # --- helpers -------------------------------------------------------------------

    @staticmethod
    def _kv_table() -> QTableWidget:
        t = QTableWidget(0, 2)
        t.setHorizontalHeaderLabels(["Name", "Value"])
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        return t

    @staticmethod
    def _fill_kv(t: QTableWidget, kv: dict) -> None:
        t.setRowCount(len(kv))
        for r, (k, v) in enumerate(kv.items()):
            t.setItem(r, 0, QTableWidgetItem(k))
            t.setItem(r, 1, QTableWidgetItem(v))


def _x_label(pv: str) -> str:
    """What an array's index means, from the PV name."""
    if ":tbt:" in pv or pv.endswith(":tbt"):
        return "turn"
    if pv.split(":", 1)[-1].startswith(("beam:", "survey:")):
        return "lattice element"
    return "index"


def _plottable_shape(pv: str, ch: Channel, latest: Optional[dict]) -> bool:
    """A channel to show as a plot straight away: an array, an image or a table."""
    raw = (latest or {}).get("raw")
    if raw is not None and not isinstance(raw, float):
        return True
    return pv.endswith(":image") or ":tbt:" in pv or ch.protocol == "pva"


def _link(name: str) -> str:
    return f"<a href='dev:{name}'>{name}</a>"


def _expand(item: QTreeWidgetItem, deep: bool) -> None:
    """Expand a top-level item (once it is in the tree); with deep, its children too."""
    item.setExpanded(True if deep else item.childCount() == 1)
    if deep:
        for i in range(item.childCount()):
            item.child(i).setExpanded(True)


def _bold() -> QFont:
    f = QFont()
    f.setBold(True)
    return f
