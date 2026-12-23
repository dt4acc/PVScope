"""The catalog of a running twin: built from what it serves.

The served PV names are the truth. A facility catalog (MML's AO, dt4acc's device
database), if there is one, is only knowledge to arrange them: which served PVs belong to
which device, its type, family, sector, its supply. A served PV the knowledge does not
place goes under the device its name starts with, else into a device named by the
first part of its name, of type ``other``. Nothing the knowledge has but the twin does
not serve appears.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Dict, List, Optional, Set

from .model import Catalog, Channel, Device


def catalog_from_served(served: Set[str], facility: str, knowledge: Optional[Catalog] = None) -> Catalog:
    cat = Catalog(facility=facility)
    used: Set[str] = set()
    if knowledge is not None:
        for d in knowledge.devices:
            chans = [replace(c) for c in d.channels if c.pv in served]
            if chans:
                cat.devices.append(replace(d, channels=chans, info=dict(d.info)))
                used.update(c.pv for c in chans)

    by_name: Dict[str, Device] = {d.name: d for d in cat.devices}
    groups: Dict[str, List[str]] = {}
    for name in sorted(served - used):
        parts = name.split(":")
        owner = next(
            (by_name[":".join(parts[:i])] for i in range(len(parts) - 1, 0, -1) if ":".join(parts[:i]) in by_name),
            None,
        )
        if owner is not None:
            owner.channels.append(Channel(name, name[len(owner.name) + 1 :], exists_on="unknown", protocol="ca+pva"))
            continue
        groups.setdefault(device_key(name), []).append(name)

    for head, names in groups.items():
        dtype, family = classify_twin_name(head)
        cat.devices.append(
            Device(
                name=head,
                type=dtype,
                family=family,
                facility=facility,
                channels=[Channel(n, n[len(head) + 1 :] or n, exists_on="unknown", protocol="ca+pva") for n in names],
                source="served by the twin",
            )
        )
    cat.link_supplies()
    return cat


#: what every dt4acc twin serves under the same names, beside the facility's devices
#: (see e.g. dt4acc's custom_facility/bessyii/pv_list.md): name -> (type, family)
DT4ACC_TWIN_NAMES = {
    "TUNEZR": ("tune", "tune"),
    "ORBITCC": ("bpm", "BPM system"),
    "ORBITCCP": ("bpm", "BPM system"),
    "beam": ("twin", "beam & lattice"),
    "survey": ("twin", "beam & lattice"),
    "lattice_info": ("twin", "beam & lattice"),
    "TBT": ("twin", "simulation"),
    "noise": ("twin", "simulation"),
    "simulator_ring": ("twin", "simulation"),
}

#: patterns for names that vary per facility: (regex, type, family)
DT4ACC_TWIN_PATTERNS = (
    (r"RF-\d+$", "rf", "cavity"),  # KIT's cavities in the twin
    (r"CAV\w*$", "rf", "cavity"),
)


def classify_twin_name(device: str):
    """(type, family) of a device the catalog does not know, from dt4acc's names; else
    ("other", the letters it starts with)."""
    if device in DT4ACC_TWIN_NAMES:
        return DT4ACC_TWIN_NAMES[device]
    for rx, dtype, family in DT4ACC_TWIN_PATTERNS:
        if re.match(rx, device):
            return dtype, family
    return "other", _family_of(device)


def device_key(name: str) -> str:
    """The device a bare PV name belongs to: its first part, or its first two when the
    first is a short area code (KIT's ``A:SR-S1:...``)."""
    parts = name.split(":")
    if len(parts) > 2 and len(parts[0]) <= 2:
        return ":".join(parts[:2])
    return parts[0]


def _family_of(device: str) -> str:
    """Letters a device name starts with: HCM-S1-01 -> HCM, beam -> beam, TUNEZR -> TUNEZR."""
    m = re.match(r"[A-Za-z_]+", device.split(":")[-1])
    return m.group(0) if m else device
