"""The command line's start options."""

import pytest

import pvscope.__main__ as cli
from pvscope.gui import main_window
from pvscope.model import Catalog

from conftest import quad


@pytest.fixture
def opened(app, monkeypatch):
    """The windows main() opens, without an event loop or a network."""
    cat = Catalog("mls", [quad("Q1M1", "P1")])
    cat.link_supplies()
    seen = []

    class Window:
        def __init__(self, catalog, **options):
            self.options, self.shown = options, None
            seen.append(self)

        def show(self):
            pass

        def goto(self, name):
            self.shown = name

    monkeypatch.setattr(cli, "load_catalog", lambda *a: cat)
    monkeypatch.setattr(main_window, "MainWindow", Window)
    monkeypatch.setattr("PyQt5.QtWidgets.QApplication", lambda argv: type("App", (), {"exec_": lambda self: 0})())
    return seen


def test_device_and_read_only(opened):
    assert cli.main(["mls", "--device", "P1", "--read-only"]) == 0
    assert opened[0].shown == "P1" and opened[0].options["read_only"] is True
    assert cli.main(["mls"]) == 0
    assert opened[1].shown is None and opened[1].options["read_only"] is False


@pytest.mark.parametrize("args", [["mls", "--device", "nope"], ["--device", "Q1M1"]])
def test_bad_device_stops(opened, args):
    with pytest.raises(SystemExit):
        cli.main(args)
    assert opened == []
