"""Boot update must retain the actual board FIT and reject unknown/active state."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "target"))
import kit
sys.modules["fdt_audit"] = kit.audit_module()


class BootUpdateTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("rf_boot_update", ROOT / "target/rf_boot_update.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_transaction_saves_actual_bytes_before_replace_and_reads_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            boot = root / "boot"
            boot.mkdir()
            (boot / "image.ub").write_bytes(b"actual board original")
            result = self.module.replace_fit(boot, root / "backups", b"new image", b"actual board original")
            self.assertEqual((Path(result["backup"]) / "image.ub").read_bytes(), b"actual board original")
            self.assertEqual((boot / "image.ub").read_bytes(), b"new image")
            self.assertEqual(result["status"], "INSTALLED_REBOOT_PENDING")
            self.assertFalse(result["rebooted"])

    def test_changed_board_file_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            boot = root / "boot"
            boot.mkdir()
            (boot / "image.ub").write_bytes(b"user changed it")
            with self.assertRaisesRegex(ValueError, "changed"):
                self.module.replace_fit(boot, root / "backups", b"new", b"expected")
            self.assertEqual((boot / "image.ub").read_bytes(), b"user changed it")
            self.assertFalse((root / "backups").exists())

    def test_failure_after_replace_restores_actual_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            boot = root / "boot"
            boot.mkdir()
            (boot / "image.ub").write_bytes(b"original")
            real = self.module.atomic_write
            def failing(path, data):
                real(path, data)
                if data == b"new":
                    raise OSError("injected post-replace failure")
            with patch.object(self.module, "atomic_write", side_effect=failing):
                with self.assertRaisesRegex(OSError, "injected"):
                    self.module.replace_fit(boot, root / "backups", b"new", b"original")
            self.assertEqual((boot / "image.ub").read_bytes(), b"original")
            saved = list((root / "backups").glob("*/image.ub"))
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0].read_bytes(), b"original")


BUILD = Path(os.environ.get("BOOTKIT_BUILD_DIR", str(ROOT / "work/buildroot")))


@unittest.skipUnless(sys.platform != "win32" and (BUILD / "host/bin/fdtput").exists(), "requires native fdtput")
class NativeBootUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import rf_compat
        cls.module = rf_compat.update
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.bundle = Path(cls.temp.name) / "bundle"
        rf_compat.build(ROOT / "dist/libresdr-rev5-pynq-3.0.1-r5-20261211", BUILD / "host",
                        ROOT / "inputs/hardware/system.hwh", cls.bundle, reconstruct_r6=True)
        cls.payload = cls.module.checked_payload(cls.bundle)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.boot = self.root / "boot"
        self.boot.mkdir()
        for name in ("BOOT.BIN", "boot.scr", "image.ub"):
            (self.boot / name).write_bytes(self.payload["baseline/" + name])
        self.state = self.root / "backups"
        self.commands = []
        def command(args):
            self.commands.append(args)
            if args[0] == "/usr/bin/findmnt":
                return json.dumps({"filesystems": [dict(target="/boot", source="/dev/mmcblk0p1", fstype="vfat", options="ro,relatime")]})
            if args[0] != "/usr/bin/mount":
                self.fail("unexpected target command: " + str(args))
            return ""
        for context in (patch.object(self.module, "BOOT", self.boot),
                        patch.object(self.module, "STATE", self.state),
                        patch.object(self.module.rx_only, "target_check"),
                        patch.object(self.module.rx_only, "command", side_effect=command),
                        patch.object(self.module.rx_only, "require_no_clients")):
            context.start()
            self.addCleanup(context.stop)

    def test_active_receiver_refuses_before_remount_or_backup(self):
        self.module.rx_only.require_no_clients.side_effect = ValueError("active receiver")
        with self.assertRaisesRegex(ValueError, "active receiver"):
            self.module.apply(self.bundle, "install", receiver_stopped=True)
        self.assertFalse(self.state.exists())
        self.assertEqual((self.boot / "image.ub").read_bytes(), self.payload["baseline/image.ub"])
        self.assertEqual(len(self.commands), 1)

    def test_actual_fit_install_and_rollback_restore_mount_mode(self):
        original = (self.boot / "image.ub").read_bytes()
        result = self.module.apply(self.bundle, "install", receiver_stopped=True)
        backup = Path(result["backup"])
        self.assertEqual((backup / "image.ub").read_bytes(), original)
        self.assertEqual((self.boot / "image.ub").read_bytes(), self.payload["image.ub"])
        self.assertEqual([c[2] for c in self.commands[1:]], ["remount,rw", "remount,ro"])
        self.assertFalse(result["rebooted"])
        reverted = self.module.apply(self.bundle, "rollback", receiver_stopped=True, backup=backup)
        self.assertEqual(reverted["status"], "ROLLED_BACK_REBOOT_PENDING")
        self.assertEqual((self.boot / "image.ub").read_bytes(), original)
        self.assertEqual(self.commands[-1][2], "remount,ro")

    def test_failed_update_restores_original_fit_and_readonly_mount(self):
        real = self.module.atomic_write
        def failing(path, data):
            real(path, data)
            if path == self.boot / "image.ub" and data == self.payload["image.ub"]:
                raise OSError("injected write failure")
        with patch.object(self.module, "atomic_write", side_effect=failing):
            with self.assertRaisesRegex(OSError, "injected"):
                self.module.apply(self.bundle, "install", receiver_stopped=True)
        self.assertEqual((self.boot / "image.ub").read_bytes(), self.payload["baseline/image.ub"])
        self.assertEqual(self.commands[-1][2], "remount,ro")

    def test_unknown_fit_is_rejected_before_writes(self):
        wrong = bytearray(self.payload["baseline/image.ub"])
        kernel = self.module.fit_parts(bytes(wrong))[1]
        wrong[wrong.find(kernel) + 123] ^= 1
        (self.boot / "image.ub").write_bytes(wrong)
        with self.assertRaisesRegex(ValueError, "integrity"):
            self.module.apply(self.bundle, "install", receiver_stopped=True)
        self.assertFalse(self.state.exists())
        self.assertEqual((self.boot / "image.ub").read_bytes(), wrong)
        self.assertEqual(len(self.commands), 1)

    def test_repack_timestamp_is_allowed_but_other_dt_properties_are_not(self):
        import rf_compat
        candidate = self.root / "compare"
        candidate.mkdir()
        image = candidate / "image.ub"
        image.write_bytes(self.payload["image.ub"])
        subprocess.run([BUILD / "host/bin/fdtput", "-t", "i", image, "/", "timestamp", "1"], check=True)
        self.module.require_same_fit(image.read_bytes(), self.payload["image.ub"])
        _, kernel, dtb = self.module.fit_parts(self.payload["image.ub"])
        (candidate / "zImage").write_bytes(kernel)
        (candidate / "system.dtb").write_bytes(dtb)
        subprocess.run([BUILD / "host/bin/fdtput", "-t", "s", candidate / "system.dtb", "/", "model", "Unexpected board"], check=True)
        rf_compat.make_fit(candidate, BUILD / "host", 1)
        with self.assertRaisesRegex(ValueError, "unknown installed"):
            self.module.require_same_fit(image.read_bytes(), self.payload["image.ub"])
        with self.assertRaisesRegex(ValueError, "more than"):
            self.module.require_transition(self.payload["baseline/image.ub"], image.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
