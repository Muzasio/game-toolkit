"""Tests for the Steam VDF editor and monitor parsing."""

import pytest

from gametune import display, steam

VDF = '''"UserLocalConfigStore"
{
\t"Software"
\t{
\t\t"Valve"
\t\t{
\t\t\t"Steam"
\t\t\t{
\t\t\t\t"apps"
\t\t\t\t{
\t\t\t\t\t"440"
\t\t\t\t\t{
\t\t\t\t\t\t"LaunchOptions"\t\t"-novid"
\t\t\t\t\t}
\t\t\t\t\t"730"
\t\t\t\t\t{
\t\t\t\t\t\t"LastPlayed"\t\t"1"
\t\t\t\t\t\t"cloud"
\t\t\t\t\t\t{
\t\t\t\t\t\t\t"LaunchOptions"\t\t"nested-not-this"
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
\t"apps"
\t{
\t\t"730"\t\t"not a block"
\t}
}
'''


def test_missing_launch_options_reads_empty():
    assert steam.get_launch_options(VDF) == ""
    assert steam.get_launch_options(VDF, "440") == "-novid"
    assert steam.get_launch_options(VDF, "999") is None


def test_insert_then_replace():
    new = steam.set_launch_options(VDF, 'taskset -c 0-5 %command% -name "x y"')
    assert steam.get_launch_options(new) == 'taskset -c 0-5 %command% -name "x y"'
    assert steam.get_launch_options(new, "440") == "-novid"  # other game untouched
    assert len(new.splitlines()) == len(VDF.splitlines()) + 1
    newer = steam.set_launch_options(new, "")
    assert steam.get_launch_options(newer) == ""
    assert len(newer.splitlines()) == len(new.splitlines())


def test_rejects_newline():
    with pytest.raises(ValueError):
        steam.set_launch_options(VDF, "a\n}")


def test_write_refuses_while_steam_runs(monkeypatch):
    monkeypatch.setattr(steam, "steam_running", lambda: True)
    with pytest.raises(RuntimeError):
        steam.write_launch_options("x")


def test_pin_rejects_bad_cores():
    with pytest.raises(ValueError):
        steam.pin(1, "0-5; rm -rf /")


def test_parse_monitors():
    data = {"outputs": [
        {"name": "DP-1", "connected": True, "enabled": True, "priority": 1,
         "currentModeId": "2", "modes": [
             {"id": "1", "refreshRate": 60.0, "size": {"width": 1920, "height": 1080}},
             {"id": "2", "refreshRate": 179.99, "size": {"width": 1920, "height": 1080}}]},
        {"name": "HDMI-A-1", "connected": True, "enabled": False, "priority": 2,
         "currentModeId": "1", "modes": [
             {"id": "1", "refreshRate": 60.0, "size": {"width": 1920, "height": 1080}}]},
        {"name": "DP-2", "connected": False},
    ]}
    mons = display.parse_monitors(data)
    assert [(m.name, m.enabled, m.primary, round(m.hz)) for m in mons] == [
        ("DP-1", True, True, 180), ("HDMI-A-1", False, False, 60)]
    assert display.primary_monitor(mons).name == "DP-1"


def test_set_monitor_rejects_bad_name():
    with pytest.raises(ValueError):
        display.set_monitor("DP-1.disable output.x", False)
