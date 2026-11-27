#!/usr/bin/env python3
"""Lifeline: temporary primary/backup internet failover.

Changes route metrics at runtime only (nmcli device modify). Nothing is saved
to your connection profiles (only lifeline_settings.json for UI settings). Closing the app restores the original metrics.

Requires: python-pyqt6 (pacman -S python-pyqt6)
Voice: pre-generated WAVs next to this script, played by the first available of
paplay/aplay/ffplay. No speech synthesis. If a WAV or player is missing: bell only.
Icon: lifeline_icon_512.png next to this script.
"""
import atexit
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                             QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                             QVBoxLayout, QWidget)

PRIMARY_METRIC = 100
BACKUP_METRIC = 600
FAILED_METRIC = 900  # primary pushed behind the backup while it is down

SAY_LOST = "Connection lost"
SAY_BACKUP = "Backup connected"
SAY_RESTORED = "Connection restored"


GREEN, AMBER, GREY = "#5cc28a", "#e5a823", "#7d8088"

STYLE = """
* { font-family: "Noto Sans", "Inter", sans-serif; font-size: 10pt; color: #e8e8ea; }
QWidget#root { background: #0b0c0e; }
QLabel { background: transparent; }
QLabel#title { font-size: 20pt; font-weight: 700; color: #e5a823; }
QLabel#sub { color: #7d8088; }
QLabel#head { color: #b9bbc2; font-size: 9pt; font-weight: 700; letter-spacing: 2px; }
QLabel#hint { color: #7d8088; font-size: 9pt; }
QFrame#card { background: #131416; border: 1px solid #232428; border-radius: 10px; }
QLineEdit, QComboBox, QSpinBox {
    background: #0e0f11; border: 1px solid #2a2b30; border-radius: 8px; padding: 7px 10px;
    selection-background-color: #e5a823; selection-color: #111; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 1px solid #e5a823; }
QComboBox::drop-down, QSpinBox::up-button, QSpinBox::down-button { border: none; width: 18px; }
QComboBox QAbstractItemView { background: #131416; border: 1px solid #2a2b30;
    selection-background-color: #e5a823; selection-color: #111; }
QCheckBox { spacing: 8px; background: transparent; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid #3a3b42; background: #0e0f11; }
QCheckBox::indicator:checked { background: #e5a823; border: 1px solid #e5a823; }
QPushButton { background: #1b1c20; border: 1px solid #2a2b30; border-radius: 8px; padding: 8px 14px; }
QPushButton:hover { background: #24252a; border: 1px solid #e5a823; }
QPushButton#primary { background: #e5a823; border: none; color: #141414; font-weight: 700; padding: 13px; }
QPushButton#primary:hover { background: #f0b93f; }
QPushButton#danger { background: #1b1c20; border: 1px solid #c94a4f; color: #ff7378;
    font-weight: 700; padding: 13px; }
QPushButton#danger:hover { background: #2a1a1b; }
QPlainTextEdit { background: #0e0f11; border: 1px solid #232428; border-radius: 8px;
    padding: 8px; color: #9a9ca4; }
"""


def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:  # noqa: BLE001
        return 1, "", str(e)


def list_interfaces():
    rc, out, _ = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"])
    res = []
    for line in out.splitlines():
        parts = line.split(":")
        if len(parts) >= 3 and parts[2] == "connected" and parts[1] in ("ethernet", "wifi", "gsm", "bridge"):
            res.append(parts[0])
    return res


def get_metric(dev):
    """Current runtime ipv4 route-metric of the device's applied config (-1 = auto)."""
    rc, con, _ = run(["nmcli", "-t", "-g", "GENERAL.CONNECTION", "device", "show", dev])
    if rc == 0 and con:
        rc, out, _ = run(["nmcli", "-t", "-g", "ipv4.route-metric", "connection", "show", con])
        if rc == 0 and out.lstrip("-").isdigit():
            return int(out)
    return -1


def set_metric(dev, metric):
    rc, out, err = run(["nmcli", "device", "modify", dev, "ipv4.route-metric", str(metric)], timeout=25)
    return rc == 0, err or out


def notify(title, body, urgent=False):
    if shutil.which("notify-send"):
        run(["notify-send", "-a", "Lifeline", "-u", "critical" if urgent else "normal",
             "-i", "network-wired", title, body])


def ping_ok(dev, target, timeout_s):
    rc, _, _ = run(["ping", "-I", dev, "-c", "1", "-W", str(timeout_s), target], timeout=timeout_s + 3)
    return rc == 0


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(SCRIPT_DIR, "lifeline_settings.json")
ICON_FILE = os.path.join(SCRIPT_DIR, "lifeline_icon_512.png")
WAV_FOR = {
    SAY_LOST: "connection_lost.wav",
    SAY_BACKUP: "backup_connected.wav",
    SAY_RESTORED: "connection_restored.wav",
}


