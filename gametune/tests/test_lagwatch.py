"""Tests for the network lag watch. Only example and public DNS IPs are used."""

import os

from gametune import lagwatch

ROUTE = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth9\t00000000\t02004064\t0003\t0\t0\t600\t00000000\t0\t0\t0
eth8\t00000000\t01004064\t0003\t0\t0\t100\t00000000\t0\t0\t0
eth9\t0000A8C0\t00000000\t0001\t0\t0\t600\t00FFFFFF\t0\t0\t0
"""

DEV = """Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
  eth9: 1000 10 2 3 0 0 0 0 2000 20 4 5 0 0 0 0
"""


def test_default_route_picks_lowest_metric(tmp_path):
    p = tmp_path / "route"
    p.write_text(ROUTE)
    assert lagwatch.default_route(str(p)) == ("eth8", "100.64.0.1")


def test_default_route_missing_file(tmp_path):
    assert lagwatch.default_route(str(tmp_path / "none")) is None


def test_link_kind(tmp_path):
    (tmp_path / "wl9" / "wireless").mkdir(parents=True)
    (tmp_path / "eth9").mkdir()
    assert lagwatch.link_kind("wl9", str(tmp_path)) == "wifi"
    assert lagwatch.link_kind("eth9", str(tmp_path)) == "ethernet"
    assert lagwatch.link_kind("wg0", str(tmp_path)) == "vpn"


def test_iface_errors(tmp_path):
    p = tmp_path / "dev"
    p.write_text(DEV)
    assert lagwatch.iface_errors("eth9", str(p)) == 2 + 3 + 4 + 5
    assert lagwatch.iface_errors("nope", str(p)) is None


def test_parse_ping_lines():
    ok = "[1700000000.123456] 64 bytes from 192.0.2.1: icmp_seq=4 ttl=64 time=12.5 ms"
    lost = "[1700000001.000000] no answer yet for icmp_seq=5"
    assert lagwatch.parse_ping(ok) == (1700000000.123456, 12.5)
    assert lagwatch.parse_ping(lost) == (1700000001.0, None)
    assert lagwatch.parse_ping("PING 192.0.2.1 (192.0.2.1) 56(84) bytes of data.") is None


def _udp_line(remote_hex: str, inode: str) -> str:
    return (f"  1: 0F02000A:9C40 {remote_hex}:6987 01 00000000:00000000 00:00000000 "
            f"00000000  1000        0 {inode} 2 0000000000000000 0\n")


def test_game_peers_only_public_own_sockets(tmp_path):
    pid = tmp_path / "42"
    (pid / "fd").mkdir(parents=True)
    (pid / "net").mkdir()
    os.symlink("socket:[111]", pid / "fd" / "5")
    os.symlink("/dev/null", pid / "fd" / "0")
    header = "  sl  local_address rem_address   st ...\n"
    (pid / "net" / "udp").write_text(
        header
        + _udp_line("09090909", "111")    # 9.9.9.9: public DNS, stands in for a game server
        + _udp_line("0100007F", "111")    # 127.0.0.1: loopback, skipped
        + _udp_line("01FF1FAC", "111")    # a private LAN address: skipped
        + _udp_line("01010101", "999"))   # 1.1.1.1: not this game's socket
    peers = lagwatch.game_peers(42, str(tmp_path))
    assert peers == ["9.9.9.9"]


def _log(tmp_path, rows):
    p = tmp_path / "net_test.csv"
    p.write_text("time,kind,target,value\n" + "".join(",".join(map(str, r)) + "\n" for r in rows))
    return str(p)


def test_analyze_steady_network(tmp_path):
    rows = [(0, "link", "eth9", "ethernet"), (0, "server", "192.0.2.7", "")]
    for i in range(300):
        rows.append((i, "ping", "router", "0.40"))
        rows.append((i, "ping", "server", f"{30 + (i % 2) * 0.5:.2f}"))
    rows += [(0, "errors", "eth9", 7), (299, "errors", "eth9", 7)]
    rep = lagwatch.analyze(_log(tmp_path, rows))
    assert rep.router.sent == 300 and rep.server.loss == 0
    assert round(rep.server.median) == 30
    assert rep.causes[-1].startswith("Network looked steady")


def test_analyze_router_loss_on_wifi(tmp_path):
    rows = [(0, "link", "wl9", "wifi"), (0, "server", "192.0.2.7", "")]
    for i in range(200):
        rows.append((i, "ping", "router", "" if i % 20 == 0 else "2.0"))
        rows.append((i, "ping", "server", "" if i % 20 == 0 else "35.0"))
    rows += [(0, "wifi", "wl9", -75)]
    rep = lagwatch.analyze(_log(tmp_path, rows))
    assert rep.router.loss == 5.0
    text = " ".join(rep.causes)
    assert "inside your home" in text and "Wi-Fi" in text and "-75 dBm" in text


def test_analyze_server_spikes_only(tmp_path):
    rows = [(0, "link", "eth9", "ethernet"), (0, "server", "192.0.2.7", "")]
    for i in range(200):
        rows.append((i, "ping", "router", "0.5"))
        rows.append((i, "ping", "server", "140.0" if i % 10 == 0 else "30.0"))
    rep = lagwatch.analyze(_log(tmp_path, rows))
    assert len(rep.server.spikes) == 20 and not rep.router.spikes
    assert any("on the way to Valve" in c for c in rep.causes)
    assert "Worst Game server spikes" in lagwatch.report_text(rep)


def test_analyze_server_blocks_ping(tmp_path):
    rows = [(0, "link", "eth9", "ethernet"), (0, "server", "192.0.2.7", "")]
    for i in range(120):
        rows.append((i, "ping", "router", "0.5"))
        rows.append((i, "ping", "server", ""))
    rep = lagwatch.analyze(_log(tmp_path, rows))
    assert any("does not answer ping" in c for c in rep.causes)
    assert not any("on the way to Valve" in c for c in rep.causes)


def test_analyze_empty_log(tmp_path):
    rep = lagwatch.analyze(_log(tmp_path, []))
    assert rep.causes == ["Empty log: the watch stopped before any ping."]


def test_pinger_rejects_non_ip():
    import pytest
    with pytest.raises(ValueError):
        lagwatch.Pinger("server", "example.com; rm -rf ~", lambda *a: None)


SDR = {"pops": {
    "aaa": {"desc": "Place A", "relays": [{"ipv4": "9.9.9.9"}, {"ipv4": "bad"}]},
    "bbb": {"desc": "Place B", "relays": [{"ipv4": "1.1.1.1"}]},
    "ccc": {"desc": "No relays"},
    "BAD CODE": {"desc": "x", "relays": [{"ipv4": "8.8.8.8"}]},
}}


def test_parse_relays_keeps_only_valid():
    assert lagwatch.parse_relays(SDR) == {"aaa": ("Place A", ["9.9.9.9"]),
                                          "bbb": ("Place B", ["1.1.1.1"])}
    assert lagwatch.parse_relays({}) == {}


def test_nearest_relay_picks_lowest_ping():
    relays = lagwatch.parse_relays(SDR)
    fake = {"9.9.9.9": 80.0, "1.1.1.1": 20.0}
    assert lagwatch.nearest_relay(relays, fake.get) == ("bbb", "Place B", "1.1.1.1", 20.0)
    assert lagwatch.nearest_relay(relays, lambda ip: None) is None


def test_load_relays_uses_fresh_cache(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(lagwatch, "SDR_CACHE", str(tmp_path / "sdr-{appid}.json"))
    (tmp_path / "sdr-730.json").write_text(json.dumps(SDR))
    assert set(lagwatch.load_relays(730, fetch=False)) == {"aaa", "bbb"}
    assert lagwatch.load_relays(999, fetch=False) == {}


def test_report_names_the_relay(tmp_path):
    rows = [(0, "link", "eth9", "ethernet"), (0, "server", "9.9.9.9", "relay aaa Place A")]
    for i in range(120):
        rows.append((i, "ping", "router", "0.5"))
        rows.append((i, "ping", "server", "40.0"))
    rep = lagwatch.analyze(_log(tmp_path, rows))
    assert rep.server_name() == "Valve relay (Place A)"  # no ", (Land)" part
    assert "Valve relay (Place A):" in lagwatch.report_text(rep)
    assert "Place A" not in rep.short() and "server 40 ms" in rep.short()


def _three(tmp_path, router, internet, server, via="relay aaa Place A (Land)"):
    rows = [(0, "link", "eth9", "ethernet"), (0, "server", "9.9.9.9", via)]
    for i in range(300):
        rows += [(i, "ping", "router", router(i)), (i, "ping", "internet", internet(i)),
                 (i, "ping", "server", server(i))]
    return lagwatch.analyze(_log(tmp_path, rows))


def test_relay_loss_not_counted_when_internet_clean(tmp_path):
    rep = _three(tmp_path, lambda i: "0.3", lambda i: "15.0",
                 lambda i: "" if i % 8 == 0 else "50.0")
    assert rep.server.loss > 10
    assert any("not counted as loss" in c for c in rep.causes)
    assert rep.causes[-1].startswith("Network looked steady")
    assert "Valve relay (Place A):" in lagwatch.report_text(rep)


def test_internet_line_loss(tmp_path):
    rep = _three(tmp_path, lambda i: "0.3", lambda i: "" if i % 10 == 0 else "15.0",
                 lambda i: "" if i % 10 == 0 else "50.0")
    text = " ".join(rep.causes)
    assert "Lag on your internet line" in text and "not counted" not in text


def test_game_server_loss_still_counted(tmp_path):
    rep = _three(tmp_path, lambda i: "0.3", lambda i: "15.0",
                 lambda i: "" if i % 10 == 0 else "50.0", via="game")
    assert any("on the way to Valve" in c for c in rep.causes)
