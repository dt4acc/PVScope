"""Virtual devices from a dt4acc twin's PV list (``custom_facility/<twin>/pv_list.md``).

The PV list documents every PV the twin serves, in tables under ``##`` / ``###``
headings, with the columns *PV | description | write | protocol | machine*. Rows with a
template name (``<supply>:set``) are covered by the device sources; the rows with
concrete names (tune, orbit, optics, RF, pinholes, ...) become devices of type
``virtual``, one per ``###`` heading.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from ..model import Channel, Device

_EXISTS = {"yes": "both", "similar": "similar", "no": "twin"}
_ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|(.*)\|\s*$")


def devices_from_pv_list(path: Path, facility: str, section: str = "Virtual devices") -> List[Device]:
    """Devices of the ``##`` section ``section`` (all sections if empty)."""
    path = Path(path).expanduser()
    devices: List[Device] = []
    h2: Optional[str] = None
    current: Optional[Device] = None
    for line in path.read_text().splitlines():
        if line.startswith("## "):
            h2, current = line[3:].strip(), None
            continue
        if section and h2 != section:
            continue
        if line.startswith("### "):
            h3 = line[4:].strip()
            # outside "Virtual devices" the heading alone is too vague ("Settings and results")
            name = h3 if not section or section == "Virtual devices" else f"{(h2 or '').split(' (')[0]}: {h3}"
            current = Device(
                name=name,
                type="virtual",
                family=h2 or "",
                facility=facility,
                source=f"dt4acc:{path.name}",
            )
            devices.append(current)
            continue
        m = _ROW.match(line)
        if not m or current is None or "<" in m.group(1):
            continue
        pv = m.group(1).strip()
        cols = [c.strip() for c in m.group(2).split("|")]
        desc, write, proto, machine = (cols + [""] * 4)[:4]
        current.channels.append(
            Channel(
                pv=pv,
                role=desc,
                settable=write == "acts",
                exists_on=_EXISTS.get(machine, "twin"),
                protocol="pva" if proto.upper() == "PVA" else "ca+pva",
            )
        )
    return [d for d in devices if d.channels]
