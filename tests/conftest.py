"""A small catalog in a window whose backends touch no network."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt5.QtCore import QObject, pyqtSignal
from PyQt5.QtWidgets import QApplication

from pvscope.gui.main_window import MainWindow
from pvscope.model import Catalog, Channel, Device


class FakeBackend(QObject):
    update = pyqtSignal(str, dict)
    info = pyqtSignal(str, dict)
    fields = pyqtSignal(str, dict)
    put_done = pyqtSignal(str, bool, str)
    structure = pyqtSignal(str, dict)
    values = pyqtSignal(int, dict)
    timeout = 100.0

    def __init__(self):
        super().__init__()
        self.subscribed, self.puts, self.pins = [], [], set()
        #: what the server holds, for reads; PVs whose writes fail
        self.held, self.broken = {}, set()

    def subscribe(self, pvs):
        self.subscribed += pvs

    def unsubscribe_all(self):
        self.subscribed = []

    def pinned(self, pv):
        return pv in self.pins

    def request_info(self, pv):
        pass

    request_fields = request_info

    def put(self, pv, value):
        self.puts.append((pv, value))
        ok = pv not in self.broken
        if ok:
            self.held[pv] = value
        self.put_done.emit(pv, ok, "done" if ok else "timeout")

    def request_values(self, token, pvs):
        self.values.emit(token, {pv: self.held.get(pv) for pv in pvs})

    def send(self, pv, value, severity="NO_ALARM"):
        self.update.emit(pv, {"connected": True, "value": f"{value:g}", "raw": float(value), "severity": severity})


def quad(name, supply):
    return Device(
        name, "quadrupole", "Q1", "test", sector="S1", supply=supply,
        channels=[
            Channel(f"{supply}:set", "setpoint", "A", settable=True, protocol="ca+pva", via=supply),
            Channel(f"{supply}:rdbk", "readback", "A", protocol="ca+pva", via=supply),
            Channel(f"{name}:Cm:set", "Cm:set", settable=True, exists_on="twin", protocol="ca+pva"),
        ],
    )


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app):
    cat = Catalog("test", [quad("Q1M10", "P2"), quad("Q1M1", "P1"), quad("Q1M2", "P2")])
    cat.devices.append(Device("BPM1", "bpm", "BPM", "test", channels=[Channel("BPM1:X", "x", "mm", exists_on="similar", protocol="ca+pva")]))
    cat.link_supplies()
    w = MainWindow(cat, twin_prefix="TW", machine=True, protocol="PVA", live=FakeBackend(), live_pva=FakeBackend())
    yield w
    w.family.stop()
    w.deleteLater()
