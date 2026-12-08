"""TC Logger – desktop GUI for the Chroma 51101-8 thermocouple data logger."""
from __future__ import annotations

import csv
import sys
import time
from datetime import datetime
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QObject, QSettings, QThread, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMainWindow,
    QMessageBox, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from . import __version__
from .processing import (AVERAGE_CHOICES, MEDIAN_CHOICES, AlarmConfig, AlarmEvent,
                         AlarmState, ChannelFilter)
from .protocol import (FILTERS, SENSOR_TYPES, TC_TYPES, Logger51101, LoggerError,
                       Reading, list_ports)

APP_NAME = "TC Logger"
COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e",
          "#9467bd", "#8c564b", "#e377c2", "#17becf"]
WINDOWS = {"1 min": 60, "10 min": 600, "1 h": 3600, "8 h": 28800, "All": None}
# Time axis modes: label -> (axis title, divisor for elapsed seconds; None = clock time)
TIME_MODES = {
    "Clock time": ("Time (local clock, HH:MM:SS)", None),
    "Elapsed (s)": ("Time (elapsed, seconds)", 1),
    "Elapsed (min)": ("Time (elapsed, minutes)", 60),
    "Elapsed (h)": ("Time (elapsed, hours)", 3600),
}
INVALID_NAME_CHARS = set('<>:"/\\|?*')
MAX_POINTS = 200_000  # per channel, in memory for the plot
MAX_EVENTS_SHOWN = 500
VAL_STYLE = "font-family: Consolas; font-size: 12pt; padding: 0 4px;"
ALARM_STYLE = VAL_STYLE + " color: white; background: #c00; font-weight: bold;"
STATUS_STYLE = VAL_STYLE + " color: #c00;"


