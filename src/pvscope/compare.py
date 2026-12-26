"""Many devices side by side, and the twin against the machine: the logic, without Qt."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional

from .model import Device

#: roles shown first in a family's table (case ignored): MML's, dt4acc's, the BPMs'
MAIN_ROLES = ("setpoint", "monitor", "readback", "x", "y", "signal:sa:x", "signal:sa:y")


@dataclass
class Group:
    """Devices shown together: a type, a family, a sector, the supplies of a type."""

    key: str
    title: str
    devices: List[Device] = field(default_factory=list)


def roles_of(devices: List[Device]) -> List[str]:
    """Every role the devices have, in the order they are met."""
    return list(dict.fromkeys(c.role for d in devices for c in d.channels))


def default_roles(devices: List[Device]) -> List[str]:
    """The main roles the devices have; if none, their first two."""
    roles = roles_of(devices)
    return [r for r in roles if r.lower() in MAIN_ROLES] or roles[:2]


def difference(twin, machine) -> Optional[float]:
    """twin - machine, for two finite numbers; None for anything else (arrays, text, no value)."""
    if not isinstance(twin, float) or not isinstance(machine, float):
        return None
    d = twin - machine
    return d if math.isfinite(d) else None


def beyond(diff: Optional[float], machine: Optional[float], rel: float, absolute: float) -> bool:
    """Whether a difference exceeds ``absolute + rel * |machine|`` (as numpy.isclose)."""
    return diff is not None and machine is not None and abs(diff) > absolute + rel * abs(machine)
