"""Which source builds the catalog of each facility, and where its files are.

Paths default to where the dt4acc twins keep them; override a facility's file with
``--source`` on the command line, or the dt4acc checkout with ``DT4ACC_ROOT``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Dict, Optional, Sequence

from .model import Catalog, Channel
from .sources.dt4acc_pvlist import devices_from_pv_list
from .sources.dt4acc_setup import catalog_from_dt4acc
from .sources.mml_ao import catalog_from_ao, load_ao_file

_HOME = Path.home()


def _dt4acc_root() -> Path:
    return Path(os.environ.get("DT4ACC_ROOT", _HOME / "workspace" / "dt4acc")).expanduser()


def _ao(
    facility: str,
    default: Callable[[], Path],
    twin_magnet_fields: Sequence[str] = (),
    twin_bpm_fields: Sequence[str] = (),
    magnet_names: Optional[Callable[[], Path]] = None,
):
    def build(source: Optional[Path]) -> Catalog:
        path = Path(source) if source else default()
        cat = catalog_from_ao(load_ao_file(path), facility, source=f"mml-ao:{path.name}")
        if magnet_names is not None:
            _name_magnets(cat, magnet_names())
        _soft_ioc_protocol(cat)
        if twin_magnet_fields:
            _add_twin_magnet_channels(cat, twin_magnet_fields)
        if twin_bpm_fields:
            for d in cat.devices:
                if d.type == "bpm":
                    d.channels += [
                        Channel(f"{d.name}:{f}", f, units="mm" if f[-1] in "XY" else None,
                                exists_on="twin" if ":tbt:" in f else "similar", protocol="ca+pva")
                        for f in twin_bpm_fields
                    ]
        return cat

    return build


def _bessyii(source: Optional[Path]) -> Catalog:
    root = _dt4acc_root() / "src" / "dt4acc"
    setup = Path(source) if source else root / "custom_epics" / "data" / "standard" / "accelerator_setup.json"
    lattice = root / "custom_facility" / "bessyii" / "resources" / "storage_ring" / "input" / "bessy2_storage_ring.json"
    cat = catalog_from_dt4acc("bessyii", setup, lattice if lattice.exists() else None)
    _soft_ioc_protocol(cat)
    pv_list = root / "custom_facility" / "bessyii" / "pv_list.md"
    if pv_list.exists():
        for section in ("Virtual devices", "Turn by turn (ring twin alone)", "Lattice at run time (ring twin alone)"):
            cat.devices += devices_from_pv_list(pv_list, "bessyii", section)
    return cat


def _soft_ioc_protocol(cat: Catalog) -> None:
    """A dt4acc EPICS twin is a soft IOC with QSRV: its records answer CA and PVA."""
    for d in list(cat.devices) + list(cat.supplies.values()):
        for c in d.channels:
            if c.protocol == "ca":
                c.protocol = "ca+pva"


def _name_magnets(cat: Catalog, setup_file: Path) -> None:
    """MML knows a magnet by (family, [sector, child]) only; a dt4acc device database
    (``accelerator_setup.json``: type, family, name, device) names it as the twin does
    (KIT: ``Q1-S1-01``). Renames the catalog's magnets accordingly, if the file is there."""
    import json

    if not setup_file.exists():
        return
    names = {}
    for e in json.loads(setup_file.read_text()):
        dev = e.get("device")
        if e.get("family") and e.get("name") and isinstance(dev, list) and len(dev) == 2:
            names[(e["family"], int(dev[0]), int(dev[1]))] = e["name"]
    for d in cat.devices:
        if d.type in _MAGNETS and d.index is not None:
            new = names.get((d.family, d.index[0], d.index[1]))
            if new:
                d.info.setdefault("MML device", f"{d.family}{list(d.index)}")
                d.name = new
    cat.link_supplies()


_MAGNETS = {"quadrupole", "sextupole", "octupole", "skew_quadrupole", "horizontal_steerer", "vertical_steerer", "steerer", "dipole"}


def _add_twin_magnet_channels(cat: Catalog, fields: Sequence[str]) -> None:
    """The twin's own magnet PVs (``<magnet>:Cm:setCur``, ...): MML's CommonNames are the
    magnet names the twin uses."""
    for d in cat.devices:
        if d.type in _MAGNETS and "(" not in d.name:
            for f in fields:
                d.channels.append(
                    Channel(f"{d.name}:{f}", f, settable="set" in f.lower() or f == "im:I", exists_on="twin", protocol="ca+pva")
                )


#: facility -> (description, builder(source override) -> Catalog)
FACILITIES: Dict[str, tuple] = {
    "mls": (
        "MLS storage ring (MML AO, ao_mls.json)",
        _ao(
            "mls",
            lambda: _dt4acc_root() / "src/dt4acc/custom_facility/mls/resources/input/ao_mls.json",
            twin_magnet_fields=("Cm:setCur", "Cm:rdCur", "im:I"),
            # the twin names its BPM readings as the BPM system, MML as the old IOC (rdX)
            twin_bpm_fields=("signal:sa:X", "signal:sa:Y", "signal:tbt:X", "signal:tbt:Y", "signal:tbt:survived"),
        ),
    ),
    "bessyii": ("BESSY II storage ring (dt4acc device database + lattice BPMs)", _bessyii),
    "kit": (
        "KIT / KARA storage ring (MML AO in savemml .mat, magnet names from the twin's device database)",
        _ao(
            "kit",
            lambda: _HOME / "Documents/dt4acc_config_data_kit/25_gev_savemml.mat",
            magnet_names=lambda: _HOME / "Documents/dt4acc_config_data_kit/accelerator_setup.json",
            twin_magnet_fields=("Cm:set", "Cm:rdbk", "im:I", "x:set", "y:set"),
        ),
    ),
    "als": (
        "ALS storage ring (MML AO .mat)",
        _ao("als", lambda: _HOME / "Documents/dt4acc_als_data/ao_as_loaded_from_mml.mat"),
    ),
}


def load_catalog(facility: str, source: Optional[str] = None) -> Catalog:
    try:
        _, build = FACILITIES[facility]
    except KeyError:
        raise SystemExit(f"unknown facility {facility!r}; known: {', '.join(FACILITIES)}")
    return build(Path(source).expanduser() if source else None)