class ClockAxis(pg.AxisItem):
    """Epoch-seconds axis labelled as local HH:MM:SS (date added when spanning days)."""
    STEPS = [0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800,
             3600, 7200, 10800, 21600, 43200, 86400]

    def __init__(self):
        super().__init__("bottom")
        self.enableAutoSIPrefix(False)
        self._utc_offset = datetime.now().astimezone().utcoffset().total_seconds()

    def tickValues(self, minVal, maxVal, size):
        span = maxVal - minVal
        if span <= 0:
            return []
        max_ticks = max(2, int(size / 90))  # ~90 px per HH:MM:SS label
        step = next((s for s in self.STEPS if span / s <= max_ticks), self.STEPS[-1])
        off = self._utc_offset  # align ticks to local clock, not UTC
        first = ((minVal + off) // step + 1) * step - off
        n = int((maxVal - first) / step) + 1
        return [(step, [first + i * step for i in range(max(0, n))])]

    def tickStrings(self, values, scale, spacing):
        if not values:
            return []
        span_days = (max(values) - min(values)) >= 86400
        fmt = "%m-%d %H:%M:%S" if span_days else "%H:%M:%S"
        out = []
        for v in values:
            try:
                d = datetime.fromtimestamp(v)
            except (OverflowError, OSError, ValueError):
                out.append("")
                continue
            s = d.strftime(fmt)
            if spacing < 1:
                s += f".{d.microsecond // 100000}"
            out.append(s)
        return out


def default_data_dir() -> Path:
    """Released build: TCLogger\\_internal\\Data. Development: <project>\\Data."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent / "_internal"))
    else:
        base = Path(__file__).resolve().parent.parent
    return base / "Data"


def limit_spin(unit: str) -> QDoubleSpinBox:
    sb = QDoubleSpinBox()
    sb.setRange(-500, 3500)
    sb.setDecimals(1)
    sb.setSingleStep(1.0)
    sb.setSuffix(f" {unit}")
    sb.setKeyboardTracking(False)
    return sb


class PollWorker(QObject):
    """Polls the logger on its own thread at a fixed interval.

    After FAIL_LIMIT consecutive failed reads the link is treated as broken:
    - reconnect=True (recording): keep retrying to reopen the port until it
      comes back (comm_lost / comm_restored);
    - reconnect=False (monitoring only): emit disconnected and stop.
    """
    FAIL_LIMIT = 3
    RETRY_S = 2.0

    sample = Signal(float, list)     # epoch time, list[Reading]
    error = Signal(str)              # one failed read (transient)
    comm_lost = Signal(float, str)   # time, reason – reconnecting
    comm_restored = Signal(float, float)  # time, outage seconds
    disconnected = Signal(str)       # gave up (monitoring mode)

    def __init__(self, dev: Logger51101, interval: float, reconnect: bool = False):
        super().__init__()
        self.dev = dev
        self.interval = interval
        self.reconnect = reconnect
        self._run = True

    @Slot()
    def run(self):
        next_t = time.monotonic()
        fails = 0
        first_fail = 0.0
        lost_at: float | None = None   # time of first failed read of the outage
        while self._run:
            try:
                if lost_at is not None:
                    if not self.reconnect:  # recording stopped during the outage
                        self.disconnected.emit("Communication lost")
                        break
                    self.dev.reopen()
                readings = self.dev.read_all()
                if lost_at is not None:  # restored only once real data comes back
                    now = time.time()
                    self.comm_restored.emit(now, now - lost_at)
                    lost_at = None
                    next_t = time.monotonic()  # restart the sample clock (no catch-up burst)
                fails = 0
                self.sample.emit(time.time(), readings)
            except (LoggerError, OSError) as e:
                fails += 1
                if fails == 1:
                    first_fail = time.time()
                if lost_at is None:
                    if fails < self.FAIL_LIMIT:
                        self.error.emit(str(e))
                    elif self.reconnect:
                        lost_at = first_fail
                        self.comm_lost.emit(lost_at, str(e))
                    else:
                        self.disconnected.emit(str(e))
                        break
            step = self.interval if lost_at is None else max(self.interval, self.RETRY_S)
            next_t += step
            delay = next_t - time.monotonic()
            if delay < 0:          # fell behind; resync
                next_t = time.monotonic()
                delay = 0
            end = time.monotonic() + delay
            while self._run:
                left = end - time.monotonic()
                if left <= 0:
                    break
                time.sleep(min(0.05, left))

    def stop(self):
        self._run = False


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__} – Chroma 51101-8")
        self.resize(1360, 820)
        self.settings = QSettings("Chroma ATE", "TC Logger")

        self.dev: Logger51101 | None = None
        self.thread: QThread | None = None
        self.worker: PollWorker | None = None
        self.types = [0] * 8
        self.t0: float | None = None
        self.tdata: list[float] = []
        self.ydata: list[list[float]] = [[] for _ in range(8)]
        self.csv_file = None
        self.csv_writer = None
        self.csv_rows = 0
        self.csv_filtered = False
        self.rec_t0 = 0.0
        self.csv_value_cols = 8
        self.pending_events: list[str] = []
        self.event_count = 0
        self.filters = [ChannelFilter() for _ in range(8)]
        self.alarms = [AlarmState() for _ in range(8)]
        self.last_vals: list[float | None] = [None] * 8

        self._build_ui()
        self._load_settings()
        self._refresh_ports()
        self._set_connected(False)

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        root = QWidget()
        main = QVBoxLayout(root)

        # Connection bar
        conn = QHBoxLayout()
        self.port_cb = QComboBox(); self.port_cb.setMinimumWidth(320)
        self.refresh_btn = QPushButton("Refresh")
        self.connect_btn = QPushButton("Connect")
        self.info_lbl = QLabel("Not connected")
        conn.addWidget(QLabel("Port:")); conn.addWidget(self.port_cb)
        conn.addWidget(self.refresh_btn); conn.addWidget(self.connect_btn)
        conn.addSpacing(20); conn.addWidget(self.info_lbl, 1)
        main.addLayout(conn)

        # Alarm banner
        self.banner = QLabel()
        self.banner.setStyleSheet("background: #c00; color: white; font-weight: bold;"
                                  " font-size: 11pt; padding: 6px;")
        self.banner.setWordWrap(True)
        self.banner.hide()
        main.addWidget(self.banner)

        # Communication banner (device disconnected / reconnecting)
        self.comm_banner = QLabel()
        self.comm_banner.setAlignment(Qt.AlignCenter)
        self.comm_banner.setWordWrap(True)
        self.comm_banner.setStyleSheet("color: #c00; background: #fff0f0; border: 3px solid #c00;"
                                       " font-size: 22pt; font-weight: bold; padding: 10px;")
        self.comm_banner.hide()
        main.addWidget(self.comm_banner)

        split = QSplitter(Qt.Horizontal)
        main.addWidget(split, 1)

        # Left: settings
        left = QWidget(); lv = QVBoxLayout(left); lv.setContentsMargins(0, 0, 0, 0)

        acq = QGroupBox("Acquisition"); ag = QGridLayout(acq)
        self.interval_sb = QDoubleSpinBox()
        self.interval_sb.setRange(0.2, 3600); self.interval_sb.setDecimals(1)
        self.interval_sb.setSingleStep(0.5); self.interval_sb.setValue(1.0)
        self.interval_sb.setSuffix(" s")
        self.unit_cb = QComboBox(); self.unit_cb.addItems(["°C", "°F"])
        self.window_cb = QComboBox(); self.window_cb.addItems(list(WINDOWS)); self.window_cb.setCurrentText("10 min")
        self.time_cb = QComboBox(); self.time_cb.addItems(list(TIME_MODES))
        self.run_btn = QPushButton("Start monitoring")
        ag.addWidget(QLabel("Sample interval"), 0, 0); ag.addWidget(self.interval_sb, 0, 1)
        ag.addWidget(QLabel("Unit"), 0, 2); ag.addWidget(self.unit_cb, 0, 3)
        ag.addWidget(QLabel("Plot window"), 1, 0); ag.addWidget(self.window_cb, 1, 1)
        ag.addWidget(QLabel("Time axis"), 1, 2); ag.addWidget(self.time_cb, 1, 3)
        ag.addWidget(self.run_btn, 2, 0, 1, 4)
        lv.addWidget(acq)

        rec = QGroupBox("Recording (CSV)"); rg = QGridLayout(rec)
        try:
            default_data_dir().mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.dir_edit = QLineEdit(str(default_data_dir()))
        self.dir_btn = QPushButton("…"); self.dir_btn.setFixedWidth(30)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("blank = TC_YYYYMMDD_HHMMSS")
        self.name_edit.setToolTip("File name for the CSV (.csv is added if missing).\n"
                                  "Leave blank to use a date/time name.")
        self.rec_btn = QPushButton("Start recording")
        self.rec_lbl = QLabel("Not recording"); self.rec_lbl.setWordWrap(True)
        rg.addWidget(QLabel("Folder"), 0, 0); rg.addWidget(self.dir_edit, 0, 1); rg.addWidget(self.dir_btn, 0, 2)
        rg.addWidget(QLabel("File name"), 1, 0); rg.addWidget(self.name_edit, 1, 1, 1, 2)
        rg.addWidget(self.rec_btn, 2, 0, 1, 3); rg.addWidget(self.rec_lbl, 3, 0, 1, 3)
        lv.addWidget(rec)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_channels_tab(), "Channels")
        self.tabs.addTab(self._build_alarms_tab(), "Alarms")
        self.tabs.addTab(self._build_filter_tab(), "Filtering")
        self.tabs.addTab(self._build_events_tab(), "Events")
        self.tabs.currentChanged.connect(
            lambda idx: idx == 3 and self.tabs.tabBar().setTabTextColor(3, self.palette().windowText().color()))
        lv.addWidget(self.tabs, 1)
        split.addWidget(left)

        # Right: plot
        pg.setConfigOptions(antialias=True, background="w", foreground="k")
        self.plot = pg.PlotWidget(axisItems={"bottom": ClockAxis()})
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self._set_time_axis()
        self.plot.setLabel("left", "Temperature", units="°C")
        self.legend = self.plot.addLegend(offset=(10, 10))
        self.curves = [self.plot.plot([], [], pen=pg.mkPen(COLORS[i], width=2), name=f"CH{i + 1}")
                       for i in range(8)]
        self.lo_lines, self.hi_lines = [], []
        for i in range(8):
            for store in (self.lo_lines, self.hi_lines):
                ln = pg.InfiniteLine(angle=0, movable=False,
                                     pen=pg.mkPen(COLORS[i], width=1, style=Qt.DashLine))
                ln.hide()
                self.plot.addItem(ln, ignoreBounds=True)
                store.append(ln)
        split.addWidget(self.plot)
        split.setSizes([520, 840])

        self.setCentralWidget(root)
        self.status = self.statusBar()

        # Signals
        self.refresh_btn.clicked.connect(self._refresh_ports)
        self.connect_btn.clicked.connect(self._toggle_connect)
        self.run_btn.clicked.connect(self._toggle_run)
        self.rec_btn.clicked.connect(self._toggle_record)
        self.dir_btn.clicked.connect(self._choose_dir)
        self.apply_btn.clicked.connect(self._apply_settings)
        self.unit_cb.currentTextChanged.connect(self._unit_changed)
        self.window_cb.currentTextChanged.connect(lambda _: self._redraw())
        self.time_cb.currentTextChanged.connect(self._time_mode_changed)

    def _build_channels_tab(self) -> QWidget:
        w = QWidget(); cg = QGridLayout(w)
        for c, h in enumerate(["Plot", "Name", "Type", "Reading"]):
            cg.addWidget(QLabel(f"<b>{h}</b>"), 0, c)
        self.ch_show, self.ch_name, self.ch_type, self.ch_val = [], [], [], []
        for i in range(8):
            show = QCheckBox(f"CH{i + 1}"); show.setChecked(True)
            show.setStyleSheet(f"color: {COLORS[i]}; font-weight: bold;")
            name = QLineEdit(f"CH{i + 1}")
            tcb = QComboBox()
            for code, label in SENSOR_TYPES.items():
                tcb.addItem(label, code)
            val = QLabel("—"); val.setMinimumWidth(110)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setStyleSheet(VAL_STYLE)
            for c, wd in enumerate((show, name, tcb, val)):
                cg.addWidget(wd, i + 1, c)
            show.toggled.connect(self._update_visibility)
            name.editingFinished.connect(self._update_legend)
            self.ch_show.append(show); self.ch_name.append(name)
            self.ch_type.append(tcb); self.ch_val.append(val)

        fl = QHBoxLayout()
        self.filter_cb = QComboBox()
        for code, label in FILTERS.items():
            self.filter_cb.addItem(label, code)
        fl.addWidget(QLabel("Logger hardware filter")); fl.addWidget(self.filter_cb, 1)
        cg.addLayout(fl, 9, 0, 1, 4)
        self.apply_btn = QPushButton("Write types && hardware filter to logger…")
        cg.addWidget(self.apply_btn, 10, 0, 1, 4)
        cg.setRowStretch(11, 1)
        return w

    def _build_alarms_tab(self) -> QWidget:
        w = QWidget(); g = QGridLayout(w)
        for c, h in enumerate(["Ch", "Low", "Low limit", "High", "High limit", "TC open", "State"]):
            g.addWidget(QLabel(f"<b>{h}</b>"), 0, c)
        self.lo_on, self.lo_sb, self.hi_on, self.hi_sb, self.open_on, self.al_state = [], [], [], [], [], []
        for i in range(8):
            lab = QLabel(f"CH{i + 1}"); lab.setStyleSheet(f"color: {COLORS[i]}; font-weight: bold;")
            lo_on = QCheckBox(); lo = limit_spin("°C"); lo.setValue(0.0)
            hi_on = QCheckBox(); hi = limit_spin("°C"); hi.setValue(100.0)
            op = QCheckBox(); op.setChecked(True)
            st = QLabel("—"); st.setMinimumWidth(80)
            for c, wd in enumerate((lab, lo_on, lo, hi_on, hi, op, st)):
                g.addWidget(wd, i + 1, c)
            for cb in (lo_on, hi_on, op):
                cb.toggled.connect(self._alarm_config_changed)
            for sb in (lo, hi):
                sb.valueChanged.connect(self._alarm_config_changed)
            self.lo_on.append(lo_on); self.lo_sb.append(lo); self.hi_on.append(hi_on)
            self.hi_sb.append(hi); self.open_on.append(op); self.al_state.append(st)
        db = QHBoxLayout()
        self.deadband_sb = limit_spin("°C"); self.deadband_sb.setRange(0, 100); self.deadband_sb.setValue(1.0)
        self.deadband_sb.setToolTip("Hysteresis: an alarm clears only after the value moves back\n"
                                    "past the limit by this amount.")
        self.lines_cb = QCheckBox("Show limit lines on plot"); self.lines_cb.setChecked(True)
        self.lines_cb.toggled.connect(self._update_limit_lines)
        self.deadband_sb.valueChanged.connect(self._alarm_config_changed)
        db.addWidget(QLabel("Deadband")); db.addWidget(self.deadband_sb); db.addSpacing(16)
        db.addWidget(self.lines_cb); db.addStretch(1)
        g.addLayout(db, 9, 0, 1, 7)
        note = QLabel("Alarms are checked on the displayed (filtered) value. "
                      "Events appear in the Events tab and, while recording, in the "
                      "recording's Events column.")
        note.setWordWrap(True); note.setStyleSheet("color: #555;")
        g.addWidget(note, 10, 0, 1, 7)
        g.setRowStretch(11, 1)
        return w

    def _build_filter_tab(self) -> QWidget:
        w = QWidget(); g = QGridLayout(w)
        self.median_cb = QComboBox()
        for n in MEDIAN_CHOICES:
            self.median_cb.addItem("Off" if n == 0 else f"{n} samples", n)
        self.avg_cb = QComboBox()
        for n in AVERAGE_CHOICES:
            self.avg_cb.addItem("Off" if n == 0 else f"{n} samples", n)
        self.median_cb.currentIndexChanged.connect(self._filter_changed)
        self.avg_cb.currentIndexChanged.connect(self._filter_changed)
        self.interval_sb.valueChanged.connect(self._filter_changed)
        g.addWidget(QLabel("<b>Software filters</b> (applied to all channels, in this order)"), 0, 0, 1, 2)
        g.addWidget(QLabel("1. Median spike filter"), 1, 0); g.addWidget(self.median_cb, 1, 1)
        g.addWidget(QLabel("2. Moving average"), 2, 0); g.addWidget(self.avg_cb, 2, 1)
        self.filter_info = QLabel(); self.filter_info.setWordWrap(True)
        g.addWidget(self.filter_info, 3, 0, 1, 2)
        note = QLabel(
            "<b>How noise is handled</b><br>"
            "• <b>Common-mode noise</b> is rejected in the logger hardware: each input is "
            "isolated and differential (1000 VDC channel-to-channel).<br>"
            "• <b>Logger hardware filter</b> (Channels tab) averages inside the logger and is "
            "saved in the logger.<br>"
            "• <b>Median</b> removes single-sample spikes, e.g. from relay or compressor switching.<br>"
            "• <b>Moving average</b> smooths remaining ripple, e.g. 50/60 Hz pickup.<br>"
            "The plot, readings and alarms use the filtered value. While filtering is on, "
            "recordings keep the raw value and add a filtered column for each channel.")
        note.setWordWrap(True); note.setStyleSheet("color: #444;")
        g.addWidget(note, 4, 0, 1, 2)
        g.setRowStretch(5, 1)
        return w

    def _build_events_tab(self) -> QWidget:
        w = QWidget(); v = QVBoxLayout(w)
        self.events_list = QListWidget()
        self.events_list.setStyleSheet("font-family: Consolas;")
        btns = QHBoxLayout()
        self.events_lbl = QLabel("No events")
        clr = QPushButton("Clear list"); clr.clicked.connect(self.events_list.clear)
        btns.addWidget(self.events_lbl, 1); btns.addWidget(clr)
        v.addWidget(self.events_list, 1); v.addLayout(btns)
        return w

    # --------------------------------------------------------- settings
    def _load_settings(self):
        s = self.settings
        if not s.contains("unit"):
            self._filter_changed()
            return
        for wdg in (self.unit_cb, self.median_cb, self.avg_cb):
            wdg.blockSignals(True)
        self.unit_cb.setCurrentText(s.value("unit", "°C"))
        self._set_limit_suffix()
        self.interval_sb.setValue(float(s.value("interval", 1.0)))
        self.window_cb.setCurrentText(s.value("window", "10 min"))
        self.time_cb.setCurrentText(s.value("time_mode", "Clock time"))
        self.median_cb.setCurrentIndex(max(0, self.median_cb.findData(int(s.value("median", 0)))))
        self.avg_cb.setCurrentIndex(max(0, self.avg_cb.findData(int(s.value("average", 0)))))
        self.deadband_sb.setValue(float(s.value("deadband", 1.0)))
        self.lines_cb.setChecked(s.value("limit_lines", "true") == "true")
        for i in range(8):
            p = f"ch{i + 1}/"
            self.ch_name[i].setText(s.value(p + "name", f"CH{i + 1}"))
            self.ch_show[i].setChecked(s.value(p + "show", "true") == "true")
            self.lo_on[i].setChecked(s.value(p + "low_on", "false") == "true")
            self.lo_sb[i].setValue(float(s.value(p + "low", 0.0)))
            self.hi_on[i].setChecked(s.value(p + "high_on", "false") == "true")
            self.hi_sb[i].setValue(float(s.value(p + "high", 100.0)))
            self.open_on[i].setChecked(s.value(p + "open_on", "true") == "true")
        for wdg in (self.unit_cb, self.median_cb, self.avg_cb):
            wdg.blockSignals(False)
        self._update_legend()
        self._filter_changed()
        self._update_limit_lines()

    def _save_settings(self):
        s = self.settings
        b = lambda x: "true" if x else "false"  # noqa: E731
        s.setValue("unit", self.unit_cb.currentText())
        s.setValue("interval", self.interval_sb.value())
        s.setValue("window", self.window_cb.currentText())
        s.setValue("time_mode", self.time_cb.currentText())
        s.remove("folder")  # data folder is never remembered: always starts at <program>\Data
        s.setValue("median", self.median_cb.currentData())
        s.setValue("average", self.avg_cb.currentData())
        s.setValue("deadband", self.deadband_sb.value())
        s.setValue("limit_lines", b(self.lines_cb.isChecked()))
        for i in range(8):
            p = f"ch{i + 1}/"
            s.setValue(p + "name", self.ch_name[i].text())
            s.setValue(p + "show", b(self.ch_show[i].isChecked()))
            s.setValue(p + "low_on", b(self.lo_on[i].isChecked()))
            s.setValue(p + "low", self.lo_sb[i].value())
            s.setValue(p + "high_on", b(self.hi_on[i].isChecked()))
            s.setValue(p + "high", self.hi_sb[i].value())
            s.setValue(p + "open_on", b(self.open_on[i].isChecked()))
        s.sync()

    # --------------------------------------------------------- connection
    def _refresh_ports(self):
        cur = self.port_cb.currentData() or self.settings.value("port")
        self.port_cb.clear()
        for dev, desc in list_ports():
            self.port_cb.addItem(f"{dev} – {desc}", dev)
        idx = self.port_cb.findData(cur)
        if idx < 0:  # prefer a Prolific / USB-serial port
            idx = next((i for i in range(self.port_cb.count())
                        if "Prolific" in self.port_cb.itemText(i)), 0)
        self.port_cb.setCurrentIndex(idx)

    def _toggle_connect(self):
        if self.dev:
            self._disconnect()
            return
        port = self.port_cb.currentData()
        if not port:
            return
        dev = None
        try:
            dev = Logger51101(port)
            if not dev.ping():
                raise LoggerError("Device did not answer")
            info = dev.info()
            types = [dev.sensor_type(ch) for ch in range(info.channels)]
        except Exception as e:  # noqa: BLE001 – show any open/comm failure
            if dev:
                dev.close()
            QMessageBox.critical(self, APP_NAME, f"Could not connect on {port}:\n{e}")
            return
        self.dev = dev
        self.settings.setValue("port", port)
        self.types = types
        for i, t in enumerate(types):
            self.ch_type[i].setCurrentIndex(self.ch_type[i].findData(t))
        self.filter_cb.setCurrentIndex(self.filter_cb.findData(info.filter))
        fatal = "" if info.fatal == 0 else f" – FATAL ERROR 0x{info.fatal:02X}"
        self.info_lbl.setText(f"51101-8 on {port} · {info.channels} ch · FW {info.firmware} · {info.status}{fatal}")
        self._set_connected(True)
        self._update_axis_label()
        self._set_limit_suffix()
        self.comm_banner.hide()
        self.status.showMessage("Connected", 3000)

    def _disconnect(self):
        self._stop_run()
        if self.dev:
            self.dev.close()
        self.dev = None
        self.info_lbl.setText("Not connected")
        self._set_connected(False)
        self._reset_alarms()
        for v in self.ch_val:  # never leave stale readings on screen
            v.setText("—")

    def _set_connected(self, on: bool):
        self.connect_btn.setText("Disconnect" if on else "Connect")
        self.port_cb.setEnabled(not on); self.refresh_btn.setEnabled(not on)
        self.run_btn.setEnabled(on)
        self.apply_btn.setEnabled(on)
        self.rec_btn.setEnabled(on)

    # ----------------------------------------------------------- polling
    def _toggle_run(self):
        if self.thread:
            self._stop_run()
        else:
            self._start_run()

    def _start_run(self):
        if not self.dev or self.thread:
            return
        for f in self.filters:
            f.reset()
        self.worker = PollWorker(self.dev, self.interval_sb.value(),
                                 reconnect=self.csv_writer is not None)
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.sample.connect(self._on_sample)
        self.worker.error.connect(self._on_error)
        self.worker.comm_lost.connect(self._on_comm_lost)
        self.worker.comm_restored.connect(self._on_comm_restored)
        self.worker.disconnected.connect(self._on_disconnected)
        self.thread.start()
        self.run_btn.setText("Stop monitoring")
        self.interval_sb.setEnabled(False)
        self.apply_btn.setEnabled(False)

    def _stop_run(self):
        self._stop_record()
        if self.worker:
            self.worker.stop()
        if self.thread:
            self.thread.quit()
            self.thread.wait(3000)
        self.thread = None
        self.worker = None
        self.run_btn.setText("Start monitoring")
        self.interval_sb.setEnabled(True)
        self.apply_btn.setEnabled(self.dev is not None)

    def _unit_of(self, i: int) -> str:
        t = self.types[i]
        return self.unit_cb.currentText() if t in TC_TYPES else ("A" if t == 0x09 else "V")

    @Slot(float, list)
    def _on_sample(self, ts: float, readings: list[Reading]):
        if self.t0 is None:
            self.t0 = ts
        to_f = self.unit_cb.currentText() == "°F"
        raw_vals, filt_vals = [], []
        self.tdata.append(ts)
        deadband = self.deadband_sb.value()
        for i in range(8):
            r = readings[i] if i < len(readings) else Reading(None, "N/A")
            v = r.value
            if v is not None and self.types[i] in TC_TYPES and to_f:
                v = v * 9 / 5 + 32
            fv = self.filters[i].process(v)
            self.last_vals[i] = fv
            unit = self._unit_of(i)

            for ev in self.alarms[i].evaluate(fv, r.status, self._alarm_cfg(i), deadband):
                self._log_event(ts, i, ev, unit)
            in_alarm = bool(self.alarms[i].active)
            self.ch_val[i].setText(r.status if fv is None else f"{fv:.2f} {unit}")
            self.ch_val[i].setStyleSheet(ALARM_STYLE if in_alarm else
                                         STATUS_STYLE if r.status else VAL_STYLE)
            self._show_alarm_state(i)

            self.ydata[i].append(float("nan") if fv is None else fv)
            raw_vals.append(r.status if v is None else f"{v:.4f}")
            filt_vals.append(r.status if fv is None else f"{fv:.4f}")
        if len(self.tdata) > MAX_POINTS:
            del self.tdata[0]
            for y in self.ydata:
                del y[0]
        if self.csv_writer:
            vals = raw_vals + (filt_vals if self.csv_filtered else [])
            self._write_row(ts, vals, self.pending_events)
            self.pending_events = []
            self.csv_rows += 1
            self.rec_lbl.setText(f"Recording → {Path(self.csv_file.name).name}\n{self.csv_rows} rows")
        self._update_banner()
        self._redraw()

    @Slot(str)
    def _on_error(self, msg: str):
        self.status.showMessage(f"Read error: {msg}", 5000)

    @Slot(str)
    def _on_disconnected(self, reason: str):
        """Monitoring only: link broken – stop and tell the user loudly."""
        port = self.dev.port if self.dev else ""
        self._disconnect()
        self._log_comm_event(time.time(), "DISCONNECTED", reason)
        self.info_lbl.setText(f"Device disconnected ({port})")
        self.comm_banner.setText("⚠ DEVICE DISCONNECTED ⚠\n"
                                 "Check the USB cable and logger, then click Connect.")
        self.comm_banner.show()

    @Slot(float, str)
    def _on_comm_lost(self, ts: float, reason: str):
        """Recording: link broken – worker keeps trying to reconnect."""
        self._log_comm_event(ts, "COMM LOST", reason)
        self.comm_banner.setText("⚠ COMMUNICATION LOST – RECONNECTING… ⚠\n"
                                 f"Recording continues; outage since {datetime.fromtimestamp(ts):%H:%M:%S} is logged.")
        self.comm_banner.show()
        for i in range(8):
            self.ch_val[i].setText("—")
            self.ch_val[i].setStyleSheet(STATUS_STYLE)
            self.filters[i].reset()
        # break the plotted lines across the gap
        self.tdata.append(ts)
        for y in self.ydata:
            y.append(float("nan"))
        self.info_lbl.setText(f"Reconnecting to {self.dev.port if self.dev else ''}…")

    @Slot(float, float)
    def _on_comm_restored(self, ts: float, outage: float):
        self._log_comm_event(ts, "COMM RESTORED", f"outage {outage:.0f} s")
        self.comm_banner.hide()
        self.info_lbl.setText(f"51101-8 on {self.dev.port if self.dev else ''} · reconnected "
                              f"{datetime.fromtimestamp(ts):%H:%M:%S} after {outage:.0f} s")
        self.status.showMessage(f"Communication restored after {outage:.0f} s", 10000)

    # ----------------------------------------------------------- filters
    def _filter_changed(self):
        m, a = self.median_cb.currentData() or 0, self.avg_cb.currentData() or 0
        self.filters = [ChannelFilter(m, a) for _ in range(8)]
        iv = self.interval_sb.value()
        if m or a:
            parts = []
            if m:
                parts.append(f"median over {m} samples ({m * iv:g} s)")
            if a:
                parts.append(f"average over {a} samples ({a * iv:g} s)")
            delay = ((m // 2) + (a - 1) / 2 if a else m // 2) * iv
            self.filter_info.setText("Active: " + ", then ".join(parts)
                                     + f".\nThe filtered trace lags the raw signal by about {delay:g} s.")
        else:
            self.filter_info.setText("Software filtering is off.")

    # ------------------------------------------------------------ alarms
    def _alarm_cfg(self, i: int) -> AlarmConfig:
        return AlarmConfig(self.lo_on[i].isChecked(), self.lo_sb[i].value(),
                           self.hi_on[i].isChecked(), self.hi_sb[i].value(),
                           self.open_on[i].isChecked())

    def _alarm_config_changed(self):
        self._update_limit_lines()

    def _set_limit_suffix(self):
        for i in range(8):
            u = self._unit_of(i)
            self.lo_sb[i].setSuffix(f" {u}"); self.hi_sb[i].setSuffix(f" {u}")
        self.deadband_sb.setSuffix(f" {self.unit_cb.currentText()}")

    def _update_limit_lines(self):
        on = self.lines_cb.isChecked()
        for i in range(8):
            vis = on and self.ch_show[i].isChecked()
            self.lo_lines[i].setValue(self.lo_sb[i].value())
            self.hi_lines[i].setValue(self.hi_sb[i].value())
            self.lo_lines[i].setVisible(vis and self.lo_on[i].isChecked())
            self.hi_lines[i].setVisible(vis and self.hi_on[i].isChecked())

    def _show_alarm_state(self, i: int):
        act = self.alarms[i].active
        lab = self.al_state[i]
        if act:
            lab.setText(" ".join(sorted(act)))
            lab.setStyleSheet("color: white; background: #c00; font-weight: bold; padding: 0 4px;")
        else:
            lab.setText("OK" if self.thread else "—")
            lab.setStyleSheet("color: #070;" if self.thread else "")

    def _update_banner(self):
        parts = []
        for i in range(8):
            for kind in sorted(self.alarms[i].active):
                name = self.ch_name[i].text() or f"CH{i + 1}"
                v = self.last_vals[i]
                val = "" if v is None else f" {v:.2f} {self._unit_of(i)}"
                parts.append(f"{name} {kind}{val}")
        if parts:
            self.banner.setText("⚠ ALARM — " + " · ".join(parts))
            self.banner.show()
        else:
            self.banner.hide()

    def _reset_alarms(self):
        self.alarms = [AlarmState() for _ in range(8)]
        for i in range(8):
            self._show_alarm_state(i)
            self.ch_val[i].setStyleSheet(VAL_STYLE)
        self.banner.hide()

    def _ch_label(self, i: int) -> str:
        name = self.ch_name[i].text().strip()
        return f"CH{i + 1}" if not name or name == f"CH{i + 1}" else f"CH{i + 1} ({name})"

    def _log_event(self, ts: float, i: int, ev: AlarmEvent, unit: str):
        """Channel alarm event – raised while a sample is processed, so it goes in that row."""
        val = "" if ev.value is None else f" {ev.value:.2f} {unit}"
        lim = "" if ev.limit is None else f" (limit {ev.limit:.1f})"
        text = f"{self._ch_label(i)} {ev.kind} {ev.event}{val}{lim}"
        self._add_event(ts, text, ev.event == "ALARM", in_sample=True)

    def _log_comm_event(self, ts: float, event: str, detail: str):
        """System event – not tied to a sample, so it gets its own row."""
        self._add_event(ts, f"SYSTEM {event}: {detail}", event != "COMM RESTORED", in_sample=False)

    def _add_event(self, ts: float, text: str, is_alarm: bool, in_sample: bool):
        stamp = datetime.fromtimestamp(ts)
        self.events_list.insertItem(0, f"{stamp:%H:%M:%S}  {text}")
        if is_alarm:
            self.events_list.item(0).setForeground(Qt.red)
            self.tabs.tabBar().setTabTextColor(3, Qt.red)
        while self.events_list.count() > MAX_EVENTS_SHOWN:
            self.events_list.takeItem(self.events_list.count() - 1)
        self.event_count += 1
        self.events_lbl.setText(f"{self.event_count} events this session")

        # Events are only written to file as part of a recording (Events column)
        if not self.csv_writer:
            return
        if in_sample:
            self.pending_events.append(text)
        else:
            self._write_row(ts, [""] * self.csv_value_cols, [text])

    def _write_row(self, ts: float, values: list[str], events: list[str]):
        self.csv_writer.writerow([datetime.fromtimestamp(ts).isoformat(timespec="milliseconds"),
                                  f"{ts - self.rec_t0:.3f}", *values, "; ".join(events)])
        self.csv_file.flush()

    # -------------------------------------------------------------- plot
    def _redraw(self):
        if not self.tdata:
            return
        win = WINDOWS[self.window_cb.currentText()]
        start = 0
        if win:
            cutoff = self.tdata[-1] - win
            lo, hi = 0, len(self.tdata)
            while lo < hi:
                mid = (lo + hi) // 2
                if self.tdata[mid] < cutoff:
                    lo = mid + 1
                else:
                    hi = mid
            start = lo
        t = self.tdata[start:]
        div = TIME_MODES[self.time_cb.currentText()][1]
        if div is not None:  # elapsed time from first sample
            t = [(x - self.t0) / div for x in t]
        for i, c in enumerate(self.curves):
            if self.ch_show[i].isChecked():
                c.setData(t, self.ydata[i][start:], connect="finite")

    def _set_time_axis(self):
        title, div = TIME_MODES[self.time_cb.currentText()]
        axis = ClockAxis() if div is None else pg.AxisItem("bottom")
        self.plot.setAxisItems({"bottom": axis})
        axis.enableAutoSIPrefix(False)
        self.plot.setLabel("bottom", title)

    def _time_mode_changed(self):
        self._set_time_axis()
        self._redraw()
        self.plot.enableAutoRange()

    def _update_visibility(self):
        for i, c in enumerate(self.curves):
            c.setVisible(self.ch_show[i].isChecked())
        self._update_limit_lines()
        self._redraw()

    def _update_legend(self):
        for i, c in enumerate(self.curves):
            self.legend.getLabel(c).setText(self.ch_name[i].text() or f"CH{i + 1}")

    def _update_axis_label(self):
        units = {self._unit_of(i) for i in range(8)}
        self.plot.setLabel("left", "Value" if len(units) > 1 else
                           ("Temperature" if units & {"°C", "°F"} else "Value"),
                           units=", ".join(sorted(units)))

    def _unit_changed(self):
        new = self.unit_cb.currentText()
        conv = (lambda v: v * 9 / 5 + 32) if new == "°F" else (lambda v: (v - 32) * 5 / 9)
        for i in range(8):
            if self.types[i] in TC_TYPES:
                self.lo_sb[i].setValue(conv(self.lo_sb[i].value()))
                self.hi_sb[i].setValue(conv(self.hi_sb[i].value()))
        self.deadband_sb.setValue(self.deadband_sb.value() * (9 / 5 if new == "°F" else 5 / 9))
        self._set_limit_suffix()
        # Clear plot history and filters so units are never mixed
        self.tdata.clear()
        self.t0 = None
        for y in self.ydata:
            y.clear()
        for c in self.curves:
            c.setData([], [])
        for f in self.filters:
            f.reset()
        self._reset_alarms()
        self._update_axis_label()
        self._update_limit_lines()

    # --------------------------------------------------------- recording
    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Data folder", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    def _toggle_record(self):
        if self.csv_writer:
            self._stop_record()
        else:
            self._start_record()

    def _start_record(self):
        folder = Path(self.dir_edit.text())
        name = self.name_edit.text().strip()
        if name.lower().endswith(".csv"):
            name = name[:-4].rstrip()
        if not name:
            name = f"TC_{datetime.now():%Y%m%d_%H%M%S}"
        bad = sorted(INVALID_NAME_CHARS & set(name))
        if bad or name.endswith(".") or name.endswith(" "):
            QMessageBox.warning(self, APP_NAME, "File name can't contain "
                                + (" ".join(bad) if bad else "a trailing dot or space") + ".")
            return
        path = folder / f"{name}.csv"
        if path.exists() and QMessageBox.question(
                self, APP_NAME, f"{path.name} already exists in\n{folder}\n\nOverwrite it?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self.csv_file = open(path, "w", newline="", encoding="utf-8-sig")
        except OSError as e:
            QMessageBox.critical(self, APP_NAME, f"Cannot create file:\n{e}")
            return
        self.csv_writer = csv.writer(self.csv_file)
        self.csv_filtered = self.filters[0].active
        fdesc = self.filters[0].describe()
        hdr = ["Timestamp", "Elapsed_s"]
        labels = []
        for i in range(8):
            t = self.types[i]
            labels.append((self.ch_name[i].text() or f"CH{i + 1}",
                           f"{SENSOR_TYPES.get(t, '?')}, {self._unit_of(i)}"))
        hdr += [f"{n} [{d}]" for n, d in labels]
        if self.csv_filtered:
            hdr += [f"{n} filt {fdesc} [{d}]" for n, d in labels]
        self.csv_value_cols = len(hdr) - 2
        hdr.append("Events")
        self.csv_writer.writerow(hdr)
        # alarms already active when recording starts go in the first row
        self.pending_events = [f"{self._ch_label(i)} {kind} ALARM ACTIVE AT START"
                               for i in range(8) for kind in sorted(self.alarms[i].active)]
        self.rec_t0 = time.time()
        self.csv_rows = 0
        self.rec_btn.setText("Stop recording")
        self.rec_lbl.setText(f"Recording → {path.name}")
        self._lock_for_recording(True)
        if self.worker:
            self.worker.reconnect = True
        if not self.thread:
            self._start_run()

    def _stop_record(self):
        if self.worker:
            self.worker.reconnect = False
        if not self.csv_writer:
            return
        name = Path(self.csv_file.name).name
        self.csv_file.close()
        self.csv_file = None
        self.csv_writer = None
        self.pending_events = []
        self.rec_btn.setText("Start recording")
        self.rec_lbl.setText(f"Saved {name} ({self.csv_rows} rows)")
        self._lock_for_recording(False)

    def _lock_for_recording(self, on: bool):
        for w in (self.dir_edit, self.dir_btn, self.name_edit, self.unit_cb,
                  self.median_cb, self.avg_cb, *self.ch_name):
            w.setEnabled(not on)

    # --------------------------------------------------- write settings
    def _apply_settings(self):
        if not self.dev:
            return
        new_types = [cb.currentData() for cb in self.ch_type]
        new_filter = self.filter_cb.currentData()
        cur_filter = self.dev.filter()
        changes = [f"CH{i + 1}: {SENSOR_TYPES[self.types[i]]} → {SENSOR_TYPES[t]}"
                   for i, t in enumerate(new_types) if t != self.types[i]]
        if new_filter != cur_filter:
            changes.append(f"Hardware filter: {FILTERS[cur_filter]} → {FILTERS[new_filter]}")
        if not changes:
            QMessageBox.information(self, APP_NAME, "Logger already matches these settings.")
            return
        msg = ("These settings are saved permanently in the logger's memory:\n\n"
               + "\n".join(changes) + "\n\nWrite them now?")
        if QMessageBox.question(self, APP_NAME, msg) != QMessageBox.Yes:
            return
        try:
            for i, t in enumerate(new_types):
                if t != self.types[i]:
                    self.dev.set_sensor_type(i, t)
                    self.types[i] = t
            if new_filter != cur_filter:
                self.dev.set_filter(new_filter)
        except (LoggerError, OSError, ValueError) as e:
            QMessageBox.critical(self, APP_NAME, f"Write failed:\n{e}")
            return
        self._update_axis_label()
        self._set_limit_suffix()
        self.status.showMessage("Settings written and verified", 5000)

    def closeEvent(self, e):
        self._save_settings()
        self._disconnect()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
