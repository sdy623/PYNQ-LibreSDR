#!/usr/bin/env python3
"""Add LibreSDR's compatibility IPv4 only while networkd uses IPv4LL.

systemd-networkd owns DHCP, IPv4LL, link changes, DNS and routes. This helper
owns only the labelled 192.168.1.10/24 secondary address, never a default route.
"""
import ipaddress
import json
import os
from pathlib import Path
import subprocess

INTERFACE = "eth0"
ADDRESS = "192.168.1.10"
PREFIX = 24
LABEL = "eth0:yuri"
IP = "/usr/sbin/ip"
ARPING = "/usr/bin/arping"


def command(args, *, check=True):
    result = subprocess.run(args, capture_output=True, text=True, timeout=8,
                            env=dict(os.environ, LC_ALL="C"))
    if check and result.returncode:
        raise RuntimeError(f"{args[0]} failed ({result.returncode}): {result.stderr.strip()}")
    return result


def snapshot(runner=command):
    # A physically absent interface is normal during startup/shutdown.
    if not Path("/sys/class/net/" + INTERFACE).exists():
        return dict(carrier=False, addresses=[])
    # Without IPv4, `ip -4 address` returns [] rather than the link itself.
    # Read all families here; state() selects IPv4 below.
    links = json.loads(runner([IP, "-j", "address", "show", "dev", INTERFACE]).stdout)
    if len(links) != 1 or links[0].get("ifname") != INTERFACE:
        raise ValueError("cannot uniquely read eth0")
    return dict(carrier="LOWER_UP" in links[0].get("flags", []),
                addresses=links[0].get("addr_info", []))


def owned(item):
    # A DHCP lease of the same IP must never be mistaken for our secondary.
    return (item.get("family") == "inet" and item.get("local") == ADDRESS and
            item.get("prefixlen") == PREFIX and item.get("label") == LABEL and
            not item.get("dynamic", False) and
            item.get("valid_life_time") in ("forever", 4294967295))


def state(observed):
    addresses = observed["addresses"]
    managed = [item for item in addresses if owned(item)]
    ipv4 = [item for item in addresses if item.get("family") == "inet"]
    linklocal = any(ipaddress.IPv4Address(item["local"]).is_link_local for item in ipv4)
    ordinary = any(not ipaddress.IPv4Address(item["local"]).is_link_local and
                   not owned(item) for item in ipv4)
    return dict(owned=bool(managed), fallback=bool(observed["carrier"] and linklocal and not ordinary))


def reconcile(read=snapshot, runner=command):
    observed = state(read())
    if observed["owned"] and not observed["fallback"]:
        # Re-read immediately before deletion; only our exact label/lifetime
        # qualifies. A new lease or manual configuration is preserved.
        latest = state(read())
        if latest["owned"] and not latest["fallback"]:
            runner([IP, "address", "del", f"{ADDRESS}/{PREFIX}", "dev", INTERFACE])
            return dict(status="FALLBACK_REMOVED")
        return dict(status="STATE_CHANGED_RETRY")
    if not observed["fallback"]:
        return dict(status="DHCP_OR_LINK_WAIT")
    if observed["owned"]:
        return dict(status="FALLBACK_READY", address=f"{ADDRESS}/{PREFIX}")
    probe = runner([ARPING, "-D", "-q", "-I", INTERFACE, "-c", "3", "-w", "4", ADDRESS], check=False)
    if probe.returncode == 1:
        return dict(status="FALLBACK_ADDRESS_IN_USE", address=ADDRESS, ipv4ll="retained")
    if probe.returncode != 0:
        raise RuntimeError("ARP conflict check failed; fixed address not assigned: " + probe.stderr.strip())
    latest = state(read())
    if not latest["fallback"] or latest["owned"]:
        return dict(status="STATE_CHANGED_RETRY")
    runner([IP, "address", "add", f"{ADDRESS}/{PREFIX}", "dev", INTERFACE, "label", LABEL])
    if not state(read())["owned"]:
        raise RuntimeError("compatibility address readback failed")
    return dict(status="FALLBACK_ADDED", address=f"{ADDRESS}/{PREFIX}", ipv4ll="retained")


def main():
    import rx_only
    if os.geteuid() != 0:
        raise ValueError("run through the board's libresdr-network-fallback.service")
    rx_only.target_check()
    result = reconcile()
    if result["status"] not in ("FALLBACK_READY", "DHCP_OR_LINK_WAIT"):
        print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(json.dumps(dict(status="STOP", error=str(error))))
        raise SystemExit(1)
