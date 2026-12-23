"""Plots of a channel's live value, after Jive's attribute charts.

What is plotted follows from the value:

* a number: a trend over time (the updates since the channel was selected)
* an array: a curve over its index (turns for turn by turn data, elements for optics)
* an image: a 2-d array, or a flat array whose shape is given (``image:width`` /
  ``image:height`` beside it), or an NTNDArray
* an NTTable: its numeric columns over the rows, labelled by its first text column

The embedded view follows the selected channel; a plot window watches one PV of its own
and keeps it monitored when the device changes.
"""

from __future__ import annotations

import time
from collections import deque
from datetime import datetime
from typing import Callable, Optional, Tuple

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PyQt5.QtCore import QTimer, pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

#: points kept for a trend
TREND_POINTS = 5000
#: shortest time between two redraws (s)
REDRAW_PERIOD = 0.25

ShapeFn = Callable[[], Optional[Tuple[int, int]]]


class PlotView(QWidget):
    #: the user wants this plot in a window of its own
    detach = pyqtSignal(str)

    def __init__(self, detachable: bool = True, parent=None):
        super().__init__(parent)
        self.pv: Optional[str] = None
        self.label = ""
        self.x_label = "index"
        self.shape_fn: Optional[ShapeFn] = None
        self._trend: deque = deque(maxlen=TREND_POINTS)
        self._last = None
        self._dirty = False
        self._last_draw = 0.0
        self._kind = ""

        self.fig = Figure(figsize=(6, 3), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.ax = self.fig.add_subplot(111)
        self._image = None
        self._colorbar = None

        self.title = QLabel("select a channel")
        self.column = QComboBox()
        self.column.setVisible(False)
        self.column.currentTextChanged.connect(lambda _t: self._redraw(force=True))
        self.pause = QCheckBox("pause")
        clear = QPushButton("clear")
        clear.setToolTip("forget the trend so far")
        clear.clicked.connect(self._clear)
        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(self.column)
        top.addWidget(self.pause)
        top.addWidget(clear)
        if detachable:
            pop = QPushButton("open in window")
            pop.setToolTip("this plot in a window of its own, kept when you select another device")
            pop.clicked.connect(lambda: self.pv and self.detach.emit(self.pv))
            top.addWidget(pop)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addWidget(NavigationToolbar2QT(self.canvas, self))
        lay.addWidget(self.canvas, 1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._redraw)
        self._timer.start(int(REDRAW_PERIOD * 1000))

    # --- what to plot --------------------------------------------------------------

    def set_target(self, pv: Optional[str], label: str = "", x_label: str = "index", shape_fn: Optional[ShapeFn] = None):
        """Plot this PV from now on (None: nothing)."""
        if pv == self.pv:
            return
        self.pv, self.label, self.x_label, self.shape_fn = pv, label, x_label, shape_fn
        self._trend.clear()
        self._last = None
        self._kind = ""
        self.column.setVisible(False)
        self.title.setText(f"<b>{pv}</b>  {label}" if pv else "select a channel")
        self._reset_axes()
        self.canvas.draw_idle()

    def feed(self, pv: str, data: dict) -> None:
        """A monitor update; ignored unless it is for the PV plotted."""
        if pv != self.pv or not data.get("connected") or self.pause.isChecked():
            return
        raw = data.get("raw")
        if raw is None:
            return
        if isinstance(raw, float):
            self._trend.append((data.get("timestamp") or time.time(), raw))
        self._last = raw
        self._dirty = True

    def kind_of(self, raw) -> str:
        if isinstance(raw, dict) and "table" in raw:
            return "table"
        if isinstance(raw, np.ndarray):
            if raw.ndim == 2:
                return "image"
            shape = self.shape_fn() if self.shape_fn else None
            if shape and raw.size == shape[0] * shape[1] and shape[0] > 1:
                return "image"
            return "curve"
        if isinstance(raw, float):
            return "trend"
        return ""

    # --- drawing -------------------------------------------------------------------

    def _clear(self) -> None:
        self._trend.clear()
        self._dirty = True

    def _reset_axes(self) -> None:
        self.fig.clear()
        self.ax = self.fig.add_subplot(111)
        self._image = None
        self._colorbar = None

    def _redraw(self, force: bool = False) -> None:
        if not (self._dirty or force) or self._last is None:
            return
        now = time.time()
        if not force and now - self._last_draw < REDRAW_PERIOD:
            return
        self._dirty = False
        self._last_draw = now
        kind = self.kind_of(self._last)
        if kind != self._kind:
            self._reset_axes()
            self._kind = kind
        try:
            getattr(self, f"_draw_{kind}", lambda: None)()
        except Exception as e:  # a value that does not fit the plot: say so, do not crash
            self.ax.clear()
            self.ax.text(0.5, 0.5, f"cannot plot: {e}", ha="center", va="center", transform=self.ax.transAxes)
        self.canvas.draw_idle()

    def _draw_trend(self) -> None:
        ax = self.ax
        ax.clear()
        if self._trend:
            t, y = zip(*self._trend)
            ax.plot([datetime.fromtimestamp(x) for x in t], y, ".-", ms=3, lw=1)
            ax.set_title(f"{self.pv}: {y[-1]:.6g}", fontsize=9)
        ax.set_xlabel("time")
        ax.grid(True, alpha=0.3)
        self.fig.autofmt_xdate()

    def _draw_curve(self) -> None:
        ax = self.ax
        ax.clear()
        y = np.asarray(self._last, dtype=float)
        ax.plot(np.arange(len(y)), y, lw=1)
        finite = y[np.isfinite(y)]
        stats = f"n = {len(y)}"
        if len(finite):
            stats += f", min {finite.min():.4g}, max {finite.max():.4g}, mean {finite.mean():.4g}, rms {finite.std():.4g}"
        else:
            stats += ", no finite values"
        ax.set_title(f"{self.pv}   ({stats})", fontsize=9)
        ax.set_xlabel(self.x_label)
        ax.grid(True, alpha=0.3)

    def _draw_image(self) -> None:
        img = np.asarray(self._last, dtype=float)
        if img.ndim == 1:
            h, w = self.shape_fn()
            img = img.reshape(h, w)
        if self._image is not None and self._image.get_array().shape == img.shape:
            self._image.set_data(img)
            self._image.set_clim(np.nanmin(img), np.nanmax(img))
        else:
            self.ax.clear()
            self._image = self.ax.imshow(img, origin="upper", aspect="equal", interpolation="nearest")
            if self._colorbar is None:
                self._colorbar = self.fig.colorbar(self._image, ax=self.ax)
        self.ax.set_title(f"{self.pv}   ({img.shape[1]} × {img.shape[0]}, max {np.nanmax(img):.4g})", fontsize=9)

    def _draw_table(self) -> None:
        cols = self._last["table"]
        numeric = [c for c, v in cols.items() if isinstance(v, np.ndarray) and v.dtype.kind in "fiu"]
        text = next((c for c, v in cols.items() if c not in numeric), None)
        choices = ["all columns"] + numeric
        if [self.column.itemText(i) for i in range(self.column.count())] != choices:
            self.column.blockSignals(True)
            self.column.clear()
            self.column.addItems(choices)
            self.column.blockSignals(False)
        self.column.setVisible(True)
        chosen = self.column.currentText()
        show = numeric if chosen in ("", "all columns") else [chosen]
        ax = self.ax
        ax.clear()
        n = 0
        for c in show:
            y = np.asarray(cols[c], dtype=float)
            n = len(y)
            ax.plot(np.arange(n), y, ".-", ms=3, lw=1, label=c)
        if text is not None and 0 < n <= 60:
            ax.set_xticks(np.arange(n))
            ax.set_xticklabels([str(x) for x in cols[text]][:n], rotation=90, fontsize=7)
        else:
            ax.set_xlabel(f"row ({text})" if text else "row")
        if len(show) > 1:
            ax.legend(fontsize=8, ncol=min(len(show), 4))
        ax.set_title(f"{self.pv}   ({n} rows)", fontsize=9)
        ax.grid(True, alpha=0.3)


class PlotWindow(QWidget):
    """One PV in a window of its own: it stays monitored when the device changes."""

    def __init__(self, pv: str, backend, label: str = "", x_label: str = "index", shape: Optional[Tuple[int, int]] = None, first: Optional[dict] = None):
        super().__init__()
        self.setWindowTitle(pv)
        self.resize(800, 500)
        self.pv = pv
        self.backend = backend
        self.view = PlotView(detachable=False)
        self.view.set_target(pv, label, x_label, (lambda: shape) if shape else None)
        QVBoxLayout(self).addWidget(self.view)
        backend.update.connect(self.view.feed)
        backend.pin(pv)
        if first:
            self.view.feed(pv, first)

    def closeEvent(self, e) -> None:
        try:
            self.backend.update.disconnect(self.view.feed)
        except TypeError:
            pass
        self.backend.unpin(self.pv)
        super().closeEvent(e)
