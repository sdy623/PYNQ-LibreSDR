"""Regression tests on archived evidence and small deliberately damaged fixtures."""
import copy
import json
import struct
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from zipfile import ZipFile

from audit import ROOT, device_tree, hardware, read_fdt, reg_ranges, report

MANIFEST = Path(__file__).with_name("bundles.json")
BUNDLES = json.loads(MANIFEST.read_text()) if MANIFEST.is_file() else []
ARCHIVES_AVAILABLE = len(BUNDLES) >= 3 and all(
    (ROOT / name).is_file() for bundle in BUNDLES[:3] for name in bundle["files"].values())
ARCHIVE_REASON = "optional private January/March archive fixtures are not included; supply bundles.json and its original files"
SCRATCH = ROOT/"analysis/pynq-lab/test-fixtures"
if ARCHIVES_AVAILABLE:
    SCRATCH.mkdir(parents=True,exist_ok=True)


class FdtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw=(ROOT/BUNDLES[0]["files"]["dtb"]).read_bytes() if ARCHIVES_AVAILABLE else None

    @unittest.skipUnless(ARCHIVES_AVAILABLE, ARCHIVE_REASON)
    def test_raw_nodes_and_alias(self):
        d=device_tree(self.raw)
        self.assertEqual(d["resolved_stdout"],"/axi/serial@e0000000")
        self.assertTrue(d["stdout_exists"])
        self.assertEqual(d["memory_bytes"],1073741824)

    def test_short_and_wrong_magic(self):
        # These parser rejection cases do not require historical hardware data.
        raw=self.raw if self.raw is not None else bytes(40)
        for b in (b"",raw[:20],b"xxxx"+raw[4:]):
            with self.assertRaises(ValueError):
                read_fdt(b)

    @unittest.skipUnless(ARCHIVES_AVAILABLE, ARCHIVE_REASON)
    def test_truncation_not_accepted_as_tree(self):
        with self.assertRaises(ValueError):
            read_fdt(self.raw[:-20])

    @unittest.skipUnless(ARCHIVES_AVAILABLE, ARCHIVE_REASON)
    def test_bad_name_offset(self):
        raw=bytearray(self.raw)
        off=struct.unpack_from(">I",raw,8)[0]
        end=off+struct.unpack_from(">I",raw,36)[0]
        # First property follows root BEGIN_NODE and padding.
        self.assertEqual(struct.unpack_from(">I",raw,off+8)[0],3)
        struct.pack_into(">I",raw,off+16,2**32-1)
        with self.assertRaises(ValueError):
            read_fdt(raw)

    def test_parent_cells_and_64_bit_address(self):
        d={"/":{"#address-cells":struct.pack(">I",2),"#size-cells":struct.pack(">I",2)},
           "/memory":{"reg":struct.pack(">4I",1,0,0,0x40000000)}}
        self.assertEqual(reg_ranges(d,"/memory"),[(2**32,2**30)])

    @unittest.skipUnless(ARCHIVES_AVAILABLE, ARCHIVE_REASON)
    def test_fit_default_selects_linux_dtb(self):
        direct=device_tree((ROOT/BUNDLES[1]["files"]["dtb"]).read_bytes())
        fit=device_tree((ROOT/BUNDLES[2]["files"]["dtb"]).read_bytes())
        self.assertEqual(fit["fit"],dict(config="conf-1",image="fdt-0"))
        for k in ("memory_bytes","stdout","serial","dmac"):
            self.assertEqual(fit[k],direct[k])


