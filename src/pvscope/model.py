"""The browser's catalog: devices and their channels, the same for every facility.

A source (an MML accelerator object, a dt4acc device database, later ChannelFinder or a
facility catalog) fills it; the trees and panels only read it.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Callable, Dict, Iterable, List, Optional, Tuple

#: device types the browser knows; a source maps its own names onto these
DEVICE_TYPES = (
    "dipole",
    "quadrupole",
    "sextupole",
    "octupole",
    "skew_quadrupole",
    "horizontal_steerer",
    "vertical_steerer",
    "steerer",
    "bpm",
    "rf",
    "beam_current",
    "tune",
    "insertion_device",
    "vacuum",
    "virtual",
    "twin",
    "other",
)


@dataclass
class Channel:
    """One PV of a device, named as on the machine (without the twin's prefix)."""

    pv: str
    #: what it is for the device: setpoint, monitor, x, y, or the AO field it came from
    role: str
    units: Optional[str] = None
    range: Optional[Tuple[float, float]] = None
    #: the source says one writes to it (a setpoint); the live CA access rights decide
    settable: bool = False
    #: where the PV exists: "both" (the machine, and the twin under its prefix),
    #: "similar" (the twin has its own version of a machine PV), "twin" (twin only)
    exists_on: str = "both"
    #: how the twin serves it: "ca" (Channel Access), "pva" (PV Access only, e.g. a
    #: structure), "ca+pva" (a record of a soft IOC with QSRV: both)
    protocol: str = "ca"
    #: the supply this channel belongs to, when shown on a magnet it drives
    via: Optional[str] = None


@dataclass
class Device:
    name: str
    type: str
    family: str
    facility: str
    sector: Optional[str] = None
    #: MML's device index (sector, child)
    index: Optional[Tuple[int, int]] = None
    position: Optional[float] = None
    channels: List[Channel] = field(default_factory=list)
    #: where it came from: "mml-ao:<file>", "dt4acc:<file>", ...
    source: str = ""
    #: free text the source knows: MemberOf, the supply, the host magnet, ...
    info: Dict[str, str] = field(default_factory=dict)
    #: the power supply that drives it (a magnet), by name
    supply: Optional[str] = None

    def channel(self, role: str) -> Optional[Channel]:
        return next((c for c in self.channels if c.role == role), None)


@dataclass
class Catalog:
    facility: str
    devices: List[Device] = field(default_factory=list)
    #: power supplies, by name; built from the magnets by link_supplies()
    supplies: Dict[str, Device] = field(default_factory=dict)
    #: supply name -> the magnets it drives
    driven: Dict[str, List[Device]] = field(default_factory=dict)

    def link_supplies(self) -> None:
        """Make a device of each supply the magnets name: its channels are the magnets'
        channels marked ``via`` that supply; it drives every magnet that names it."""
        self.supplies.clear()
        self.driven.clear()
        for d in self.devices:
            if not d.supply:
                continue
            self.driven.setdefault(d.supply, []).append(d)
            if d.supply in self.supplies:
                continue
            chans = [replace(c, via=None) for c in d.channels if c.via == d.supply]
            self.supplies[d.supply] = Device(
                name=d.supply,
                type="power_supply",
                family=d.type,
                facility=d.facility,
                sector=d.sector,
                channels=chans,
                source=d.source,
            )
        for name, mags in self.driven.items():
            sup = self.supplies[name]
            sectors = {m.sector for m in mags}
            sup.sector = sectors.pop() if len(sectors) == 1 else None
            sup.info["drives"] = f"{len(mags)} magnet{'s' if len(mags) != 1 else ''}"

    def find(self, name: str) -> Optional[Device]:
        """A device or a supply by its name."""
        return self.supplies.get(name) or next((d for d in self.devices if d.name == name), None)

    def supplies_by_type(self, devices: Optional[List[Device]] = None) -> Dict[str, List[Device]]:
        """Magnet type -> its supplies; only supplies driving one of ``devices`` if given."""
        names = None if devices is None else {d.supply for d in devices if d.supply}
        tree: Dict[str, List[Device]] = defaultdict(list)
        for s in sorted(self.supplies.values(), key=lambda s: _natural_key(s.name)):
            if names is None or s.name in names:
                tree[s.family].append(s)
        order = {t: i for i, t in enumerate(DEVICE_TYPES)}
        return {t: tree[t] for t in sorted(tree, key=lambda t: (order.get(t, 99), t))}

    def by_type(self) -> Dict[str, Dict[str, List[Device]]]:
        """type -> family -> devices, in the order of DEVICE_TYPES."""
        tree: Dict[str, Dict[str, List[Device]]] = defaultdict(lambda: defaultdict(list))
        for d in self.devices:
            tree[d.type][d.family].append(d)
        order = {t: i for i, t in enumerate(DEVICE_TYPES)}
        return {t: dict(tree[t]) for t in sorted(tree, key=lambda t: (order.get(t, 99), t))}

    def by_sector(self) -> Dict[str, Dict[str, List[Device]]]:
        """sector -> type -> devices; devices without a sector under "(none)"."""
        tree: Dict[str, Dict[str, List[Device]]] = defaultdict(lambda: defaultdict(list))
        for d in self.devices:
            tree[d.sector or "(none)"][d.type].append(d)
        return {s: dict(tree[s]) for s in sorted(tree, key=_natural_key)}

    def pvs(self) -> Iterable[str]:
        for d in self.devices:
            for c in d.channels:
                yield c.pv

    def search(self, text: str) -> List[Device]:
        """Devices whose name, family, supply or one of whose PVs matches (see matcher)."""
        hit = matcher(text)
        return [
            d
            for d in self.devices
            if hit(d.name) or hit(d.family) or (d.supply and hit(d.supply)) or any(hit(c.pv) for c in d.channels)
        ]


def matcher(text: str) -> Callable[[str], bool]:
    """A test for names, case ignored: with ``*`` or ``?`` the whole name must fit the
    pattern (``Q1*K1*``), else it must contain the text."""
    t = text.lower()
    if "*" in t or "?" in t:
        # only * and ? are special: PV names may hold [ ]
        rx = re.compile("".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in t))
        return lambda name: rx.fullmatch(name.lower()) is not None
    return lambda name: t in name.lower()


def _natural_key(s: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", s)]
