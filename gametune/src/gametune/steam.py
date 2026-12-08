"""Read and change Steam launch options and CS2 video settings.

Steam keeps launch options in userdata/<id>/config/localconfig.vdf under
UserLocalConfigStore > Software > Valve > Steam > apps > <appid> > LaunchOptions.
Steam rewrites that file when it exits, so it is only changed while Steam is closed.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass

CS2_APPID = "730"
STEAM_ROOTS = ("~/.local/share/Steam", "~/.steam/steam",
               "~/.var/app/com.valvesoftware.Steam/.local/share/Steam")
APPS_PATH = ("userlocalconfigstore", "software", "valve", "steam", "apps")

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|(//[^\n]*)|(\s+)')


@dataclass
class Tok:
    kind: str  # "str", "{" or "}"
    text: str
    start: int
    end: int


def tokenize(text: str) -> list[Tok]:
    toks, pos = [], 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise ValueError(f"bad VDF at offset {pos}")
        if m.group(1) is not None:
            toks.append(Tok("str", m.group(1), m.start(), m.end()))
        elif m.group(2):
            toks.append(Tok(m.group(2), m.group(2), m.start(), m.end()))
        pos = m.end()
    return toks


def _find_block(toks: list[Tok], path: tuple[str, ...]) -> tuple[int, int] | None:
    """Return token indexes of '{' and '}' for the block at path (case-insensitive)."""
    stack: list[str] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t.kind == "str" and i + 1 < len(toks) and toks[i + 1].kind == "{":
            stack.append(t.text.lower())
            if tuple(stack) == path:
                depth, j = 0, i + 1
                while j < len(toks):
                    depth += {"{": 1, "}": -1}.get(toks[j].kind, 0)
                    if depth == 0:
                        return i + 1, j
                    j += 1
                return None
            i += 2
        elif t.kind == "}":
            if stack:
                stack.pop()
            i += 1
        elif t.kind == "str":
            i += 2  # key + value
        else:
            i += 1
    return None


def _direct_value(toks: list[Tok], open_i: int, close_i: int, key: str) -> int | None:
    """Token index of the value for key directly inside a block."""
    depth, i = 0, open_i + 1
    while i < close_i:
        t = toks[i]
        if t.kind == "{":
            depth += 1
        elif t.kind == "}":
            depth -= 1
        elif depth == 0 and t.kind == "str" and toks[i + 1].kind == "str":
            if t.text.lower() == key.lower():
                return i + 1
            i += 1
        i += 1
    return None


def get_launch_options(text: str, appid: str = CS2_APPID) -> str | None:
    toks = tokenize(text)
    block = _find_block(toks, APPS_PATH + (appid,))
    if block is None:
        return None
    vi = _direct_value(toks, *block, "LaunchOptions")
    return "" if vi is None else toks[vi].text.replace('\\"', '"')


def set_launch_options(text: str, value: str, appid: str = CS2_APPID) -> str:
    if "\n" in value or "\r" in value:
        raise ValueError("launch options must be one line")
    quoted = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    toks = tokenize(text)
    block = _find_block(toks, APPS_PATH + (appid,))
    if block is None:
        raise ValueError(f"app {appid} not found in localconfig.vdf")
    vi = _direct_value(toks, *block, "LaunchOptions")
    if vi is not None:
        t = toks[vi]
        return text[:t.start] + quoted + text[t.end:]
    # Insert a new line right after the block's '{', with the same indent.
    open_t = toks[block[0]]
    line_start = text.rfind("\n", 0, open_t.start) + 1
    indent = text[line_start:open_t.start] + "\t"
    insert = f'\n{indent}"LaunchOptions"\t\t{quoted}'
    return text[:open_t.end] + insert + text[open_t.end:]


def steam_root() -> str | None:
    for root in STEAM_ROOTS:
        path = os.path.expanduser(root)
        if os.path.isdir(os.path.join(path, "userdata")):
            return os.path.realpath(path)
    return None


def local_config() -> str | None:
    """localconfig.vdf of the most recently used Steam account."""
    root = steam_root()
    if not root:
        return None
    files = glob.glob(os.path.join(root, "userdata", "*", "config", "localconfig.vdf"))
    return max(files, key=os.path.getmtime) if files else None


def steam_running() -> bool:
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/comm") as fh:
                    if fh.read().strip() in ("steam", "steamwebhelper"):
                        return True
            except OSError:
                pass
    return False


def read_launch_options() -> str | None:
    path = local_config()
    if not path:
        return None
    with open(path, encoding="utf-8", errors="replace") as fh:
        return get_launch_options(fh.read())


def write_launch_options(value: str) -> str:
    """Write CS2 launch options. Steam must be closed. Returns the backup path."""
    if steam_running():
        raise RuntimeError("Close Steam first: it overwrites this file when it exits.")
    path = local_config()
    if not path:
        raise RuntimeError("Steam config not found.")
    with open(path, encoding="utf-8") as fh:
        old = fh.read()
    new = set_launch_options(old, value)
    backup = path + ".gametune.bak"
    shutil.copy2(path, backup)
    folder = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".gametune-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(new)
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return backup


# --- CS2 video settings (read only) ---------------------------------------
def cs2_video() -> dict[str, str]:
    """Settings from the newest cs2_video.txt."""
    root = steam_root()
    if not root:
        return {}
    files = glob.glob(os.path.join(root, "userdata", "*", CS2_APPID, "local", "cfg",
                                   "cs2_video.txt"))
    if not files:
        return {}
    with open(max(files, key=os.path.getmtime), encoding="utf-8", errors="replace") as fh:
        toks = tokenize(fh.read())
    out = {}
    for a, b in zip(toks, toks[1:]):
        if a.kind == "str" and b.kind == "str" and a.text.startswith("setting."):
            out[a.text[8:]] = b.text
    return out


# --- live process pinning -------------------------------------------------
def cache_cores() -> str | None:
    """CPU list of the L3 group with the biggest cache, if groups differ."""
    groups: dict[str, int] = {}
    for d in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cache/index3"):
        try:
            with open(os.path.join(d, "shared_cpu_list")) as fh:
                cpus = fh.read().strip()
            with open(os.path.join(d, "size")) as fh:
                size = int(fh.read().strip().rstrip("K"))
        except (OSError, ValueError):
            continue
        groups[cpus] = size
    if len(set(groups.values())) < 2:
        return None
    return max(groups, key=groups.get)


def game_pid(name: str = "cs2") -> int | None:
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/comm") as fh:
                    if fh.read().strip() == name:
                        return int(pid)
            except OSError:
                pass
    return None


def allowed_cores(pid: int) -> str | None:
    try:
        with open(f"/proc/{pid}/status") as fh:
            for line in fh:
                if line.startswith("Cpus_allowed_list:"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return None


def pin(pid: int, cores: str) -> None:
    if not re.fullmatch(r"[0-9,\-]+", cores):
        raise ValueError("bad core list")
    subprocess.run(["taskset", "-apc", cores, str(pid)], check=True,
                   capture_output=True, timeout=5)