def load_settings():
    """Saved UI settings, or {} if the file is missing or unreadable."""
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_settings(d):
    try:
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
        os.replace(tmp, SETTINGS_FILE)
        return True
    except Exception:  # noqa: BLE001
        return False


def wav_path(text):
    name = WAV_FOR.get(text)
    if not name:
        return None
    path = os.path.join(SCRIPT_DIR, name)
    return path if os.path.isfile(path) else None


def play_wav(path):
    """Play a WAV with the FIRST available player only. Never tries a second player,
    so audio that played but exited non-zero can't be repeated. True if a player ran."""
    players = (
        ("paplay", ["paplay", path]),
        ("aplay", ["aplay", "-q", path]),
        ("ffplay", ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path]),
    )
    for exe, cmd in players:
        if shutil.which(exe):
            run(cmd, timeout=30)
            return True
    return False


class Speaker:
    """Queued announcements: WAV only. No WAV or no player: bell. No speech synthesis."""

    def __init__(self):
        self.q = queue.Queue()
        self.enabled = True
        threading.Thread(target=self._loop, daemon=True).start()

    def say(self, text):
        if self.enabled:
            self.q.put(text)

    def _loop(self):
        while True:
            text = self.q.get()
            if not self.enabled:
                continue
            wav = wav_path(text)
            if wav and play_wav(wav):
                continue
            sys.stdout.write("\a")
            sys.stdout.flush()
            QApplication.beep()


