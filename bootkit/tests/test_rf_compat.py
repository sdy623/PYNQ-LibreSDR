"""Explicit RF profile selection must not widen legacy checks or touch other DT data."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import kit
import recipes

BUILD = Path(os.environ.get("BOOTKIT_BUILD_DIR", str(ROOT / "work/buildroot")))
BASE = ROOT / "inputs/hardware/libresdr.dtb"
HWH = ROOT / "inputs/hardware/system.hwh"
PHY = "/axi/spi@e0006000/ad9361-phy@0"


class RfProfileSettingsTests(unittest.TestCase):
    def test_old_default_stays_9363_and_unknown_profiles_are_rejected(self):
        self.assertEqual(recipes.settings({}).get("RF_PROFILE"), "ad9363a")
        self.assertEqual(recipes.settings({"RF_PROFILE": "ad9361"}).get("RF_PROFILE"), "ad9361")
        with self.assertRaisesRegex(ValueError, "RF_PROFILE"):
            recipes.settings({"RF_PROFILE": "ad9364"})


@unittest.skipUnless(sys.platform != "win32" and (BUILD / "host/bin/fdtput").exists(), "requires native fdtput")
class RfProfileDtbTests(unittest.TestCase):
    def test_explicit_9361_changes_only_binding_and_root_policy(self):
        original = BASE.read_bytes()
        before = kit.audit_module().read_fdt(original)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "system.dtb"
            report = kit.stage_linux_dtb(BASE, dest, BUILD / "host/bin/fdtput", rf_profile="ad9361")
            after = kit.audit_module().read_fdt(dest.read_bytes())
            expected = {path: dict(props) for path, props in before.items()}
            expected[PHY]["compatible"] = b"adi,ad9361\0"
            expected["/chosen"]["bootargs"] = b"console=ttyPS0,115200 earlycon root=/dev/mmcblk0p2 ro rootwait net.ifnames=0\0"
            self.assertEqual(after, expected)
            self.assertEqual(BASE.read_bytes(), original)
            self.assertFalse(report["only_chosen_bootargs_changed"])
            self.assertEqual(kit.board_dtb_contract(dest, HWH, rf_profile="ad9361")["rf_profile"], "ad9361")
            with self.assertRaisesRegex(ValueError, "binding"):
                kit.board_dtb_contract(dest, HWH)
            with self.assertRaises(FileExistsError):
                kit.stage_linux_dtb(BASE, dest, BUILD / "host/bin/fdtput", rf_profile="ad9361")

    def test_legacy_check_cannot_accept_9361_without_explicit_profile(self):
        report = kit.board_dtb_contract(BASE, HWH)
        self.assertEqual(report["rf_profile"], "ad9363a")
        with self.assertRaisesRegex(ValueError, "binding"):
            kit.board_dtb_contract(BASE, HWH, rf_profile="ad9361")

    def test_profile_does_not_allow_two_channel_or_clock_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "system.dtb"
            kit.stage_linux_dtb(BASE, dest, BUILD / "host/bin/fdtput", rf_profile="ad9361")
            subprocess.run([BUILD / "host/bin/fdtput", dest, PHY, "adi,2rx-2tx-mode-enable"], check=True)
            with self.assertRaisesRegex(ValueError, "one-channel"):
                kit.board_dtb_contract(dest, HWH, rf_profile="ad9361")

    def test_small_bundle_reconstructs_only_r6_root_policy_then_changes_binding(self):
        import rf_compat
        with tempfile.TemporaryDirectory() as tmp:
            # Build a small valid FIT/script fixture instead of requiring an
            # earlier private release directory in a fresh public checkout.
            baseline = Path(tmp) / "baseline"
            baseline.mkdir()
            (baseline / "system.dtb").write_bytes(BASE.read_bytes())
            (baseline / "zImage").write_bytes(b"test-only-kernel-payload")
            (baseline / "BOOT.BIN").write_bytes(b"test-only-unchanged-boot-payload")
            rf_compat.make_fit(baseline, BUILD / "host", 1796947200)
            (baseline / "boot.cmd").write_text(kit.boot_script().replace("/dev/mmcblk0p2 ro ", "/dev/mmcblk0p2 rw "))
            subprocess.run([BUILD / "host/bin/mkimage", "-A", "arm", "-T", "script", "-C", "none", "-n", "LibreSDR SD boot", "-d", "boot.cmd", "boot.scr"], cwd=baseline, env=dict(os.environ, SOURCE_DATE_EPOCH="1796947200"), check=True, capture_output=True)
            output = Path(tmp) / "candidate"
            result = rf_compat.build(baseline, BUILD / "host", HWH, output, reconstruct_r6=True)
            self.assertEqual(result["baseline_kind"], "RECONSTRUCTED_R6_BASELINE")
            self.assertTrue(result["transition"]["kernel_unchanged"])
            self.assertTrue(result["transition"]["only_rf_binding_changed"])
            self.assertEqual((output / "baseline/BOOT.BIN").read_bytes(), (baseline / "BOOT.BIN").read_bytes())
            with self.assertRaises(FileExistsError):
                rf_compat.build(baseline, BUILD / "host", HWH, output, reconstruct_r6=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
