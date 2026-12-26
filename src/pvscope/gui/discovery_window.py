"""The start window: what is running, as Jive's server tree shows what is exported.

Searches the network for PVA servers, lists their PVs, groups them by prefix and
recognises each twin's facility from the catalogs. Opening a twin opens a browser window
for it (several may be open at once); a facility can also be opened offline.
"""

from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Set

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..discovery import RunningTwin, discover, group_twins
from ..facilities import FACILITIES, load_catalog
from ..model import Catalog

_COLS = ["Prefix", "Facility (recognised)", "PVs", "names known", "Servers", "Host", "Note"]


class _Worker(QObject):
    done = pyqtSignal(list, str)
    catalogs_ready = pyqtSignal(dict)


class DiscoveryWindow(QMainWindow):
    def __init__(self, wait: float = 2.0, read_only: bool = False):
        super().__init__()
        self.read_only = read_only
        self.setWindowTitle("PVScope – running twins")
        self.resize(1000, 420)
        self.wait = wait
        self.twins: List[RunningTwin] = []
        self.windows: List[QMainWindow] = []
        #: facility -> machine names of its catalog (for recognising twins)
        self._catalog_names: Optional[Dict[str, Set[str]]] = None
        self._worker = _Worker()
        self._worker.done.connect(self._on_done)

        self.status = QLabel("searching …")
        self.table = QTableWidget(0, len(_COLS))
        self.table.setHorizontalHeaderLabels(_COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.open_twin(r))

        refresh = QPushButton("Search again")
        refresh.clicked.connect(self.refresh)
        open_btn = QPushButton("Open twin")
        open_btn.clicked.connect(lambda: self.open_twin(self.table.currentRow()))
        self.offline = QComboBox()
        self.offline.addItems(sorted(FACILITIES))
        offline_btn = QPushButton("Open catalog offline")
        offline_btn.setToolTip("browse a facility's catalog without a twin (and read the machine)")
        offline_btn.clicked.connect(self.open_offline)

        buttons = QHBoxLayout()
        buttons.addWidget(refresh)
        buttons.addWidget(open_btn)
        buttons.addStretch(1)
        buttons.addWidget(self.offline)
        buttons.addWidget(offline_btn)

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("<b>Twins running on the network</b> (PV Access servers, grouped by PV prefix)"))
        lay.addWidget(self.table, 1)
        lay.addWidget(self.status)
        lay.addLayout(buttons)
        self.setCentralWidget(w)
        self.refresh()

    # --- searching -----------------------------------------------------------------

    def refresh(self) -> None:
        self.status.setText("searching for PVA servers …")
        threading.Thread(target=self._search, daemon=True).start()

    def _search(self) -> None:
        t0 = time.time()
        try:
            if self._catalog_names is None:
                self._catalog_names = _catalog_names()
            servers = discover(self.wait)
            twins = group_twins(servers, self._catalog_names)
            msg = f"{len(servers)} PVA servers, {len(twins)} prefixes, in {time.time() - t0:.1f} s"
        except Exception as e:
            twins, msg = [], f"search failed: {e}"
        self._worker.done.emit(twins, msg)

    def _on_done(self, twins: list, msg: str) -> None:
        self.twins = twins
        self.status.setText(msg + ("" if twins else " — nothing running? Open a catalog offline below."))
        self.table.setRowCount(len(twins))
        for r, t in enumerate(twins):
            note = []
            if t.duplicates:
                note.append(f"⚠ {len(t.duplicates)} PVs served twice: two twins with prefix '{t.prefix}'?")
            if t.facility is None:
                note.append("facility not recognised: browsed by name only")
            cells = [
                t.prefix,
                t.facility or "?",
                str(len(t.names)),
                f"{t.matched}" if t.facility else "",
                ", ".join(f"{s.address} ({len(s.channels)})" for s in t.servers),
                ", ".join(t.hosts),
                "; ".join(note),
            ]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if t.duplicates:
                    it.setBackground(QBrush(QColor(255, 220, 200)))
                elif t.facility is None:
                    it.setForeground(QBrush(QColor(130, 130, 130)))
                self.table.setItem(r, c, it)
        if twins:
            self.table.selectRow(0)

    # --- opening -------------------------------------------------------------------

    def open_twin(self, row: int) -> None:
        if not 0 <= row < len(self.twins):
            return
        t = self.twins[row]
        from ..live_catalog import catalog_from_served
        from .main_window import MainWindow

        # what the twin serves is the truth; the facility catalog only helps arrange it
        knowledge = load_catalog(t.facility) if t.facility else None
        cat = catalog_from_served(t.names, t.facility or t.prefix, knowledge)
        win = MainWindow(cat, twin_prefix=t.prefix, protocol="PVA", served=t.names, read_only=self.read_only)
        what = f"{t.facility} twin" if t.facility else "PVs"
        win.setWindowTitle(f"{what} '{t.prefix}' on {', '.join(t.hosts)} – PVScope")
        self._keep(win)

    def open_offline(self) -> None:
        from .main_window import MainWindow

        win = MainWindow(load_catalog(self.offline.currentText()), read_only=self.read_only)
        self._keep(win)

    def _keep(self, win: QMainWindow) -> None:
        self.windows = [w for w in self.windows if w.isVisible()] + [win]
        win.show()


def _catalog_names() -> Dict[str, Set[str]]:
    """facility -> machine names of its catalog; facilities whose files are missing are left out."""
    out = {}
    for fac in FACILITIES:
        try:
            out[fac] = set(load_catalog(fac).pvs())
        except Exception:
            pass
    return out
