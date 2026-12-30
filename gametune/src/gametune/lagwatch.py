"""Lag watch, network part: ping the router and the game server while you play.

Pinging both tells where lag comes from:
  router bad            -> inside your home (cable, Wi-Fi, router)
  router fine, server bad -> past your router (internet line or game server)
  both fine             -> not the network (use the stutter recorder)

Read only, no root. One ping per second per target, so it adds almost no load.
The log (CSV, 0600) stays on this PC: time,kind,target,value
  ping   router|internet|server  round trip in ms ("" = lost)
  server ip             server changed (value: "relay <pop> <place>" or "game")
  errors iface          drops + errors counted by the network card so far
  link   iface          ethernet | wifi | vpn
"""

from __future__ import annotations

import csv
import glob
import ipaddress
import json
import os
import re
import shutil
import signal
import statistics
import subprocess
import threading
import time
from dataclasses import dataclass, field

LOG_DIR = "~/.local/share/gametune/lag"
PID_FILE = "lagwatch.pid"
CHECK_EVERY_S = 5        # look for the game server / card errors this often
SPIKE_MIN_MS = 20.0      # a ping spike is at least median + 20 ms ...
SPIKE_FACTOR = 2.0       # ... and at least 2x the median
LOSS_WARN = 1.0          # % lost pings that counts as a problem
JITTER_WARN_MS = 5.0
MIN_KEEP_S = 10          # shorter watches are deleted (mis-clicks)

# Valve's public relay list (Steam Datagram Relay). CS2 sends match traffic through
# these relays with unconnected UDP sockets, so the real server IP can't be read
# from /proc without root. The nearest relay is on the same path, and it answers ping.
SDR_URL = "https://api.steampowered.com/ISteamApps/GetSDRConfig/v1/?appid={appid}"
SDR_CACHE = "~/.cache/gametune/sdr-{appid}.json"
SDR_MAX_AGE_S = 7 * 86400
SDR_MAX_BYTES = 2_000_000
# A big anycast DNS server: a near, steady point on the open internet. It answers
# every ping, so its loss is real loss on your internet line (Valve relays drop
# some pings on purpose, so their loss is not counted).
INTERNET_HOST = "1.1.1.1"

PING_RE = re.compile(r"^\[(\d+\.\d+)\].*icmp_seq=(\d+).*time=([\d.]+) ms")
LOST_RE = re.compile(r"^\[(\d+\.\d+)\] no answer yet for icmp_seq=(\d+)")


# --- reading the system (pure, testable) ------------------------------------
def log_dir() -> str:
    path = os.path.expanduser(LOG_DIR)
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def default_route(path: str = "/proc/net/route") -> tuple[str, str] | None:
    """(interface, router IP) of the IPv4 default route with the lowest metric."""
    best = None
    try:
        with open(path, encoding="ascii") as fh:
            next(fh, None)
            for line in fh:
                f = line.split()
                if len(f) < 7 or f[1] != "00000000" or not int(f[3], 16) & 1:
                    continue
                gw = str(ipaddress.IPv4Address(int(f[2], 16).to_bytes(4, "little")))
                metric = int(f[6])
                if best is None or metric < best[0]:
                    best = (metric, f[0], gw)
    except (OSError, ValueError):
        return None
    return (best[1], best[2]) if best else None


def link_kind(iface: str, sys_net: str = "/sys/class/net") -> str:
    base = os.path.join(sys_net, iface)
    if os.path.isdir(os.path.join(base, "wireless")) or os.path.isdir(os.path.join(base, "phy80211")):
        return "wifi"
    if os.path.exists(os.path.join(base, "tun_flags")) or iface.startswith(("wg", "tailscale", "tun")):
        return "vpn"
    return "ethernet"


def iface_errors(iface: str, path: str = "/proc/net/dev") -> int | None:
    """Receive + send drops and errors counted by the card since boot."""
    try:
        with open(path, encoding="ascii") as fh:
            for line in fh:
                name, _, rest = line.partition(":")
                if name.strip() == iface:
                    v = [int(x) for x in rest.split()]
                    return v[2] + v[3] + v[10] + v[11]  # rx errs, rx drop, tx errs, tx drop
    except (OSError, ValueError, IndexError):
        pass
    return None


def wifi_signal(iface: str, path: str = "/proc/net/wireless") -> float | None:
    """Signal level in dBm (closer to 0 is better), None if not Wi-Fi."""
    try:
        with open(path, encoding="ascii") as fh:
            for line in fh:
                name, _, rest = line.partition(":")
                if name.strip() == iface:
                    return float(rest.split()[2].rstrip("."))
    except (OSError, ValueError, IndexError):
        pass
    return None


