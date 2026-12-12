import io
import unittest
from unittest.mock import Mock, patch

import build
import jupyter_mdns as mdns


def ip(value, scope="global", **kwargs):
    return dict(family="inet", local=value, scope=scope, **kwargs)


LL = ip("169.254.203.75", "link")
COMPAT = ip("192.168.1.10", prefixlen=24, label="eth0:yuri", valid_life_time="forever")
DHCP = ip("192.168.40.253", dynamic=True)


class TestDns(unittest.TestCase):
    def test_keeps_working_direct_link_and_follows_dhcp(self):
        self.assertEqual(mdns.address(dict(carrier=True, addresses=[LL, COMPAT])), "192.168.1.10")
        self.assertEqual(mdns.address(dict(carrier=True, addresses=[LL, COMPAT, DHCP])), "192.168.40.253")

    def test_ipv4ll_without_compatible_ip_and_no_carrier(self):
        self.assertEqual(mdns.address(dict(carrier=True, addresses=[LL, ip("192.168.1.10", tentative=True)])),
                         "169.254.203.75")
        self.assertIsNone(mdns.address(dict(carrier=False, addresses=[LL, COMPAT])))

    @patch("jupyter_mdns.print", create=True)
    def test_forward_only_dns_group_withdraws_on_change_or_link_down(self, _print):
        first, second = Mock(), Mock()
        first.GetState.return_value = 2
        pub = mdns.Publisher(Mock(side_effect=[first, second]))
        self.assertTrue(pub.update((9, "192.168.1.10")))
        first.AddAddress.assert_called_once_with(9, 0, 16, mdns.HOST, "192.168.1.10", timeout=4)
        first.Commit.assert_called_once()
        self.assertFalse(pub.update((9, "192.168.1.10")))
        first.Free.assert_not_called()
        self.assertTrue(pub.update((9, "192.168.40.253")))
        first.Free.assert_called_once()
        second.AddAddress.assert_called_once_with(9, 0, 16, mdns.HOST, "192.168.40.253", timeout=4)
        self.assertTrue(pub.update(None))
        second.Free.assert_called_once()

    @patch("jupyter_mdns.print", create=True)
    def test_collision_stops_without_claiming_established(self, _print):
        group = Mock()
        group.GetState.return_value = 3
        pub = mdns.Publisher(lambda: group)
        pub.update((9, "192.168.1.10"))
        with self.assertRaisesRegex(RuntimeError, "collision"):
            pub.update((9, "192.168.1.10"))


class TestImage(unittest.TestCase):
    def test_copy_detects_short_image(self):
        with self.assertRaisesRegex(ValueError, "truncated"):
            build.exact_copy(io.BytesIO(b"hi"), io.BytesIO(), 3)

    def test_payload_has_expected_scope(self):
        class Fake:
            def read(self, name):
                return {
                    "/etc/systemd/system/iiod.service.d/20-libresdr-rx-only.conf":
                        b"ExecStartPre=/usr/bin/python3 -B /usr/local/share/libresdr/rx_only.py initialize\n",
                    "/etc/systemd/system/libresdr-network-fallback.service": b"Type=oneshot\nnetwork_fallback.py",
                    "/etc/avahi/hosts": b"# empty\n",
                    "/etc/avahi/services/libresdr-iio.service": b"_iio._tcp",
                    "/etc/libiio.ini": b"[Context Attributes]\nhw_serial=\n",
                    "/etc/pynq-libresdr-release": b'{"version":"0.1.0-rc.1","initial_time_utc":"2026-12-11T00:00:00Z"}',
                }.get(name, b"Yuri 0.1.0-rc.1\n")
        add, replace = build.payload(Fake())
        self.assertEqual(len(add), 4)
        self.assertEqual(len(replace), 4)
        self.assertIn(b"altvoltage1 powerdown 1", add[next(k for k in add if "tx-lo-off" in k)])
        self.assertIn(b"Wants=libresdr-jupyter-mdns.service", add[next(k for k in add if "20-jupyter" in k)])
        self.assertIn(b"2026-12-11T00:00:00Z", replace["/etc/pynq-libresdr-release"])


if __name__ == "__main__":
    unittest.main()
