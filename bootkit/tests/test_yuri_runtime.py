"""Yuri image policy and deterministic DHCP/fallback transitions, no board access."""
from copy import deepcopy
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from target import iio_discovery, network_fallback as net, rx_only, yuri
import rootfs


def address(ip, *, label="eth0", dynamic=False, prefix=24):
    return dict(family="inet", local=ip, prefixlen=prefix, label=label,
                dynamic=dynamic, valid_life_time=3600 if dynamic else "forever")


LL = address("169.254.8.251", prefix=16)
FIXED = address(net.ADDRESS, label=net.LABEL)
DHCP = address("192.168.0.55", dynamic=True)


class Network:
    def __init__(self, *addresses, carrier=True, arp=0):
        self.current = dict(carrier=carrier, addresses=list(addresses))
        self.commands = []
        self.arp = arp
        self.probe_hook = None

    def read(self):
        return deepcopy(self.current)

    def run(self, args, *, check=True):
        self.commands.append(args)
        if args[0] == net.ARPING:
            if self.probe_hook:
                self.probe_hook()
            return subprocess.CompletedProcess(args, self.arp, "", "ARP test error" if self.arp == 2 else "")
        if args[1:3] == ["address", "add"]:
            self.current["addresses"].append(deepcopy(FIXED))
        elif args[1:3] == ["address", "del"]:
            self.current["addresses"] = [a for a in self.current["addresses"] if not net.owned(a)]
        else:
            raise AssertionError(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    def reconcile(self):
        return net.reconcile(self.read, self.run)


class FallbackTests(unittest.TestCase):
    def test_dhcp_or_initial_wait_never_adds_or_probes_fixed_address(self):
        for addresses in ((), (DHCP,), (DHCP, LL)):
            n = Network(*addresses)
            self.assertEqual(n.reconcile()["status"], "DHCP_OR_LINK_WAIT")
            self.assertEqual(n.commands, [])

    def test_networkd_ipv4ll_starts_arp_checked_compatibility_address(self):
        n = Network(LL)
        self.assertEqual(n.reconcile()["status"], "FALLBACK_ADDED")
        self.assertEqual(n.commands[0], [net.ARPING, "-D", "-q", "-I", "eth0", "-c", "3", "-w", "4", "192.168.1.10"])
        self.assertEqual(n.commands[1], [net.IP, "address", "add", "192.168.1.10/24", "dev", "eth0", "label", "eth0:yuri"])
        self.assertIn(LL, n.current["addresses"])
        n.commands.clear()
        self.assertEqual(n.reconcile()["status"], "FALLBACK_READY")
        self.assertEqual(n.commands, [])

    def test_dhcp_success_removes_only_our_fixed_address_then_loss_recovers(self):
        n = Network(LL, FIXED, DHCP)
        self.assertEqual(n.reconcile()["status"], "FALLBACK_REMOVED")
        self.assertEqual(n.current["addresses"], [LL, DHCP])
        n.current["addresses"].remove(DHCP)
        self.assertEqual(n.reconcile()["status"], "FALLBACK_ADDED")

    def test_unplug_removes_fixed_and_replug_waits_for_networkd(self):
        n = Network(LL, FIXED, carrier=False)
        self.assertEqual(n.reconcile()["status"], "FALLBACK_REMOVED")
        n.current = dict(carrier=True, addresses=[])
        n.commands.clear()
        self.assertEqual(n.reconcile()["status"], "DHCP_OR_LINK_WAIT")
        self.assertEqual(n.commands, [])

    def test_same_ip_dhcp_lease_or_user_static_address_is_preserved(self):
        for item in (address(net.ADDRESS), address(net.ADDRESS, label=net.LABEL, dynamic=True),
                     address(net.ADDRESS, label=net.LABEL, prefix=16)):
            n = Network(LL, item)
            self.assertEqual(n.reconcile()["status"], "DHCP_OR_LINK_WAIT")
            self.assertEqual(n.commands, [])

    def test_conflict_retains_ipv4ll_without_using_contested_address(self):
        n = Network(LL, arp=1)
        self.assertEqual(n.reconcile()["status"], "FALLBACK_ADDRESS_IN_USE")
        self.assertEqual(n.current["addresses"], [LL])
        self.assertEqual(len(n.commands), 1)

    def test_probe_error_is_not_treated_as_free_address(self):
        n = Network(LL, arp=2)
        with self.assertRaisesRegex(RuntimeError, "ARP conflict check failed"):
            n.reconcile()
        self.assertEqual(n.current["addresses"], [LL])

    def test_dhcp_arriving_during_probe_prevents_static_add(self):
        n = Network(LL)
        n.probe_hook = lambda: n.current["addresses"].append(DHCP)
        self.assertEqual(n.reconcile()["status"], "STATE_CHANGED_RETRY")
        self.assertEqual(len(n.commands), 1)

    def test_changed_ownership_before_delete_is_preserved(self):
        n = Network(LL, FIXED, DHCP)
        before, after = n.read(), dict(carrier=True, addresses=[LL, address(net.ADDRESS, dynamic=True)])
        with patch.object(n, "read", side_effect=[before, after]):
            self.assertEqual(n.reconcile()["status"], "STATE_CHANGED_RETRY")
        self.assertEqual(n.commands, [])


class YuriOverlayTests(unittest.TestCase):
    def test_release_identity_retains_the_supported_base_and_user_codename(self):
        payload = yuri.payloads()
        release = iio_discovery.parse_release(payload["etc/os-release"].decode())
        self.assertEqual(release["ID"], "pynqlinux")
        self.assertEqual(release["VERSION_ID"], "3.0")
        self.assertEqual(release["UBUNTU_CODENAME"], "jammy")
        self.assertEqual(release["PRETTY_NAME"], "PYNQ-LibreSDR 0.1.0-rc.2 (Yuri)")
        self.assertEqual(release["VARIANT_ID"], "pynq-libresdr")
        self.assertEqual(release["BUILD_ID"], yuri.release()["version"])
        self.assertEqual(json.loads(payload["etc/pynq-libresdr-release"]), yuri.release())
        self.assertEqual(payload["etc/hostname"], b"libresdr-yuri\n")
        fixture = json.loads((ROOT / "tests/fixtures/pynq-r6-identity.json").read_text())
        iio_discovery.validate_target_identity(release, "armhf", "armv7l", 32, fixture["packages"])

    def test_time_is_one_release_seed_not_an_every_boot_forced_reset(self):
        payload = yuri.payloads()
        self.assertEqual(yuri.epoch(), int(datetime(2026, 12, 11, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(payload["etc/fake-hwclock.data"], b"2026-12-11 00:00:00\n")
        self.assertNotIn(b"\nFORCE=", payload["etc/default/fake-hwclock"])
        self.assertIn(b"Before=systemd-timesyncd.service", payload["etc/systemd/system/fake-hwclock.service.d/yuri.conf"])
        self.assertNotIn("var/lib/systemd/timesync/clock", payload)
        self.assertFalse(any("ExecStart=" in value.decode(errors="replace") and "date " in value.decode(errors="replace") for value in payload.values()))

    def test_overlay_has_one_eth0_owner_and_preserves_dds_and_discovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "overlay.tar"
            rootfs.write_overlay(out)
            with tarfile.open(out) as archive:
                members = {m.name: m for m in archive}
                self.assertEqual(len(members), len(archive.getmembers()), "duplicate archive paths")
                self.assertTrue(all(m.mtime == yuri.epoch() for m in members.values()))
                network = archive.extractfile("etc/systemd/network/10-libresdr.network").read()
                self.assertIn(b"DHCP=ipv4", network)
                self.assertIn(b"LinkLocalAddressing=ipv4", network)
                self.assertNotIn(b"ipv4-fallback", network)  # Not a systemd 249 value.
                self.assertNotIn(b"DHCPServer=yes", network)
                old = archive.extractfile("etc/network/interfaces.d/libresdr").read()
                self.assertNotIn(b"iface eth0", old)
                self.assertEqual(archive.extractfile(rx_only.SCRIPT).read(), rx_only.payloads()[rx_only.SCRIPT])
                self.assertIn(b"hw_model=LibreSDR Rev.5 (Yuri)\nhw_serial=\n", archive.extractfile("etc/libiio.ini").read())
                for name, expected in yuri.patch_runtime_payloads().items():
                    self.assertEqual(archive.extractfile(name).read(), expected)
                for name, target in yuri.links().items():
                    self.assertTrue(members[name].issym())
                    self.assertEqual(members[name].linkname, target)


if __name__ == "__main__":
    unittest.main(verbosity=2)
