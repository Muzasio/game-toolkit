"""Monitors and KDE compositor settings (KDE Plasma 6, Wayland). No root needed."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass

KWIN_TEARING_DEFAULT = True  # kwin.kcfg: [Compositing] AllowTearing default true


@dataclass
class Monitor:
    name: str
    enabled: bool
    primary: bool
    width: int
    height: int
    hz: float


def _run(args: list[str], timeout: float = 3.0) -> subprocess.CompletedProcess | None:
    if shutil.which(args[0]) is None:
        return None
    try:
        # KDE tools are Qt apps: don't pass on a Qt platform override.
        env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
        return subprocess.run(args, capture_output=True, text=True,
                              timeout=timeout, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None


def parse_monitors(data: dict) -> list[Monitor]:
    mons = []
    for o in data.get("outputs", []):
        if not o.get("connected"):
            continue
        mode = next((m for m in o.get("modes", []) if m.get("id") == o.get("currentModeId")), {})
        size = mode.get("size", {})
        mons.append(Monitor(
            name=o.get("name", "?"),
            enabled=bool(o.get("enabled")),
            primary=o.get("priority") == 1,
            width=int(size.get("width", 0)),
            height=int(size.get("height", 0)),
            hz=float(mode.get("refreshRate", 0)),
        ))
    return mons


def monitors() -> list[Monitor]:
    out = _run(["kscreen-doctor", "-j"])
    if out is None or out.returncode != 0:
        return []
    try:
        return parse_monitors(json.loads(out.stdout))
    except (json.JSONDecodeError, TypeError, ValueError):
        return []


def primary_monitor(mons: list[Monitor] | None = None) -> Monitor | None:
    mons = monitors() if mons is None else mons
    on = [m for m in mons if m.enabled]
    return next((m for m in on if m.primary), on[0] if on else None)


def set_monitor(name: str, on: bool) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("bad monitor name")
    out = _run(["kscreen-doctor", f"output.{name}.{'enable' if on else 'disable'}"])
    if out is None or out.returncode != 0:
        raise RuntimeError((out.stderr.strip() if out else "") or "kscreen-doctor failed")


def tearing_allowed() -> bool | None:
    """KWin [Compositing] AllowTearing; None if KDE tools are missing."""
    out = _run(["kreadconfig6", "--file", "kwinrc", "--group", "Compositing",
                "--key", "AllowTearing", "--default", str(KWIN_TEARING_DEFAULT).lower()])
    if out is None or out.returncode != 0:
        return None
    return out.stdout.strip().lower() == "true"


def set_tearing(on: bool) -> None:
    out = _run(["kwriteconfig6", "--file", "kwinrc", "--group", "Compositing",
                "--key", "AllowTearing", "--type", "bool", "true" if on else "false"])
    if out is None or out.returncode != 0:
        raise RuntimeError("kwriteconfig6 failed")
    # Ask KWin to reload its config (qdbus6 on Arch, qdbus on some distros).
    for tool in ("qdbus6", "qdbus"):
        r = _run([tool, "org.kde.KWin", "/KWin", "reconfigure"])
        if r is not None and r.returncode == 0:
            return
    raise RuntimeError("Saved, but KWin did not reload: log out and in.")
