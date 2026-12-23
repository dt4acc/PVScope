"""Catalog from MATLAB Middle Layer's accelerator object (AO).

Every MML facility has one (BESSY II's MML fork aside), so this is the source that works
for all of them: the families, their devices (MML's DeviceList, ``[sector, child]``), and
for each device the channel names of ``Setpoint``, ``Monitor`` and any other sub-field
that carries ``ChannelNames``.

Reads the AO as JSON (as exported for dt4acc, e.g. ``ao_mls.json``) or straight from a
MATLAB ``.mat`` file (``save`` of ``getao``, or MML's ``*savemml*.mat``).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..model import Catalog, Channel, Device

#: MemberOf entry (or family name) -> device type; the first match in this order wins
_TYPE_RULES: Sequence[Tuple[str, str]] = (
    ("HCM", "horizontal_steerer"),
    ("VCM", "vertical_steerer"),
    ("SKEWQUAD", "skew_quadrupole"),
    ("SKEWQUADRUPOLE", "skew_quadrupole"),
    ("CQS", "skew_quadrupole"),
    ("COR", "steerer"),
    ("QUAD", "quadrupole"),
    ("SEXT", "sextupole"),
    ("OCTU", "octupole"),
    ("BEND", "dipole"),
    ("BPM", "bpm"),
    ("RF", "rf"),
    ("DCCT", "beam_current"),
    ("BEAM CURRENT", "beam_current"),
    ("TUNE", "tune"),
    ("ID", "insertion_device"),
    ("INSERTION DEVICE", "insertion_device"),
    ("EPU", "insertion_device"),
    ("PRESSURE", "vacuum"),
    ("IONPUMP", "vacuum"),
    ("IONGAUGE", "vacuum"),
)

#: sub-fields that are written to (the live CA access rights decide in the end)
_SETTABLE_FIELDS = ("Setpoint",)


def load_ao_file(path: Path) -> Dict[str, Any]:
    """The AO as a dict family -> family structure, from a .json or a .mat file."""
    path = Path(path).expanduser()
    if path.suffix.lower() == ".mat":
        return _load_mat(path)
    with open(path) as fp:
        data = json.load(fp)
    return _find_ao(data) or data


def catalog_from_ao(ao: Dict[str, Any], facility: str, source: str = "") -> Catalog:
    cat = Catalog(facility=facility)
    bpm_planes: Dict[Tuple[int, int], Device] = {}

    for fam_name, fam in ao.items():
        if not isinstance(fam, dict):
            continue
        devlist = _device_list(fam.get("DeviceList"))
        fields = _channel_fields(fam, len(devlist))
        if not devlist or not fields:
            continue  # a family without channels (GeV, BPM lists for orbit checks, ...)

        dtype = _device_type(fam_name, fam.get("MemberOf"))
        common = _str_list(fam.get("CommonNames"), len(devlist))
        sectors = _str_list(fam.get("Sectors"), len(devlist))
        positions = _num_list(fam.get("Position"), len(devlist))
        status = _num_list(fam.get("Status"), len(devlist))
        ranges = _ranges(fam.get("Setpoint"), len(devlist))
        units = {
            f: _units(fam.get(f)) for f in fields
        }

        # BPMx / BPMy: one BPM device with an x and a y channel
        plane = _bpm_plane(fam_name) if dtype == "bpm" else None

        names = _device_names(fam_name, devlist, common, fields)
        for i, idx in enumerate(devlist):
            chans: List[Channel] = []
            for f, pvs in fields.items():
                pv = pvs[i]
                if not pv:
                    continue
                role = (plane if f == "Monitor" else f"{f} {plane}") if plane else f
                chans.append(
                    Channel(
                        pv=pv,
                        role=role,
                        units=units.get(f),
                        range=ranges[i] if f == "Setpoint" else None,
                        settable=f in _SETTABLE_FIELDS,
                    )
                )
            if not chans:
                continue
            sector = sectors[i] or (f"Sector {idx[0]}" if idx[0] is not None else None)
            info = {"MemberOf": ", ".join(_str_list(fam.get("MemberOf"), None))}
            if status[i] is not None and status[i] == 0:
                info["Status"] = "0 (not in use in MML)"

            supply = _supply_name(chans) if dtype in _MAGNET_TYPES else None
            if supply:
                for c in chans:
                    if c.role in ("Setpoint", "Monitor"):
                        c.via = supply

            if plane:
                existing = bpm_planes.get(idx)
                if existing is not None:
                    existing.channels.extend(chans)
                    existing.family = "BPM"
                    continue
            dev = Device(
                name=names[i],
                type=dtype,
                family="BPM" if plane else fam_name,
                facility=facility,
                sector=sector,
                index=idx,
                position=positions[i],
                channels=chans,
                source=source,
                info=info,
                supply=supply,
            )
            if plane:
                bpm_planes[idx] = dev
            cat.devices.append(dev)
    cat.link_supplies()
    return cat


_MAGNET_TYPES = {
    "dipole", "quadrupole", "sextupole", "octupole", "skew_quadrupole",
    "horizontal_steerer", "vertical_steerer", "steerer",
}


def _supply_name(chans: List[Channel]) -> Optional[str]:
    """The supply behind a magnet's Setpoint / Monitor channels: what their names share,
    cut at a ':' and without a trailing quantity (KIT's ``A:SR:PS:MQ1-01:Current``);
    for names without ':' (ALS' fixed-width names) the setpoint channel itself."""
    pvs = [c.pv for c in chans if c.role in ("Setpoint", "Monitor")]
    if not pvs:
        return None
    stem = _stem(pvs)
    if stem:
        head, sep, last = stem.rpartition(":")
        if sep and not any(ch.isdigit() for ch in last):
            stem = head
        return stem
    sp = next((c.pv for c in chans if c.role == "Setpoint"), None)
    return sp or pvs[0]


# --- AO structure helpers ------------------------------------------------------------


def _device_type(fam_name: str, member_of: Any) -> str:
    members = [m.upper() for m in _str_list(member_of, None)]
    upper = fam_name.upper()
    for key, dtype in _TYPE_RULES:
        if key in members:
            return dtype
    for key, dtype in _TYPE_RULES:
        if upper.startswith(key):
            return dtype
    return "other"


def _bpm_plane(fam_name: str) -> Optional[str]:
    m = re.fullmatch(r"BPM([xy])", fam_name, flags=re.I)
    return m.group(1).lower() if m else None


def _channel_fields(fam: Dict[str, Any], n: int) -> Dict[str, List[str]]:
    """Sub-field name -> one channel name per device, for every sub-field with channels."""
    out: Dict[str, List[str]] = {}
    for key, sub in fam.items():
        if isinstance(sub, dict) and "ChannelNames" in sub:
            names = _str_list(sub["ChannelNames"], n)
            if any(names):
                out[key] = names
    # Setpoint and Monitor first, the rest as they come
    order = {"Setpoint": 0, "Monitor": 1}
    return dict(sorted(out.items(), key=lambda kv: order.get(kv[0], 2)))


def _device_names(
    fam_name: str, devlist: List[Tuple[int, int]], common: List[str], fields: Dict[str, List[str]]
) -> List[str]:
    """CommonNames if MML has them, else the PV stem shared by a device's channels, else
    family(sector,child). Whatever is chosen must be unique within the family."""
    if all(common) and len(set(common)) == len(common):
        return common
    stems = []
    for i in range(len(devlist)):
        pvs = [pvs[i] for pvs in fields.values() if pvs[i]]
        stems.append(_stem(pvs))
    if all(stems) and len(set(stems)) == len(stems):
        return stems
    return [f"{fam_name}({s},{c})" for s, c in devlist]


def _stem(pvs: List[str]) -> str:
    """What the channel names of one device share, cut at a ':' (KIT, MLS, ...)."""
    if not pvs:
        return ""
    if len(pvs) == 1:
        head, sep, _ = pvs[0].rpartition(":")
        return head if sep else ""
    prefix = pvs[0]
    for p in pvs[1:]:
        while not p.startswith(prefix):
            prefix = prefix[:-1]
    return prefix.rsplit(":", 1)[0] if ":" in prefix else ""


def _device_list(dl: Any) -> List[Tuple[int, int]]:
    if dl is None:
        return []
    if isinstance(dl, (list, tuple)) and len(dl) == 2 and all(isinstance(v, (int, float)) for v in dl):
        dl = [dl]  # one device, squeezed by MATLAB / scipy
    out = []
    for row in dl or []:
        if isinstance(row, (list, tuple)) and len(row) >= 2:
            out.append((int(row[0]), int(row[1])))
    return out


def _str_list(v: Any, n: Optional[int]) -> List[str]:
    if v is None:
        items: List[str] = []
    elif isinstance(v, str):
        items = [v]
    elif isinstance(v, (list, tuple)):
        items = ["".join(x) if isinstance(x, list) and all(isinstance(c, str) for c in x) else str(x) for x in v]
    else:
        items = [str(v)]
    items = [s.strip() for s in items]
    if n is None:
        return items
    return (items + [""] * n)[:n]


def _num_list(v: Any, n: int) -> List[Optional[float]]:
    if isinstance(v, (int, float)):
        v = [v]
    if not isinstance(v, (list, tuple)) or len(v) != n:
        return [None] * n
    return [float(x) if isinstance(x, (int, float)) else None for x in v]


def _ranges(sp: Any, n: int) -> List[Optional[Tuple[float, float]]]:
    r = sp.get("Range") if isinstance(sp, dict) else None
    if isinstance(r, (list, tuple)) and len(r) == 2 and all(isinstance(x, (int, float)) for x in r):
        r = [r]
    if not isinstance(r, (list, tuple)) or len(r) != n:
        return [None] * n
    return [(float(x[0]), float(x[1])) if isinstance(x, (list, tuple)) and len(x) == 2 else None for x in r]


def _units(sub: Any) -> Optional[str]:
    if not isinstance(sub, dict):
        return None
    u = sub.get("HWUnits")
    return u.strip() if isinstance(u, str) and u.strip() else None


def _find_ao(d: Any) -> Optional[Dict[str, Any]]:
    if isinstance(d, dict):
        for key in ("AO", "ao"):
            if isinstance(d.get(key), dict):
                return d[key]
        for v in d.values():
            r = _find_ao(v)
            if r is not None:
                return r
    return None


def _load_mat(path: Path) -> Dict[str, Any]:
    import numpy as np
    from scipy.io import loadmat
    from scipy.io.matlab import mat_struct

    def conv(o: Any) -> Any:
        if isinstance(o, mat_struct):
            return {k: conv(getattr(o, k)) for k in o._fieldnames}
        if isinstance(o, np.ndarray):
            if o.dtype == object:
                return [conv(x) for x in o.tolist()] if o.ndim else conv(o.item())
            return o.tolist()
        if isinstance(o, np.generic):
            return o.item()
        return o

    # simplify_cells trips over some MML structs (0-d arrays): convert by hand
    raw = loadmat(str(path), squeeze_me=True, struct_as_record=False, chars_as_strings=True)
    data = {k: conv(v) for k, v in raw.items() if not k.startswith("__")}
    ao = _find_ao(data)
    if ao is None:
        raise ValueError(f"{path}: no AO structure found")
    return ao