class Bus(QObject):
    log = pyqtSignal(str)
    status = pyqtSignal(str, str)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("Lifeline")
        if os.path.isfile(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setMinimumWidth(560)
        self.active = False
        self.stop_evt = threading.Event()
        self.orig = {}  # dev -> original metric
        self.failed_over = False
        self.worker = None
        self.speaker = Speaker()
        self.bus = Bus()
        self.bus.log.connect(self._append_log)
        self.bus.status.connect(self._set_status)
        self.saved = load_settings()
        self.want_pri = self._str(self.saved.get("primary"))
        self.want_bak = self._str(self.saved.get("backup"))
        self._loading = True
        self._build()
        self.refresh()
        self._apply_saved()
        self._loading = False
        atexit.register(self.restore)

    # ---------- UI ----------
    @staticmethod
    def _str(v):
        return v if isinstance(v, str) else ""

    @staticmethod
    def _combo_dev(c):
        d = c.currentData()
        return d if isinstance(d, str) and d else c.currentText()

    def _apply_saved(self):
        d = self.saved

        def num(key, spin):
            v = d.get(key)
            if isinstance(v, int) and not isinstance(v, bool):
                spin.setValue(max(spin.minimum(), min(spin.maximum(), v)))

        t = d.get("target")
        if isinstance(t, str) and t.strip():
            self.e_target.setText(t.strip())
        num("interval", self.s_interval)
        num("failures", self.s_fails)
        num("timeout", self.s_timeout)
        for key, box in (("auto_switch_back", self.k_failback), ("notifications", self.k_notify),
                         ("voice", self.k_voice)):
            if isinstance(d.get(key), bool):
                box.setChecked(d[key])

    def _collect(self):
        return {
            "primary": self.want_pri or self._combo_dev(self.c_pri),
            "backup": self.want_bak or self._combo_dev(self.c_bak),
            "target": self.e_target.text().strip(),
            "interval": self.s_interval.value(),
            "failures": self.s_fails.value(),
            "timeout": self.s_timeout.value(),
            "auto_switch_back": self.k_failback.isChecked(),
            "notifications": self.k_notify.isChecked(),
            "voice": self.k_voice.isChecked(),
        }

    def _save(self, *_):
        if getattr(self, "_loading", True):
            return
        save_settings(self._collect())

    def _pick(self, which):
        if self._loading:
            return
        if which == "pri":
            self.want_pri = self._combo_dev(self.c_pri)
        else:
            self.want_bak = self._combo_dev(self.c_bak)
        self._save()

    def _card(self):
        c = QFrame()
        c.setObjectName("card")
        return c

    def _head(self, text):
        h = QLabel(text.upper())
        h.setObjectName("head")
        return h

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 20)
        root.setSpacing(14)

        title = QLabel("Lifeline")
        title.setObjectName("title")
        sub = QLabel("Primary / backup internet failover \u00b7 runtime only, settings are remembered")
        sub.setObjectName("sub")
        root.addWidget(title)
        root.addWidget(sub)

        # status card
        sc = self._card()
        sv = QVBoxLayout(sc)
        sv.setContentsMargins(16, 14, 16, 14)
        sv.addWidget(self._head("Status"))
        sl = QHBoxLayout()
        sv.addLayout(sl)
        self.dot = QLabel("\u25CF")
        self.status_lbl = QLabel("Normal mode (nothing changed)")
        self.status_lbl.setStyleSheet("font-size: 12pt; font-weight: 600; color: #e8e8ea;")
        sl.addWidget(self.dot)
        sl.addWidget(self.status_lbl, 1)
        self.dot.setStyleSheet(f"color: {GREY}; font-size: 14pt;")
        root.addWidget(sc)

        # settings card
        cc = self._card()
        g = QGridLayout(cc)
        g.setContentsMargins(16, 16, 16, 16)
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)
        g.addWidget(self._head("Settings"), 0, 0, 1, 3)
        g.setColumnStretch(1, 1)

        self.c_pri = QComboBox()
        self.c_bak = QComboBox()
        self.e_target = QLineEdit("1.1.1.1")
        self.s_interval = self._spin(1, 120, 5)
        self.s_fails = self._spin(1, 20, 3)
        self.s_timeout = self._spin(1, 10, 2)
        self.k_failback = QCheckBox("Switch back automatically when primary recovers")
        self.k_failback.setChecked(True)
        self.k_notify = QCheckBox("Desktop notifications")
        self.k_notify.setChecked(True)
        self.k_voice = QCheckBox("Voice announcements")
        self.k_voice.setChecked(True)
        self.flag_failback = True
        self.flag_notify = True
        self.k_failback.toggled.connect(lambda v: setattr(self, "flag_failback", v))
        self.k_notify.toggled.connect(lambda v: setattr(self, "flag_notify", v))
        self.k_voice.toggled.connect(lambda v: setattr(self.speaker, "enabled", v))
        self.c_pri.activated.connect(lambda _i: self._pick("pri"))
        self.c_bak.activated.connect(lambda _i: self._pick("bak"))
        self.e_target.editingFinished.connect(self._save)
        self.e_target.textChanged.connect(self._save)
        for w in (self.s_interval, self.s_fails, self.s_timeout):
            w.valueChanged.connect(self._save)
            w.editingFinished.connect(self._save)
        for w in (self.k_failback, self.k_notify, self.k_voice):
            w.toggled.connect(self._save)
        btn_ref = QPushButton("Refresh")
        btn_ref.clicked.connect(self.refresh)

        rows = [("Primary interface", self.c_pri), ("Backup interface", self.c_bak),
                ("Ping target", self.e_target), ("Check every (s)", self.s_interval),
                ("Failures before switch", self.s_fails), ("Ping timeout (s)", self.s_timeout)]
        for i, (t, w) in enumerate(rows):
            g.addWidget(QLabel(t), i + 1, 0)
            g.addWidget(w, i + 1, 1)
        g.addWidget(btn_ref, 1, 2, 2, 1)
        g.addWidget(self.k_failback, 7, 0, 1, 3)
        g.addWidget(self.k_notify, 8, 0, 1, 3)
        g.addWidget(self.k_voice, 9, 0, 1, 3)
        root.addWidget(cc)

        self.btn = QPushButton("Start backup mode")
        self.btn.setObjectName("primary")
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.clicked.connect(self.toggle)
        root.addWidget(self.btn)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(160)
        mono = QFont("monospace")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(9)
        self.log.setFont(mono)
        lc = self._card()
        lv = QVBoxLayout(lc)
        lv.setContentsMargins(16, 14, 16, 14)
        lv.addWidget(self._head("Activity"))
        lv.addWidget(self.log, 1)
        root.addWidget(lc, 1)

    def _spin(self, lo, hi, val):
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setValue(val)
        return s

    # ---------- thread-safe UI helpers ----------
    def logmsg(self, msg):
        self.bus.log.emit(msg)

    def setstatus(self, s, color=GREY):
        self.bus.status.emit(s, color)

    def _append_log(self, msg):
        self.log.appendPlainText(time.strftime("%H:%M:%S ") + msg)

    def _set_status(self, s, color):
        self.status_lbl.setText(s)
        self.dot.setStyleSheet(f"color: {color}; font-size: 14pt;")

    # ---------- logic ----------
    def refresh(self):
        devs = list_interfaces()
        cur_p = self.want_pri or self._combo_dev(self.c_pri)
        cur_b = self.want_bak or self._combo_dev(self.c_bak)
        for c, cur, dflt in ((self.c_pri, cur_p, 0), (self.c_bak, cur_b, 1)):
            c.clear()
            for d in devs:
                c.addItem(d, d)
            if cur in devs:
                c.setCurrentIndex(devs.index(cur))
            elif cur:
                # saved device not connected: keep it visible, marked, never wiped
                c.addItem(f"{cur} (not connected)", cur)
                c.setCurrentIndex(c.count() - 1)
            elif len(devs) > dflt:
                c.setCurrentIndex(dflt)
        self.logmsg("Connected interfaces: " + (", ".join(devs) or "none found"))

    def toggle(self):
        if self.active:
            self.stop()
        else:
            self.start()

    def _set_button(self, running):
        self.btn.setText("Stop and restore normal mode" if running else "Start backup mode")
        self.btn.setObjectName("danger" if running else "primary")
        self.btn.style().unpolish(self.btn)
        self.btn.style().polish(self.btn)

    def start(self):
        pri, bak = self._combo_dev(self.c_pri), self._combo_dev(self.c_bak)
        missing = [d for d in (pri, bak) if d and d not in list_interfaces()]
        if missing:
            QMessageBox.critical(self, "Lifeline", "Not connected: " + ", ".join(missing))
            return
        if not pri or not bak or pri == bak:
            QMessageBox.critical(self, "Lifeline", "Pick two different connected interfaces.")
            return
        self.orig = {pri: get_metric(pri), bak: get_metric(bak)}
        ok1, e1 = set_metric(pri, PRIMARY_METRIC)
        ok2, e2 = set_metric(bak, BACKUP_METRIC)
        if not (ok1 and ok2):
            self.logmsg("Failed to set metrics: " + (e1 or e2))
            self.restore()
            return
        self.active = True
        self.failed_over = False
        self.stop_evt.clear()
        self._set_button(True)
        self.setstatus(f"BACKUP MODE: {pri} primary, {bak} fallback", GREEN)
        self.logmsg(f"Metrics set: {pri}={PRIMARY_METRIC}, {bak}={BACKUP_METRIC} (runtime only)")
        cfg = (pri, bak, self.e_target.text().strip() or "1.1.1.1", max(1, self.s_interval.value()),
               max(1, self.s_fails.value()), max(1, self.s_timeout.value()))
        self.worker = threading.Thread(target=self.watch, args=cfg, daemon=True)
        self.worker.start()

    def watch(self, pri, bak, target, interval, need_fails, tmo):
        fails = 0
        while not self.stop_evt.is_set():
            ok = ping_ok(pri, target, tmo)
            if self.stop_evt.is_set():
                break
            if ok:
                fails = 0
                if self.failed_over and self.flag_failback:
                    set_metric(pri, PRIMARY_METRIC)
                    self.failed_over = False
                    self.setstatus(f"BACKUP MODE: {pri} primary (recovered)", GREEN)
                    self.logmsg(f"{pri} is back, switched back to primary")
                    self.speaker.say(SAY_RESTORED)
                    if self.flag_notify:
                        notify("Primary connection restored", f"Back on {pri}")
            else:
                fails += 1
                self.logmsg(f"Ping via {pri} failed ({fails}/{need_fails})")
                if fails >= need_fails and not self.failed_over:
                    set_metric(pri, FAILED_METRIC)
                    self.failed_over = True
                    self.setstatus(f"FAILED OVER to {bak}", AMBER)
                    self.logmsg(f"Primary {pri} is down, traffic now via {bak}")
                    self.speaker.say(SAY_LOST)
                    self.speaker.say(SAY_BACKUP)
                    if self.flag_notify:
                        notify("Primary connection failed", f"Switched to backup ({bak})", urgent=True)
            self.stop_evt.wait(interval)

    def stop(self):
        self.stop_evt.set()
        self.restore()
        self.active = False
        self._set_button(False)
        self.setstatus("Normal mode (original settings restored)", GREY)

    def restore(self):
        for dev, m in list(self.orig.items()):
            ok, err = set_metric(dev, m)
            self.logmsg(f"Restored {dev} metric to {m}" if ok else f"Could not restore {dev}: {err}")
        self.orig = {}

    def closeEvent(self, ev):
        self._loading = False
        self._save()
        self.stop_evt.set()
        self.speaker.enabled = False
        self.restore()
        ev.accept()


def main():
    if not shutil.which("nmcli"):
        raise SystemExit("nmcli (NetworkManager) not found")
    app = QApplication(sys.argv)
    app.setApplicationName("lifeline")
    # Wayland: taskbar matches lifeline.desktop - but only if that file is
    # installed, otherwise xdg-desktop-portal registration can block startup.
    _desktop_dirs = [
        os.path.expanduser("~/.local/share/applications"),
        "/usr/local/share/applications",
        "/usr/share/applications",
    ]
    if any(os.path.isfile(os.path.join(d, "lifeline.desktop")) for d in _desktop_dirs):
        app.setDesktopFileName("lifeline")
    app.setStyleSheet(STYLE)
    if os.path.isfile(ICON_FILE):
        app.setWindowIcon(QIcon(ICON_FILE))
    w = Window()
    w.show()
    signal.signal(signal.SIGINT, lambda *_: w.close())
    signal.signal(signal.SIGTERM, lambda *_: w.close())
    tick = QTimer()  # lets Python signal handlers run while Qt loops
    tick.start(300)
    tick.timeout.connect(lambda: None)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
