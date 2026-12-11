"""RX-only startup and offline file transaction; no device or radio access."""
import importlib.util
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Radio:
    """The observed single-channel ADI attributes, at the CLI boundary."""
    def __init__(self):
        self.scales = ["0.250000"] * 4
        self.powerdown, self.gain, self.available = "1", "-89.750000 dB", "0"
        self.writes = []
        self.ignore_write = False

    def __call__(self, args):
        assert args[:3] == ["/usr/local/bin/iio_attr", "-u", "local:"]
        if args[3] == "-B":
            assert args[4:] == ["cf-ad9361-dds-core-lpc", "data_available"]
            return self.available
        assert args[3:5] == ["-o", "-c"]
        device, channel, attr = args[5:8]
        if device == "ad9361-phy":
            assert len(args) == 8, "the initializer must not write PHY attributes"
            return {("altvoltage1", "powerdown"): self.powerdown,
                    ("altvoltage1", "frequency"): "2450000000",
                    ("voltage0", "hardwaregain"): self.gain}[channel, attr]
        assert device == "cf-ad9361-dds-core-lpc"
        index = int(channel.removeprefix("altvoltage"))
        if len(args) == 9:
            assert attr == "scale" and args[8] == "0"
            self.writes.append((index, args[8]))
            if not self.ignore_write:
                self.scales[index] = "0.000000"
        return {"scale": self.scales[index], "raw": "1", "frequency": "3999511"}[attr]


