"""Stutter recorder: MangoHud frame logs and a plain-English report.

MangoHud (0.8.x) writes <game>_<date>.csv with one row per frame. Row 1-2 are
system info, row 3 the column names (fps, frametime, cpu_load, gpu_load, ...).
Logging only works while the HUD is shown, so a tiny FPS-only HUD is used.
"""

from __future__ import annotations

import csv
import glob
import os
import statistics
from dataclasses import dataclass, field

LOG_DIR = "~/.local/share/gametune/logs"
START_AFTER_S = 10      # skip the first seconds (loading)
DURATION_S = 1800       # record up to 30 minutes per game start
SPIKE_MIN_MS = 33.0     # a spike is at least this long ...
SPIKE_FACTOR = 3.0      # ... and at least 3x the median frame time


def log_dir() -> str:
    path = os.path.expanduser(LOG_DIR)
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def mangohud_config() -> str:
    return ",".join([
        "fps_only", "position=bottom-right", "font_size=14", "background_alpha=0",
        f"autostart_log={START_AFTER_S}", f"log_duration={DURATION_S}",
        f"output_folder={log_dir()}",
    ])


def is_recorder_env(env: dict[str, str]) -> bool:
    return env.get("MANGOHUD") == "1" and "output_folder=" + os.path.expanduser(LOG_DIR) \
        in env.get("MANGOHUD_CONFIG", "")


def latest_log() -> str | None:
    files = [f for f in glob.glob(os.path.join(os.path.expanduser(LOG_DIR), "*.csv"))
             if not f.endswith("_summary.csv")]
    return max(files, key=os.path.getmtime) if files else None


@dataclass
class Report:
    path: str
    frames: int = 0
    minutes: float = 0.0
    avg_fps: float = 0.0
    low1_fps: float = 0.0
    median_ms: float = 0.0
    spikes: list[dict] = field(default_factory=list)
    causes: list[str] = field(default_factory=list)

    def short(self) -> str:
        return (f"{self.minutes:.1f} min · avg {self.avg_fps:.0f} FPS · "
                f"1% low {self.low1_fps:.0f} · {len(self.spikes)} spikes")


def _f(row: dict, key: str) -> float:
    try:
        return float(row.get(key) or 0)
    except ValueError:
        return 0.0


def read_rows(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    start = next((i for i, l in enumerate(lines) if l.startswith("fps,frametime")), None)
    if start is None:
        raise ValueError("not a MangoHud frame log")
    return list(csv.DictReader(lines[start:]))


def analyze(path: str) -> Report:
    # Drop broken rows: MangoHud sometimes writes one absurd frame time.
    rows = [r for r in read_rows(path) if 0 < _f(r, "frametime") < 5000]
    rep = Report(path=path, frames=len(rows))
    if len(rows) < 30:
        rep.causes.append("Too short to judge: play at least a minute.")
        return rep
    ft = [_f(r, "frametime") for r in rows]
    t0 = _f(rows[0], "elapsed")
    rep.minutes = (_f(rows[-1], "elapsed") - t0) / 60e9
    rep.median_ms = statistics.median(ft)
    rep.avg_fps = 1000 / statistics.fmean(ft)
    worst = sorted(ft, reverse=True)[:max(1, len(ft) // 100)]
    rep.low1_fps = 1000 / statistics.fmean(worst)

    limit = max(SPIKE_MIN_MS, SPIKE_FACTOR * rep.median_ms)
    med = {k: statistics.median(_f(r, k) for r in rows)
           for k in ("cpu_load", "gpu_load", "gpu_core_clock", "cpu_mhz", "swap_used",
                     "cpu_temp", "gpu_temp", "gpu_vram_used")}
    for r in rows:
        if _f(r, "frametime") >= limit:
            rep.spikes.append({
                "at_s": (_f(r, "elapsed") - t0) / 1e9,
                "ms": _f(r, "frametime"),
                **{k: _f(r, k) for k in med},
            })
    rep.causes = _causes(rep, med, rows)
    return rep


def _causes(rep: Report, med: dict, rows: list[dict]) -> list[str]:
    s = rep.spikes
    if not s:
        return ["No stutter found: frame times were steady."]
    out = []
    n = len(s)

    def share(cond) -> float:
        return sum(1 for x in s if cond(x)) / n

    if share(lambda x: x["gpu_load"] >= 95) > 0.5:
        out.append("GPU at full load during most spikes: lower graphics settings.")
    if med["gpu_core_clock"] and share(lambda x: x["gpu_core_clock"] < 0.8 * med["gpu_core_clock"]) > 0.5:
        out.append("GPU clock dropped during spikes: check GPU power/heat.")
    if med["cpu_mhz"] and share(lambda x: x["cpu_mhz"] < 0.8 * med["cpu_mhz"]) > 0.5:
        out.append("CPU clock dropped during spikes: check CPU cooling and power profile.")
    if max(x["cpu_temp"] for x in s) >= 90:
        out.append("CPU reached 90°C or more: possible heat throttling.")
    swap = [_f(r, "swap_used") for r in rows]
    if max(swap) - min(swap) > 0.5:
        out.append("Swap use grew during the game: RAM is short, close other apps.")
    if rep.minutes >= 4:
        first = sum(1 for x in s if x["at_s"] < 120)
        later = n - first
        later_rate = later / max(rep.minutes - 2, 0.1)
        if first / 2 > 2 * later_rate:
            out.append("Most spikes in the first 2 minutes, then fewer: shaders being "
                       "built. Raise the shader cache size and play on: it gets better.")
    if not out:
        out.append("Spikes happen while CPU and GPU load look normal: typical of shader "
                   "building or a background hitch. Try the bigger shader cache, close "
                   "OBS/browsers, and turn off the 2nd screen to compare.")
    per_min = n / max(rep.minutes, 0.1)
    out.insert(0, f"{n} spikes over {limit_text(rep)} ({per_min:.1f} per minute).")
    return out


def limit_text(rep: Report) -> str:
    return f"{max(SPIKE_MIN_MS, SPIKE_FACTOR * rep.median_ms):.0f} ms"


def report_text(rep: Report) -> str:
    lines = [
        f"Log: {os.path.basename(rep.path)}",
        f"Length: {rep.minutes:.1f} min, {rep.frames} frames",
        f"Average: {rep.avg_fps:.0f} FPS · 1% low: {rep.low1_fps:.0f} FPS · "
        f"median frame: {rep.median_ms:.1f} ms",
        "",
        "What it looks like:",
        *[f"  - {c}" for c in rep.causes],
    ]
    if rep.spikes:
        lines += ["", "Worst spikes (time · frame · CPU% · GPU% · GPU MHz · CPU MHz · swap GB):"]
        for x in sorted(rep.spikes, key=lambda x: x["ms"], reverse=True)[:15]:
            m, sec = divmod(int(x["at_s"]), 60)
            lines.append(f"  {m:02d}:{sec:02d} · {x['ms']:6.1f} ms · {x['cpu_load']:3.0f}% · "
                         f"{x['gpu_load']:3.0f}% · {x['gpu_core_clock']:4.0f} · "
                         f"{x['cpu_mhz']:4.0f} · {x['swap_used']:.1f}")
    return "\n".join(lines)
