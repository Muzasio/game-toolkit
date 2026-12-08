"""Tests for the root helper, run against a fake /sys in a temp folder."""

import os

import pytest

from gametune import checks, helper


def make(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    return path


@pytest.fixture
def fake_root(tmp_path):
    root = str(tmp_path)
    make(root, "sys/bus/platform/drivers/amd_x3d_vcache/AMDI0101:00/amd_x3d_mode", "frequency\n")
    for n in (0, 1):
        make(root, f"sys/devices/system/cpu/cpu{n}/cpufreq/scaling_governor", "powersave\n")
    make(root, "sys/devices/system/cpu/cpu0/cpufreq/scaling_available_governors",
         "performance powersave\n")
    return root


def read(root, rel):
    with open(os.path.join(root, rel)) as fh:
        return fh.read()


def test_set_x3d(fake_root):
    assert "cache" in helper.run(["set", "x3d_mode", "cache"], fake_root)
    assert read(fake_root, "sys/bus/platform/drivers/amd_x3d_vcache/AMDI0101:00/amd_x3d_mode") == "cache"


def test_set_governor_all_cpus(fake_root):
    assert helper.set_value("governor", "performance", fake_root) == 2
    for n in (0, 1):
        assert read(fake_root, f"sys/devices/system/cpu/cpu{n}/cpufreq/scaling_governor") == "performance"


@pytest.mark.parametrize("argv", [
    ["set", "x3d_mode", "turbo"],
    ["set", "x3d_mode", "cache\nfrequency"],
    ["set", "governor", "schedutil"],
    ["set", "swappiness", "10"],
    ["set", "../../etc/passwd", "x"],
    ["keep", "governor", "performance"],
    ["rm", "-rf"],
    [],
])
def test_rejects_bad_input(fake_root, argv):
    with pytest.raises(helper.HelperError):
        helper.run(argv, fake_root)


def test_refuses_symlink_out_of_sys(fake_root, tmp_path):
    outside = make(str(tmp_path), "elsewhere/secret", "x")
    link = os.path.join(fake_root, "sys/devices/system/cpu/cpu2/cpufreq")
    os.makedirs(os.path.dirname(link))
    os.symlink(os.path.dirname(outside), link)
    os.rename(outside, os.path.join(os.path.dirname(outside), "scaling_governor"))
    with pytest.raises(helper.HelperError):
        helper.set_value("governor", "performance", fake_root)


def test_missing_driver(tmp_path):
    with pytest.raises(helper.HelperError):
        helper.set_value("x3d_mode", "cache", str(tmp_path))


def test_keep_and_unkeep(fake_root):
    helper.run(["keep", "x3d_mode", "cache"], fake_root)
    rule = os.path.join(fake_root, helper.X3D_RULE)
    assert oct(os.stat(rule).st_mode & 0o777) == "0o644"
    assert checks.kept_x3d_value(rule) == "cache"
    helper.run(["unkeep", "x3d_mode"], fake_root)
    assert not os.path.exists(rule)
    assert checks.kept_x3d_value(rule) == ""
    helper.run(["unkeep", "x3d_mode"], fake_root)  # second time is fine


def test_main_needs_root(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert helper.main() == 1
