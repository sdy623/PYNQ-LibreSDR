"""Contract tests: the software builder must not depend on vendor installations."""
import importlib.util
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BootkitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = None
        if (ROOT / "kit.py").exists():
            spec = importlib.util.spec_from_file_location("bootkit", ROOT / "kit.py")
            cls.module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.module)

    def kit(self):
        self.assertIsNotNone(self.module, "independent build entry has not been implemented")
        return self.module

    def test_host_build_has_no_vivado_or_petalinux_requirement(self):
        k = self.kit()
        report = k.evaluate_host("Linux", "x86_64", 10 * 1024**3,
                                 {x: "/usr/bin/" + x for x in k.HOST_COMMANDS})
        self.assertEqual(report["blockers"], [])
        self.assertNotIn("vivado", report["commands"])
        self.assertNotIn("petalinux-build", report["commands"])

    def test_preflight_reports_missing_tools_and_space_separately(self):
        k = self.kit()
        r = k.evaluate_host("Linux", "x86_64", 1024, {})
        self.assertIn("HOST_TOOLS_MISSING", [x["code"] for x in r["blockers"]])
        self.assertIn("HOST_SPACE_LOW", [x["code"] for x in r["blockers"]])

    def test_preflight_finds_the_downloaded_rootfs(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "downloads").mkdir()
            (root / "downloads/jammy.arm.3.0.1.tar.gz").write_bytes(b"test")
            with patch.object(k, "HERE", root):
                self.assertTrue(k.preflight()["image_inputs"]["pynq_rootfs"])

    def test_build_environment_excludes_wsl_windows_paths_with_spaces(self):
        k = self.kit()
        self.assertTrue(callable(getattr(k, "build_environment", None)), "isolated native build environment is missing")
        env = k.build_environment({"PATH": "/usr/bin:/mnt/c/Program Files/Git/cmd:/opt/bin", "LANG": "ja_JP.UTF-8"})
        self.assertEqual(env["PATH"], "/usr/bin:/opt/bin")
        self.assertEqual(env["LANG"], "ja_JP.UTF-8")

    def test_native_build_limits_package_jobs_and_builds_filesystem_tools(self):
        k = self.kit()
        self.assertIn("host-dosfstools", k.HOST_TARGETS)
        self.assertIn("host-e2fsprogs", k.HOST_TARGETS)
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            with patch.object(k, "fetch_buildroot", return_value=root / "source"), patch.object(k, "WORK", root / "work"), patch.object(k, "run"), patch.object(k.vendor_sources, "entries", return_value={}):
                base, _ = k.configure(2)
            self.assertIn("BR2_JLEVEL=2", base)

    def test_buildroot_accepts_a_separate_native_output_without_moving_old_work(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            output = root / "native-output"
            output.mkdir()
            (output / ".config").write_text("existing configuration\n")
            with patch.object(k, "fetch_buildroot", return_value=root / "source"), patch.object(k, "run") as run, patch.object(k.vendor_sources, "entries", return_value={}):
                base, actual = k.configure(2, output)
            self.assertEqual(actual, output)
            self.assertIn("O=" + str(output.resolve()), base)
            run.assert_not_called()
            self.assertEqual((output / ".config").read_text(), "existing configuration\n")

    def test_kernel_build_does_not_require_board_files_and_checks_its_outputs(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            output = Path(t)
            kernel = output / "build/linux-test"
            (kernel / "include/config").mkdir(parents=True)
            (kernel / "include/config/kernel.release").write_text("5.15.36-libresdr-pynq\n")
            (kernel / ".config").write_text("CONFIG_IIO=y\n")
            (output / "images").mkdir()
            zimage = bytearray(64)
            zimage[0x24:0x28] = bytes.fromhex("18286f01")
            (output / "images/zImage").write_bytes(zimage)
            modules = output / "target/lib/modules/5.15.36-libresdr-pynq/extra"
            modules.mkdir(parents=True)
            elf = bytearray(64)
            elf[:6] = b"\x7fELF\x01\x01"
            elf[18:20] = bytes([40, 0])
            (modules / "zocl.ko").write_bytes(elf + b"vermagic=5.15.36-libresdr-pynq SMP mod_unload ARMv7 \0")
            from types import SimpleNamespace
            with patch.object(k, "configure", return_value=(["make"], output)), patch.object(k, "run") as run, patch.object(k, "hardware_inputs", side_effect=AssertionError("kernel-only touched hardware gate")), patch.object(k, "preflight", return_value={"blockers": []}), patch.object(k, "WORK", output), patch.object(k.shutil, "disk_usage", return_value=SimpleNamespace(free=20 * 1024**3)):
                result = k.kernel_build(2, output)
            command = run.call_args.args[0]
            self.assertIn("BR2_LINUX_KERNEL_DTS_SUPPORT=", command)
            self.assertIn("BR2_LINUX_KERNEL_CUSTOM_DTS_PATH=", command)
            self.assertIn("linux", command)
            self.assertIn("pynq-zocl", command)
            self.assertNotIn("uboot", command)
            self.assertEqual(result["kernel_release"], "5.15.36-libresdr-pynq")
            self.assertEqual(result["board_dtb"], "PENDING_HARDWARE_HANDOFF")
            self.assertTrue((output / "kernel-result.json").is_file())
            checked = {"evidence": "VERIFIED_TEST_DTB_CONTRACT"}
            board_result = k.kernel_result(output, checked_board_dtb=checked)
            self.assertEqual(board_result["board_dtb"], "VERIFIED_BUILT_STATIC")
            self.assertEqual(board_result["board_dtb_contract"], checked)
            (modules / "zocl.ko").write_bytes(elf + b"vermagic=wrong-version SMP\0")
            with self.assertRaisesRegex(ValueError, "vermagic"):
                k.kernel_result(output)

    def test_tar_export_rejects_escape_before_writing_anything(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            archive = root / "bad.tar.gz"
            with tarfile.open(archive, "w:gz") as f:
                for name in ("repo/good", "repo/../../escape"):
                    member = tarfile.TarInfo(name)
                    member.size = 1
                    f.addfile(member, io.BytesIO(b"x"))
            with self.assertRaisesRegex(ValueError, "unsafe"):
                k.extract_source(archive, root / "source")
            self.assertFalse((root / "source").exists())
            self.assertFalse((root / "escape").exists())

    def test_tar_export_keeps_executable_and_refuses_existing_tree(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            archive = root / "good.tar.gz"
            with tarfile.open(archive, "w:gz") as f:
                member = tarfile.TarInfo("repo/build.sh")
                member.mode, member.size = 0o755, 4
                f.addfile(member, io.BytesIO(b"test"))
            k.extract_source(archive, root / "source")
            self.assertEqual((root / "source/build.sh").read_bytes(), b"test")
            with self.assertRaises(FileExistsError):
                k.extract_source(archive, root / "source")

    def test_output_never_overwrites_existing_directory(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "keep").mkdir()
            (root / "keep/data").write_text("keep")
            with self.assertRaises(FileExistsError):
                k.new_output(root / "keep")
            self.assertEqual((root / "keep/data").read_text(), "keep")

    @unittest.skipIf(sys.platform == "win32", "symlink creation tested on Linux")
    def test_rootfs_overlay_leaf_symlink_is_preserved_but_never_followed(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            archive = root / "links.tar.gz"
            with tarfile.open(archive, "w:gz") as f:
                member = tarfile.TarInfo("repo/overlay/init")
                member.type, member.linkname = tarfile.SYMTYPE, "/sbin/init"
                f.addfile(member)
            k.extract_source(archive, root / "source")
            self.assertEqual((root / "source/overlay/init").readlink(), Path("/sbin/init"))
            with tarfile.open(archive, "w:gz") as f:
                member = tarfile.TarInfo("repo/link")
                member.type, member.linkname = tarfile.SYMTYPE, t
                f.addfile(member)
                member = tarfile.TarInfo("repo/link/escape")
                member.size = 1
                f.addfile(member, io.BytesIO(b"x"))
            with self.assertRaisesRegex(ValueError, "unsafe"):
                k.extract_source(archive, root / "rejected")
            self.assertFalse((root / "escape").exists())

    def test_boot_script_uses_second_partition_and_explicit_fit_config(self):
        k = self.kit()
        text = k.boot_script()
        self.assertIn("root=/dev/mmcblk0p2", text)
        self.assertIn("image.ub", text)
        self.assertIn("#conf-libresdr", text)
        self.assertNotIn("saveenv", text)
        self.assertNotIn("fpga load", text)
        self.assertIn("net.ifnames=0", text)

    def test_boot_files_archive_contains_only_the_matching_fat_files(self):
        import zipfile
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            names = ("BOOT.BIN", "image.ub", "boot.scr", "BOOT_KIT.txt")
            for name in names:
                (root / name).write_bytes(name.encode())
            (root / "not-for-fat.elf").write_bytes(b"intermediate")
            archive = k.package_boot_files(root)
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(tuple(z.namelist()), names)
                for name in names:
                    self.assertEqual(z.read(name), name.encode())
            with self.assertRaises(FileExistsError):
                k.package_boot_files(root)

    def test_fit_readback_checks_selected_kernel_and_dtb_bytes(self):
        from types import SimpleNamespace
        k = self.kit()
        nodes = {
            "/configurations": {"default": b"conf-libresdr\0"},
            "/configurations/conf-libresdr": {"kernel": b"kernel-1\0", "fdt": b"fdt-1\0"},
            "/images/kernel-1": {"data": b"kernel"},
            "/images/fdt-1": {"data": b"dtb"},
        }
        parser = SimpleNamespace(read_fdt=lambda data: nodes, string=lambda data: data.rstrip(b"\0").decode())
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for name, content in (("image.ub", b"fit"), ("zImage", b"kernel"), ("system.dtb", b"dtb")):
                (root / name).write_bytes(content)
            with patch.object(k, "audit_module", return_value=parser):
                self.assertTrue(k.verify_fit_payloads(root)["dtb_bytes_match"])
                (root / "system.dtb").write_bytes(b"stale dtb")
                with self.assertRaisesRegex(ValueError, "system.dtb"):
                    k.verify_fit_payloads(root)
                nodes["/configurations"]["default"] = b"other\0"
                with self.assertRaisesRegex(ValueError, "default configuration"):
                    k.verify_fit_payloads(root)

    def test_gzip_export_checks_all_bytes_and_preserves_existing_archives(self):
        import gzip
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            raw, compressed = root / "image.img", root / "image.img.gz"
            data = bytes(range(256)) * 10000 + b"end"
            raw.write_bytes(data)
            result = k.compress_gzip(raw, compressed)
            self.assertEqual(result["raw_bytes"], len(data))
            self.assertTrue(result["decompressed_byte_compare"])
            self.assertEqual(raw.read_bytes(), data)
            with self.assertRaises(FileExistsError):
                k.compress_gzip(raw, compressed)
            raw.write_bytes(data[:-1] + b"X")
            with self.assertRaisesRegex(ValueError, "payload differs"):
                k.verify_gzip(raw, compressed)

    def test_image_config_matches_filesystem_tools_and_partition_types(self):
        k = self.kit()
        self.assertTrue(callable(getattr(k, "smoke_image_config", None)))
        cfg = k.smoke_image_config()
        self.assertIn('extraargs = "-F 32"', cfg)
        self.assertIn('partition-type = 0x0c', cfg)
        self.assertIn('size = 64M', cfg)
        self.assertNotIn(';', cfg, "genimage integer options reject C-style semicolons")
        self.assertIn('use-mke2fs = true', cfg, "genext2fs is not part of the toolchain")

    def test_mbr_reader_finds_two_non_overlapping_partitions(self):
        k = self.kit()
        import struct
        b = bytearray(512)
        b[510:] = b"\x55\xaa"
        for offset, flag, typ, start, sectors in ((446, 0x80, 0x0c, 2048, 65536),
                                                 (462, 0, 0x83, 67584, 131072)):
            struct.pack_into("<B3sB3sII", b, offset, flag, b"\0"*3, typ, b"\0"*3, start, sectors)
        r = k.read_mbr(bytes(b))
        self.assertEqual([(p["type"], p["start"], p["sectors"]) for p in r],
                         [(12, 2048, 65536), (131, 67584, 131072)])
        struct.pack_into("<I", b, 462+8, 4096)
        with self.assertRaisesRegex(ValueError, "overlap"):
            k.read_mbr(bytes(b))

    def test_combined_image_partition_is_checked_not_just_source_files(self):
        k = self.kit()
        self.assertTrue(callable(getattr(k, "verify_partition", None)))
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "part").write_bytes(b"A" * 512)
            (root / "image").write_bytes(b"\0" * 512 + b"A" * 512)
            p = {"start": 1, "sectors": 1}
            k.verify_partition(root / "image", root / "part", p)
            (root / "image").write_bytes(b"\0" * 512 + b"B" * 512)
            with self.assertRaisesRegex(ValueError, "partition payload"):
                k.verify_partition(root / "image", root / "part", p)
            (root / "image").write_bytes(b"\0" * 512)
            with self.assertRaisesRegex(ValueError, "truncated"):
                k.verify_partition(root / "image", root / "part", p)

    def test_hardware_gate_retains_both_historical_failures(self):
        k = self.kit()
        # Portable stimuli for the observed failure types, not redistributed
        # private historical bundles or a claim to repeat their provenance audit.
        from zipfile import ZipFile
        import copy
        audit = k.audit_module()
        hardware = dict(memory_bytes=2**30, uart_external_ports=[], registers=[],
                        uart=[dict(index=0, base=0xe0000000, enabled=True, route="EMIO"),
                              dict(index=1, base=0xe0001000, enabled=False, route="MIO")])
        tree = dict(memory_bytes=2**30, stdout_exists=True, stdout_status="okay",
                    serial=[dict(status="okay", ranges=[(0xe0000000,4096)])], dmac=[])
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            with ZipFile(root / "fixture.xsa", "w") as archive:
                archive.writestr("xsa.json", json.dumps(dict(generatedVersion="fixture", generatedTimestamp="fixture", devices=[dict(part=dict(name="xc7z020clg400-2"))])))
                archive.writestr("system.hwh", b"fixture")
                archive.writestr("system_top.bit", b"fixture")
            (root / "fixture.dtb").write_bytes(b"fixture")
            bundle = dict(id="regression-stimulus", lineage="synthetic test only", files=dict(xsa="fixture.xsa", dtb="fixture.dtb"))
            with patch.object(audit, "hardware", return_value=hardware), patch.object(audit, "device_tree", return_value=tree):
                jan = audit.report(bundle, root)
            mismatch = copy.deepcopy(tree)
            mismatch["memory_bytes"] = 2**29
            mismatch["serial"][0]["ranges"] = [(0xe0001000,4096)]
            with patch.object(audit, "hardware", return_value=hardware), patch.object(audit, "device_tree", return_value=mismatch):
                march = audit.report(bundle, root)
            self.assertIn("UART_EMIO_NOT_EXPORTED", [x["code"] for x in jan["findings"]])
            self.assertIn("DDR_DESCRIPTION_MISMATCH", [x["code"] for x in march["findings"]])
            self.assertIn("UART_STAGE_MISMATCH", [x["code"] for x in march["findings"]])

    def test_software_gate_does_not_substitute_a_historical_or_foreign_bundle(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            report = k.hardware_inputs(root)
            self.assertEqual([x["code"] for x in report["blockers"]], ["HARDWARE_HANDOFF_MISSING"])
            (root / "manifest.json").write_text(json.dumps({"target": "e200", "approval": {"status": "PENDING"}}))
            report = k.hardware_inputs(root)
            codes = [x["code"] for x in report["blockers"]]
            self.assertIn("NOT_LIBRESDR", codes)
            self.assertIn("BOARD_REVIEW_PENDING", codes)

    def test_software_gate_does_not_accept_empty_approval_or_external_files(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "manifest.json").write_text(json.dumps({
                "target": "libresdr", "approval": {"status": "APPROVED", "record": ""},
                "files": {"xsa": "../outside.xsa"}}))
            report = k.hardware_inputs(root)
            codes = [x["code"] for x in report["blockers"]]
            self.assertIn("BOARD_REVIEW_PENDING", codes)
            self.assertIn("HANDOFF_FILE_OUTSIDE_BUNDLE", codes)

    def test_final_image_gate_stops_before_creating_any_output(self):
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            with patch.object(k, "HERE", root), patch.object(k, "run") as run:
                with self.assertRaisesRegex(ValueError, "HARDWARE_HANDOFF_MISSING"):
                    k.package_image(root / "buildroot", root / "rootfs", root / "release")
            run.assert_not_called()
            self.assertFalse((root / "release").exists())

    def test_final_packaging_places_fsbl_before_static_pl_and_uboot(self):
        k = self.kit()
        bif = k.boot_bif()
        self.assertLess(bif.index("[bootloader] fsbl.elf"), bif.index("system.bit"))
        self.assertLess(bif.index("system.bit"), bif.index("u-boot.elf"))
        cfg = k.final_image_config(Path("/tmp/rootfs.ext4"))
        self.assertIn('"BOOT.BIN", "image.ub", "boot.scr"', cfg)
        self.assertIn('size = 256M', cfg)
        self.assertIn('extraargs = "-F 32"', cfg)
        self.assertIn('image = "/tmp/rootfs.ext4"', cfg)
        self.assertNotIn(';', cfg)

    @unittest.skipIf(sys.platform == "win32" or os.environ.get("BOOTKIT_UNIT_ONLY"), "uses the built dtc")
    def test_uboot_checks_actual_embedded_dtb_and_console_against_linux(self):
        import subprocess
        k = self.kit()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            tree = root / "build/uboot-custom"
            (tree / "arch/arm/dts").mkdir(parents=True)
            (root / "images").mkdir()
            (tree / ".config").write_text("CONFIG_OF_EMBED=y\nCONFIG_ENV_IS_NOWHERE=y\n")
            dts = root / "test.dts"
            dts.write_text('''/dts-v1/; / { #address-cells = <1>; #size-cells = <1>;
              aliases { serial0 = &uart0; }; chosen { stdout-path = "serial0:115200n8"; };
              memory@0 { device_type = "memory"; reg = <0 0x40000000>; };
              uart0: serial@e0000000 { compatible = "xlnx,xuartps"; reg = <0xe0000000 0x1000>; status = "okay"; };
            };''')
            dtb = tree / "arch/arm/dts/libresdr.dtb"
            host = Path(os.environ.get("BOOTKIT_BUILD_DIR", ROOT / "work/buildroot")) / "host"
            subprocess.run([host / "bin/dtc", "-I", "dts", "-O", "dtb", "-o", dtb, dts], check=True)
            data = dtb.read_bytes()
            elf = bytearray(64)
            elf[:6] = b"\x7fELF\x01\x01"
            elf[18:20] = bytes([40, 0])
            (root / "images/u-boot").write_bytes(elf + data)
            report = {"device_tree": k.audit_module().device_tree(data)}
            self.assertTrue(k.check_built_uboot(root, report)["embedded_dtb"])
            bad = {"device_tree": dict(report["device_tree"], memory_bytes=512 * 1024**2)}
            with self.assertRaisesRegex(ValueError, "memory"):
                k.check_built_uboot(root, bad)
            bad = {"device_tree": dict(report["device_tree"], uart_base=0xe0001000)}
            with self.assertRaisesRegex(ValueError, "console"):
                k.check_built_uboot(root, bad)
            (root / "images/u-boot").write_bytes(elf)
            with self.assertRaisesRegex(ValueError, "embedded"):
                k.check_built_uboot(root, report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
