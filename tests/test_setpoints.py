"""Setpoint files, changes of many devices, the write log, menus and search patterns."""

import json

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

from pvscope.gui import writes
from pvscope.gui.setpoint_dialogs import BulkDialog
from pvscope.model import matcher
from pvscope.setpoints import Snapshot, Write, differs, is_state, new_value, settable

from conftest import quad


@pytest.fixture
def asked(monkeypatch):
    """Every confirmation asked for; all are accepted."""
    seen = []
    monkeypatch.setattr(writes, "confirm", lambda parent, title, todo, remark="": seen.append((todo, remark)) or True)
    return seen


@pytest.fixture
def held(win):
    win.pva.held.update({"TW:P1:set": 10.0, "TW:P2:set": 20.0, "TW:Q1M1:Cm:set": 0.0})
    return win.pva.held


def save(win, monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(path), ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    win.save_setpoints(win.catalog.devices)


# --- the logic -----------------------------------------------------------------------


def test_new_value():
    assert new_value(2.0, "set", 5.0) == 5 and new_value(2.0, "add", -0.5) == 1.5 and new_value(2.0, "scale", 1.1) == 2.2
    assert new_value(None, "set", 5.0) == 5 and new_value(None, "add", 1.0) is None


def test_only_supply_setpoints_are_state():
    chans = settable([quad("Q1M1", "P2"), quad("Q1M2", "P2")])
    assert [c.pv for c in chans] == ["P2:set", "Q1M1:Cm:set", "Q1M2:Cm:set"]  # the supply's once
    assert [c.pv for c in chans if is_state(c)] == ["P2:set"]


def test_differs():
    assert not differs(1.0, 1.0 + 1e-9) and differs(1.0, 1.001) and not differs(1.0, None)
    assert not differs(0.0, 0.0) and differs(0.0, 1e-6)


@pytest.mark.parametrize("text", ["", "{}", "[1]", '{"pvscope_setpoints": 2, "values": {}}',
                                  '{"pvscope_setpoints": 1}', '{"pvscope_setpoints": 1, "values": {"a": "x"}}',
                                  '{"pvscope_setpoints": 1, "values": {"a": NaN}}', '{"pvscope_setpoints": 1, "values": {"a": true}}'])
def test_bad_files_are_refused(tmp_path, text):
    (tmp_path / "f.json").write_text(text)
    with pytest.raises(ValueError):
        Snapshot.load(tmp_path / "f.json")


def test_matcher():
    assert matcher("m1k1")("Q1M1K1RP")
    hit = matcher("q1*k1*")
    assert hit("Q1M1K1RP") and not hit("Q1M1K3RP") and not hit("XQ1M1K1RP")
    assert matcher("A[1]*")("A[1]:x") and not matcher("A[1]*")("A1:x")


# --- saving, comparing, restoring ----------------------------------------------------


def test_save_compare_restore(win, held, asked, monkeypatch, tmp_path):
    f = tmp_path / "s.json"
    save(win, monkeypatch, f)
    assert json.loads(f.read_text())["values"] == {"P1:set": 10.0, "P2:set": 20.0}
    held["TW:P2:set"] = 21.0
    w = win.compare_setpoints(str(f))
    assert w.different() == ["P2:set"] and w.table.rowCount() == 1
    w.all_btn.click()
    (todo, _), = asked
    assert [(x.pv, x.old, x.value) for x in todo] == [("TW:P2:set", 21.0, 20.0)]
    assert "2 magnets" in todo[0].note
    assert win.pva.puts == [("TW:P2:set", 20.0)] and win.ca.puts == []
    assert w.different() == []  # read again after the write


def test_unread_setpoint_is_left_out_of_the_file_and_said(win, held, monkeypatch, tmp_path):
    del held["TW:P1:set"]
    said = []
    f = tmp_path / "s.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(f), ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[-1]))
    win.save_setpoints(win.catalog.devices)
    assert Snapshot.load(f).values == {"P2:set": 20.0} and "P1:set" in said[0]


def test_file_with_a_pv_that_is_no_setpoint_cannot_write_it(win, held, asked, tmp_path):
    f = tmp_path / "s.json"
    Snapshot("other", "x", {"Q1M1:Cm:set": 5.0, "P1:rdbk": 1.0, "NEW:set": 1.0, "P1:set": 11.0}).save(f)
    w = win.compare_setpoints(str(f))
    assert w.different() == ["P1:set"]
    w.all_btn.click()
    assert win.pva.puts == [("TW:P1:set", 11.0)]


def test_saved_from_one_prefix_restored_to_another(win, held, asked, monkeypatch, tmp_path):
    f = tmp_path / "s.json"
    save(win, monkeypatch, f)
    win.prefix_edit.setText("T2")
    win.pva.held["T2:P1:set"] = 1.0
    win.compare_setpoints(str(f)).all_btn.click()
    assert win.pva.puts == [("T2:P1:set", 10.0)]  # P2 is not served there


# --- many devices at once ------------------------------------------------------------


def test_change_devices_writes_a_shared_supply_once(win, held, asked):
    q10, q1, q2 = (win.catalog.find(n) for n in ("Q1M10", "Q1M1", "Q1M2"))
    win.change_devices([q1, q2, q10], "setpoint", "add", 1.0)
    assert win.pva.puts == [("TW:P1:set", 11.0), ("TW:P2:set", 21.0)] and win.ca.puts == []
    assert "not selected" not in asked[0][0][1].note
    win.change_devices([q2], "setpoint", "scale", 2.0)
    assert win.pva.puts[-1] == ("TW:P2:set", 42.0) and "1 of them not selected" in asked[1][0][0].note


def test_unread_devices_are_left_out_and_named(win, held, asked):
    del held["TW:P1:set"]
    win.change_devices(win.catalog.devices[:3], "setpoint", "set", 5.0)
    assert win.pva.puts == [("TW:P2:set", 5.0)] and "P1:set" in asked[0][1]


def test_twin_only_channel_can_only_be_set(app):
    dlg = BulkDialog([quad("Q1M1", "P1"), quad("Q1M2", "P2")])
    modes = lambda: [dlg.mode.itemData(i) for i in range(dlg.mode.count())]
    assert [dlg.role.itemText(i) for i in range(dlg.role.count())] == ["setpoint", "Cm:set"]
    assert modes() == ["set", "add", "scale"]
    dlg.role.setCurrentText("Cm:set")
    assert modes() == ["set"]
    assert not dlg.ok.isEnabled()
    dlg.value.setText("1.5")
    assert dlg.ok.isEnabled()
    dlg.value.setText("1,5")
    assert not dlg.ok.isEnabled()


def test_cancel_writes_nothing(win, held, monkeypatch):
    monkeypatch.setattr(writes, "confirm", lambda *a: False)
    win.change_devices(win.catalog.devices[:3], "setpoint", "add", 1.0)
    assert win.pva.puts == [] and win.log.rows == []


def test_cancel_is_the_default_button(app):
    dlg = writes.ConfirmDialog("t", [Write("TW:a", 1.0, 0.5)])
    default = [b.text() for b in dlg.findChildren(writes.QDialogButtonBox)[0].buttons() if b.isDefault()]
    assert len(default) == 1 and "Cancel" in default[0]


# --- the writer ----------------------------------------------------------------------


def test_writer_refuses_all_if_one_is_not_the_twins(win):
    with pytest.raises(PermissionError):
        win.writer.submit([Write("TW:P1:set", 1.0, backend=win.pva), Write("P1:set", 1.0, backend=win.ca)])
    assert win.pva.puts == [] and win.ca.puts == []


def test_read_only_writes_nothing(win, held, asked):
    win.read_only = True
    warned = []
    QMessageBox.warning, keep = (lambda *a: warned.append(a[-1])), QMessageBox.warning
    try:
        win.change_devices(win.catalog.devices[:1], "setpoint", "set", 1.0)
    finally:
        QMessageBox.warning = keep
    assert win.pva.puts == [] and warned


def test_failures_are_logged_and_a_dead_twin_is_given_up(win):
    counts = []
    win.writer.done.connect(lambda *a: counts.append(a))
    names = [f"TW:x{i}" for i in range(6)]
    win.pva.broken.update(names[1:])
    win.writer.submit([Write(n, float(i), backend=win.pva) for i, n in enumerate(names)])
    assert counts == [(1, 3, 2)]
    results = [r[4].split(":")[0] for r in win.log.rows]
    assert results == ["written"] + ["failed"] * 3 + ["not sent"] * 2


def test_log_csv(win, held, asked, tmp_path):
    win.change_devices(win.catalog.devices[:1], "setpoint", "set", 5.0)
    win.log.write_csv(str(tmp_path / "log.csv"))
    head, row = (tmp_path / "log.csv").read_text().splitlines()
    assert head == "Time,PV,Old,New,Result" and row.endswith("TW:P2:set,20.0,5.0,written")


# --- menu, search --------------------------------------------------------------------


def test_menu_copies_and_goes(win):
    d = win.catalog.find("Q1M2")
    acts = {a.text(): a for a in win._menu(d, d.channels[0]).actions()}
    acts["Copy twin PV"].trigger()
    assert QApplication.clipboard().text() == "TW:P2:set"
    acts["Copy machine PV"].trigger()
    assert QApplication.clipboard().text() == "P2:set"
    acts["Go to supply P2"].trigger()
    assert win.device.name == "P2"
    assert "Copy machine PV" not in {a.text() for a in win._menu(d, d.channels[2]).actions()}  # twin only


def test_search_pattern_and_history(win):
    win.search.setText("Q1M1*")
    win._remember_search()
    assert set(win._items[win.tree_type]) >= {"Q1M1", "Q1M10"} and "Q1M2" not in win._items[win.tree_type]
    win.search.setText("bpm")
    win._remember_search()
    assert win._searches.stringList() == ["bpm", "Q1M1*"]
