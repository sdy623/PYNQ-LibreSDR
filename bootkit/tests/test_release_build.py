import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import release_info
import release_inventory
import vendor_sources
import kit
import hardware_assets
import io
import tarfile


class ReleaseMetadataTests(unittest.TestCase):
    def test_time_and_kernel_abi(self):
        self.assertEqual(release_info.epoch(), 1796947200)
        self.assertEqual(release_info.metadata()["kernel_release"], "5.15.36-libresdr-pynq")
        self.assertEqual(release_info.metadata()["rf_profile"], "ad9361")

    def test_package_source_versions_are_not_lost(self):
        packages = release_inventory.parse_status("Package: binary\nStatus: install ok installed\nVersion: 1.2-3+b1\nArchitecture: armhf\nSource: source (1.2-3)\n\nPackage: removed\nStatus: deinstall ok config-files\n")
        self.assertEqual(packages, [dict(package="binary", version="1.2-3+b1", architecture="armhf", source="source", source_version="1.2-3")])

    def test_locks_and_gitmodules_agree(self):
        modules = (HERE.parent / ".gitmodules").read_text()
        for name, pin in vendor_sources.entries().items():
            self.assertIn("path = vendor/" + name, modules)
            self.assertIn("url = " + pin["git_url"], modules)
            self.assertRegex(pin["commit"], r"^[0-9a-f]{40}$")

    def test_buildroot_consumes_pinned_source_overrides_and_preserves_different_config(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            out = base / "output"
            pins = {name: {} for name in ("linux", "uboot", "xrt")}
            with patch.object(kit, "fetch_buildroot", return_value=base/"buildroot"), patch.object(kit, "run"), patch.object(vendor_sources, "entries", return_value=pins), patch.object(vendor_sources, "checked", side_effect=lambda name: base/name):
                kit.configure(2, out)
                contents = (out / "local.mk").read_text()
                for name, prefix in (("linux", "LINUX"), ("uboot", "UBOOT"), ("xrt", "PYNQ_ZOCL")):
                    self.assertIn(prefix + "_OVERRIDE_SRCDIR = " + str(base/name), contents)
                (out / "local.mk").write_text("user override\n")
                with self.assertRaisesRegex(ValueError, "source overrides differ"):
                    kit.configure(2, out)
                self.assertEqual((out / "local.mk").read_text(), "user override\n")


class HardwareAssetTests(unittest.TestCase):
    def test_minimal_export_import_excludes_internal_diagnostics(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root/"source"
            source.mkdir()
            files = dict(xsa="a.xsa", hwh="a.hwh", bit="a.bit", fsbl="fsbl.elf", dtb="a.dtb", linux_dts="linux/libresdr.dts", uboot_dts="uboot/libresdr.dts")
            for name in [*files.values(), "ps7_init.c", "ps7_init.h", "ps7_init.tcl"]:
                path=source/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"fixture:"+name.encode())
            manifest=dict(id=hardware_assets.R5_ID, files=files, approval=dict(status="APPROVED", record="REVIEW.md"))
            (source/"manifest.json").write_text(json.dumps(manifest))
            for name in ("REVIEW.md", "input-check.json", "static-review.json", "io-classification.json", "private.txt"):
                (source/name).write_text("internal-only-fixture")
            with patch.object(kit, "hardware_inputs", return_value=dict(blockers=[])):
                archive=hardware_assets.export(source, root/"hardware.tar.gz")
                with tarfile.open(archive) as stream:
                    names=set(stream.getnames())
                    self.assertNotIn("REVIEW.md", names)
                    self.assertNotIn("private.txt", names)
                    self.assertNotIn("input-check.json", names)
                    self.assertNotIn("static-review.json", names)
                    self.assertNotIn("io-classification.json", names)
                    self.assertIn("notices/fsbl-nonspdx-notices.json", names)
                    self.assertIn("notices/xilinx-embeddedsw-license.txt", names)
                    self.assertIn("ps7_init.c", names)
                    self.assertIn("not its raw receipt", stream.extractfile("R5_REVIEW.md").read().decode())
                result=hardware_assets.unpack(archive, root/"imported")
                self.assertEqual((result/"a.xsa").read_bytes(), (source/"a.xsa").read_bytes())
                self.assertEqual(json.loads((result/"manifest.json").read_text())["approval"]["record_kind"], "PUBLICATION_SUMMARY_OF_RETAINED_REVIEW")
                with self.assertRaises(FileExistsError):
                    hardware_assets.unpack(archive, result)
            self.assertEqual(json.loads((source/"manifest.json").read_text()), manifest)

    def test_unsafe_archive_rejected_before_creating_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            archive=root/"unsafe.tar.gz"
            with tarfile.open(archive, "w:gz") as stream:
                member=tarfile.TarInfo("../escape")
                member.size=1
                stream.addfile(member, io.BytesIO(b"x"))
            with self.assertRaisesRegex(ValueError, "unsafe"):
                hardware_assets.unpack(archive, root/"output")
            self.assertFalse((root/"output").exists())


@unittest.skipUnless(shutil.which("git"), "Git required")
class PinnedExportTests(unittest.TestCase):
    def test_initialize_accepts_empty_gitlink_dir_and_preserves_unknown_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            upstream = repo / "upstream"
            upstream.mkdir()
            subprocess.run(["git", "init", str(upstream)], check=True, capture_output=True)
            (upstream / "file").write_text("source\n")
            subprocess.run(["git", "-C", str(upstream), "add", "file"], check=True)
            subprocess.run(["git", "-C", str(upstream), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--no-gpg-sign", "-m", "fixture"], check=True, capture_output=True)
            sha = vendor_sources.git(upstream, "rev-parse", "HEAD")
            target = repo / "vendor/example"
            target.mkdir(parents=True)
            pins = {"example": dict(path="../vendor/example", commit=sha, git_url=str(upstream))}
            with patch.object(vendor_sources, "REPO", repo), patch.object(vendor_sources, "HERE", repo/"bootkit"), patch.object(vendor_sources, "entries", return_value=pins), patch.object(vendor_sources.platform, "system", return_value="Linux"):
                vendor_sources.initialize()
                self.assertEqual((target/"file").read_text(), "source\n")
                unknown = repo/"vendor/unknown"
                unknown.mkdir()
                (unknown/"keep.txt").write_text("user content\n")
                pins["unknown"] = dict(path="../vendor/unknown", commit=sha, git_url=str(upstream))
                with self.assertRaisesRegex(ValueError, "missing pinned submodule"):
                    vendor_sources.initialize(["unknown"])
                self.assertEqual((unknown/"keep.txt").read_text(), "user content\n")

    def test_export_uses_commit_and_rejects_dirty_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            source = repo / "vendor/example"
            source.mkdir(parents=True)
            subprocess.run(["git", "init", str(source)], check=True, capture_output=True)
            (source / "LICENSE").write_text("fixture notice\n")
            subprocess.run(["git", "-C", str(source), "add", "LICENSE"], check=True)
            subprocess.run(["git", "-C", str(source), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--no-gpg-sign", "-m", "fixture"], check=True, capture_output=True)
            sha = vendor_sources.git(source, "rev-parse", "HEAD")
            pins = {"example": dict(path="../vendor/example", commit=sha)}
            with patch.object(vendor_sources, "REPO", repo), patch.object(vendor_sources, "HERE", repo/"bootkit"), patch.object(vendor_sources, "entries", return_value=pins):
                output = vendor_sources.export("example", repo/"export")
                self.assertEqual((output/"LICENSE").read_text(), "fixture notice\n")
                self.assertFalse((output/".git").exists())
                (source/"LICENSE").write_text("modified\n")
                with self.assertRaisesRegex(ValueError, "modified submodule"):
                    vendor_sources.checked("example")


@unittest.skipUnless(shutil.which("make") and sys.platform != "win32", "Linux GNU Make required")
class RootMakeTests(unittest.TestCase):
    def test_root_defaults_reach_bootkit_and_make_has_no_build_side_effect(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            shutil.copyfile(HERE.parent/"Makefile", path/"Makefile")
            shutil.copyfile(HERE.parent/"release.json", path/"release.json")
            (path/"bootkit").mkdir()
            (path/"bootkit/Makefile").write_text('image:\n\t@printf "%s\\n" "$(RF_PROFILE)" "$(RUN)" "$(OUT)" > values\n')
            result = subprocess.run(["make"], cwd=path, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((path/"bootkit/values").exists())
            result = subprocess.run(["make", "image"], cwd=path, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((path/"bootkit/values").read_text().splitlines(), ["ad9361", "yuri-0.1.0-rc.1", str(path/"dist/0.1.0-rc.1-Yuri")])