def _hex_ip(text: str) -> str:
    raw = bytes.fromhex(text)
    # /proc/net stores the address as 32-bit words in host (little-endian) order.
    fixed = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
    return str(ipaddress.ip_address(fixed))


def socket_inodes(pid: int, proc: str = "/proc") -> set[str]:
    out = set()
    for fd in glob.glob(os.path.join(proc, str(pid), "fd", "*")):
        try:
            target = os.readlink(fd)
        except OSError:
            continue
        if target.startswith("socket:["):
            out.add(target[8:-1])
    return out


def game_peers(pid: int, proc: str = "/proc") -> list[str]:
    """Public IPs the game talks to, most-used first (UDP before TCP)."""
    inodes = socket_inodes(pid, proc)
    count: dict[str, int] = {}
    for table in ("udp", "udp6", "tcp", "tcp6"):
        try:
            with open(os.path.join(proc, str(pid), "net", table), encoding="ascii") as fh:
                next(fh, None)
                for line in fh:
                    f = line.split()
                    if len(f) < 10 or f[9] not in inodes:
                        continue
                    ip = _hex_ip(f[2].split(":")[0])
                    addr = ipaddress.ip_address(ip)
                    mapped = getattr(addr, "ipv4_mapped", None)
                    if mapped:
                        addr, ip = mapped, str(mapped)
                    if addr.is_unspecified or addr.is_loopback or addr.is_private \
                            or addr.is_link_local or addr.is_multicast:
                        continue
                    count[ip] = count.get(ip, 0) + (10 if table.startswith("udp") else 1)
        except (OSError, ValueError):
            continue
    return sorted(count, key=lambda k: -count[k])


def parse_ping(line: str) -> tuple[float, float | None] | None:
    """One `ping -D -O` line -> (unix time, ms or None if lost)."""
    m = PING_RE.match(line)
    if m:
        return float(m.group(1)), float(m.group(3))
    m = LOST_RE.match(line)
    if m:
        return float(m.group(1)), None
    return None


# --- Valve relays ------------------------------------------------------------
def parse_relays(data: dict) -> dict[str, tuple[str, list[str]]]:
    """SDR config JSON -> {pop code: (place, [relay IPv4s])}. Bad entries are skipped."""
    out = {}
    for code, pop in (data.get("pops") or {}).items():
        if not isinstance(pop, dict) or not re.fullmatch(r"[a-z0-9]{2,8}", str(code)):
            continue
        ips = []
        for relay in pop.get("relays") or []:
            try:
                ips.append(str(ipaddress.IPv4Address(relay.get("ipv4", ""))))
            except (ValueError, AttributeError):
                continue
        if ips:
            out[code] = (str(pop.get("desc", code))[:60], ips)
    return out


