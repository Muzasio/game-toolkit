"""Build Steam launch options from on/off parts, keeping anything else the user typed.

Shape: [ENV=val ...] [taskset -c CORES] [other wrappers] [gamescope ... --] %command% [game args]
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

_ENV = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_CORES = re.compile(r"^[0-9,\-]+$")


@dataclass
class Launch:
    env: dict[str, str] = field(default_factory=dict)
    taskset: str | None = None
    extra: list[str] = field(default_factory=list)  # unknown wrappers, kept as is
    gamescope: list[str] | None = None  # args between "gamescope" and "--"
    suffix: str = ""  # text after %command% (game arguments), kept verbatim


def parse(text: str) -> Launch:
    text = text.strip()
    if "%command%" not in text:
        return Launch(suffix=(" " + text) if text else "")
    prefix, _, suffix = text.partition("%command%")
    try:
        toks = shlex.split(prefix)
    except ValueError as exc:
        raise ValueError(f"cannot read launch options: {exc}") from exc
    out = Launch(suffix=suffix)
    i = 0
    while i < len(toks):
        t = toks[i]
        if _ENV.match(t) and not out.extra and out.taskset is None and out.gamescope is None:
            key, _, val = t.partition("=")
            out.env[key] = val
            i += 1
        elif (t == "taskset" and toks[i + 1:i + 2] == ["-c"]
              and i + 2 < len(toks) and _CORES.match(toks[i + 2])):
            out.taskset = toks[i + 2]
            i += 3
        elif t == "gamescope" and "--" in toks[i + 1:]:
            end = toks.index("--", i + 1)
            out.gamescope = toks[i + 1:end]
            i = end + 1
        else:
            out.extra.append(t)
            i += 1
    return out


def render(lo: Launch) -> str:
    parts = [f"{k}={shlex.quote(v)}" for k, v in lo.env.items()]
    if lo.taskset:
        parts += ["taskset", "-c", lo.taskset]
    parts += [shlex.quote(t) for t in lo.extra]
    if lo.gamescope is not None:
        parts += ["gamescope", *map(shlex.quote, lo.gamescope), "--"]
    if not parts and not lo.suffix.strip():
        return ""
    return " ".join(parts + ["%command%"]) + lo.suffix.rstrip()
