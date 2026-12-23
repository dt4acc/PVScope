"""Live Channel Access: monitors, record fields, channel info and writes, for the Qt GUI.

aioca runs on an asyncio loop in a thread of its own; results come back as Qt signals
(queued into the GUI thread). Everything is keyed by the full PV name, prefix included.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Dict, Iterable, List

import aioca
from PyQt5.QtCore import QObject, pyqtSignal

#: record fields shown for a channel (those a record type lacks come back empty)
RECORD_FIELDS = (
    "DESC", "RTYP", "EGU", "PREC", "SCAN", "DTYP",
    "HOPR", "LOPR", "DRVH", "DRVL",
    "HIHI", "HIGH", "LOW", "LOLO",
    "INP", "OUT", "DOL", "FLNK", "ASG",
)

_DBR_NAMES = {0: "STRING", 1: "SHORT", 2: "FLOAT", 3: "ENUM", 4: "CHAR", 5: "LONG", 6: "DOUBLE"}

SEVERITY = {0: "NO_ALARM", 1: "MINOR", 2: "MAJOR", 3: "INVALID"}


class LiveCA(QObject):
    #: pv, {"connected", "value", "severity", "timestamp"}
    update = pyqtSignal(str, dict)
    #: pv, {"host", "read", "write", "datatype", "count", "units", "limits", "precision"} or {"error"}
    info = pyqtSignal(str, dict)
    #: pv, {field: value as text}
    fields = pyqtSignal(str, dict)
    #: pv, ok, message
    put_done = pyqtSignal(str, bool, str)

    def __init__(self, timeout: float = 2.0, parent=None):
        super().__init__(parent)
        self.timeout = timeout
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="aioca", daemon=True)
        self._thread.start()
        self._subs: Dict[str, aioca.Subscription] = {}
        #: PVs a plot window watches: kept when the device changes
        self._pinned: Dict[str, int] = {}
        #: PVs the current device shows
        self._wanted: set = set()

    # --- monitors ------------------------------------------------------------------

    def subscribe(self, pvs: Iterable[str]) -> None:
        pvs = list(pvs)
        self._wanted.update(pvs)
        self._loop.call_soon_threadsafe(self._subscribe, pvs)

    def unsubscribe_all(self) -> None:
        """Drop the current device's monitors; pinned PVs (plot windows) stay."""
        self._wanted = set()
        self._loop.call_soon_threadsafe(self._close_unpinned)

    def pin(self, pv: str) -> None:
        self._pinned[pv] = self._pinned.get(pv, 0) + 1
        self._loop.call_soon_threadsafe(self._subscribe, [pv])

    def unpin(self, pv: str) -> None:
        n = self._pinned.get(pv, 0) - 1
        if n > 0:
            self._pinned[pv] = n
            return
        self._pinned.pop(pv, None)
        if pv not in self._wanted:
            self._loop.call_soon_threadsafe(self._close, pv)

    def _close_unpinned(self) -> None:
        for pv in [p for p in self._subs if p not in self._pinned and p not in self._wanted]:
            self._close(pv)

    def _close(self, pv: str) -> None:
        s = self._subs.pop(pv, None)
        if s is not None:
            s.close()

    def _subscribe(self, pvs: List[str]) -> None:
        for pv in pvs:
            if pv in self._subs:
                continue
            self._subs[pv] = aioca.camonitor(
                pv,
                lambda v, pv=pv: self._on_value(pv, v),
                format=aioca.FORMAT_TIME,
                notify_disconnect=True,
                all_updates=False,
            )

    def _on_value(self, pv: str, v) -> None:
        if not getattr(v, "ok", True):
            self.update.emit(pv, {"connected": False})
            return
        self.update.emit(
            pv,
            {
                "connected": True,
                "value": _text(v),
                "severity": SEVERITY.get(getattr(v, "severity", 0), str(getattr(v, "severity", ""))),
                "timestamp": getattr(v, "timestamp", None),
                "raw": _raw(v),
            },
        )

    # --- one-shot reads ------------------------------------------------------------

    def request_info(self, pv: str) -> None:
        asyncio.run_coroutine_threadsafe(self._info(pv), self._loop)

    async def _info(self, pv: str) -> None:
        try:
            ci = await aioca.cainfo(pv, timeout=self.timeout)
            out = {
                "host": ci.host,
                "read": ci.read,
                "write": ci.write,
                "datatype": _DBR_NAMES.get(ci.datatype, str(ci.datatype)),
                "count": ci.count,
            }
            ctrl = await aioca.caget(pv, format=aioca.FORMAT_CTRL, timeout=self.timeout, throw=False)
            if getattr(ctrl, "ok", False):
                for key, attr in (("units", "units"), ("precision", "precision")):
                    if hasattr(ctrl, attr):
                        out[key] = getattr(ctrl, attr)
                if hasattr(ctrl, "lower_ctrl_limit"):
                    out["control limits"] = f"{ctrl.lower_ctrl_limit} .. {ctrl.upper_ctrl_limit}"
                if hasattr(ctrl, "lower_disp_limit"):
                    out["display limits"] = f"{ctrl.lower_disp_limit} .. {ctrl.upper_disp_limit}"
                if hasattr(ctrl, "lower_alarm_limit"):
                    out["alarm limits"] = f"{ctrl.lower_alarm_limit} .. {ctrl.upper_alarm_limit}"
                if hasattr(ctrl, "enums"):
                    out["states"] = ", ".join(ctrl.enums)
        except Exception as e:  # not connected, no such PV, ...
            out = {"error": str(e) or type(e).__name__}
        self.info.emit(pv, out)

    def request_fields(self, pv: str) -> None:
        asyncio.run_coroutine_threadsafe(self._fields(pv), self._loop)

    async def _fields(self, pv: str) -> None:
        record = pv.split(".", 1)[0]
        names = [f"{record}.{f}" for f in RECORD_FIELDS]
        values = await aioca.caget(names, timeout=self.timeout, throw=False, datatype=aioca.DBR_STRING)
        self.fields.emit(
            pv, {f: (str(v) if getattr(v, "ok", True) else "") for f, v in zip(RECORD_FIELDS, values)}
        )

    # --- writes --------------------------------------------------------------------

    def put(self, pv: str, value) -> None:
        asyncio.run_coroutine_threadsafe(self._put(pv, value), self._loop)

    async def _put(self, pv: str, value) -> None:
        try:
            await aioca.caput(pv, value, wait=True, timeout=self.timeout)
            self.put_done.emit(pv, True, "done")
        except Exception as e:
            self.put_done.emit(pv, False, str(e) or type(e).__name__)


def _raw(v):
    """The value for plotting: a numpy array (waveform), a float (number), or None."""
    import numpy as np

    if isinstance(v, np.ndarray):
        return np.array(v)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return None


def _text(v) -> str:
    """A value as text: numbers short, waveforms as their length and first entries."""
    try:
        import numpy as np

        if isinstance(v, np.ndarray):
            head = ", ".join(f"{x:.4g}" if isinstance(x, (float, np.floating)) else str(x) for x in v[:4])
            return f"[{len(v)}] {head}{', …' if len(v) > 4 else ''}"
    except ImportError:
        pass
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)