class RxOnlyTests(unittest.TestCase):
    def module(self):
        path = ROOT / "target/rx_only.py"
        self.assertTrue(path.is_file(), "RX-only startup policy is missing")
        spec = importlib.util.spec_from_file_location("rx_only", path)
        result = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(result)
        return result

    def test_startup_only_zeroes_four_scales_and_keeps_phy_inhibited(self):
        m, radio = self.module(), Radio()
        result = m.initialize(radio)
        self.assertEqual(radio.scales, ["0.000000"] * 4)
        self.assertEqual(radio.writes, [(0, "0"), (1, "0"), (2, "0"), (3, "0")])
        self.assertEqual(result["after"]["tx_lo_powerdown"], "1")
        self.assertEqual(result["after"]["tx_hardwaregain"], "-89.750000 dB")
        self.assertEqual(result["before"]["dds"]["altvoltage0"]["scale"], "0.250000")
        radio.writes.clear()
        m.initialize(radio)
        self.assertEqual(radio.writes, [])

    def test_unsafe_or_unreadable_preconditions_refuse_all_writes(self):
        m = self.module()
        for field, value in (("powerdown", "0"), ("gain", "-20.000000 dB"),
                             ("available", "4096"), ("available", "ERROR -2")):
            with self.subTest(field=field, value=value):
                radio = Radio()
                setattr(radio, field, value)
                with self.assertRaises(ValueError):
                    m.initialize(radio)
                self.assertEqual(radio.writes, [])

    def test_partial_write_or_bad_readback_fails_without_restoring_nonzero(self):
        m, radio = self.module(), Radio()
        radio.ignore_write = True
        with self.assertRaisesRegex(ValueError, "DDS"):
            m.initialize(radio)
        self.assertTrue(radio.writes)
        self.assertTrue(all(value == "0" for _, value in radio.writes))

    @unittest.skipIf(sys.platform == "win32", "Linux atomic file installation")
    def test_cli_install_never_changes_iio_and_only_reloads_unit_metadata(self):
        m, radio = self.module(), Radio()
        radio.scales = ["0.000000"] * 4
        commands = []
        def runner(args):
            commands.append(args)
            if args[0] == "/usr/bin/systemctl":
                return ""
            return radio(args)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            apply, snapshot = m.install_files, m.snapshot
            with patch.object(sys, "argv", ["install-rx-only.py", "install", "--receiver-stopped"]), \
                    patch.object(m.os, "geteuid", return_value=0, create=True), \
                    patch.object(m, "target_check"), patch.object(m, "require_no_clients"), \
                    patch.object(m, "command", side_effect=runner), \
                    patch.object(m, "snapshot", side_effect=lambda: snapshot(radio)), \
                    patch.object(m, "install_files", side_effect=lambda _, p, s: apply(root, p, s)):
                with contextlib.redirect_stdout(io.StringIO()) as stdout:
                    m.main()
                self.assertFalse(json.loads(stdout.getvalue())["service_restarted"])
            self.assertEqual(radio.writes, [])
            self.assertEqual(commands, [["/usr/bin/systemctl", "daemon-reload"]])
            self.assertEqual((root / m.DROPIN).read_text(), m.DROPIN_TEXT)

    @unittest.skipIf(sys.platform == "win32", "Linux atomic file installation")
    def test_interrupted_install_can_rollback_without_overwriting_foreign_files(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertTrue(callable(getattr(m, "write_new", None)), "atomic file installation is missing")
            real_write = m.write_new
            def write(path, content):
                if str(path).endswith("20-libresdr-rx-only.conf"):
                    raise OSError("fixture write failure")
                real_write(path, content)
            with patch.object(m, "write_new", side_effect=write):
                with self.assertRaisesRegex(OSError, "fixture"):
                    m.install_files(root, m.payloads(), {})
            backup = next((root / m.STATE).iterdir())
            m.rollback_files(root, backup)
            self.assertFalse((root / m.SCRIPT).exists())
            self.assertFalse((root / m.DROPIN).exists())

    def test_numeric_parser_rejects_cli_labels_multiple_values_and_nonfinite(self):
        m = self.module()
        self.assertEqual(m.number("-89.750000 dB", " dB"), -89.75)
        for value in ("altvoltage0: 0.25", "0\n0.25", "NaN", "Infinity", "ERROR -2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                m.number(value)

    @unittest.skipIf(sys.platform == "win32", "Linux atomic file installation")
    def test_install_is_files_only_backed_up_and_rollback_never_accesses_radio(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payloads = m.payloads()
            result = m.install_files(root, payloads, {"fixture": "already muted"})
            backup = Path(result["backup"])
            self.assertEqual(json.loads((backup / "state.json").read_text())["radio_state"],
                             {"fixture": "already muted"})
            for path, content in payloads.items():
                self.assertEqual((root / path).read_bytes(), content)
            result2 = m.install_files(root, payloads, {})
            self.assertEqual(result2["changes"], "ALREADY_INSTALLED")
            m.rollback_files(root, backup)
            for path in payloads:
                self.assertFalse((root / path).exists())
            self.assertTrue((backup / "state.json").is_file())

    @unittest.skipIf(sys.platform == "win32", "Linux atomic file installation")
    def test_unknown_existing_file_and_changed_installed_file_are_preserved(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payloads = m.payloads()
            first = root / next(iter(payloads))
            first.parent.mkdir(parents=True)
            first.write_text("user configuration")
            with self.assertRaisesRegex(ValueError, "existing"):
                m.install_files(root, payloads, {})
            self.assertEqual(first.read_text(), "user configuration")
            first.unlink()
            result = m.install_files(root, payloads, {})
            first.write_text("later user change")
            with self.assertRaisesRegex(ValueError, "changed"):
                m.rollback_files(root, Path(result["backup"]))
            self.assertEqual(first.read_text(), "later user change")
            self.assertTrue(all((root / name).exists() for name in payloads))

    @unittest.skipIf(sys.platform == "win32", "native symlink test")
    def test_install_rejects_redirected_parent_directory(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "root"
            outside = Path(temporary) / "outside"
            root.mkdir(); outside.mkdir()
            (root / "usr").symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "symlink"):
                m.install_files(root, m.payloads(), {})
            self.assertEqual(list(outside.iterdir()), [])

    def test_active_iio_connection_blocks_persistent_install(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(ValueError, "Stop"):
                m.require_no_clients(Path(temporary), lambda args: "ESTAB client")

    @unittest.skipIf(sys.platform == "win32", "Linux sysfs path names")
    def test_client_check_handles_unnamed_trigger_and_rejects_enabled_buffers(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            devices = root / "sys/bus/iio/devices"
            for index, name in enumerate(("cf-ad9361-dds-core-lpc", "cf-ad9361-lpc")):
                device = devices / f"iio:device{index}"
                (device / "buffer").mkdir(parents=True)
                (device / "name").write_text(name)
                (device / "buffer/enable").write_text("0\n")
            (devices / "iio:device4").mkdir()  # observed trigger has no name
            m.require_no_clients(root, lambda args: "")
            (devices / "iio:device1/buffer/enable").write_text("1\n")
            with self.assertRaisesRegex(ValueError, "Stop"):
                m.require_no_clients(root, lambda args: "")

    def test_overlay_installs_fail_closed_prestart_without_replacing_unit(self):
        m = self.module()
        import rootfs
        with tempfile.TemporaryDirectory() as temporary:
            overlay = Path(temporary) / "overlay.tar"
            rootfs.write_overlay(overlay)
            with tarfile.open(overlay) as archive:
                for name, content in m.payloads().items():
                    self.assertEqual(archive.extractfile(name).read(), content)
                self.assertNotIn("lib/systemd/system/iiod.service", archive.getnames())
                dropin = archive.extractfile(m.DROPIN).read().decode()
                self.assertIn("ExecStartPre=/usr/bin/python3 -B /usr/local/share/libresdr/rx_only.py initialize", dropin)
                self.assertNotIn("ExecStartPre=-", dropin)

    def test_old_resume_has_no_new_gate_new_overlay_requires_both_exact_payloads(self):
        m = self.module()
        import rootfs
        import userspace
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = root / "old.tar"
            with tarfile.open(old, "w"):
                pass
            self.assertFalse(userspace.validate_rx_only_image(lambda c: self.fail(c), old))
            new = root / "new.tar"
            rootfs.write_overlay(new)
            payloads = {"cat /" + name: content for name, content in m.payloads().items()}
            self.assertTrue(userspace.validate_rx_only_image(payloads.__getitem__, new))
            payloads["cat /" + m.DROPIN] = b"[Service]\n"
            with self.assertRaisesRegex(ValueError, "RX-only"):
                userspace.validate_rx_only_image(payloads.__getitem__, new)


if __name__ == "__main__":
    unittest.main(verbosity=2)
