"""Tests for the read-only checks."""

import os

from gametune import checks


def test_background_apps_sums_processes(tmp_path):
    for pid, comm, kib in [("10", "firefox", 2048), ("11", "firefox", 1024),
                           ("12", "bash", 9999), ("13", "obs", 512)]:
        d = tmp_path / pid
        d.mkdir()
        (d / "comm").write_text(comm + "\n")
        (d / "status").write_text(f"Name:\t{comm}\nVmRSS:\t   {kib} kB\n")
    (tmp_path / "self").mkdir()
    rows = checks.background_apps(str(tmp_path))
    assert rows == [("firefox", "browser", 3.0), ("obs", "recording", 0.5)]


def test_background_apps_ignores_vanished_process(tmp_path):
    (tmp_path / "99").mkdir()  # no comm file: process ended
    assert checks.background_apps(str(tmp_path)) == []


def test_all_checks_runs_on_this_pc():
    items = checks.all_checks()
    keys = [i.key for i in items]
    assert {"x3d_mode", "governor", "power_profile", "memory", "gamemode"} <= set(keys)
    for item in items:
        assert item.status in (checks.OK, checks.WARN, checks.BAD, checks.INFO)


def test_kept_value_missing_file(tmp_path):
    assert checks.kept_x3d_value(os.path.join(tmp_path, "none.rules")) == ""
