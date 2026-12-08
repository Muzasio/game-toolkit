#!/usr/bin/python3 -I
"""gametune root helper.

Installed root-owned at /usr/local/libexec/gametune-helper and run only
through pkexec. It changes a small fixed list of settings and checks every
value against an allow-list. Standard library only.

Usage:
  gametune-helper set x3d_mode cache|frequency
  gametune-helper set governor <one of scaling_available_governors>
  gametune-helper keep x3d_mode cache|frequency   (set now + after reboot)
  gametune-helper unkeep x3d_mode                 (stop setting it at boot)
"""

from __future__ import annotations

import glob
import os
import sys
import tempfile

SETTINGS = {
    "x3d_mode": {
        "glob": "sys/bus/platform/drivers/amd_x3d_vcache/*/amd_x3d_mode",
        "values": ("cache", "frequency"),
    },
    "governor": {
        "glob": "sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_governor",
        "values_file": "sys/devices/system/cpu/cpu0/cpufreq/scaling_available_governors",
    },
}
X3D_RULE = "etc/udev/rules.d/90-gametune-x3d.rules"


class HelperError(Exception):
    pass


def allowed_values(key: str, root: str = "/") -> tuple[str, ...]:
    spec = SETTINGS.get(key)
    if spec is None:
        raise HelperError(f"unknown setting: {key!r}")
    if "values" in spec:
        return spec["values"]
    try:
        with open(os.path.join(root, spec["values_file"]), encoding="ascii") as fh:
            return tuple(fh.read().split())
    except OSError as exc:
        raise HelperError(f"cannot read allowed values for {key}") from exc


def targets(key: str, root: str = "/") -> list[str]:
    sys_dir = os.path.realpath(os.path.join(root, "sys"))
    paths = []
    for path in sorted(glob.glob(os.path.join(root, SETTINGS[key]["glob"]))):
        real = os.path.realpath(path)
        if not real.startswith(sys_dir + os.sep):
            raise HelperError(f"refusing path outside /sys: {path}")
        paths.append(real)
    if not paths:
        raise HelperError(f"{key} is not available on this system")
    return paths


def set_value(key: str, value: str, root: str = "/") -> int:
    if value not in allowed_values(key, root):
        raise HelperError(f"value {value!r} not allowed for {key}")
    paths = targets(key, root)
    for path in paths:
        with open(path, "w", encoding="ascii") as fh:
            fh.write(value)
    return len(paths)


def rule_text(value: str) -> str:
    return (
        "# Written by gametune: set the AMD X3D cache mode at boot.\n"
        'ACTION=="add|bind", SUBSYSTEM=="platform", DRIVER=="amd_x3d_vcache", '
        f'ATTR{{amd_x3d_mode}}="{value}"\n'
    )


def keep_x3d(value: str, root: str = "/") -> None:
    set_value("x3d_mode", value, root)
    rule = os.path.join(root, X3D_RULE)
    folder = os.path.dirname(rule)
    os.makedirs(folder, mode=0o755, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".gametune-")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(rule_text(value))
        os.chmod(tmp, 0o644)
        os.replace(tmp, rule)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def unkeep_x3d(root: str = "/") -> None:
    try:
        os.unlink(os.path.join(root, X3D_RULE))
    except FileNotFoundError:
        pass


def run(argv: list[str], root: str = "/") -> str:
    if len(argv) == 3 and argv[0] == "set":
        count = set_value(argv[1], argv[2], root)
        return f"{argv[1]} = {argv[2]} ({count} file(s))"
    if len(argv) == 3 and argv[0] == "keep" and argv[1] == "x3d_mode":
        keep_x3d(argv[2], root)
        return f"x3d_mode = {argv[2]}, kept after reboot"
    if len(argv) == 2 and argv[0] == "unkeep" and argv[1] == "x3d_mode":
        unkeep_x3d(root)
        return "x3d_mode no longer set at boot"
    raise HelperError("usage: set KEY VALUE | keep x3d_mode VALUE | unkeep x3d_mode")


def main() -> int:
    if os.geteuid() != 0:
        print("gametune-helper: must run as root (through pkexec)", file=sys.stderr)
        return 1
    try:
        print(run(sys.argv[1:]))
    except (HelperError, OSError) as exc:
        print(f"gametune-helper: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
