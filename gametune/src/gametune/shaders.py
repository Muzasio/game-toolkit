"""NVIDIA and Steam shader caches.

From the NVIDIA driver README (section "Shader disk cache"):
- cache folder: $__GL_SHADER_DISK_CACHE_PATH, else $XDG_CACHE_HOME/nvidia/GLCache,
  else ~/.cache/nvidia/GLCache (older drivers: ~/.nv/GLCache).
- __GL_SHADER_DISK_CACHE_SIZE (bytes) sets the size. If only one app sets it,
  other apps reset the cache to the default size and wipe it when it is over,
  so it must be set for the whole session: ~/.config/environment.d/.
"""

from __future__ import annotations

import os
import re
import shutil

SIZE_KEY = "__GL_SHADER_DISK_CACHE_SIZE"
BIG_SIZE = 12_000_000_000  # 12 GB
ENV_FILE = "~/.config/environment.d/90-gametune-shader-cache.conf"


def nvidia_cache_dir() -> str:
    custom = os.environ.get("__GL_SHADER_DISK_CACHE_PATH")
    if custom:
        return custom
    legacy = os.path.expanduser("~/.nv/GLCache")
    if os.path.isdir(legacy):
        return legacy
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "nvidia", "GLCache")


def dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def biggest_app_cache(path: str | None = None) -> int:
    """Size of the biggest per-app folder in the cache (one folder per program)."""
    path = path or nvidia_cache_dir()
    try:
        subs = [os.path.join(path, d) for d in os.listdir(path)]
    except OSError:
        return 0
    return max((dir_size(d) for d in subs if os.path.isdir(d)), default=0)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} GB"


def global_limit(env_file: str = ENV_FILE) -> int | None:
    """Size set by gametune for the whole session, or None."""
    try:
        with open(os.path.expanduser(env_file), encoding="ascii") as fh:
            for line in fh:
                m = re.fullmatch(rf"\s*{SIZE_KEY}=(\d+)\s*", line)
                if m:
                    return int(m.group(1))
    except OSError:
        pass
    return None


def set_global_limit(size: int | None, env_file: str = ENV_FILE) -> None:
    """Write (or remove, if size is None) the session-wide cache size."""
    path = os.path.expanduser(env_file)
    if size is None:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        return
    if not isinstance(size, int) or size <= 0:
        raise ValueError("size must be a positive number of bytes")
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "w", encoding="ascii") as fh:
        fh.write("# Written by gametune: bigger NVIDIA shader cache for all apps.\n"
                 f"{SIZE_KEY}={size}\n")


def session_limit() -> int | None:
    """Size active in this login session (environment of this program)."""
    val = os.environ.get(SIZE_KEY, "")
    return int(val) if val.isdigit() else None


def process_limit(pid: int) -> int | None:
    """Size active in a running game, read from its environment."""
    try:
        with open(f"/proc/{pid}/environ", "rb") as fh:
            for entry in fh.read().split(b"\0"):
                if entry.startswith(SIZE_KEY.encode() + b"="):
                    val = entry.split(b"=", 1)[1]
                    return int(val) if val.isdigit() else None
    except OSError:
        pass
    return None


def clear_nvidia_cache(path: str | None = None) -> int:
    """Delete the files inside the NVIDIA cache folder. Returns bytes freed."""
    path = os.path.realpath(path or nvidia_cache_dir())
    home = os.path.realpath(os.path.expanduser("~"))
    if not path.startswith(home + os.sep) or "GLCache" not in path:
        raise ValueError(f"refusing to clear unexpected folder: {path}")
    freed = dir_size(path)
    for name in os.listdir(path):
        full = os.path.join(path, name)
        if os.path.isdir(full) and not os.path.islink(full):
            shutil.rmtree(full)
        else:
            os.unlink(full)
    return freed
