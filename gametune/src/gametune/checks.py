"""Read-only checks of the system settings that matter for gaming.

Nothing here needs root and nothing here changes the system.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
from dataclasses import dataclass, field

OK, WARN, BAD, INFO = "ok", "warn", "bad", "info"

X3D_GLOB = "/sys/bus/platform/drivers/amd_x3d_vcache/*/amd_x3d_mode"
GOV_GLOB = "/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_governor"
GOV_AVAIL = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_available_governors"
X3D_RULE = "/etc/udev/rules.d/90-gametune-x3d.rules"
POWER_PROFILES = ("performance", "balanced", "power-saver")

# Programs that often eat RAM, CPU or GPU time while a game runs.
HEAVY_APPS = {
    "firefox": "browser",
    "msedge": "browser",
    "chrome": "browser",
    "chromium": "browser",
    "brave": "browser",
    "opera": "browser",
    "vivaldi-bin": "browser",
    "obs": "recording",
    "Discord": "chat",
    "discord": "chat",
    "electron": "app",
    "code": "editor",
    "blender": "3D app",
    "ollama": "AI model",
}


@dataclass
class Item:
    key: str
    label: str
    value: str
    status: str
    hint: str = ""
    options: list[str] = field(default_factory=list)  # empty = read-only
    kept: str = ""  # value saved to apply after reboot ("" = none)
    group: str = "System"
    values: dict[str, str] = field(default_factory=dict)  # option label -> real value
    selected: str = ""  # option to show in the list ("" = value)


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="ascii", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _run(args: list[str], timeout: float = 2.0) -> str | None:
    if shutil.which(args[0]) is None:
        return None
    try:
        out = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def kept_x3d_value(rule_path: str = X3D_RULE) -> str:
    """Return the X3D mode saved in the udev rule, or "" if none."""
    text = _read(rule_path) or ""
    for mode in ("cache", "frequency"):
        if f'ATTR{{amd_x3d_mode}}="{mode}"' in text:
            return mode
    return ""


def x3d_mode() -> Item:
    paths = sorted(glob.glob(X3D_GLOB))
    value = _read(paths[0]) if paths else None
    if value is None:
        return Item("x3d_mode", "X3D cache mode", "not found", INFO,
                    "No X3D CPU, or the amd_x3d_vcache driver is not loaded.")
    item = Item("x3d_mode", "X3D cache mode", value, OK,
                options=["cache", "frequency"], kept=kept_x3d_value())
    if value == "cache":
        item.hint = "Games run first on the cores with the big cache."
    else:
        item.status = BAD
        item.hint = "Games may run on cores without the big cache: low FPS, stutter."
    return item


def cpu_governor() -> Item:
    values = {_read(p) for p in glob.glob(GOV_GLOB)} - {None}
    options = (_read(GOV_AVAIL) or "").split()
    if not values:
        return Item("governor", "CPU governor", "not found", INFO,
                    "No cpufreq driver found.")
    value = values.pop() if len(values) == 1 else "mixed"
    item = Item("governor", "CPU governor", value, OK, options=options)
    if value == "performance":
        item.hint = "CPU stays ready at high clocks: steadier frame times."
    else:
        item.status = WARN
        item.hint = "'performance' can give steadier frame times."
    return item


def power_profile() -> Item:
    value = _run(["powerprofilesctl", "get"])
    if value is None:
        return Item("power_profile", "Power profile", "not found", INFO,
                    "power-profiles-daemon is not running.")
    item = Item("power_profile", "Power profile", value, OK,
                options=list(POWER_PROFILES))
    if value == "performance":
        item.hint = "Best for games. It stays after reboot."
    elif value == "balanced":
        item.status = WARN
        item.hint = "Fine for desktop. Use 'performance' for games."
    else:
        item.status = BAD
        item.hint = "Power saver lowers CPU and GPU speed."
    return item


def nvidia_gpu() -> Item | None:
    out = _run([
        "nvidia-smi",
        "--query-gpu=name,driver_version,pstate,utilization.gpu,"
        "memory.used,memory.total,temperature.gpu",
        "--format=csv,noheader,nounits",
    ])
    if not out:
        return None
    parts = [p.strip() for p in out.splitlines()[0].split(",")]
    if len(parts) != 7:
        return None
    name, driver, pstate, util, used, total, temp = parts
    try:
        temp_c = float(temp)
    except ValueError:
        temp_c = None
    temp_txt = f"{temp_c:.0f}°C" if temp_c is not None else "? °C"
    item = Item("gpu", "NVIDIA GPU",
                f"{name} · {util}% busy · {used}/{total} MiB · {temp_txt} · {pstate}",
                OK, f"Driver {driver}.")
    if temp_c is not None and temp_c >= 83:
        item.status = WARN
        item.hint += " Hot: check fans and airflow."
    return item


def _meminfo() -> dict[str, int]:
    info: dict[str, int] = {}
    for line in (_read("/proc/meminfo") or "").splitlines():
        key, _, rest = line.partition(":")
        num = rest.split()
        if num and num[0].isdigit():
            info[key] = int(num[0])  # KiB
    return info


def memory() -> Item:
    m = _meminfo()
    gib = 1024 * 1024
    total = m.get("MemTotal", 0) / gib
    avail = m.get("MemAvailable", 0) / gib
    swap_used = (m.get("SwapTotal", 0) - m.get("SwapFree", 0)) / gib
    item = Item("memory", "RAM", f"{avail:.1f} GiB free of {total:.1f} GiB · "
                f"swap used {swap_used:.1f} GiB", OK)
    if avail < 2:
        item.status, item.hint = BAD, "Very low: close apps before playing."
    elif avail < 4:
        item.status, item.hint = WARN, "Low: close browsers and other big apps."
    else:
        item.hint = "Enough free RAM."
    return item


def gamemode() -> Item:
    if shutil.which("gamemoded"):
        return Item("gamemode", "GameMode", "installed", OK,
                    "Add 'gamemoderun %command%' to a game's Steam launch options.")
    return Item("gamemode", "GameMode", "not installed", INFO,
                "Optional. Install the 'gamemode' package for per-game tweaks.")


def background_apps(proc: str = "/proc") -> list[tuple[str, str, float]]:
    """Return (name, kind, RAM in MiB) for heavy apps, biggest first."""
    totals: dict[str, float] = {}
    for pid in os.listdir(proc):
        if not pid.isdigit():
            continue
        comm = _read(os.path.join(proc, pid, "comm"))
        if comm not in HEAVY_APPS:
            continue
        rss_kib = 0
        for line in (_read(os.path.join(proc, pid, "status")) or "").splitlines():
            if line.startswith("VmRSS:"):
                rss_kib = int(line.split()[1])
                break
        totals[comm] = totals.get(comm, 0.0) + rss_kib / 1024
    rows = [(name, HEAVY_APPS[name], mib) for name, mib in totals.items()]
    return sorted(rows, key=lambda r: r[2], reverse=True)


def all_checks() -> list[Item]:
    items = [x3d_mode(), cpu_governor(), power_profile()]
    gpu = nvidia_gpu()
    if gpu:
        items.append(gpu)
    items += [memory(), gamemode()]
    items += display_checks()
    items += cs2_checks()
    items += network_checks()
    return items


# --- Display ----------------------------------------------------------------
def display_checks() -> list[Item]:
    from . import display

    items = []
    mons = display.monitors()
    on = [m for m in mons if m.enabled]
    if mons:
        text = " · ".join(
            f"{m.name} {m.hz:.0f} Hz{' (main)' if m.primary else ''}{'' if m.enabled else ' (off)'}"
            for m in mons)
        rates = {round(m.hz) for m in on}
        item = Item("monitors", "Monitors", text, OK, group="Display")
        if len(rates) > 1:
            item.status = WARN
            item.hint = ("Screens run at different speeds. Moving things on the slow screen "
                         "(video, Discord, OBS preview) can make the game stutter.")
        else:
            item.hint = "All screens run at the same speed."
        items.append(item)
        for m in mons:
            if m.primary:
                continue
            items.append(Item(
                f"screen:{m.name}", f"Screen {m.name}", "on" if m.enabled else "off",
                WARN if m.enabled and len(rates) > 1 else OK,
                "Turn it off while you play to test mixed-refresh stutter.",
                options=["on", "off"], group="Display"))
    tear = display.tearing_allowed()
    if tear is not None:
        items.append(Item(
            "tearing", "Allow tearing (KDE)", "on" if tear else "off",
            OK if tear else WARN,
            "Fullscreen games can show frames right away instead of waiting for the desktop."
            if tear else "Off: every game frame waits for the desktop. Turn on for games.",
            options=["on", "off"], group="Display"))
    return items


# --- CS2 --------------------------------------------------------------------

def cs2_checks() -> list[Item]:
    from . import steam

    items = []
    video = steam.cs2_video()
    if video:
        if video.get("fullscreen") == "1":
            mode = "Fullscreen"
        elif video.get("nowindowborder") == "1":
            mode = "Fullscreen Windowed"
        else:
            mode = "Windowed"
        vsync = "on" if video.get("mat_vsync") == "1" else "off"
        items.append(Item("cs2_video", "CS2 display", f"{mode} · V-Sync {vsync}",
                          WARN if mode == "Windowed" else OK,
                          "Change in CS2: Settings > Video.", group="CS2"))

    cores = steam.cache_cores()
    pid = steam.game_pid("cs2")
    if cores:
        if pid is None:
            items.append(Item("cs2_lock", "CS2 core lock (now)", "CS2 not running", INFO,
                              f"Start CS2 to lock it to the big-cache cores ({cores}).",
                              group="CS2"))
        else:
            allowed = steam.allowed_cores(pid) or "?"
            locked = allowed == cores
            items.append(Item(
                "cs2_lock", "CS2 core lock (now)",
                f"locked to {allowed}" if locked else f"all cores ({allowed})",
                OK if locked else WARN,
                "Game threads stay on the big-cache cores." if locked else
                "Threads can move to the small-cache cores: stutter. Lock until CS2 closes.",
                options=["cache cores", "all cores"],
                values={"cache cores": cores, "all cores": _all_cpus()},
                group="CS2"))

    items += launch_checks()
    items += shader_checks(pid)
    items += recorder_checks()
    return items


# --- CS2 launch options (each part is an on/off row) -------------------------
LAUNCH_PARTS = {
    "core_lock": ("Launch: core lock", "Keeps CS2 on the big-cache cores every time it starts."),
    "gamescope": ("Launch: gamescope", "Runs CS2 inside gamescope (Valve's mini compositor) "
                  "at your main screen's size and Hz. Test it: Alt-Tab can act odd."),
    "wayland": ("Launch: native Wayland", "Skips XWayland. Test it: if CS2 won't start, "
                "turn it off."),
    "recorder": ("Launch: stutter recorder", "Logs every frame with MangoHud (tiny FPS "
                 "counter, bottom right) from 10 s after start, up to 30 min."),
}


def launch_flags(lo) -> dict[str, bool]:
    from . import recorder

    return {
        "core_lock": lo.taskset is not None,
        "gamescope": lo.gamescope is not None,
        "wayland": lo.env.get("SDL_VIDEO_DRIVER") == "wayland",
        "recorder": recorder.is_recorder_env(lo.env),
    }


def set_launch_flag(text: str, flag: str, on: bool) -> str:
    """Return new launch options with one part turned on or off."""
    from . import display, launch, recorder, steam

    lo = launch.parse(text)
    if flag == "core_lock":
        cores = steam.cache_cores()
        if on and not cores:
            raise ValueError("this CPU has no separate big-cache cores")
        lo.taskset = cores if on else None
    elif flag == "gamescope":
        if on:
            mon = display.primary_monitor()
            w, h, hz = ((mon.width, mon.height, round(mon.hz)) if mon and mon.width
                        else (1920, 1080, 60))
            lo.gamescope = ["-W", str(w), "-H", str(h), "-r", str(hz), "-f"]
        else:
            lo.gamescope = None
    elif flag == "wayland":
        # SDL3 and SDL2 names, so it works whichever SDL the game uses.
        for key in ("SDL_VIDEO_DRIVER", "SDL_VIDEODRIVER"):
            if on:
                lo.env[key] = "wayland"
            else:
                lo.env.pop(key, None)
    elif flag == "recorder":
        if on:
            lo.env["MANGOHUD"] = "1"
            lo.env["MANGOHUD_CONFIG"] = recorder.mangohud_config()
        else:
            lo.env.pop("MANGOHUD", None)
            lo.env.pop("MANGOHUD_CONFIG", None)
    else:
        raise ValueError(f"unknown launch part {flag}")
    return launch.render(lo)


def launch_checks() -> list[Item]:
    from . import launch, steam

    current = steam.read_launch_options()
    if current is None:
        return []
    items = [Item("cs2_launch", "CS2 launch options", current or "(none)", OK,
                  "Turn parts on/off below. Saved to Steam while Steam is closed; while "
                  "Steam is open the new text is copied for you to paste in "
                  "CS2 > Properties > Launch Options.",
                  options=["copy"], group="CS2", selected="copy")]
    try:
        flags = launch_flags(launch.parse(current))
    except ValueError as exc:
        items[0].status, items[0].hint = WARN, f"{exc}. Fix it in Steam first."
        return items
    for flag, (label, hint) in LAUNCH_PARTS.items():
        if flag == "core_lock" and not steam.cache_cores():
            continue
        if flag == "recorder" and not shutil.which("mangohud"):
            items.append(Item("launch:recorder", label, "MangoHud not installed", INFO,
                              "Install the 'mangohud' package to record stutter.",
                              group="CS2"))
            continue
        on = flags[flag]
        items.append(Item(f"launch:{flag}", label, "on" if on else "off", OK, hint,
                          options=["on", "off"], group="CS2"))
    return items


# --- Shader cache -------------------------------------------------------------
def shader_checks(pid: int | None) -> list[Item]:
    from . import shaders, steam

    folder = shaders.nvidia_cache_dir()
    if not os.path.isdir(folder):
        return []
    size = shaders.dir_size(folder)
    saved = shaders.global_limit()
    active = shaders.session_limit()
    game = shaders.process_limit(pid) if pid else None
    biggest = shaders.biggest_app_cache(folder)
    parts = [f"{shaders.human(size)} used (biggest game {shaders.human(biggest)})"]
    parts.append(f"limit {shaders.human(active)}" if active else "limit: driver default")
    if pid:
        parts.append(f"CS2 now: {shaders.human(game) if game else 'driver default'}")
    item = Item("shader_limit", "NVIDIA shader cache", " · ".join(parts), OK,
                options=["12 GB (all apps)", "driver default"], group="CS2",
                selected="12 GB (all apps)" if saved else "driver default")
    if saved and not active:
        item.status = WARN
        item.hint = "Saved. Log out and back in so Steam and games get the new size."
    elif not active and biggest >= 0.95 * 2**30:
        item.status = BAD
        item.hint = ("A game's cache is at about 1 GiB: likely full. A full cache deletes "
                     "old shaders, so the game rebuilds them while you play (random "
                     "spikes). Pick 12 GB, Apply, then log out and in.")
    elif not active:
        item.status = WARN
        item.hint = ("A full cache deletes old shaders, so the game rebuilds them while "
                     "you play (random spikes). Pick 12 GB, Apply, then log out and in.")
    else:
        item.hint = "Big cache active for all apps."
    items = [item]

    root = steam.steam_root()
    steam_cache = os.path.join(root, "steamapps", "shadercache", steam.CS2_APPID) if root else ""
    if steam_cache and os.path.isdir(steam_cache):
        items.append(Item("steam_shaders", "CS2 shader cache (Steam)",
                          shaders.human(shaders.dir_size(steam_cache)), INFO,
                          "Steam's pre-built shaders for CS2. Managed by Steam.",
                          group="CS2"))
    items.append(Item("shader_clear", "Clear NVIDIA shader cache", shaders.human(size), INFO,
                      "Only if spikes stay after a driver update. The first matches after "
                      "clearing stutter while shaders are rebuilt. Close games first.",
                      options=["clear now"], group="CS2", selected="clear now"))
    return items


# --- Stutter recorder ---------------------------------------------------------
def recorder_checks() -> list[Item]:
    from . import recorder

    path = recorder.latest_log()
    if not path:
        return [Item("recording", "Last recording", "none yet", INFO,
                     "Turn on 'Launch: stutter recorder', play a match, then come back.",
                     group="CS2")]
    try:
        rep = recorder.analyze(path)
    except (OSError, ValueError) as exc:
        return [Item("recording", "Last recording", "unreadable", WARN, str(exc), group="CS2")]
    status = OK if not rep.spikes else WARN
    return [Item("recording", "Last recording", rep.short(), status,
                 rep.causes[-1] if rep.causes else "",
                 options=["show report", "open folder"], group="CS2",
                 selected="show report")]


# --- Network (lag watch) -----------------------------------------------------
def network_checks() -> list[Item]:
    from . import lagwatch

    items = []
    route = lagwatch.default_route()
    if route is None:
        items.append(Item("net_link", "Network link", "no default route", BAD,
                          "Not connected?", group="Network"))
    else:
        iface, _gw = route
        kind = lagwatch.link_kind(iface)
        hint = {"wifi": "Wi-Fi adds jitter and lost packets. A cable is best for games.",
                "vpn": "Games go through a VPN: it adds ping. Turn it off while playing."}
        items.append(Item("net_link", "Network link", f"{kind} ({iface})",
                          OK if kind == "ethernet" else WARN, hint.get(kind, ""),
                          group="Network"))
    pid = lagwatch.running_pid()
    last = lagwatch.latest_log()
    if pid is not None:
        value, status, hint = "running", INFO, "Play a match, then stop it and show the report."
    elif last:
        try:
            rep = lagwatch.analyze(last)
            value, hint = rep.short(), rep.causes[-1]
            status = OK if hint.startswith("Network looked steady") else WARN
        except (OSError, ValueError) as exc:
            value, status, hint = "unreadable", WARN, str(exc)
    else:
        value, status, hint = "none yet", INFO, (
            "Start it, play a match, stop it: it pings your router and the game server "
            "each second to show if lag is at home, on the internet line, or not network.")
    items.append(Item("lagwatch", "Lag watch (network)", value, status, hint,
                      options=["stop", "show report"] if pid else
                      ["start", "show report", "open folder"],
                      group="Network",
                      selected="stop" if pid else "show report" if last else "start"))
    return items


def _all_cpus() -> str:
    return f"0-{(os.cpu_count() or 1) - 1}"
