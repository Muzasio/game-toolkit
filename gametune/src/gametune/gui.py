"""gametune window: shows gaming settings and lets you change them."""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QStatusBar, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from . import checks, display, lagwatch, recorder, shaders, steam

HELPER = "/usr/local/libexec/gametune-helper"
COLORS = {checks.OK: "#3fb950", checks.WARN: "#d29922",
          checks.BAD: "#f85149", checks.INFO: "#8b949e"}
REFRESH_MS = 3000
GROUPS = ("System", "Display", "CS2", "Network")
ROOT_KEYS = ("x3d_mode", "governor")


def helper_ready() -> bool:
    try:
        st = os.stat(HELPER)
    except OSError:
        return False
    # Root-owned and not writable by others, so pkexec runs trusted code.
    return st.st_uid == 0 and not st.st_mode & 0o022 and os.access(HELPER, os.X_OK)


class Row:
    """Widgets for one setting."""

    def __init__(self, grid: QGridLayout, r: int, win: "MainWindow") -> None:
        self.dot = QLabel("●")
        self.label = QLabel()
        self.label.setFont(QFont(self.label.font().family(), weight=QFont.Bold))
        self.value = QLabel()
        self.value.setWordWrap(True)
        self.value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: palette(placeholder-text);")
        self.combo = QComboBox()
        self.apply = QPushButton("Apply")
        self.keep = QCheckBox("Keep after reboot")
        self.item: checks.Item | None = None
        for col, w in enumerate((self.dot, self.label, self.value, self.combo,
                                 self.apply, self.keep)):
            grid.addWidget(w, r * 2, col)
        grid.addWidget(self.hint, r * 2 + 1, 1, 1, 5)
        # Stop live refresh from resetting a choice the user has not applied yet.
        self.combo.activated.connect(lambda _i: self.combo.setProperty("touched", True))
        self.apply.clicked.connect(lambda: win.apply(self))
        self.keep.clicked.connect(lambda on: win.keep(self, on))

    def update(self, item: checks.Item, can_root: bool) -> None:
        self.item = item
        self.dot.setStyleSheet(f"color: {COLORS[item.status]}; font-size: 16px;")
        self.label.setText(item.label)
        self.value.setText(item.value)
        self.hint.setText(item.hint)
        settable = bool(item.options)
        enabled = settable and (can_root or item.key not in ROOT_KEYS)
        self.combo.setVisible(settable)
        self.apply.setVisible(settable)
        if settable and not self.combo.view().isVisible():
            if [self.combo.itemText(i) for i in range(self.combo.count())] != item.options:
                self.combo.clear()
                self.combo.addItems(item.options)
            show = item.selected or item.value
            if show in item.options and not self.combo.property("touched"):
                self.combo.setCurrentText(show)
        self.combo.setEnabled(enabled)
        self.apply.setEnabled(enabled)
        self.keep.setVisible(item.key == "x3d_mode")
        self.keep.setEnabled(can_root)
        self.keep.setChecked(bool(item.kept))
        if item.kept:
            self.keep.setToolTip(f"Set to '{item.kept}' at every boot.")

    def choice(self) -> tuple[str, str]:
        label = self.combo.currentText()
        return label, (self.item.values.get(label, label) if self.item else label)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("gametune")
        self.resize(1000, 1000)
        self.proc: QProcess | None = None
        self.can_root = helper_ready()
        self.rows: dict[str, Row] = {}
        self.keys: list[str] = []

        central = QWidget()
        layout = QVBoxLayout(central)

        self.settings = QWidget()
        self.settings_layout = QVBoxLayout(self.settings)
        self.settings_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.settings)
        layout.addWidget(scroll, 3)

        apps_box = QGroupBox("Background apps (close them while you play)")
        apps_layout = QVBoxLayout(apps_box)
        self.apps = QTableWidget(0, 3)
        self.apps.setHorizontalHeaderLabels(["App", "Type", "RAM (about)"])
        self.apps.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.apps.verticalHeader().setVisible(False)
        self.apps.setEditTriggers(QTableWidget.NoEditTriggers)
        self.apps.setMaximumHeight(140)
        apps_layout.addWidget(self.apps)
        layout.addWidget(apps_box, 0)

        bottom = QHBoxLayout()
        self.auto = QCheckBox("Live refresh")
        # Off by default: polling nvidia-smi while a game runs can cause small hitches.
        self.auto.setChecked(False)
        self.auto.setToolTip("Refresh every 3 s. Leave off while playing.")
        kde = QPushButton("KDE display settings")
        kde.clicked.connect(lambda: QProcess.startDetached("systemsettings", ["kcm_kscreen"]))
        refresh = QPushButton("Refresh now")
        refresh.clicked.connect(self.refresh)
        bottom.addWidget(self.auto)
        bottom.addStretch(1)
        bottom.addWidget(kde)
        bottom.addWidget(refresh)
        layout.addLayout(bottom)

        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        if not self.can_root:
            self.statusBar().showMessage(
                f"X3D mode and CPU governor are read-only: helper not installed at {HELPER} "
                "(see README).")

        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.auto.isChecked() and self.refresh())
        self.timer.start(REFRESH_MS)
        self.refresh()

    def _build(self, items: list[checks.Item]) -> None:
        """(Re)create the group boxes when the list of settings changes."""
        while self.settings_layout.count():
            w = self.settings_layout.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.rows = {}
        for group in GROUPS:
            group_items = [i for i in items if i.group == group]
            if not group_items:
                continue
            box = QGroupBox(group)
            grid = QGridLayout(box)
            grid.setColumnStretch(2, 1)
            for r, item in enumerate(group_items):
                self.rows[item.key] = Row(grid, r, self)
            self.settings_layout.addWidget(box)
        self.settings_layout.addStretch(1)
        self.keys = [i.key for i in items]

    def refresh(self) -> None:
        items = checks.all_checks()
        if [i.key for i in items] != self.keys:
            self._build(items)
        for item in items:
            self.rows[item.key].update(item, self.can_root)

        apps = checks.background_apps()
        self.apps.setRowCount(len(apps))
        for r, (name, kind, mib) in enumerate(apps):
            ram = QTableWidgetItem(f"{mib / 1024:.1f} GiB" if mib >= 1024 else f"{mib:.0f} MiB")
            if mib >= 1024:
                ram.setForeground(QColor(COLORS[checks.WARN]))
            for c, cell in enumerate((QTableWidgetItem(name), QTableWidgetItem(kind), ram)):
                self.apps.setItem(r, c, cell)

    # --- changes -------------------------------------------------------
    def _msg(self, text: str, ms: int = 10000) -> None:
        self.statusBar().showMessage(text, ms)

    def _after_change(self) -> None:
        for row in self.rows.values():
            row.combo.setProperty("touched", False)
        self.refresh()

    def _start(self, program: str, args: list[str], what: str) -> None:
        if self.proc is not None:
            self._msg("Busy: wait for the last change to finish.")
            return
        self.proc = QProcess(self)
        self.proc.setProgram(program)
        self.proc.setArguments(args)
        self.proc.finished.connect(lambda code, _s: self._done(code, what))
        self._msg(f"Applying: {what} …", 0)
        self.proc.start()

    def _done(self, code: int, what: str) -> None:
        proc, self.proc = self.proc, None
        err = bytes(proc.readAllStandardError()).decode(errors="replace").strip()
        if code == 0:
            self._msg(f"OK: {what}")
        elif code in (126, 127) and not err:
            self._msg("Cancelled: password prompt closed.")
        else:
            self._msg(f"Failed: {what}: {err or f'exit {code}'}", 0)
        self._after_change()

    def _now(self, func, what: str) -> None:
        """Run a quick change in this process and report it."""
        try:
            extra = func()
        except (OSError, RuntimeError, ValueError) as exc:
            self._msg(f"Failed: {what}: {exc}", 0)
        else:
            self._msg(f"OK: {what}{extra or ''}")
        self._after_change()

    def apply(self, row: Row) -> None:
        if row.item is None:
            return
        key = row.item.key
        label, value = row.choice()
        if key == "power_profile":
            self._start("powerprofilesctl", ["set", value], f"power profile = {value}")
        elif key == "x3d_mode" and row.keep.isChecked():
            self._start("pkexec", [HELPER, "keep", "x3d_mode", value],
                        f"X3D mode = {value} (kept after reboot)")
        elif key in ROOT_KEYS:
            self._start("pkexec", [HELPER, "set", key, value], f"{key} = {value}")
        elif key.startswith("screen:"):
            name = key.split(":", 1)[1]
            self._now(lambda: display.set_monitor(name, value == "on"),
                      f"screen {name} {value}")
        elif key == "tearing":
            self._now(lambda: display.set_tearing(value == "on"), f"allow tearing {value}")
        elif key == "cs2_lock":
            pid = steam.game_pid("cs2")
            if pid is None:
                self._msg("CS2 is not running.")
                return
            self._now(lambda: steam.pin(pid, value), f"CS2 locked to cores {value}")
        elif key == "cs2_launch":
            QGuiApplication.clipboard().setText(steam.read_launch_options() or "")
            self._msg("Launch options copied.")
        elif key.startswith("launch:"):
            flag = key.split(":", 1)[1]
            try:
                new = checks.set_launch_flag(steam.read_launch_options() or "", flag,
                                             value == "on")
            except ValueError as exc:
                self._msg(f"Failed: {exc}", 0)
                return
            self.set_launch(f"{row.item.label} {value}", new)
        elif key == "shader_limit":
            size = shaders.BIG_SIZE if value.startswith("12") else None
            self._now(lambda: shaders.set_global_limit(size),
                      f"shader cache = {value}. Log out and back in to use it")
        elif key == "shader_clear":
            self.clear_shaders()
        elif key == "lagwatch":
            self.lag_action(value)
        elif key == "recording":
            if value == "open folder":
                QDesktopServices.openUrl(QUrl.fromLocalFile(recorder.log_dir()))
            else:
                self.show_report()

    def set_launch(self, what: str, value: str) -> None:
        if steam.steam_running():
            QGuiApplication.clipboard().setText(value)
            self._msg("Steam is open, so the new launch options were copied. Paste them in "
                      "Steam: CS2 > Properties > Launch Options (or close Steam and Apply).", 0)
            return
        self._now(lambda: f" (backup: {os.path.basename(steam.write_launch_options(value))})",
                  what)

    def clear_shaders(self) -> None:
        if steam.game_pid("cs2") is not None:
            self._msg("Close CS2 first.")
            return
        folder = shaders.nvidia_cache_dir()
        ok = QMessageBox.question(
            self, "Clear shader cache",
            f"Delete everything in\n{folder}?\n\nGames rebuild their shaders on the next "
            "start, so the first matches stutter.")
        if ok != QMessageBox.Yes:
            return
        self._now(lambda: f" ({shaders.human(shaders.clear_nvidia_cache())} freed)",
                  "shader cache cleared")

    def lag_action(self, value: str) -> None:
        if value == "start":
            if lagwatch.running_pid() is not None:
                self._msg("Lag watch is already running.")
            elif QProcess.startDetached(sys.executable, ["-m", "gametune", "--lag"])[0]:
                self._msg("Lag watch started. Play a match, then choose 'stop'.")
            else:
                self._msg("Failed: could not start the lag watch.", 0)
            QTimer.singleShot(1000, self._after_change)
        elif value == "stop":
            self._msg("Lag watch stopped." if lagwatch.stop_running() else "Not running.")
            QTimer.singleShot(1500, self._after_change)
        elif value == "open folder":
            QDesktopServices.openUrl(QUrl.fromLocalFile(lagwatch.log_dir()))
        else:
            path = lagwatch.latest_log()
            if not path:
                self._msg("No lag watch yet.")
                return
            try:
                text = lagwatch.report_text(lagwatch.analyze(path))
            except (OSError, ValueError) as exc:
                self._msg(f"Failed: {exc}", 0)
                return
            self.text_dialog("Lag report (network)", text)

    def show_report(self) -> None:
        path = recorder.latest_log()
        if not path:
            self._msg("No recording yet.")
            return
        try:
            text = recorder.report_text(recorder.analyze(path))
        except (OSError, ValueError) as exc:
            self._msg(f"Failed: {exc}", 0)
            return
        self.text_dialog("Stutter report", text)

    def text_dialog(self, title: str, text: str) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(760, 520)
        lay = QVBoxLayout(dlg)
        box = QPlainTextEdit(text)
        box.setReadOnly(True)
        box.setFont(QFont("monospace"))
        lay.addWidget(box)
        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        dlg.exec()

    def keep(self, row: Row, on: bool) -> None:
        if on:
            _label, value = row.choice()
            self._start("pkexec", [HELPER, "keep", "x3d_mode", value],
                        f"X3D mode = {value} (kept after reboot)")
        else:
            self._start("pkexec", [HELPER, "unkeep", "x3d_mode"],
                        "X3D mode no longer set at boot")


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("gametune")
    app.setDesktopFileName("gametune")
    win = MainWindow()
    win.show()
    return app.exec()
