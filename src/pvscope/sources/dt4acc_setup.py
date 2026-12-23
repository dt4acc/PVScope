"""Catalog from a dt4acc twin's device database, for a facility without an MML AO file.

BESSY II: its MML fork keeps the AO out of the repository, so the physics devices come
from what the twin itself is built from: ``accelerator_setup.json`` (magnet, type, the
supply that drives it) and the lattice (the ring BPMs, ``BPMZ*``).

The supply PVs exist on the machine; the magnet PVs exist only in the twin (BESSY II
drives magnets through their supplies); the BPM PVs are the twin's version of the BPM
system's (see dt4acc's ``custom_facility/bessyii/pv_list.md``).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from ..model import Catalog, Channel, Device

#: twin-only magnet PVs a write acts on (dt4acc pv_list.md: "acts")
_TWIN_SETTABLE = ("Cm:set", "Cm:setCur", "im:I", "x:set", "y:set", "x:setCur", "y:setCur")

_TYPES = {
    "Quadrupole": "quadrupole",
    "Sextupole": "sextupole",
    "Octupole": "octupole",
    "SkewQuadrupoleCorrector": "skew_quadrupole",
    "SkewQuadrupole": "skew_quadrupole",
    "Bend": "dipole",
    "Dipole": "dipole",
}


def catalog_from_dt4acc(
    facility: str,
    setup_file: Path,
    lattice_file: Optional[Path] = None,
    *,
    supply_fields: Sequence[str] = ("set", "rdbk"),
    magnet_fields: Sequence[str] = ("Cm:set", "Cm:rdbk", "im:I"),
    bpm_prefix: str = "BPMZ",
    bpm_fields: Sequence[str] = ("signal:sa:X", "signal:sa:Y"),
    bpm_tbt_fields: Sequence[str] = ("signal:tbt:X", "signal:tbt:Y", "signal:tbt:survived"),
    sector_regex: str = r"([DT][1-8])R$",
) -> Catalog:
    setup_file = Path(setup_file).expanduser()
    with open(setup_file) as fp:
        setup = json.load(fp)
    sector_re = re.compile(sector_regex)
    src = f"dt4acc:{setup_file.name}"
    cat = Catalog(facility=facility)

    for e in setup:
        name = e.get("name")
        if not name:
            continue
        dtype = _type_of(e.get("type", ""), name)
        pc = e.get("pc")
        set_f, rdbk_f = supply_fields
        chans: List[Channel] = []
        if pc:
            chans += [
                Channel(f"{pc}:{set_f}", "setpoint", units="A", settable=True, via=pc),
                Channel(f"{pc}:{rdbk_f}", "readback", units="A", via=pc),
            ]
        for f in magnet_fields:
            chans.append(Channel(f"{name}:{f}", f, settable=f in _TWIN_SETTABLE, exists_on="twin"))
        info: Dict[str, str] = {}
        if e.get("host"):
            info["mounted on"] = e["host"]
        cat.devices.append(
            Device(
                name=name,
                type=dtype,
                family=_family(name),
                facility=facility,
                sector=_sector(sector_re, name),
                channels=chans,
                source=src,
                info=info,
                supply=pc or None,
            )
        )

    if lattice_file is not None:
        for bpm, pos in _bpms(Path(lattice_file).expanduser(), bpm_prefix):
            cat.devices.append(
                Device(
                    name=bpm,
                    type="bpm",
                    family="BPM",
                    facility=facility,
                    sector=_sector(sector_re, bpm),
                    position=pos,
                    channels=[
                        Channel(f"{bpm}:{f}", f, units="mm", exists_on="similar") for f in bpm_fields
                    ]
                    + [
                        Channel(f"{bpm}:{f}", f, units="mm" if f[-1] in "XY" else None, exists_on="twin")
                        for f in bpm_tbt_fields
                    ],
                    source=f"dt4acc:{Path(lattice_file).name}",
                )
            )
    cat.link_supplies()
    return cat


def _type_of(t: str, name: str) -> str:
    if t == "Steerer":
        if name.startswith("H"):
            return "horizontal_steerer"
        if name.startswith("V"):
            return "vertical_steerer"
        return "steerer"
    return _TYPES.get(t, "other")


def _family(name: str) -> str:
    """BESSY II: the member and its index, e.g. Q3M1D1R -> Q3, HS4M2D1R -> HS4, CQS3M1T1R -> CQS3."""
    m = re.match(r"([A-Z]+\d*)", name)
    return m.group(1) if m else name


def _sector(rx: "re.Pattern[str]", name: str) -> Optional[str]:
    m = rx.search(name)
    return m.group(1) if m else None


def _bpms(lattice_file: Path, prefix: str) -> Iterable[tuple]:
    """BPM names and positions from a pyAT JSON lattice, in lattice order."""
    with open(lattice_file) as fp:
        lat = json.load(fp)
    s = 0.0
    seen = set()
    for el in lat.get("elements", []):
        name = el.get("FamName", "")
        if name.startswith(prefix) and name not in seen:
            seen.add(name)
            yield name, s
        s += float(el.get("Length", 0.0) or 0.0)
