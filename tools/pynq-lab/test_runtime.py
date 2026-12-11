"""Runtime checks use synthetic sysfs ownership around the archived January DT."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from audit import ROOT, hardware, read_fdt
from runtime import PROPERTIES, check, collect

MANIFEST = Path(__file__).with_name("bundles.json")
BUNDLES = json.loads(MANIFEST.read_text()) if MANIFEST.is_file() else []
BUNDLE = BUNDLES[0] if BUNDLES else None
ARCHIVES_AVAILABLE = BUNDLE is not None and all(
    (ROOT / BUNDLE["files"][key]).is_file() for key in ("hwh", "dtb"))
ARCHIVE_REASON = "optional private January HWH/DT fixture is not included; supply bundles.json and its original files"
HW = hardware((ROOT / BUNDLE["files"]["hwh"]).read_bytes()) if ARCHIVES_AVAILABLE else None
NODES = read_fdt((ROOT / BUNDLE["files"]["dtb"]).read_bytes()) if ARCHIVES_AVAILABLE else None
RX = "/fpga-axi@0/dma@7c400000"
TX = "/fpga-axi@0/dma@7c420000"
ADC = "/fpga-axi@0/cf-ad9361-lpc@79020000"
DDS = "/fpga-axi@0/cf-ad9361-dds-core-lpc@79024000"


def fixture():
    return dict(schema=1, source="SYNTHETIC_SYSFS_WITH_ARCHIVED_DT", errors=[],
        nodes={k:{p:v.hex() for p,v in props.items() if p in PROPERTIES}
               for k,props in NODES.items()},
        platform=[dict(id="7c400000.dma", of_node=RX, driver="dma-axi-dmac"),
                  dict(id="7c420000.dma", of_node=TX, driver="dma-axi-dmac")],
        iio=[dict(id="iio:device0", of_node=ADC, driver="cf_axi_adc",
                  attrs={"name":"cf-ad9361-lpc"}, buffer={"enable":"0","length":"4096"},
                  scan={"in_voltage0_type":"le:s12/16>>0","in_voltage0_index":"0","in_voltage0_en":"0"}),
             dict(id="iio:device1", of_node=DDS, driver="cf_axi_dds",
                  attrs={"name":"cf-ad9361-dds-core-lpc"}, buffer={"enable":"0","length":"4096"},
                  scan={"out_voltage0_type":"le:s16/16>>0","out_voltage0_index":"0","out_voltage0_en":"0"})])


@unittest.skipUnless(ARCHIVES_AVAILABLE, ARCHIVE_REASON)
class RuntimeTests(unittest.TestCase):
    def codes(self, s):
        return [f["code"] for f in check(s, HW)["findings"]]

    def test_positive_route_is_not_hardware_acceptance(self):
        r=check(fixture(), HW)
        self.assertEqual(r["findings"], [])
        self.assertEqual(r["gate"], "BINDINGS_CONSISTENT_CAPTURE_PENDING")
        self.assertEqual([d["direction"] for d in r["dma"]], ["rx","tx"])
        self.assertEqual(r["dma"][0]["iio"][0]["id"], "iio:device0")
        self.assertEqual(r["capture"], "PENDING")

    def test_unbound_and_wrong_owner(self):
        for driver, code in ((None,"DMA_DRIVER_UNBOUND"),("uio_pdrv_genirq","DMA_DRIVER_MISMATCH")):
            s=fixture(); s["platform"][0]["driver"]=driver
            self.assertIn(code, self.codes(s))

    def test_disabled_parent(self):
        s=fixture(); s["nodes"]["/fpga-axi@0"]["status"]=b"disabled\0".hex()
        self.assertIn("DMA_DT_DISABLED", self.codes(s))

    def test_shifted_reg_and_size(self):
        for reg, code in (("7c40100000001000","DMA_DT_MISSING"),
                          ("7c40000000002000","DMA_RANGE_MISMATCH")):
            s=fixture();s["nodes"][RX]["reg"]=reg
            self.assertIn(code,self.codes(s))

    def test_nonidentity_bus_translation(self):
        s=fixture()
        # All children move +0x1000 in CPU address space; raw reg must not pass.
        s["nodes"]["/fpga-axi@0"]["ranges"]="0000000000001000ffffe000"
        self.assertIn("DMA_DT_MISSING", self.codes(s))

    def test_wrong_rx_dma_or_missing_iio(self):
        s=fixture(); s["nodes"][ADC]["dmas"]=s["nodes"][DDS]["dmas"]
        self.assertIn("IIO_ROUTE_MISSING", self.codes(s))
        s=fixture(); s["iio"]=[]
        self.assertIn("IIO_ROUTE_MISSING", self.codes(s))

    def test_truncated_dma_specifier(self):
        s=fixture(); s["nodes"][ADC]["dmas"]="00000016"
        self.assertIn("DMA_SPECIFIER_INVALID", self.codes(s))

    def test_wrong_dma_channel(self):
        s=fixture();s["nodes"][ADC]["dmas"]="0000001600000001"
        self.assertIn("DMA_CHANNEL_MISMATCH",self.codes(s))

    def test_unbound_iio(self):
        s=fixture();s["iio"][0]["driver"]=None
        self.assertIn("IIO_DRIVER_UNBOUND", self.codes(s))

    def test_busy_or_unknown_buffer_blocks_new_capture(self):
        for state, code in (("1","IIO_BUFFER_BUSY"),(None,"IIO_BUFFER_STATE_UNKNOWN")):
            s=fixture();s["iio"][0]["buffer"]["enable"]=state
            self.assertIn(code,self.codes(s))

    def test_scan_format_missing(self):
        s=fixture();s["iio"][0]["scan"]={}
        self.assertIn("IIO_SCAN_FORMAT_MISSING",self.codes(s))

    def test_errors_and_missing_dt_are_not_clean(self):
        s=fixture();s["errors"]=[dict(path="/sys/foo",error="PermissionError")]
        self.assertIn("SNAPSHOT_INCOMPLETE",self.codes(s))
        s=fixture();s["nodes"]={}
        self.assertIn("DT_MISSING",self.codes(s))

    @unittest.skipUnless(os.name=="posix", "Linux sysfs names and symlinks require Linux")
    def test_collect_real_symlink_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def put(path,data):
                p=root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
            put("proc/sys/kernel/osrelease",b"fixture-kernel\n")
            dt=root/"sys/firmware/devicetree/base"
            for n,props in fixture()["nodes"].items():
                for p,v in props.items(): put("sys/firmware/devicetree/base"+n+"/"+p,bytes.fromhex(v))
            try:
                for row in fixture()["platform"]:
                    dev=root/"sys/bus/platform/devices"/row["id"];dev.mkdir(parents=True)
                    drv=root/"sys/bus/platform/drivers"/row["driver"];drv.mkdir(parents=True,exist_ok=True)
                    (dev/"of_node").symlink_to(dt/row["of_node"].lstrip("/"), target_is_directory=True)
                    (dev/"driver").symlink_to(drv, target_is_directory=True)
                for row in fixture()["iio"]:
                    dev=root/"sys/devices/platform"/row["id"];dev.mkdir(parents=True)
                    drv=root/"sys/bus/platform/drivers"/row["driver"];drv.mkdir(parents=True,exist_ok=True)
                    (dev/"of_node").symlink_to(dt/row["of_node"].lstrip("/"), target_is_directory=True)
                    (dev/"driver").symlink_to(drv,target_is_directory=True)
                    link=root/"sys/bus/iio/devices"/row["id"];link.parent.mkdir(parents=True,exist_ok=True)
                    link.symlink_to(dev,target_is_directory=True)
                    for group in ("attrs","buffer","scan"):
                        for key,value in row[group].items():
                            folder={"attrs":"", "buffer":"buffer/", "scan":"scan_elements/"}[group]
                            p=dev/(folder+key);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(value+"\n")
            except OSError as e:
                if getattr(e,"winerror",None)==1314: self.skipTest("Windows symlink privilege unavailable; run this test under Linux")
                raise
            r=collect(root)
            self.assertEqual(r["kernel_release"],"fixture-kernel")
            self.assertEqual(r["errors"],[])
            self.assertEqual(check(r,HW)["findings"],[])
            # In some kernels the IIO identity belongs to its immediate parent.
            iio=root/"sys/devices/platform/iio:device0"
            for key in ("of_node","driver"):
                target=(iio/key).resolve();(iio/key).unlink()
                (iio.parent/key).symlink_to(target,target_is_directory=True)
            self.assertEqual(check(collect(root),HW)["findings"],[])
            # Collection neither enables a buffer nor changes its length.
            self.assertEqual((root/"sys/devices/platform/iio:device0/buffer/enable").read_text(),"0\n")


class CollectionTests(unittest.TestCase):
    def test_collect_root_with_missing_sysfs(self):
        # Public, self-contained collection failure test; no archive or board.
        with tempfile.TemporaryDirectory() as tmp:
            r=collect(Path(tmp))
            self.assertEqual(r["source"],"FIXTURE_SYSFS")
            self.assertTrue(r["errors"])
            self.assertEqual(r["nodes"],{})


if __name__=="__main__": unittest.main(verbosity=2)
