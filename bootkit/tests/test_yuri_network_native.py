"""Real ip/ARP helper transactions in a disposable Linux network namespace.

Run with unshare --net as root and YURI_NATIVE_ARPING pointing at a local test
binary. This test refuses the initial namespace and never opens a board URI.
DHCP/IPv4LL addresses are injected here; DHCP negotiation remains a board test.
"""
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from target import network_fallback as net


@unittest.skipUnless(os.environ.get("YURI_NATIVE_ARPING"), "isolated network test requires YURI_NATIVE_ARPING")
class NativeNetworkTests(unittest.TestCase):
    def test_address_transactions_reconnect_and_real_arp_conflict(self):
        self.assertEqual(os.geteuid(), 0)
        self.assertNotEqual(os.stat("/proc/self/ns/net").st_ino, os.stat("/proc/1/ns/net").st_ino,
                            "refusing the host network namespace")
        arping = Path(os.environ["YURI_NATIVE_ARPING"]).resolve()
        self.assertTrue(arping.is_file())
        net.ARPING = str(arping)
        def ip(*args):
            subprocess.run([net.IP, *args], check=True, capture_output=True, text=True)
        ip("link", "add", "eth0", "type", "veth", "peer", "name", "peer0")
        try:
            ip("link", "set", "eth0", "up")
            ip("link", "set", "peer0", "up")
            self.assertEqual(net.reconcile()["status"], "DHCP_OR_LINK_WAIT")
            ip("address", "add", "169.254.8.251/16", "dev", "eth0", "scope", "link")
            self.assertEqual(net.reconcile()["status"], "FALLBACK_ADDED")
            self.assertTrue(net.state(net.snapshot())["owned"])
            ip("address", "add", "192.168.0.55/24", "dev", "eth0", "valid_lft", "60", "preferred_lft", "60")
            self.assertEqual(net.reconcile()["status"], "FALLBACK_REMOVED")
            self.assertFalse(net.state(net.snapshot())["owned"])
            self.assertTrue(any(a.get("local") == "192.168.0.55" for a in net.snapshot()["addresses"]))
            ip("address", "del", "192.168.0.55/24", "dev", "eth0")
            self.assertEqual(net.reconcile()["status"], "FALLBACK_ADDED")
            ip("link", "set", "peer0", "down")
            self.assertEqual(net.reconcile()["status"], "FALLBACK_REMOVED")
            ip("link", "set", "peer0", "up")
            self.assertEqual(net.reconcile()["status"], "FALLBACK_ADDED")
            ip("address", "del", "192.168.1.10/24", "dev", "eth0")
            ip("address", "add", "192.168.1.10/24", "dev", "peer0")
            self.assertEqual(net.reconcile()["status"], "FALLBACK_ADDRESS_IN_USE")
            self.assertFalse(net.state(net.snapshot())["owned"])
            self.assertTrue(any(a.get("local") == "169.254.8.251" for a in net.snapshot()["addresses"]))
        finally:
            ip("link", "del", "eth0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
