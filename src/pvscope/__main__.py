"""Command line: ``python -m pvscope <facility> [--twin-prefix P] [--machine]``."""

from __future__ import annotations

import argparse
import os
import sys

from .facilities import FACILITIES, load_catalog


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="pvscope",
        description="Browse a facility's physics devices (from MML's AO or dt4acc) with live EPICS values.",
    )
    ap.add_argument(
        "facility", nargs="?", choices=sorted(FACILITIES),
        help="which catalog to load; leave out to search for running twins first",
    )
    ap.add_argument("--source", help="the catalog file instead of the facility's default")
    ap.add_argument(
        "--twin-prefix",
        default=os.environ.get("DT4ACC_PREFIX", ""),
        help="the twin's PV prefix (default: $DT4ACC_PREFIX); empty: no twin column",
    )
    ap.add_argument(
        "--protocol", choices=["ca", "pva"], default="pva",
        help="read the twin's CA+PVA PVs over CA or PVA (PVA-only PVs always over PVA)",
    )
    ap.add_argument("--machine", action="store_true", help="also read the machine's PVs (no prefix), read only")
    ap.add_argument("--list", action="store_true", help="print the catalog and exit (no GUI)")
    args = ap.parse_args(argv)

    if args.facility is None:
        if args.list:
            ap.error("--list needs a facility")
        return _discovery()

    catalog = load_catalog(args.facility, args.source)

    if args.list:
        for d in catalog.devices:
            print(f"{d.type:20} {d.family:10} {d.sector or '-':10} {d.name}")
            for c in d.channels:
                print(f"    {c.role:28} {c.pv:40} {c.exists_on:8} {c.protocol}" + (f"  supply {c.via}" if c.via else ""))
        return 0

    from PyQt5.QtWidgets import QApplication

    from .gui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    # Qt applies the user's locale; libca then fails to read e.g. EPICS_CA_CONN_TMO=30.0
    # under a decimal comma locale (de_DE)
    import locale

    locale.setlocale(locale.LC_NUMERIC, "C")
    win = MainWindow(catalog, twin_prefix=args.twin_prefix, machine=args.machine, protocol=args.protocol)
    win.show()
    return app.exec_()


def _discovery() -> int:
    import locale

    from PyQt5.QtWidgets import QApplication

    from .gui.discovery_window import DiscoveryWindow

    app = QApplication(sys.argv[:1])
    locale.setlocale(locale.LC_NUMERIC, "C")
    win = DiscoveryWindow()
    win.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
