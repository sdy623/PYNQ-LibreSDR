"""Regression: rw bypassed the actual root-fsck service on all four r5 boots."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import kit

BUILD = Path(os.environ.get("BOOTKIT_BUILD_DIR", str(ROOT / "work/buildroot")))
FSTAB = "/dev/mmcblk0p2 / ext4 defaults,noatime 0 1\n/dev/mmcblk0p1 /boot vfat ro,defaults 0 2\n"
FSCK = "[Unit]\nConditionPathIsReadWrite=!/\nConditionPathExists=!/run/initramfs/fsck-root\n[Service]\nExecStart=/lib/systemd/systemd-fsck\n"
REMOUNT = "[Unit]\nAfter=systemd-fsck-root.service\n[Service]\nExecStart=/lib/systemd/systemd-remount-fs\n"


def script_image(text):
    body = struct.pack(">II", len(text.encode()), 0) + text.encode()
    header = bytearray(64)
    struct.pack_into(">I", header, 0, 0x27051956)
    struct.pack_into(">I", header, 12, len(body))
    struct.pack_into(">I", header, 24, zlib.crc32(body))
    header[30:32] = bytes((6, 0))
    struct.pack_into(">I", header, 4, zlib.crc32(header))
    return header + body


class RootBootPolicyTests(unittest.TestCase):
    def test_historical_rw_and_conflicting_later_rw_are_rejected(self):
        for mode in ("rw", "ro rw", "rw ro", "ro ro", ""):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "initially mount ro"):
                kit.check_root_bootargs("root=/dev/mmcblk0p2 " + mode)
        kit.check_root_bootargs("root=/dev/mmcblk0p2 ro rootwait")

    def test_only_mount_mode_changes_preserving_caller_tokens(self):
        original = "console=ttyPS0,115200 root=/dev/mmcblk0p2 rw rootwait custom=value fsck.repair=preen"
        expected = original.replace(" rw ", " ro ")
        self.assertEqual(kit.readonly_bootargs(original), expected)
        self.assertEqual(kit.readonly_bootargs(expected), expected)
        self.assertEqual(kit.readonly_bootargs("root=x rw x=1 ro y=2"), "root=x ro x=1 y=2")
        self.assertEqual(kit.readonly_bootargs("root=x x=1"), "root=x x=1 ro")

    def test_forced_repair_and_skipping_fsck_are_rejected(self):
        for flag in ("fsck.repair=yes", "fsck.mode=skip", "fastboot"):
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, "skip fsck"):
                kit.check_root_bootargs("root=/dev/mmcblk0p2 ro " + flag)

    def test_script_and_maintained_dts_use_ro(self):
        line = next(line for line in kit.boot_script().splitlines() if line.startswith("setenv bootargs"))
        kit.check_root_bootargs(line.split("'", 2)[1])
        dts = (ROOT / "boards/libresdr/linux/libresdr.dts").read_text()
        line = next(line for line in dts.splitlines() if "bootargs =" in line)
        kit.check_root_bootargs(line.split('"')[1])

    def test_actual_compiled_script_not_source_alone_is_checked(self):
        image = script_image(kit.boot_script())
        self.assertEqual(kit.read_boot_script(image), kit.boot_script())
        image[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "CRC"):
            kit.read_boot_script(image)

    def test_root_check_requires_pass1_and_ordered_rw_remount(self):
        result = kit.check_rootfs_units(FSTAB, FSCK, REMOUNT)
        self.assertEqual(result["after_check_mount"], "rw")
        self.assertEqual(result["board_execution"], "PENDING")
        for args, message in (
            ((FSTAB.replace("0 1", "0 0"), FSCK, REMOUNT), "pass 1"),
            ((FSTAB.replace("defaults,noatime", "ro,noatime"), FSCK, REMOUNT), "remount"),
            ((FSTAB, FSCK.replace("=!/", "=/"), REMOUNT), "Condition"),
            ((FSTAB, FSCK, REMOUNT.replace("After=", "Before=")), "after root fsck"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                kit.check_rootfs_units(*args)

    def test_keep_raw_is_optional_and_compression_failure_retains_raw(self):
        for keep in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                raw = Path(tmp) / "disk.img"
                raw.write_bytes(b"clean root payload" * 4096)
                archive, result = kit.deliver_image(raw, "gzip", keep)
                self.assertEqual(raw.exists(), keep)
                self.assertTrue(archive.is_file())
                self.assertTrue(result["decompressed_byte_compare"])
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "disk.img"
            raw.write_bytes(b"keep")
            with patch.object(kit, "compress_gzip", side_effect=ValueError("failure")):
                with self.assertRaises(ValueError):
                    kit.deliver_image(raw, "gzip")
            self.assertEqual(raw.read_bytes(), b"keep")


@unittest.skipUnless(not os.environ.get("BOOTKIT_UNIT_ONLY") and sys.platform != "win32" and (BUILD / "host/bin/fdtput").exists(), "requires built DTC/mkimage tools")
class CompiledBootPolicyTests(unittest.TestCase):
    def test_real_dtb_staging_changes_only_bootargs_and_protects_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source, dest = tmp / "source.dtb", tmp / "system.dtb"
            dts = tmp / "test.dts"
            dts.write_text('/dts-v1/; / { model = "test"; chosen { bootargs = "root=/dev/mmcblk0p2 rw custom=kept"; }; memory@0 { device_type = "memory"; }; };')
            subprocess.run([BUILD / "host/bin/dtc", "-I", "dts", "-O", "dtb", "-o", source, dts], check=True, capture_output=True)
            original = source.read_bytes()
            report = kit.stage_linux_dtb(source, dest, BUILD / "host/bin/fdtput")
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(report["after"], "root=/dev/mmcblk0p2 ro custom=kept")
            self.assertTrue(report["only_chosen_bootargs_changed"])
            with self.assertRaises(FileExistsError):
                kit.stage_linux_dtb(source, source, BUILD / "host/bin/fdtput")

    def test_real_mkimage_script_decodes_and_rejects_crc_damage(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cmd, script = tmp / "boot.cmd", tmp / "boot.scr"
            cmd.write_text(kit.boot_script())
            subprocess.run([BUILD / "host/bin/mkimage", "-A", "arm", "-T", "script", "-C", "none", "-n", "test", "-d", cmd, script], check=True, capture_output=True)
            self.assertEqual(kit.read_boot_script(script.read_bytes()), kit.boot_script())

    def test_readonly_script_cannot_hide_rw_in_the_selected_compiled_fit_dtb(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "test.dts").write_text('/dts-v1/; / { chosen { bootargs = "root=/dev/mmcblk0p2 rw"; }; };')
            subprocess.run([BUILD / "host/bin/dtc", "-I", "dts", "-O", "dtb", "-o", tmp / "system.dtb", tmp / "test.dts"], check=True, capture_output=True)
            (tmp / "zImage").write_bytes(b"host-only FIT fixture")
            (tmp / "image.its").write_text(kit.fit_source())
            env = dict(os.environ, PATH=str(BUILD / "host/bin") + os.pathsep + os.environ["PATH"])
            subprocess.run([BUILD / "host/bin/mkimage", "-f", "image.its", "image.ub"], cwd=tmp, env=env, check=True, capture_output=True)
            (tmp / "boot.cmd").write_text(kit.boot_script())
            (tmp / "boot.scr").write_bytes(script_image(kit.boot_script()))
            with self.assertRaisesRegex(ValueError, "initially mount ro"):
                kit.verify_root_boot_policy(tmp, tmp / "not-a-rootfs", tmp / "unused-debugfs")


if __name__ == "__main__":
    unittest.main(verbosity=2)
