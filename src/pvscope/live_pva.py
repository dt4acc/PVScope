"""Live PV Access (p4p), with the same signals as live.LiveCA plus the full structure.

p4p calls back from its own worker threads; the signals queue the results into the GUI
thread. Normative types are unpacked here: NTScalar / NTScalarArray / NTEnum to a value
with alarm and time stamp, NTTable to its columns.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

from p4p.client.thread import Context, Disconnected
from PyQt5.QtCore import QObject, pyqtSignal

from .live import SEVERITY, _number, _raw, _text


class LivePVA(QObject):
    update = pyqtSignal(str, dict)
    info = pyqtSignal(str, dict)
    fields = pyqtSignal(str, dict)
    put_done = pyqtSignal(str, bool, str)
    #: token, {pv: number, or None if there is none}: the answer to request_values
    values = pyqtSignal(int, dict)
    #: pv, {"id": type id, "columns": {name: list} (NTTable) or "fields": {path: text}}
    structure = pyqtSignal(str, dict)

    def __init__(self, timeout: float = 2.0, parent=None):
        super().__init__(parent)
        self.timeout = timeout
        self._ctx = Context("pva", nt=False)
        self._subs: Dict[str, Any] = {}
        self._pinned: Dict[str, int] = {}
        self._wanted: set = set()

    # --- monitors ------------------------------------------------------------------

    def subscribe(self, pvs: Iterable[str]) -> None:
        for pv in pvs:
            self._wanted.add(pv)
            if pv not in self._subs:
                self._subs[pv] = self._ctx.monitor(pv, lambda v, pv=pv: self._on_value(pv, v), notify_disconnect=True)

    def unsubscribe_all(self) -> None:
        """Drop the current device's monitors; pinned PVs (plot windows) stay."""
        self._wanted = set()
        for pv in [p for p in self._subs if p not in self._pinned]:
            self._subs.pop(pv).close()

    def pin(self, pv: str) -> None:
        self._pinned[pv] = self._pinned.get(pv, 0) + 1
        if pv not in self._subs:
            self._subs[pv] = self._ctx.monitor(pv, lambda v, pv=pv: self._on_value(pv, v), notify_disconnect=True)

    def pinned(self, pv: str) -> bool:
        return pv in self._pinned

    def unpin(self, pv: str) -> None:
        n = self._pinned.get(pv, 0) - 1
        if n > 0:
            self._pinned[pv] = n
            return
        self._pinned.pop(pv, None)
        if pv not in self._wanted and pv in self._subs:
            self._subs.pop(pv).close()

    def _on_value(self, pv: str, v) -> None:
        if isinstance(v, Disconnected):
            self.update.emit(pv, {"connected": False})
            return
        if isinstance(v, Exception):
            return  # Cancelled on close, RemoteError: nothing to show
        self.update.emit(pv, {"connected": True, **summary(v)})

    # --- one-shot reads ------------------------------------------------------------

    def request_info(self, pv: str) -> None:
        import threading

        threading.Thread(target=self._info, args=(pv,), daemon=True).start()

    def _info(self, pv: str) -> None:
        try:
            v = self._ctx.get(pv, timeout=self.timeout)
        except Exception as e:
            self.info.emit(pv, {"error": str(e) or type(e).__name__})
            return
        out = {"protocol": "PV Access", "type": v.getID() or "(structure)", "fields": ", ".join(v.keys())}
        for path, key in (
            ("display.units", "units"),
            ("display.precision", "precision"),
            ("display.description", "description"),
        ):
            x = _get(v, path)
            if x not in (None, ""):
                out[key] = str(x)
        lo, hi = _get(v, "control.limitLow"), _get(v, "control.limitHigh")
        if lo is not None:
            out["control limits"] = f"{lo} .. {hi}"
        lo, hi = _get(v, "display.limitLow"), _get(v, "display.limitHigh")
        if lo is not None:
            out["display limits"] = f"{lo} .. {hi}"
        self.info.emit(pv, out)
        self.structure.emit(pv, full(v))

    def request_fields(self, pv: str) -> None:
        """Record fields over PVA: QSRV serves ``record.FIELD`` as channels of their own."""
        import threading

        threading.Thread(target=self._fields, args=(pv,), daemon=True).start()

    def _fields(self, pv: str) -> None:
        from .live import RECORD_FIELDS

        record = pv.split(".", 1)[0]
        names = [f"{record}.{f}" for f in RECORD_FIELDS]
        values = self._ctx.get(names, timeout=self.timeout, throw=False)
        out = {}
        for f, v in zip(RECORD_FIELDS, values):
            if isinstance(v, Exception):
                out[f] = ""
                continue
            x = _get(v, "value")
            if x is not None and hasattr(x, "keys"):  # an enum: its choice
                idx, choices = _get(v, "value.index"), _get(v, "value.choices") or []
                x = choices[idx] if idx is not None and 0 <= idx < len(choices) else idx
            out[f] = "" if x is None else (f"{x:.6g}" if isinstance(x, float) else str(x))
        self.fields.emit(pv, out)

    def request_values(self, token: int, pvs: Iterable[str]) -> None:
        """Read many PVs once, now (not from the monitors)."""
        import threading

        threading.Thread(target=self._values, args=(token, list(pvs)), daemon=True).start()

    def _values(self, token: int, pvs: list) -> None:
        out = dict.fromkeys(pvs)
        try:
            for pv, v in zip(pvs, self._ctx.get(pvs, timeout=self.timeout, throw=False)):
                out[pv] = None if isinstance(v, Exception) else _number(_get(v, "value"))
        finally:
            self.values.emit(token, out)

    # --- writes --------------------------------------------------------------------

    def put(self, pv: str, value) -> None:
        import threading

        def run():
            try:
                self._ctx.put(pv, value, timeout=self.timeout, wait=True)
                self.put_done.emit(pv, True, "done")
            except Exception as e:
                self.put_done.emit(pv, False, str(e) or type(e).__name__)

        threading.Thread(target=run, daemon=True).start()

    def close(self) -> None:
        self.unsubscribe_all()
        self._ctx.close()


