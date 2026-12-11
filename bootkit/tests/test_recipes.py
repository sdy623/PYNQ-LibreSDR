"""Exercise the real Make graph and the thin adapter, without FPGA/full-image builds."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import kit
import recipes as r
import hardware_handoff as h


@unittest.skipUnless(shutil.which("make") and sys.platform != "win32", "requires native GNU make")
class MakeGraphTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copyfile(ROOT / "Makefile", self.root / "Makefile")
        (self.root / "recipes.py").write_text('''import json, os, sys, time
from pathlib import Path
name = sys.argv[1]
with Path("calls.jsonl").open("a") as stream:
    stream.write(json.dumps(dict(name=name, out=os.environ["OUT"], mode=os.environ["MODE"])) + "\\n")
time.sleep(0.005)
sys.exit(7 if name == os.environ.get("FAIL_STAGE") else 0)
''')

    def make(self, *args, fail=""):
        return subprocess.run(["make", "--no-print-directory", "-j8", "PYTHON=" + sys.executable, *args],
                              cwd=self.root, env=dict(os.environ, FAIL_STAGE=fail), capture_output=True, text=True)

    def calls(self):
        return [json.loads(line) for line in (self.root / "calls.jsonl").read_text().splitlines()]

    def test_default_is_only_help(self):
        self.assertEqual(self.make().returncode, 0)
        self.assertEqual([c["name"] for c in self.calls()], ["help"])

    def test_parallel_image_is_serial_ordered_and_never_builds_hardware(self):
        output = str(self.root / "directory with spaces" / "release")
        result = self.make("image", "OUT=" + output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c["name"] for c in self.calls()],
                         ["guard", "check-inputs", "bootstrap", "preflight", "host-tools", "software", "userspace", "rootfs", "image"])
        self.assertTrue(all(c["out"] == output for c in self.calls()))

    def test_failed_upstream_stops_all_consumers(self):
        self.assertNotEqual(self.make("image", fail="software").returncode, 0)
        self.assertEqual(self.calls()[-1]["name"], "software")
        self.assertFalse(any(c["name"] in ("userspace", "rootfs", "image") for c in self.calls()))

    def test_kernel_rootfs_has_no_hardware_gate(self):
        self.assertEqual(self.make("rootfs", "MODE=kernel").returncode, 0)
        self.assertEqual([c["name"] for c in self.calls()],
                         ["guard", "bootstrap", "preflight", "host-tools", "kernel", "userspace", "rootfs"])

    def test_readonly_checks_do_not_download_or_freeze(self):
        self.assertEqual(self.make("preflight", "check-inputs").returncode, 0)
        self.assertEqual([c["name"] for c in self.calls()], ["preflight", "check-inputs"])

    def test_resume_does_not_rerun_userspace_or_replace_rootfs(self):
        self.assertEqual(self.make("resume-rootfs").returncode, 0)
        self.assertEqual([c["name"] for c in self.calls()], ["guard", "resume-rootfs"])

    def test_prepare_tree_reuses_components_without_recompiling(self):
        self.assertEqual(self.make("prepare-tree", "BUILD_DIR=/accepted/view").returncode, 0)
        self.assertEqual([c["name"] for c in self.calls()], ["guard", "prepare-tree"])

    def test_hardware_has_explicit_prepare_probe_build_export(self):
        self.assertEqual(self.make("hardware").returncode, 0)
        self.assertEqual([c["name"] for c in self.calls()],
                         ["hardware-deps", "hardware-probe", "hardware-prepare", "hardware", "hardware-export"])

    def test_discovery_bundle_never_enters_the_image_or_hardware_graph(self):
        (self.root / "discovery_bundle.py").write_text('''import json,sys
from pathlib import Path
Path("bundle-call.json").write_text(json.dumps(sys.argv[1:]))
''')
        work = str(self.root / "small offline bundle")
        result = self.make("discovery-bundle", "DISCOVERY_DIR=" + work)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "calls.jsonl").exists())
        self.assertEqual(json.loads((self.root / "bundle-call.json").read_text()), ["--work-dir", work])

    def test_rf_boot_fix_has_no_full_build_dependencies(self):
        (self.root / "rf_compat.py").write_text('''import json,sys
from pathlib import Path
Path("rf-call.json").write_text(json.dumps(sys.argv[1:]))
''')
        output = str(self.root / "new RF boot bundle")
        result = self.make("rf-boot-fix", "RF_PROFILE=ad9361", "RECONSTRUCT_R6=1",
                           "BASELINE_DIR=/accepted/r5", "HOST_DIR=/native/host", "RF_OUT=" + output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "calls.jsonl").exists())
        args = json.loads((self.root / "rf-call.json").read_text())
        self.assertEqual(args[args.index("--rf-profile") + 1], "ad9361")
        self.assertEqual(args[args.index("--output") + 1], output)
        self.assertIn("--reconstruct-r6", args)


class RecipeStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.patch = patch.object(r, "HERE", self.root / "kit")
        self.patch.start()
        self.addCleanup(self.patch.stop)
        r.HERE.mkdir()
        (r.HERE.parent / "release.json").write_text("fixture\n")
        for name in ("Makefile", "recipes.py", "kit.py", "sources.lock.json", "hardware.py", "hardware_handoff.py",
                     "hostdeps.py", "userspace.py", "rootfs.py", "rootfs_metadata.py", "discovery_bundle.py", "rf_compat.py", "vendor_sources.py", "release_info.py", "release_inventory.py", "storage.py"):
            (r.HERE / name).write_text("fixture\n")
        tools = r.HERE.parent / "tools/pynq-lab"
        tools.mkdir(parents=True)
        for name in ("audit.py", "runtime.py"):
            (tools / name).write_text("fixture\n")
        self.config = r.settings({"RUN": "fixture", "CACHE": str(self.root / "native-cache"), "ROOTFS_DIR": str(self.root / "legacy-rootfs")})
        self.state = r.HERE / "work/recipes/fixture/software"

    def test_kernel_freeze_ignores_broken_hardware_and_mode_transition(self):
        handoff = Path(self.config["HARDWARE_DIR"])
        handoff.mkdir(parents=True)
        (handoff / "manifest.json").write_text("broken JSON")
        r.freeze(self.config, "software")
        (handoff / "manifest.json").write_text("changed and still broken")
        self.config.update(MODE="kernel", JOBS=1)
        self.assertEqual(r.freeze(self.config, "software"), self.state)

    def test_real_input_and_configuration_changes_require_new_run(self):
        r.freeze(self.config, "software")
        (r.HERE / "README.md").write_text("documentation change")
        (r.HERE / "tests").mkdir()
        (r.HERE / "tests/new_test.py").write_text("test-only change")
        r.freeze(self.config, "software")
        (r.HERE / "userspace.py").write_text("real input changed\n")
        with self.assertRaisesRegex(ValueError, "source/config changed"):
            r.freeze(self.config, "software")
        self.config["RUN"] = "another"
        r.freeze(self.config, "software")
        self.config["ROOTFS_SIZE"] = 9000
        with self.assertRaisesRegex(ValueError, "source/config changed"):
            r.freeze(self.config, "software")

    def test_board_bundle_changes_are_frozen_only_on_consumption(self):
        handoff = Path(self.config["HARDWARE_DIR"])
        handoff.mkdir(parents=True)
        (handoff / "manifest.json").write_text(json.dumps({"files": {"bit": "board.bit"}}))
        (handoff / "board.bit").write_bytes(b"old")
        r.freeze(self.config, "board")
        (handoff / "board.bit").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "source/config changed"):
            r.freeze(self.config, "board")

    def test_successful_stage_reuses_but_input_change_and_dependency_damage_block(self):
        source, first, second = [self.root / name for name in ("source", "first", "second")]
        source.write_text("input")
        action = Mock(side_effect=lambda: first.write_text("built"))
        r.stage(self.state, "first", action, [first], inputs=[source])
        r.stage(self.state, "first", action, [first], inputs=[source])
        self.assertEqual(action.call_count, 1)
        child = Mock(side_effect=lambda: second.write_text("child"))
        r.stage(self.state, "second", child, [second], ("first",))
        source.write_text("changed input")
        with self.assertRaisesRegex(ValueError, "input changed"):
            r.stage(self.state, "second", child, [second], ("first",))
        self.assertEqual(child.call_count, 1)
        self.assertEqual(second.read_text(), "child")

    def test_missing_or_changed_output_cannot_hide_behind_a_receipt(self):
        output = self.root / "output"
        r.stage(self.state, "fixture", lambda: output.write_text("built"), [output])
        output.write_text("modified")
        with self.assertRaisesRegex(ValueError, "output changed"):
            r.stage(self.state, "fixture", Mock(), [output])

    @unittest.skipIf(sys.platform == "win32", "symlink creation tested on Linux")
    def test_output_symlink_retargeting_is_not_hidden_by_its_old_target(self):
        first, second, link = [self.root / name for name in ("first", "second", "link")]
        first.write_text("same bytes")
        second.write_text("same bytes")
        os.utime(second, ns=(first.stat().st_atime_ns, first.stat().st_mtime_ns))
        link.symlink_to(first)
        r.stage(self.state, "linked", lambda: None, [link])
        link.unlink()
        link.symlink_to(second)
        with self.assertRaisesRegex(ValueError, "output changed"):
            r.stage(self.state, "linked", Mock(), [link])

    def test_failure_never_publishes_success_or_deletes_partial_output(self):
        output = self.root / "partial"
        def failure():
            output.write_text("keep diagnostics")
            raise RuntimeError("build failed")
        with self.assertRaisesRegex(RuntimeError, "build failed"):
            r.stage(self.state, "failed", failure, [output])
        self.assertFalse((self.state / "failed.json").exists())
        self.assertEqual(output.read_text(), "keep diagnostics")

    def test_kernel_mode_image_is_rejected_before_any_build(self):
        self.config["MODE"] = "kernel"
        with patch.object(r, "require_host"), patch.dict(os.environ, REQUESTED_GOALS="image"), patch.object(r, "freeze") as freeze:
            with self.assertRaisesRegex(ValueError, "MODE=board"):
                r.run_recipe("guard", self.config)
        freeze.assert_not_called()

    def test_make_preflight_reports_userspace_tools_without_installing(self):
        with patch.object(r, "require_host"), patch.object(r.shutil, "which", return_value=None), patch.object(r, "invoke") as invoke:
            with self.assertRaisesRegex(ValueError, "cmake, pkg-config, dpkg-deb"):
                r.run_recipe("preflight", self.config)
        invoke.assert_not_called()

    def test_guard_protects_unknown_outputs_before_freezing_or_building(self):
        out = Path(self.config["OUT"])
        out.mkdir(parents=True)
        (out / "baseline").write_text("keep")
        with patch.object(r, "require_host"), patch.dict(os.environ, REQUESTED_GOALS="image"), patch.object(r, "freeze") as freeze, patch.object(r, "invoke") as invoke:
            with self.assertRaisesRegex(ValueError, "before building"):
                r.run_recipe("guard", self.config)
        freeze.assert_not_called()
        invoke.assert_not_called()
        self.assertEqual((out / "baseline").read_text(), "keep")

    def test_package_may_consume_existing_rootfs_but_image_cannot_overwrite_it(self):
        rootfs = Path(self.config["ROOTFS_DIR"])
        rootfs.mkdir(parents=True)
        r.guard_outputs(self.config, self.state, {"package"})
        with self.assertRaisesRegex(ValueError, "rootfs output preserved"):
            r.guard_outputs(self.config, self.state, {"image"})
        r.guard_outputs(self.config, self.state, {"kernel"})

    @unittest.skipIf(sys.platform == "win32", "requires Linux flock")
    def test_two_recipe_processes_cannot_write_the_shared_area_together(self):
        with r.build_lock():
            with self.assertRaisesRegex(ValueError, "another Make recipe"):
                with r.build_lock():
                    self.fail("second writer entered")

    def test_hardware_prepare_does_not_require_a_toolchain_path_until_probe(self):
        r.freeze(self.config, "hardware")
        self.config["TOOLCHAIN"] = "/opt/Xilinx"
        r.freeze(self.config, "hardware")

    def test_prepared_hdl_edits_invalidate_preparation_receipt(self):
        work = self.root / "hardware"
        (work / "hdl/projects/libresdr").mkdir(parents=True)
        tcl = work / "hdl/projects/libresdr/system_bd.tcl"
        tcl.write_text("approved settings")
        for name in ("preparation.json", "changes.patch"):
            (work / name).write_text("fixture")
        r.stage(self.state, "prepare", lambda: None, lambda: r.preparation_outputs(work))
        tcl.write_text("changed settings")
        with self.assertRaisesRegex(ValueError, "output changed"):
            r.stage(self.state, "prepare", Mock(), lambda: r.preparation_outputs(work))

    def test_rootfs_failed_compose_has_one_explicit_metadata_resume(self):
        marker = self.root / "runtime.json"
        r.stage(self.state, "userspace", lambda: marker.write_text("accepted"), [marker])
        rootfs = Path(self.config["ROOTFS_DIR"])
        def invoke(script, command, *args):
            if command == "compose":
                rootfs.mkdir(parents=True)
                (rootfs / "partial-diagnostic").write_text("keep")
                raise RuntimeError("metadata check failed")
            self.assertEqual(command, "resume-compose")
            for name in ("rootfs.ext4", "zImage", "kernel.config"):
                (rootfs / name).write_text("fixture")
            kit.save_json(rootfs / "result.json", {"evidence": "VERIFIED_ROOTFS_IMAGE"})
        with patch.object(r, "require_host"), patch.object(r, "freeze", return_value=self.state), patch.object(r, "invoke", side_effect=invoke):
            with self.assertRaisesRegex(RuntimeError, "metadata check failed"):
                r.run_recipe("rootfs", self.config)
            with self.assertRaisesRegex(ValueError, "existing rootfs output preserved"):
                r.run_recipe("rootfs", self.config)
            r.run_recipe("resume-rootfs", self.config)
            self.assertEqual((rootfs / "partial-diagnostic").read_text(), "keep")
            self.assertTrue((self.state / "rootfs.json").exists())

    def test_paths_use_caller_overrides_without_shell_splitting(self):
        config = r.settings({"RUN": "paths", "CACHE": str(self.root / "cache"),
                             "OUT": str(self.root / "out with spaces"), "JOBS": "2"})
        self.assertEqual(config["BUILD_DIR"], str(self.root / "cache/buildroot"))
        self.assertEqual(config["OUT"], str(self.root / "out with spaces"))
        with self.assertRaisesRegex(ValueError, "whitespace"):
            r.settings({"BUILD_DIR": str(self.root / "not native")})

    def test_keep_raw_is_explicit_and_frozen(self):
        self.assertFalse(self.config["KEEP_RAW"])
        self.assertTrue(r.settings({"KEEP_RAW": "1"})["KEEP_RAW"])
        with self.assertRaisesRegex(ValueError, "KEEP_RAW"):
            r.settings({"KEEP_RAW": "yes"})
        r.freeze(self.config, "software")
        self.config["KEEP_RAW"] = True
        with self.assertRaisesRegex(ValueError, "source/config changed"):
            r.freeze(self.config, "software")

    def test_rf_profile_is_frozen_and_passed_to_packaging(self):
        r.freeze(self.config, "software")
        self.config["RF_PROFILE"] = "ad9361"
        with self.assertRaisesRegex(ValueError, "source/config changed"):
            r.freeze(self.config, "software")
        for profile in ("ad9363a", "ad9361"):
            self.config["RF_PROFILE"] = profile
            with patch.object(r, "require_host"), patch.object(r, "freeze", return_value=self.state), patch.object(r, "kernel_outputs", return_value=[]), patch.object(r, "stage") as stage, patch.object(r, "invoke") as invoke:
                r.run_recipe("package", self.config)
                stage.call_args.args[2]()
                args = invoke.call_args.args
                self.assertEqual(args[args.index("--rf-profile") + 1], profile)

    def test_package_passes_keep_raw_and_tracks_both_deliveries(self):
        for keep in (False, True):
            self.config["KEEP_RAW"] = keep
            with patch.object(r, "require_host"), patch.object(r, "freeze", return_value=self.state), patch.object(r, "kernel_outputs", return_value=[]), patch.object(r, "stage") as stage, patch.object(r, "invoke") as invoke:
                r.run_recipe("package", self.config)
                call = stage.call_args.args
                call[2]()
                self.assertEqual("--keep-raw" in invoke.call_args.args, keep)
                self.assertEqual(Path(self.config["OUT"]) / "libresdr-pynq.img" in call[3], keep)

    def test_declared_genimage_patch_is_required_not_an_old_manual_binary(self):
        build = self.root / "buildroot"
        (build / "build/host-genimage-17").mkdir(parents=True)
        (build / ".config").write_text('BR2_GLOBAL_PATCH_DIR="/external/patches"\n')
        source = build / "build/host-genimage-17/util.c"
        source.write_text("char buf[4096];\n" * 2)
        with self.assertRaisesRegex(ValueError, "patch is not applied"):
            r.host_outputs(build)
        source.write_text("char buf[256 * 1024];\n" * 2)
        self.assertIn(build / "host/bin/genimage", r.host_outputs(build))


class DeliveryContractTests(unittest.TestCase):
    def test_distribution_integrity_is_one_pass_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            names = ("libresdr-pynq.img.gz", "libresdr-boot-files.zip", "BOOT.BIN", "image.ub", "boot.scr")
            for name in names:
                (output / name).write_bytes(name.encode())
            result = dict(image=str(output / names[0]), hardware_manifest="/handoff/manifest.json", rootfs_result="/rootfs/result.json")
            with patch.object(kit.hashlib, "sha256", wraps=hashlib.sha256) as digest:
                record = kit.write_distribution_records(output, result)
                self.assertEqual(digest.call_count, 5)
                with self.assertRaises(FileExistsError):
                    kit.write_distribution_records(output, result)
                self.assertEqual(digest.call_count, 5)
            self.assertEqual(len((output / "SHA256SUMS").read_text().splitlines()), 5)
            self.assertEqual(record["files"][0]["bytes"], len(names[0]))
            self.assertEqual(record["hardware_manifest"], result["hardware_manifest"])

    def test_new_bundle_missing_review_cannot_be_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kit.save_json(root / "manifest.json", dict(target="libresdr", approval=dict(status="APPROVED", record="absent.md")))
            self.assertIn("BOARD_REVIEW_MISSING", [item["code"] for item in kit.hardware_inputs(root)["blockers"]])

    def test_software_and_image_select_handoff_without_replacing_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / "selected"
            with patch.object(kit, "hardware_inputs", return_value={"blockers": [{"code": "TEST_STOP"}]}) as gate, patch.object(kit, "WORK", root):
                with self.assertRaisesRegex(ValueError, "TEST_STOP"):
                    kit.software(1, root / "build", selected)
                self.assertEqual(gate.call_args.args, (selected,))
                with self.assertRaisesRegex(ValueError, "TEST_STOP"):
                    kit.package_image(root / "build", root / "rootfs", root / "out", "gzip", selected)
                self.assertEqual(gate.call_args.args, (selected,))
            self.assertFalse((root / "out").exists())

    def test_hardware_export_rejects_unmatched_or_incomplete_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            kit.save_json(work / "preparation.json", {})
            kit.save_json(work / "build-result.json", {"evidence": "HARDWARE_BUILD_FAILED"})
            with self.assertRaisesRegex(ValueError, "matching successful"):
                h.export(work, work / "handoff")
            self.assertFalse((work / "handoff").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
