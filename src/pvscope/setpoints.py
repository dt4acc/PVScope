"""Setpoints of a twin, saved, compared and changed together: the logic, without Qt.

What is saved: the settable PVs the machine has too (supplies, RF, ...), by their machine
name, so a file fits any twin of the facility. Not the twin's own magnet PVs: measured on
the MLS twin, ``<magnet>:Cm:setCur`` keeps its old value when the supply changes the
magnet, and ``im:I`` reads 0 for a magnet at full strength. Writing those back would
overwrite the magnets with values they do not have.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .model import Channel, Device

FORMAT = 1


@dataclass
class Write:
    """One value to write to the twin."""

    #: the full name, prefix included
    pv: str
    value: Any
    old: Any = None
    note: str = ""
    backend: Any = None


def is_state(ch: Channel) -> bool:
    """Whether a channel's value is a setpoint worth saving (see above)."""
    return ch.settable and ch.exists_on != "twin"


def settable(devices: Iterable[Device], role: Optional[str] = None) -> List[Channel]:
    """The devices' settable channels, each PV once (magnets share supplies)."""
    out: Dict[str, Channel] = {}
    for d in devices:
        for c in d.channels:
            if c.settable and (role is None or c.role == role):
                out.setdefault(c.pv, c)
    return list(out.values())


def new_value(old: Optional[float], mode: str, x: float) -> Optional[float]:
    """The value a common change gives: "set", "add" or "scale"; None if it needs an old
    value and there is none."""
    if mode == "set":
        return x
    if old is None:
        return None
    return old + x if mode == "add" else old * x


@dataclass
class Snapshot:
    facility: str
    what: str
    #: machine name -> value
    values: Dict[str, float] = field(default_factory=dict)
    prefix: str = ""
    saved_at: str = ""

    def save(self, path) -> None:
        data = {
            "pvscope_setpoints": FORMAT,
            "facility": self.facility,
            "what": self.what,
            "twin_prefix": self.prefix,
            "saved_at": self.saved_at or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "values": dict(sorted(self.values.items())),
        }
        Path(path).write_text(json.dumps(data, indent=1, allow_nan=False) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path) -> "Snapshot":
        """Read a file; ValueError if it is not a complete setpoint file."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except ValueError as e:
            raise ValueError(f"not a setpoint file: {e}") from None
        if not isinstance(data, dict) or data.get("pvscope_setpoints") != FORMAT:
            raise ValueError("not a PVScope setpoint file (or of another version)")
        values = data.get("values")
        if not isinstance(values, dict):
            raise ValueError("the file has no values")
        for pv, v in values.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError(f"{pv}: {v!r} is not a number")
        return cls(
            str(data.get("facility", "")), str(data.get("what", "")), {k: float(v) for k, v in values.items()},
            str(data.get("twin_prefix", "")), str(data.get("saved_at", "")),
        )


def differs(saved: float, now: Optional[float]) -> bool:
    """Whether a value is no longer the saved one (rounding of a float32 record aside)."""
    return now is not None and not math.isclose(saved, now, rel_tol=1e-6, abs_tol=1e-12)


def split(now: Dict[str, Optional[float]]) -> Tuple[Dict[str, float], List[str]]:
    """The PVs with a number to save, and those without."""
    good = {pv: v for pv, v in now.items() if isinstance(v, float) and math.isfinite(v)}
    return good, sorted(set(now) - set(good))
