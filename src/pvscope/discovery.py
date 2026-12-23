"""Find what is running, as Jive finds it in the Tango database.

EPICS has no registry, but PV Access servers answer a discovery search and list their
channels on request (``pvlist``). A dt4acc EPICS twin is a soft IOC with QSRV plus a p4p
server: both are PVA servers, so a running twin can be found and its PVs listed. The
twin's prefix is the first part of its PV names; stripped of it, the names are matched
against the facility catalogs to tell which facility the twin is.

Channel Access servers (most machine IOCs) cannot be listed; the machine stays catalog
based.

The search and the listing use the ``pvlist`` tool of EPICS base (pvAccessCPP): found
on PATH, as ``$PVSCOPE_PVLIST``, or under ``$EPICS_BASE/bin/<arch>``.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

_SERVER = re.compile(r"GUID\s+(0x[0-9A-Fa-f]+).*?tcp@\[\s*([^\]\s]+)\s*\]")


@dataclass
class Server:
    guid: str
    address: str
    channels: List[str] = field(default_factory=list)
    error: str = ""

    @property
    def host(self) -> str:
        return self.address.rsplit(":", 1)[0]


@dataclass
class RunningTwin:
    prefix: str
    servers: List[Server]
    #: the PV names without the prefix
    names: Set[str]
    facility: Optional[str] = None
    #: names the facility's catalog has, of those the twin serves
    matched: int = 0
    #: names served by more than one server: two twins with the same prefix?
    duplicates: Set[str] = field(default_factory=set)

    @property
    def hosts(self) -> List[str]:
        return sorted({s.host for s in self.servers})


def find_pvlist() -> Optional[str]:
    candidates = [os.environ.get("PVSCOPE_PVLIST"), shutil.which("pvlist")]
    base = os.environ.get("EPICS_BASE")
    arch = os.environ.get("EPICS_HOST_ARCH", "linux-x86_64")
    if base:
        candidates.append(str(Path(base) / "bin" / arch / "pvlist"))
    candidates.append(str(Path.home() / "cpp" / "epics-base" / "bin" / arch / "pvlist"))
    return next((c for c in candidates if c and Path(c).is_file() and os.access(c, os.X_OK)), None)


def discover_servers(wait: float = 2.0, pvlist: Optional[str] = None) -> List[Server]:
    """The PVA servers that answer a discovery search within ``wait`` seconds."""
    tool = pvlist or find_pvlist()
    if tool is None:
        raise FileNotFoundError("pvlist (EPICS base, pvAccessCPP) not found: set PVSCOPE_PVLIST or EPICS_BASE")
    out = _run([tool, "-w", str(wait)], timeout=wait + 5)
    seen: Dict[str, Server] = {}
    for m in _SERVER.finditer(out):
        seen.setdefault(m.group(1), Server(guid=m.group(1), address=m.group(2)))
    return list(seen.values())


def list_channels(server: Server, wait: float = 2.0, pvlist: Optional[str] = None) -> Server:
    tool = pvlist or find_pvlist()
    try:
        out = _run([tool, "-w", str(wait), server.address], timeout=wait + 10)
        server.channels = [ln.strip() for ln in out.splitlines() if ln.strip() and not ln.startswith(("Error", "GUID"))]
    except Exception as e:  # a server that went away, a timeout
        server.error = str(e) or type(e).__name__
    return server


def discover(wait: float = 2.0) -> List[Server]:
    """All PVA servers with their channel lists (listed in parallel)."""
    tool = find_pvlist()
    servers = discover_servers(wait, tool)
    with ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(lambda s: list_channels(s, wait, tool), servers))


def group_twins(servers: Iterable[Server], catalogs: Dict[str, Set[str]]) -> List[RunningTwin]:
    """Group the servers' channels by prefix and recognise each group's facility.

    ``catalogs``: facility -> the machine names its catalog knows. A prefix is a twin of
    the facility whose catalog shares the most names with it (at least 10)."""
    by_prefix: Dict[str, Dict[str, List[str]]] = defaultdict(lambda: defaultdict(list))
    for s in servers:
        for ch in s.channels:
            prefix, sep, rest = ch.partition(":")
            if sep:
                by_prefix[prefix][s.guid].append(rest)
    guid_to_server = {s.guid: s for s in servers}

    twins = []
    for prefix, per_server in by_prefix.items():
        names: Set[str] = set()
        count: Dict[str, int] = defaultdict(int)
        for rest_list in per_server.values():
            for n in rest_list:
                count[n] += 1
            names.update(rest_list)
        t = RunningTwin(
            prefix=prefix,
            servers=[guid_to_server[g] for g in per_server],
            names=names,
            duplicates={n for n, k in count.items() if k > 1},
        )
        best = max(((len(names & cat), fac) for fac, cat in catalogs.items()), default=(0, None))
        if best[0] >= 10:
            t.matched, t.facility = best
        twins.append(t)
    twins.sort(key=lambda t: (t.facility is None, -len(t.names)))
    return twins


def _run(cmd: List[str], timeout: float) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr
