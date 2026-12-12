#!/usr/bin/env python3
"""Reconcile only the Jupyter mDNS alias on Yuri's Ethernet link."""
import ipaddress
import socket
import time

import network_fallback

HOST = "jupyter.libresdr-yuri.local"
AVAHI = "org.freedesktop.Avahi"
INET = 0
NO_REVERSE = 16


def address(state):
    if not state["carrier"]:
        return None
    items = [(item, ipaddress.IPv4Address(item["local"])) for item in state["addresses"]
             if item.get("family") == "inet" and item.get("scope") in ("global", "link")
             and not any(item.get(flag) for flag in ("tentative", "deprecated", "dadfailed"))
             and item.get("preferred_life_time") != 0]
    # Prefer a real DHCP/manual address, then the compatibility address that
    # stock Avahi also prefers, then IPv4LL when that is the only usable route.
    return next((str(ip) for item, ip in sorted(items, key=lambda p: (
        p[1].is_link_local, network_fallback.owned(p[0]), int(p[1])))), None)


class Publisher:
    def __init__(self, make_group):
        self.make_group = make_group
        self.group = None
        self.current = None

    def update(self, desired):
        if desired == self.current:
            if self.group is not None and self.group.GetState(timeout=4) in (3, 4):
                raise RuntimeError(f"Avahi did not establish {HOST}: collision or failure")
            return False
        if self.group is not None:
            self.group.Free(timeout=4)
            self.group = None
            self.current = None
        if desired is not None:
            index, ip = desired
            self.group = self.make_group()
            # Publishing a second PTR for this IP would collide with the
            # original libresdr-yuri.local registration. Publish forward-only.
            self.group.AddAddress(index, INET, NO_REVERSE, HOST, ip, timeout=4)
            self.group.Commit(timeout=4)
            self.current = desired
        print(f"{HOST} -> {desired[1] if desired else '(withdrawn)'}", flush=True)
        return True


def main():
    import dbus  # python3-dbus is already installed in the Yuri base image.

    bus = dbus.SystemBus()
    owner = bus.get_name_owner(AVAHI)
    server = dbus.Interface(bus.get_object(owner, "/"), AVAHI + ".Server")

    def make_group():
        path = server.EntryGroupNew(timeout=4)
        return dbus.Interface(bus.get_object(owner, path), AVAHI + ".EntryGroup")

    pub = Publisher(make_group)
    # The D-Bus connection owns the records. On stop or daemon restart the
    # old group disappears. A failed D-Bus call exits for systemd to retry.
    while True:
        ip = address(network_fallback.snapshot())
        current = (socket.if_nametoindex(network_fallback.INTERFACE), ip) if ip else None
        pub.update(current)
        time.sleep(3)


if __name__ == "__main__":
    main()