# --- unpacking ---------------------------------------------------------------------


def _get(v, path: str) -> Optional[Any]:
    try:
        return v[path]
    except (KeyError, AttributeError, TypeError):
        return None


def summary(v) -> dict:
    """value text, severity and time stamp for the channel table."""
    tid = v.getID() or ""
    sev = _get(v, "alarm.severity")
    sec, ns = _get(v, "timeStamp.secondsPastEpoch"), _get(v, "timeStamp.nanoseconds")
    out = {
        "severity": SEVERITY.get(sev, str(sev)) if sev is not None else "",
        "timestamp": (sec + (ns or 0) * 1e-9) if sec else None,
    }
    if "NTTable" in tid:
        cols = list(v["value"].keys())
        n = len(v["value"][cols[0]]) if cols else 0
        out["value"] = f"table: {n} rows × {len(cols)} columns ({', '.join(cols)})"
        out["raw"] = {"table": {c: _array(v["value"][c]) for c in cols}}
    elif "NTNDArray" in tid:
        img = _ndarray(v)
        out["value"] = f"image {img.shape[1]} × {img.shape[0]}" if img is not None else "image"
        out["raw"] = img
    elif "NTEnum" in tid:
        idx, choices = _get(v, "value.index"), _get(v, "value.choices") or []
        out["value"] = choices[idx] if idx is not None and 0 <= idx < len(choices) else str(idx)
    elif "value" in v.keys():
        out["value"] = _text(v["value"])
        out["raw"] = _raw(v["value"])
    else:
        out["value"] = f"structure {tid} ({', '.join(v.keys())})"
    return out


def _array(x):
    import numpy as np

    try:
        return np.asarray(x)
    except Exception:
        return x


def _ndarray(v):
    """An NTNDArray as a 2-d (rows, columns) array, or None."""
    import numpy as np

    try:
        data = np.asarray(v["value"])
        dims = [d["size"] for d in v["dimension"]]
        if len(dims) >= 2:
            return data.reshape(dims[1], dims[0])
    except Exception:
        pass
    return None


def full(v) -> dict:
    """The whole value for the structure view: an NTTable's columns, or every leaf."""
    tid = v.getID() or ""
    if "NTTable" in tid:
        val = v["value"]
        return {"id": tid, "columns": {c: list(val[c]) for c in val.keys()}}
    leaves: Dict[str, str] = {}

    def walk(x, prefix: str) -> None:
        for k in x.keys():
            p = f"{prefix}.{k}" if prefix else k
            item = x[k]
            if hasattr(item, "keys") and callable(item.keys):
                walk(item, p)
            else:
                leaves[p] = _text(item)

    walk(v, "")
    return {"id": tid, "fields": leaves}
