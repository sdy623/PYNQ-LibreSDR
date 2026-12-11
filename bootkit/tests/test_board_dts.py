"""Compile the maintained board trees and reject historical mapping regressions.

BOOTKIT_BUILD_DIR selects the native build; BOOTKIT_HWH can explicitly select
another reviewed fixture. By default, use this repository's r5 handoff HWH.
"""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path(os.environ.get("BOOTKIT_BUILD_DIR", str(ROOT / "work/buildroot")))
LINUX = BUILD / "build/linux-custom"
DTC = BUILD / "host/bin/dtc"
HWH = Path(os.environ.get("BOOTKIT_HWH", str(ROOT / "inputs/hardware/system.hwh")))


@unittest.skipUnless(not os.environ.get("BOOTKIT_UNIT_ONLY") and sys.platform != "win32" and DTC.exists() and LINUX.exists() and HWH.exists(), "requires the pinned native Linux build and HWH")
class BoardDtsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("verify_dts", ROOT / "boards/libresdr/verify_dts.py")
        cls.verify = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.verify)
        cls.source = (ROOT / "boards/libresdr/linux/libresdr.dts").read_text()
        cls.hwh = HWH.read_bytes()

    def compile(self, source):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            dts, cpp, dtb = [folder / n for n in ("test.dts", "test.pp.dts", "test.dtb")]
            dts.write_text(source)
            with cpp.open("wb") as out:
                subprocess.run(["gcc", "-E", "-nostdinc", "-undef", "-D__DTS__", "-x", "assembler-with-cpp", "-I", str(LINUX / "arch/arm/boot/dts"), "-I", str(LINUX / "scripts/dtc/include-prefixes"), str(dts)], stdout=out, check=True)
            subprocess.run([str(DTC), "-I", "dts", "-O", "dtb", "-o", str(dtb), str(cpp)], check=True, capture_output=True)
            return dtb.read_bytes()

    def test_real_tree_matches_hwh_and_static_ownership(self):
        report = self.verify.check_linux(self.compile(self.source), self.hwh)
        self.assertEqual(report["dma"]["axi_ad9361_adc_dma"]["dt_spi"], 57)
        self.assertEqual(report["dma"]["axi_ad9361_dac_dma"]["dt_spi"], 56)

    def test_f2p_pin_is_not_a_gic_spi_number(self):
        bad = self.source.replace("<0 57 IRQ_TYPE_LEVEL_HIGH>", "<0 13 IRQ_TYPE_LEVEL_HIGH>")
        with self.assertRaisesRegex(ValueError, "GIC SPI"):
            self.verify.check_linux(self.compile(bad), self.hwh)

    def test_reference_board_fclk_is_rejected(self):
        bad = self.source.replace("clocks = <&clkc 15>", "clocks = <&clkc 16>")
        with self.assertRaisesRegex(ValueError, "FCLK"):
            self.verify.check_linux(self.compile(bad), self.hwh)

    def test_fifo_destination_cannot_replace_axis(self):
        bad = self.source.replace("adi,destination-bus-type = <1>", "adi,destination-bus-type = <2>")
        with self.assertRaisesRegex(ValueError, "destination-bus-type"):
            self.verify.check_linux(self.compile(bad), self.hwh)

    def test_tezuka_rf_gpio_cannot_replace_libresdr_mapping(self):
        bad = self.source.replace("reset-gpios = <&gpio0 100 0>", "reset-gpios = <&gpio0 66 0>")
        with self.assertRaisesRegex(ValueError, "RF GPIO"):
            self.verify.check_linux(self.compile(bad), self.hwh)

    def test_usb_external_phy_cannot_bypass_reset_branch(self):
        bad = self.source.replace('dr_mode = "otg";', 'dr_mode = "otg"; usb-phy = <&ad936x_clkin>;')
        with self.assertRaisesRegex(ValueError, "ULPI"):
            self.verify.check_linux(self.compile(bad), self.hwh)


if __name__ == "__main__":
    unittest.main(verbosity=2)