@unittest.skipUnless(ARCHIVES_AVAILABLE, ARCHIVE_REASON)
class BundleTests(unittest.TestCase):
    def test_archived_january(self):
        r=report(BUNDLES[0])
        self.assertEqual(r["pair_bytes_equal"],dict(hwh=True,bit=True))
        self.assertEqual([f["code"] for f in r["findings"]],["UART_EMIO_NOT_EXPORTED"])
        dma=[p for p in r["hardware"]["registers"] if p["dma_kind"]]
        self.assertEqual([p["base"] for p in dma],[0x7c400000,0x7c420000])
        self.assertEqual([p["memory_ports"][0]["SLAVEBUSINTERFACE"] for p in dma],["S_AXI_HP1","S_AXI_HP2"])
        self.assertEqual({p["intended_owner"] for p in dma},{"linux-iio/adi-dmac"})

    def test_archived_march_both_stages(self):
        for b in BUNDLES[1:]:
            r=report(b)
            self.assertEqual(r["pair_bytes_equal"],dict(hwh=True,bit=True))
            self.assertEqual(r["device_tree"]["memory_bytes"],2**29)
            codes=[f["code"] for f in r["findings"]]
            self.assertIn("UART_STAGE_MISMATCH",codes)
            self.assertIn("STDOUT_PATH_MISSING",codes)
            self.assertEqual(codes.count("DMA_DT_MISSING"),2)
            self.assertEqual(r["gate"],"BLOCKED_STATIC_MISMATCH")

    def test_mixed_hwh_rejected(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            p=Path(tmp)/"mixed.hwh"
            p.write_bytes((ROOT/BUNDLES[1]["files"]["hwh"]).read_bytes())
            b=copy.deepcopy(BUNDLES[0])
            b["files"]["hwh"]=str(p.relative_to(ROOT))
            self.assertIn("HWH_XSA_MISMATCH",[f["code"] for f in report(b)["findings"]])

    def test_disabled_and_wrong_size_dma(self):
        original=device_tree((ROOT/BUNDLES[0]["files"]["dtb"]).read_bytes())
        d=copy.deepcopy(original)
        d["dmac"][0]["status"]="disabled"
        d["dmac"][1]["ranges"]=[(0x7c420000,0x100)]
        with patch("audit.device_tree",return_value=d):
            codes=[f["code"] for f in report(BUNDLES[0])["findings"]]
        self.assertIn("DMA_DT_DISABLED",codes)
        self.assertIn("DMA_RANGE_MISMATCH",codes)

    def test_one_bad_bitstream_byte(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            p=Path(tmp)/"bad.bit"
            data=bytearray((ROOT/BUNDLES[0]["files"]["bit"]).read_bytes())
            data[-1]^=1
            p.write_bytes(data)
            b=copy.deepcopy(BUNDLES[0]);b["files"]["bit"]=str(p.relative_to(ROOT))
            self.assertIn("BIT_XSA_MISMATCH",[f["code"] for f in report(b)["findings"]])

    def test_test_only_consistent_uart_contract(self):
        # Unit-test stimulus, NOT a corrected board design or a deployment image.
        with ZipFile(ROOT/BUNDLES[0]["files"]["xsa"]) as z:
            content={n:z.read(n) for n in ("system.hwh","system_top.bit","xsa.json")}
        old=b'NAME="PCW_UART0_UART0_IO" VALUE="EMIO"'
        self.assertEqual(content["system.hwh"].count(old),1)
        content["system.hwh"]=content["system.hwh"].replace(old,b'NAME="PCW_UART0_UART0_IO" VALUE="MIO 14 .. 15"')
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            tmp=Path(tmp)
            with ZipFile(tmp/"test.xsa","w") as z:
                for name,data in content.items():
                    z.writestr(name,data)
            (tmp/"system.hwh").write_bytes(content["system.hwh"])
            b=copy.deepcopy(BUNDLES[0])
            b["files"]["xsa"]=str((tmp/"test.xsa").relative_to(ROOT))
            b["files"]["hwh"]=str((tmp/"system.hwh").relative_to(ROOT))
            r=report(b)
            self.assertEqual(r["findings"],[])
            self.assertEqual(r["gate"],"STATIC_CONSISTENT_HARDWARE_PENDING")


if __name__=="__main__":
    unittest.main(verbosity=2)

