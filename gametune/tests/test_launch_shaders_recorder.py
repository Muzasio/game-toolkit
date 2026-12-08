"""Tests for launch-option parts, shader cache settings and the stutter report."""

import os

import pytest

from gametune import checks, launch, recorder, shaders, steam


# --- launch options -----------------------------------------------------------
@pytest.mark.parametrize("text", [
    "",
    "%command%",
    "-novid -high",
    "%command% -novid",
    "FOO=1 taskset -c 0-5,12-17 mangohud gamescope -W 1920 -H 1080 -r 180 -f -- %command% -novid",
])
def test_parse_render_round_trip(text):
    out = launch.render(launch.parse(text))
    assert launch.render(launch.parse(out)) == out
    if "-novid" in text:
        assert "%command% -novid" in out


def test_parse_parts():
    lo = launch.parse("A=1 taskset -c 0-5 gamemoderun gamescope -f -- %command% -x")
    assert lo.env == {"A": "1"}
    assert lo.taskset == "0-5"
    assert lo.extra == ["gamemoderun"]
    assert lo.gamescope == ["-f"]
    assert lo.suffix == " -x"


def test_flags_keep_user_text(monkeypatch):
    monkeypatch.setattr(steam, "cache_cores", lambda: "0-5,12-17")
    start = "%command% -framefix -setfps 180"
    a = checks.set_launch_flag(start, "core_lock", True)
    assert a == "taskset -c 0-5,12-17 %command% -framefix -setfps 180"
    b = checks.set_launch_flag(a, "wayland", True)
    assert b.startswith("SDL_VIDEO_DRIVER=wayland SDL_VIDEODRIVER=wayland taskset")
    c = checks.set_launch_flag(b, "recorder", True)
    flags = checks.launch_flags(launch.parse(c))
    assert flags == {"core_lock": True, "gamescope": False, "wayland": True, "recorder": True}
    d = checks.set_launch_flag(checks.set_launch_flag(checks.set_launch_flag(
        c, "recorder", False), "wayland", False), "core_lock", False)
    assert d == "%command% -framefix -setfps 180"


def test_bad_quotes_refused():
    with pytest.raises(ValueError):
        launch.parse('FOO="x %command%')


# --- shader cache -------------------------------------------------------------
def test_global_limit_write_read_remove(tmp_path):
    f = str(tmp_path / "env.d" / "x.conf")
    assert shaders.global_limit(f) is None
    shaders.set_global_limit(shaders.BIG_SIZE, f)
    assert shaders.global_limit(f) == shaders.BIG_SIZE
    shaders.set_global_limit(None, f)
    assert not os.path.exists(f)
    with pytest.raises(ValueError):
        shaders.set_global_limit(-1, f)


def test_clear_refuses_odd_folder(tmp_path):
    with pytest.raises(ValueError):
        shaders.clear_nvidia_cache(str(tmp_path))          # outside home / no GLCache
    with pytest.raises(ValueError):
        shaders.clear_nvidia_cache(os.path.expanduser("~"))


def test_human():
    assert shaders.human(1_100_000_000) == "1.1 GB"
    assert shaders.human(802_700_000) == "802.7 MB"


# --- stutter report -----------------------------------------------------------
def write_log(path, frametimes, gpu=50, swap=1.0):
    lines = ["os,cpu", "X,Y",
             "fps,frametime,cpu_load,cpu_power,gpu_load,cpu_temp,gpu_temp,gpu_core_clock,"
             "gpu_mem_clock,gpu_vram_used,gpu_power,ram_used,swap_used,process_rss,cpu_mhz,elapsed"]
    t = 0
    for ft in frametimes:
        t += int(ft * 1e6)
        lines.append(f"{1000/ft},{ft},30,0,{gpu},60,50,2800,10000,5,90,12,{swap},0,5000,{t}")
    path.write_text("\n".join(lines) + "\n")
    return str(path)


def test_steady_log(tmp_path):
    rep = recorder.analyze(write_log(tmp_path / "a.csv", [5.0] * 2000))
    assert rep.spikes == []
    assert round(rep.avg_fps) == 200
    assert "No stutter" in rep.causes[0]


def test_spikes_found(tmp_path):
    fts = ([5.0] * 500 + [135.0]) * 6
    rep = recorder.analyze(write_log(tmp_path / "b.csv", fts))
    assert len(rep.spikes) == 6
    assert rep.spikes[0]["ms"] == 135.0
    assert "6 spikes" in rep.causes[0]
    assert "135.0 ms" in recorder.report_text(rep)


def test_bogus_row_ignored(tmp_path):
    rep = recorder.analyze(write_log(tmp_path / "c.csv", [5.0] * 100 + [2.05e7] + [5.0] * 100))
    assert rep.frames == 200 and rep.spikes == []


def test_not_a_log(tmp_path):
    p = tmp_path / "d.csv"
    p.write_text("hello\n")
    with pytest.raises(ValueError):
        recorder.analyze(str(p))
