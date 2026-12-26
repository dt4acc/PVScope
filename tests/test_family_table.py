"""The family table and the twin / machine difference, with backends that touch no network."""

from PyQt5.QtCore import Qt

from pvscope.compare import beyond, default_roles, difference
from pvscope.gui import writes
from pvscope.live import LiveCA
from pvscope.model import Channel, Device

from conftest import quad


def open_group(win, path):
    win.tree_type.setCurrentItem(win._items[win.tree_type][f"group:{path}?"])


def rows(win):
    """The table as shown: device -> {column header: text}."""
    win.family._flush()
    m = win.family.sorter
    heads = [m.headerData(c, Qt.Horizontal).replace("\n", " ") for c in range(m.columnCount())]
    return {m.index(r, 0).data(): {h: m.index(r, c).data() for c, h in enumerate(heads)} for r in range(m.rowCount())}


def test_difference_and_tolerance():
    assert difference(1.5, 1.0) == 0.5
    assert difference(1.0, None) is None and difference([1.0], 1.0) is None
    assert difference(float("nan"), 1.0) is None
    assert beyond(1.1, 100.0, rel=0.01, absolute=0) and not beyond(1.0, 100.0, rel=0.01, absolute=0)
    assert beyond(-1.1, -100.0, rel=0.01, absolute=0)
    assert not beyond(0.001, 0.0, rel=0.01, absolute=0.01)
    assert not beyond(None, 1.0, 0, 0)


def test_default_roles():
    assert default_roles([quad("Q", "P")]) == ["setpoint", "readback"]
    assert default_roles([Device("V", "vacuum", "V", "t", channels=[Channel(p, p) for p in "abc"])]) == ["a", "b"]


def test_family_compares_twin_and_machine(win):
    open_group(win, "quadrupole/Q1")
    # a supply's PVs once, though two magnets share it; the twin over PVA, the machine over CA
    assert sorted(win.pva.subscribed) == ["TW:P1:rdbk", "TW:P1:set", "TW:P2:rdbk", "TW:P2:set"]
    assert sorted(win.ca.subscribed) == ["P1:rdbk", "P1:set", "P2:rdbk", "P2:set"]
    win.pva.send("TW:P1:set", 10.0)
    win.ca.send("P1:set", 10.05)
    win.pva.send("TW:P2:set", 20.0)
    win.ca.send("P2:set", 25.0, "MAJOR")
    t = rows(win)
    assert list(t) == ["Q1M1", "Q1M2", "Q1M10"]
    assert t["Q1M2"]["setpoint twin [A]"] == "20" and t["Q1M2"]["setpoint machine [A]"] == "25"
    assert t["Q1M2"]["Δ setpoint [A]"] == t["Q1M10"]["Δ setpoint [A]"] == "-5"
    assert t["Q1M2"]["Alarm"] == "MAJOR" and t["Q1M1"]["Alarm"] == ""
    assert t["Q1M1"]["Δ readback [A]"] == ""  # no values yet
    assert win.family.model.compared() == (2, 3)
    win.ca.send("P1:set", 10.0)
    assert rows(win)["Q1M1"]["Δ setpoint [A]"] == "0"
    win.family.rel_box.setValue(30)
    assert win.family.model.compared() == (0, 3)


def test_disconnected_value_gives_no_difference(win):
    open_group(win, "quadrupole/Q1")
    win.pva.send("TW:P1:set", 1.0)
    win.ca.send("P1:set", 2.0)
    win.ca.update.emit("P1:set", {"connected": False})
    t = rows(win)["Q1M1"]
    assert t["setpoint machine [A]"] == "disconnected" and t["Δ setpoint [A]"] == ""


def test_pv_that_never_connected_is_not_found(win):
    open_group(win, "quadrupole/Q1")
    win.pva.update.emit("TW:P1:set", {"connected": False})
    assert rows(win)["Q1M1"]["setpoint twin [A]"] == "…"
    win.family.mark_not_found()
    assert rows(win)["Q1M1"]["setpoint twin [A]"] == "not found"


def test_similar_pv_is_compared_but_not_marked(win):
    open_group(win, "bpm")
    win.pva.send("TW:BPM1:X", 1.0)
    win.ca.send("BPM1:X", 5.0)
    assert rows(win)["BPM1"]["Δ x [mm]"] == "-4"
    assert win.family.model.compared() == (0, 0)


def test_twin_only_channel_is_never_read_from_the_machine(win, app):
    open_group(win, "quadrupole/Q1")
    for a in win.family.menu.actions():
        a.setChecked(a.text() == "Cm:set")
    app.processEvents()
    assert win.ca.subscribed == []
    assert sorted(win.pva.subscribed) == ["TW:Q1M10:Cm:set", "TW:Q1M1:Cm:set", "TW:Q1M2:Cm:set"]
    assert rows(win)["Q1M1"]["Cm:set machine"] == "n/a"


def test_sort_by_difference_puts_missing_last(win):
    open_group(win, "quadrupole/Q1")
    win.pva.send("TW:P2:set", 1.0)
    win.ca.send("P2:set", 2.0)
    col = win.family.model.columns.index(("diff", "setpoint"))
    for order in (Qt.AscendingOrder, Qt.DescendingOrder):
        win.family.view.sortByColumn(col, order)
        assert list(rows(win))[-1] == "Q1M1"


def test_open_device_and_go_back_to_the_family(win):
    open_group(win, "quadrupole/Q1")
    win.family.open_device.emit("Q1M2")
    assert win.device.name == "Q1M2" and win.right.currentWidget() is win.device_panel
    win.go_back()
    assert win.device is None and win.family.group.title.startswith("Q1")
    assert win.right.currentWidget() is win.family
    win.go_forward()
    assert win.device.name == "Q1M2"


def test_pinned_pv_shows_its_last_value(win):
    open_group(win, "quadrupole/Q1")
    win.pva.send("TW:P1:set", 7.0)
    win.pva.pins.add("TW:P1:set")  # a plot window watches it: no first update again
    win.goto("Q1M1")
    assert win.table.item(0, 2).text() == "7"


def test_writes_go_to_the_twin_only(win, monkeypatch):
    monkeypatch.setattr(writes, "confirm", lambda *a: True)
    win.goto("Q1M1")
    win.write_edit.setText("3")
    win._write()
    assert win.pva.puts == [("TW:P1:set", 3.0)] and win.ca.puts == []
    # no twin prefix: nothing to write to, though the machine is shown
    win.prefix_edit.setText("")
    win._reload_device()
    win._write()
    assert len(win.pva.puts) == 1 and win.ca.puts == []


def test_ca_monitor_is_new_when_the_next_view_wants_the_pv_again(app, monkeypatch):
    """Only a new monitor sends the present value: one kept over a change of view would
    leave the cell waiting."""
    import asyncio

    import aioca

    opened, closed = [], []

    class Sub:
        def __init__(self, pv):
            self.pv = pv

        def close(self):
            closed.append(self.pv)

    monkeypatch.setattr(aioca, "camonitor", lambda pv, *a, **k: opened.append(pv) or Sub(pv))
    ca = LiveCA()

    async def switch():  # both calls queued before the loop runs either
        ca.unsubscribe_all()
        ca.subscribe(["A"])

    async def idle():
        pass

    ca.subscribe(["A"])
    for coro in (switch(), idle(), idle()):
        asyncio.run_coroutine_threadsafe(coro, ca._loop).result(5)
    assert opened == ["A", "A"] and closed == ["A"]