def load_relays(appid: int = 730, fetch: bool = True) -> dict[str, tuple[str, list[str]]]:
    """Relay list from the cache (up to 7 days old), else from Steam. {} if neither."""
    cache = os.path.expanduser(SDR_CACHE.format(appid=int(appid)))
    data = None
    try:
        if time.time() - os.path.getmtime(cache) < SDR_MAX_AGE_S or not fetch:
            with open(cache, encoding="utf-8") as fh:
                data = json.load(fh)
    except (OSError, ValueError):
        data = None
    if data is None and fetch:
        import urllib.request

        req = urllib.request.Request(SDR_URL.format(appid=int(appid)),
                                     headers={"User-Agent": "gametune"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read(SDR_MAX_BYTES + 1)
            if len(raw) > SDR_MAX_BYTES:
                raise ValueError("relay list too big")
            data = json.loads(raw)
            os.makedirs(os.path.dirname(cache), mode=0o700, exist_ok=True)
            fd = os.open(cache + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
            os.replace(cache + ".tmp", cache)
        except (OSError, ValueError):
            return load_relays(appid, fetch=False) if os.path.exists(cache) else {}
    return parse_relays(data) if isinstance(data, dict) else {}


def ping_once(host: str) -> float | None:
    """Best of 2 quick pings in ms, None if no answer."""
    ipaddress.ip_address(host)
    try:
        out = subprocess.run(["ping", "-n", "-c", "2", "-i", "0.3", "-W", "1", host],
                             capture_output=True, text=True, timeout=5, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    times = [float(x) for x in re.findall(r"time=([\d.]+) ms", out)]
    return min(times) if times else None


def nearest_relay(relays: dict[str, tuple[str, list[str]]], probe=ping_once
                  ) -> tuple[str, str, str, float] | None:
    """(pop code, place, relay IP, ms) of the relay with the lowest ping."""
    from concurrent.futures import ThreadPoolExecutor

    jobs = [(code, place, ips[0]) for code, (place, ips) in relays.items()]
    with ThreadPoolExecutor(16) as pool:
        times = list(pool.map(lambda j: probe(j[2]), jobs))
    found = [(*j, ms) for j, ms in zip(jobs, times) if ms is not None]
    return min(found, key=lambda x: x[3]) if found else None


# --- the watcher -------------------------------------------------------------
class Pinger:
    """Runs `ping` once per second and hands every answer to `on_result`."""

    def __init__(self, target: str, host: str, on_result) -> None:
        self.target, self.host = target, host
        ipaddress.ip_address(host)  # only plain IPs reach the command line
        self.proc = subprocess.Popen(
            ["ping", "-n", "-D", "-O", "-i", "1", "-W", "1", host],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.thread = threading.Thread(target=self._read, args=(on_result,), daemon=True)
        self.thread.start()

    def _read(self, on_result) -> None:
        assert self.proc.stdout
        for line in self.proc.stdout:
            res = parse_ping(line)
            if res:
                on_result(res[0], self.target, "" if res[1] is None else f"{res[1]:.2f}")

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def running_pid() -> int | None:
    """PID of a lag watch that is running now, else None."""
    try:
        with open(os.path.join(os.path.expanduser(LOG_DIR), PID_FILE), encoding="ascii") as fh:
            pid = int(fh.read().strip())
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            cmd = fh.read().replace(b"\0", b" ")
    except (OSError, ValueError):
        return None
    return pid if b"gametune" in cmd and b"--lag" in cmd else None


def stop_running() -> bool:
    pid = running_pid()
    if pid is None:
        return False
    os.kill(pid, signal.SIGTERM)
    return True


def watch(seconds: float | None = None, game: str = "cs2", say=print) -> str:
    """Record until `seconds` pass, Ctrl+C or SIGTERM. Returns the log path."""
    if shutil.which("ping") is None:
        raise RuntimeError("ping is not installed (package iputils)")
    if running_pid() is not None:
        raise RuntimeError("a lag watch is already running")
    from . import steam

    started = time.time()
    folder = log_dir()
    path = os.path.join(folder, time.strftime("net_%Y-%m-%d_%H-%M-%S.csv"))
    pid_path = os.path.join(folder, PID_FILE)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    lock = threading.Lock()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
        out = csv.writer(fh)
        out.writerow(["time", "kind", "target", "value"])

        def write(t: float, kind: str, target: str, value: str) -> None:
            with lock:
                out.writerow([f"{t:.3f}", kind, target, value])
                fh.flush()

        with open(pid_path, "w", encoding="ascii") as pf:
            pf.write(str(os.getpid()))
        pingers: dict[str, Pinger] = {}
        route = default_route()
        if route:
            iface, gw = route
            write(time.time(), "link", iface, link_kind(iface))
            pingers["router"] = Pinger("router", gw, lambda t, n, v: write(t, "ping", n, v))
            say(f"Pinging the router on {iface} ({link_kind(iface)}).")
            pingers["internet"] = Pinger("internet", INTERNET_HOST,
                                         lambda t, n, v: write(t, "ping", n, v))
        else:
            say("No default route found: is the network up?")
        server = None

        def use_server(ip: str, via: str) -> None:
            if "server" in pingers:
                pingers.pop("server").stop()
            write(time.time(), "server", ip, via)
            pingers["server"] = Pinger("server", ip, lambda t, n, v: write(t, "ping", n, v))

        relays = load_relays() if game == "cs2" else {}
        best = nearest_relay(relays) if relays else None
        if best:
            code, place, ip, ms = best
            server = ip
            use_server(ip, f"relay {code} {place}")
            say(f"Pinging the nearest Valve relay: {place} ({ms:.0f} ms).")
        elif game == "cs2":
            say("Valve relay list not available: will look for the game server instead.")
        end = None if seconds is None else time.time() + seconds
        try:
            while not stop.is_set() and (end is None or time.time() < end):
                pid = steam.game_pid(game)
                peers = game_peers(pid) if pid else []
                # With a relay in use, keep it: CS2 has no connected game socket, and a
                # TCP peer would be a Steam web server, not the match.
                if peers and peers[0] != server and not best:
                    server = peers[0]
                    use_server(server, "game")
                    say(f"Game server found: {server}")
                if route:
                    errs = iface_errors(route[0])
                    if errs is not None:
                        write(time.time(), "errors", route[0], str(errs))
                    sig = wifi_signal(route[0])
                    if sig is not None:
                        write(time.time(), "wifi", route[0], f"{sig:.0f}")
                stop.wait(CHECK_EVERY_S)
        except KeyboardInterrupt:
            pass
        finally:
            for p in pingers.values():
                p.stop()
            try:
                os.remove(pid_path)
            except OSError:
                pass
    if time.time() - started < MIN_KEEP_S:
        os.remove(path)  # a mis-click, not a real watch: keep the last real report
        raise RuntimeError(f"stopped after less than {MIN_KEEP_S} s: nothing saved")
    return path


# --- the report --------------------------------------------------------------
@dataclass
class Target:
    sent: int = 0
    lost: int = 0
    median: float = 0.0
    p95: float = 0.0
    jitter: float = 0.0
    spikes: list[tuple[float, float]] = field(default_factory=list)  # (s from start, ms)

    @property
    def loss(self) -> float:
        return 100 * self.lost / self.sent if self.sent else 0.0

    def line(self) -> str:
        if not self.sent:
            return "no data"
        if self.sent == self.lost:
            return f"{self.sent} pings, none answered"
        return (f"ping {self.median:.1f} ms (95%: {self.p95:.1f}) · jitter {self.jitter:.1f} ms"
                f" · lost {self.loss:.1f}% · {len(self.spikes)} spikes")


@dataclass
class NetReport:
    path: str
    minutes: float = 0.0
    link: str = ""
    iface: str = ""
    router: Target = field(default_factory=Target)
    internet: Target = field(default_factory=Target)
    server: Target = field(default_factory=Target)
    servers: int = 0
    server_via: str = ""
    card_errors: int = 0
    wifi_worst: float | None = None
    causes: list[str] = field(default_factory=list)

    def server_name(self) -> str:
        if self.server_via.startswith("relay "):
            parts = self.server_via.split(" ", 2)
            place = parts[2].split(" (")[0] if len(parts) > 2 else parts[1]
            return f"Valve relay ({place})"
        return "Game server"

    def short(self) -> str:
        s = self.server
        srv = ("server not found" if not s.sent else "server blocks ping" if s.sent == s.lost
               else f"server {s.median:.0f} ms, lost {s.loss:.1f}%")
        net = f" · internet {self.internet.median:.0f} ms" if self.internet.sent else ""
        return f"{self.minutes:.1f} min · router {self.router.median:.1f} ms{net} · {srv}"

    @property
    def relay(self) -> bool:
        return self.server_via.startswith("relay ")


def _target(rows: list[tuple[float, float | None]], t0: float) -> Target:
    tg = Target(sent=len(rows), lost=sum(1 for _, v in rows if v is None))
    ok = [v for _, v in rows if v is not None]
    if not ok:
        return tg
    tg.median = statistics.median(ok)
    tg.p95 = sorted(ok)[min(len(ok) - 1, int(len(ok) * 0.95))]
    if len(ok) > 1:
        tg.jitter = statistics.fmean(abs(a - b) for a, b in zip(ok, ok[1:]))
    limit = max(tg.median * SPIKE_FACTOR, tg.median + SPIKE_MIN_MS)
    tg.spikes = [(t - t0, v) for t, v in rows if v is not None and v >= limit]
    return tg


def analyze(path: str) -> NetReport:
    rep = NetReport(path=path)
    pings: dict[str, list[tuple[float, float | None]]] = {"router": [], "internet": [], "server": []}
    errs: list[int] = []
    wifi: list[float] = []
    times: list[float] = []
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        for r in csv.DictReader(fh):
            try:
                t = float(r["time"])
            except (KeyError, TypeError, ValueError):
                continue
            times.append(t)
            kind, target, value = r.get("kind"), r.get("target") or "", r.get("value") or ""
            try:
                if kind == "ping" and target in pings:
                    pings[target].append((t, float(value) if value else None))
                elif kind == "link":
                    rep.iface, rep.link = target, value
                elif kind == "server":
                    rep.servers += 1
                    rep.server_via = value
                elif kind == "errors":
                    errs.append(int(value))
                elif kind == "wifi":
                    wifi.append(float(value))
            except ValueError:
                continue
    if not times:
        rep.causes.append("Empty log: the watch stopped before any ping.")
        return rep
    t0 = min(times)
    rep.minutes = (max(times) - t0) / 60
    rep.router = _target(pings["router"], t0)
    rep.internet = _target(pings["internet"], t0)
    rep.server = _target(pings["server"], t0)
    rep.card_errors = errs[-1] - errs[0] if len(errs) > 1 else 0
    rep.wifi_worst = min(wifi) if wifi else None
    rep.causes = _causes(rep)
    return rep


def _bad(tg: Target, count_loss: bool = True) -> bool:
    return tg.sent > tg.lost and ((count_loss and tg.loss >= LOSS_WARN)
                                  or tg.jitter >= JITTER_WARN_MS
                                  or len(tg.spikes) >= max(3, tg.sent // 100))


def _causes(rep: NetReport) -> list[str]:
    out = []
    r, i, s = rep.router, rep.internet, rep.server
    name = rep.server_name()
    if rep.minutes < 1:
        out.append("Short watch: play at least a few minutes for a fair result.")
    if not s.sent:
        out.append("No game server found: only your router and internet line were tested.")
    elif s.sent == s.lost:
        out.append(f"{name} does not answer ping (it blocks it): only your router and "
                   "internet line could be tested.")
    bad_r, bad_i = _bad(r), _bad(i)
    bad_s = _bad(s, count_loss=not rep.relay)
    if bad_r:
        out.append("Lag inside your home: the router line already drops or jumps. "
                   + {"wifi": "You are on Wi-Fi: use a cable, or move closer to the router.",
                      "vpn": "Traffic goes through a VPN: turn it off for games."}
                   .get(rep.link, "Check the cable and router; restart the router."))
    elif bad_i:
        out.append("Lag on your internet line: home is fine, but pings to the open internet "
                   "drop or jump. Check if something downloads (Steam, updates, other "
                   "people at home); if it stays, call your ISP.")
    elif bad_s:
        out.append(f"Lag on the way to Valve: home and internet line are fine, but the "
                   f"{name} jumps. That is the route between your ISP and Valve: try "
                   "another region, or play at another time.")
    if rep.relay and s.lost and not bad_i:
        out.append(f"{name} ignored {s.loss:.0f}% of pings: relays limit ping on purpose, "
                   "so this is not counted as loss (your internet line did not lose them).")
    if rep.link == "vpn" and not bad_r:
        out.append("Your default route goes through a VPN: it adds ping to games.")
    if rep.card_errors > 0:
        out.append(f"The network card counted {rep.card_errors} drops/errors during the "
                   "watch: check the cable, port and driver.")
    if rep.wifi_worst is not None and rep.wifi_worst <= -70:
        out.append(f"Wi-Fi signal fell to {rep.wifi_worst:.0f} dBm (weak; -60 or better "
                   "is good).")
    steady = not (bad_r or bad_i or bad_s) and r.sent > 0 and rep.card_errors == 0
    if steady:
        out.append("Network looked steady: if the game still stutters, it is not the "
                   "network. Use the stutter recorder.")
    elif not out:
        out.append("Not enough data to judge.")
    return out


def latest_log() -> str | None:
    files = glob.glob(os.path.join(os.path.expanduser(LOG_DIR), "net_*.csv"))
    return max(files, key=os.path.getmtime) if files else None


def report_text(rep: NetReport) -> str:
    lines = [
        f"Log: {os.path.basename(rep.path)}",
        f"Length: {rep.minutes:.1f} min · link: {rep.link or '?'} ({rep.iface or '?'})"
        + (f" · {rep.servers} server change(s)" if rep.servers > 1 else ""),
        f"{'Router:':22}{rep.router.line()}",
        f"{'Internet:':22}{rep.internet.line()}",
        f"{rep.server_name() + ':':22}{rep.server.line()}"
        + (" (relay loss not counted)" if rep.relay and rep.server.lost else ""),
        "",
        "What it looks like:",
        *[f"  - {c}" for c in rep.causes],
    ]
    for name, tg in (("router", rep.router), ("internet", rep.internet),
                     (rep.server_name(), rep.server)):
        if tg.spikes:
            lines += ["", f"Worst {name} spikes (time · ping):"]
            for at, ms in sorted(tg.spikes, key=lambda x: -x[1])[:10]:
                m, sec = divmod(int(at), 60)
                lines.append(f"  {m:02d}:{sec:02d} · {ms:6.1f} ms")
    return "\n".join(lines)
