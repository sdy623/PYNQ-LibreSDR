"""ARM userspace preparation: preserve metadata without root, mounts or binfmt."""
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class UserspaceTests(unittest.TestCase):
    def module(self):
        self.assertTrue((ROOT / "userspace.py").is_file(), "ARM userspace builder is missing")
        spec = importlib.util.spec_from_file_location("userspace", ROOT / "userspace.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_guest_uses_arm_user_mode_and_a_clean_target_environment(self):
        u = self.module()
        command = u.guest_command(Path("/tmp/rootfs"), ["/bin/true"], Path("/tmp/build"))
        self.assertIn("-q", command)
        self.assertTrue(str(command[command.index("-q") + 1]).endswith("qemu-arm-static"))
        self.assertNotIn("-R", command)
        self.assertNotIn("-S", command)
        self.assertIn("/usr/bin/env", command)
        self.assertIn("-i", command)
        self.assertIn("BOARD=libresdr", command)
        self.assertNotIn("/dev:/dev", command)
        self.assertEqual(command[-1], "/bin/true")

    def test_only_generic_archive_host_keys_are_removed_from_new_staging(self):
        u = self.module()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            ssh = root / "etc/ssh"
            ssh.mkdir(parents=True)
            for kind in ("rsa", "ecdsa", "ed25519"):
                for suffix in ("", ".pub"):
                    (ssh / f"ssh_host_{kind}_key{suffix}").write_text("fixture")
            (ssh / "sshd_config").write_text("keep configuration")
            u.remove_archive_host_keys(root)
            self.assertEqual(list(p.name for p in ssh.iterdir()), ["sshd_config"])
            u.remove_archive_host_keys(root)

    @unittest.skipIf(sys.platform == "win32", "symlink creation tested on Linux")
    def test_host_key_cleanup_rejects_an_external_ssh_directory(self):
        u = self.module()
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "new/etc").mkdir(parents=True)
            (base / "outside").mkdir()
            (base / "new/etc/ssh").symlink_to(base / "outside", target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "escapes"):
                u.remove_archive_host_keys(base / "new")

    def test_runtime_report_rejects_wrong_architecture_or_library_versions(self):
        u = self.module()
        good = dict(machine="armv7l", pointer_bits=32, libiio_version=[0, 24],
                    packages={"pynq": "3.0.1", "notebook": "6.4.12", "numpy": "1.21.5",
                              "pylibiio": "0.24", "pyadi-iio": "0.0.15"},
                    imported=["pynq", "notebook", "numpy", "iio"], libad9361_loaded=True)
        u.validate_runtime(good)
        for field, value in (("pointer_bits", 64), ("libiio_version", [0, 23]),
                             ("libad9361_loaded", False)):
            bad = dict(good, **{field: value})
            with self.assertRaises(ValueError):
                u.validate_runtime(bad)

    def test_cross_build_uses_ubuntu_sysroot_and_debian_multiarch_paths(self):
        u = self.module()
        root, host = Path("/tmp/ubuntu-arm"), Path("/tmp/buildroot/host")
        options, env = u.cross_settings(root, host)
        self.assertIn("-DCMAKE_SYSROOT=" + str(root), options)
        self.assertIn("-DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY", options)
        self.assertIn("-DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY", options)
        flags = next(x for x in options if x.startswith("-DCMAKE_C_FLAGS="))
        self.assertIn("-B" + str(root) + "/usr/lib/arm-linux-gnueabihf", flags)
        self.assertIn(str(root) + "/usr/include/arm-linux-gnueabihf", flags)
        self.assertEqual(env["PKG_CONFIG_SYSROOT_DIR"], str(root))
        self.assertNotIn("/tmp/buildroot/host/lib/pkgconfig", env["PKG_CONFIG_LIBDIR"])

    @unittest.skipUnless(os.environ.get("LIBRESDR_ARM_ROOTFS"), "set LIBRESDR_ARM_ROOTFS for the real ARM integration probe")
    def test_arm_python_can_stat_and_import_its_standard_library(self):
        u = self.module()
        root = Path(os.environ["LIBRESDR_ARM_ROOTFS"])
        code = "import os,encodings,sys; assert os.path.isfile(encodings.__file__); print(sys.prefix)"
        command = u.guest_command(root, ["/usr/local/share/pynq-venv/bin/python3", "-c", code], root.parent)
        text = subprocess.check_output(command, env=u.host_environment(), text=True)
        self.assertEqual(text.strip(), "/usr/local/share/pynq-venv")

    @unittest.skipIf(sys.platform == "win32" or os.environ.get("BOOTKIT_UNIT_ONLY"), "fakeroot metadata needs built Linux tools")
    def test_preparation_preserves_archive_owners_modes_and_refuses_unknown_work(self):
        u = self.module()
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            archive = base / "input.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                member = tarfile.TarInfo("home/xilinx/owned.txt")
                member.uid, member.gid, member.mode, member.size = 1000, 1000, 0o640, 7
                tf.addfile(member, io.BytesIO(b"fixture"))
            target = base / "work"
            with patch.object(u.rootfs_input, "fetch", return_value=archive):
                root = u.prepare(target)
                # Reuse a completed, identified preparation; never extract twice.
                self.assertEqual(u.prepare(target), root)
            text = subprocess.check_output(u.fakeroot_command(target, ["stat", "-c", "%u:%g:%a", root / "home/xilinx/owned.txt"]), env=u.host_environment(), text=True)
            self.assertEqual(text.strip(), "1000:1000:640")
            self.assertEqual((root / "home/xilinx/owned.txt").read_bytes(), b"fixture")
            self.assertEqual(json.loads((target / "state.json").read_text())["phase"], "prepared")
            unknown = base / "unknown"
            unknown.mkdir()
            (unknown / "keep").write_text("keep")
            with self.assertRaisesRegex(ValueError, "unrecognized"):
                u.prepare(unknown)
            self.assertEqual((unknown / "keep").read_text(), "keep")

    @unittest.skipIf(sys.platform == "win32" or os.environ.get("BOOTKIT_UNIT_ONLY"), "ext4 population needs the built Linux tools")
    def test_ext4_population_keeps_nonroot_ownership_and_never_overwrites(self):
        u = self.module()
        with tempfile.TemporaryDirectory() as t:
            work = Path(t)
            root = work / "rootfs"
            (root / "home/xilinx").mkdir(parents=True)
            (root / "home/xilinx/data").write_text("payload\n")
            subprocess.run(u.fakeroot_command(work, ["chown", "1000:1000", root / "home/xilinx/data"]),
                           env=u.host_environment(), check=True)
            image = work / "test.ext4"
            host = Path(os.environ.get("LIBRESDR_BUILDROOT", ROOT / "work/buildroot")) / "host"
            u.write_ext4(work, root, image, host, 64)
            stat = subprocess.check_output([str(host / "sbin/debugfs"), "-R", "stat /home/xilinx/data", str(image)],
                                           stderr=subprocess.DEVNULL, text=True)
            self.assertRegex(stat, r"User:\s+1000\s+Group:\s+1000")
            data = subprocess.check_output([str(host / "sbin/debugfs"), "-R", "cat /home/xilinx/data", str(image)],
                                           stderr=subprocess.DEVNULL)
            self.assertEqual(data, b"payload\n")
            with self.assertRaises(FileExistsError):
                u.write_ext4(work, root, image, host, 64)

    def test_metadata_archive_rejects_traversal_and_unsupported_xattrs(self):
        m = self.module().rootfs_metadata
        for name in ("../escape", "/absolute", "a\nb"):
            with self.assertRaises(ValueError):
                m.relative_name(name)
        self.assertEqual(m.relative_name("./var/lib/"), "var/lib")
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "unsupported.tar"
            with tarfile.open(path, "w", format=tarfile.PAX_FORMAT) as tf:
                member = tarfile.TarInfo("data")
                member.pax_headers = {"SCHILY.xattr.security.capability": "fixture"}
                tf.addfile(member)
            with self.assertRaisesRegex(ValueError, "extended metadata"):
                m.tar_metadata(path)

    @unittest.skipIf(sys.platform == "win32" or os.environ.get("BOOTKIT_UNIT_ONLY"), "inode metadata needs built Linux tools")
    def test_path_metadata_survives_stale_device_keys_and_preserves_special_inodes(self):
        u = self.module()
        m = u.rootfs_metadata
        host = Path(os.environ.get("LIBRESDR_BUILDROOT", ROOT / "work/buildroot")) / "host"
        with tempfile.TemporaryDirectory() as t:
            work = Path(t)
            root = work / "rootfs"
            (root / "var/lib/private").mkdir(parents=True)
            (root / "var/lib/private/data").write_text("payload\n")
            (root / "var/lib/private/data").chmod(0o640)
            os.link(root / "var/lib/private/data", root / "alias")
            (root / "target-link").symlink_to("/var/lib/private/data")
            (root / "device").touch()  # fakeroot's unprivileged mknod placeholder
            (root / "new-root-owned").write_text("new\n")
            base = {
                ".": dict(uid=0, gid=0, mode=stat.S_IFDIR | 0o755, rdev=0),
                "var/lib/private": dict(uid=103, gid=106, mode=stat.S_IFDIR | 0o2700, rdev=0),
                "var/lib/private/data": dict(uid=1000, gid=42, mode=stat.S_IFREG | 0o4440, rdev=0),
                "alias": dict(uid=1000, gid=42, mode=stat.S_IFREG | 0o4440, rdev=0,
                              hardlink="var/lib/private/data"),
                "target-link": dict(uid=1000, gid=1000, mode=stat.S_IFLNK | 0o777,
                                    rdev=0, target="/var/lib/private/data"),
                "device": dict(uid=0, gid=5, mode=stat.S_IFCHR | 0o620, rdev=os.makedev(1, 3)),
            }
            manifest = m.staging_manifest(root, base, {})
            self.assertEqual(manifest["new-root-owned"]["uid"], 0)
            self.assertEqual(manifest["var/lib/private/data"]["mode"], stat.S_IFREG | 0o4440)
            # Simulate WSL remount: old fakeroot records refer to another st_dev.
            m.write_fakeroot_database(root, manifest, work / "ownership.db")
            stale = (work / "ownership.db").read_text()
            device = root.stat().st_dev
            (work / "ownership.db").write_text(stale.replace(f"dev={device:x},", f"dev={device + 32:x},"))
            output = work / "fresh"
            output.mkdir()
            u.write_ext4(work, root, output / "rootfs.ext4", host, 64, metadata=manifest)
            report = m.verify_image(host, output / "rootfs.ext4", manifest, output)
            self.assertEqual(report["special_nodes"], 1)
            self.assertEqual(report["hardlink_paths"], 1)
            # Counterexample: an actual image UID/mode error must fail, then be
            # repaired by the same full-tree path contract used by compose.
            actual = m.image_inventory(host, output / "rootfs.ext4")
            inode = actual["var/lib/private/data"]["inode"]
            m.debug_batch(host, output / "rootfs.ext4", [
                f"set_inode_field <{inode}> uid 0", f"set_inode_field <{inode}> mode 0100640"], writable=True)
            with self.assertRaisesRegex(ValueError, "metadata differs"):
                m.verify_image(host, output / "rootfs.ext4", manifest, output)
            repair = m.repair_image(host, output / "rootfs.ext4", manifest, output / "repair")
            self.assertEqual(repair["affected_paths"], 2)  # the two hardlink names
            self.assertEqual(repair["inode_fields"], 2)
            subprocess.run([host / "sbin/e2fsck", "-fn", output / "rootfs.ext4"], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            m.verify_image(host, output / "rootfs.ext4", manifest, output)
            self.assertTrue((output / "repair/image-metadata-before.json").is_file())
            image_link = work / "image-link"
            image_link.symlink_to(output / "rootfs.ext4")
            with self.assertRaisesRegex(ValueError, "regular image"):
                m.repair_image(host, image_link, manifest, output / "reject-symlink")
            # A replaced physical inode cannot silently reuse an old manifest.
            (root / "alias").unlink()
            (root / "alias").write_text("not a hardlink")
            with self.assertRaisesRegex(ValueError, "hardlink was broken"):
                m.staging_manifest(root, base, {})

    def test_metadata_inventory_rejects_missing_paths_types_and_false_hardlinks(self):
        m = self.module().rootfs_metadata
        manifest = {".": dict(mode=stat.S_IFDIR | 0o755, uid=0, gid=0, host_dev=1, host_ino=1),
                    "a": dict(mode=stat.S_IFREG | 0o644, uid=1000, gid=42, host_dev=1, host_ino=2)}
        actual = {".": dict(mode=stat.S_IFDIR | 0o755, uid=0, gid=0, inode=2),
                  "a": dict(mode=stat.S_IFREG | 0o644, uid=1000, gid=42, inode=12)}
        self.assertEqual(m.metadata_differences(manifest, actual), [])
        with self.assertRaisesRegex(ValueError, "inventory differs"):
            m.metadata_differences(manifest, {".": actual["."]})
        with self.assertRaisesRegex(ValueError, "inode type differs"):
            m.metadata_differences(manifest, dict(actual, a=dict(actual["a"], mode=stat.S_IFLNK | 0o777)))
        with self.assertRaisesRegex(ValueError, "hardlink identity differs"):
            m.metadata_differences(manifest, dict(actual, a=dict(actual["a"], inode=2)))

    def test_resume_never_edits_an_accepted_output_or_unbuilt_userspace(self):
        u = self.module()
        with tempfile.TemporaryDirectory() as t:
            work, output = Path(t) / "work", Path(t) / "output"
            work.mkdir()
            output.mkdir()
            (output / "result.json").write_text('{"evidence":"accepted"}')
            with patch.object(u, "prepare", return_value=work / "rootfs"), patch.object(
                    u.rootfs_metadata, "repair_image") as repair:
                with self.assertRaisesRegex(ValueError, "already accepted"):
                    u.resume_compose(work, Path(t) / "build", output)
                repair.assert_not_called()
                (output / "result.json").unlink()
                (work / "state.json").write_text('{"phase":"prepared"}')
                with self.assertRaisesRegex(ValueError, "complete userspace.py build"):
                    u.resume_compose(work, Path(t) / "build", output)
                repair.assert_not_called()

    def test_root_partition_scope_does_not_claim_board_validation(self):
        u = self.module()
        result = {"evidence": "VERIFIED_ROOTFS_IMAGE", "kernel": {"board_dtb": "PENDING_HARDWARE_HANDOFF"},
                  "cold_boot": "PENDING", "checks": ["FULL_PATH_METADATA"]}
        u.root_partition_scope(result)
        self.assertEqual(result["board_boot_files"], "NOT_INCLUDED_ROOT_PARTITION_ONLY")
        self.assertEqual(result["kernel"]["board_dtb"], "NOT_CHECKED_BY_ROOTFS_ENTRY")
        self.assertEqual(result["cold_boot"], "PENDING")
        self.assertEqual(result["checks"], ["FULL_PATH_METADATA"])

    def test_legacy_rootfs_resume_does_not_gain_discovery_preconditions(self):
        u = self.module()
        with tempfile.TemporaryDirectory() as t:
            archive = Path(t) / "old-static-overlay.tar"
            with tarfile.open(archive, "w"):
                pass
            with patch.object(u.discovery_bundle, "require_package_status") as require, patch.object(u.subprocess, "check_output") as debug:
                self.assertFalse(u.validate_discovery_image(debug, Path(t) / "old-root", archive))
                debug.assert_not_called()
                require.assert_not_called()

    def test_new_discovery_overlay_requires_actual_image_payloads_packages_and_links(self):
        u = self.module()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            overlay = root / "new.tar"
            u.rootfs_input.write_overlay(overlay)
            paths = ("usr/local/share/libresdr/iio-discovery.json", "etc/libiio.ini",
                     "etc/avahi/services/libresdr-iio.service", "usr/sbin/avahi-daemon")
            payloads = {}
            for name in paths:
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(("fixture: " + name).encode())
                payloads["cat /" + name] = file.read_bytes()
            pins = u.discovery_bundle.manifest()["packages"]
            status = "\n\n".join("Package: {name}\nStatus: install ok installed\nArchitecture: {architecture}\nVersion: {version}".format(**p) for p in pins)
            payloads["cat /var/lib/dpkg/status"] = status.encode()
            for name, target in (("multi-user.target.wants/avahi-daemon.service", "avahi-daemon.service"),
                                 ("sockets.target.wants/avahi-daemon.socket", "avahi-daemon.socket"),
                                 ("dbus-org.freedesktop.Avahi.service", "avahi-daemon.service")):
                payloads["stat /etc/systemd/system/" + name] = ('"/lib/systemd/system/' + target + '"').encode()
            self.assertTrue(u.validate_discovery_image(payloads.__getitem__, root, overlay))
            original = payloads["cat /var/lib/dpkg/status"]
            payloads["cat /var/lib/dpkg/status"] = b""
            with self.assertRaisesRegex(ValueError, "discovery packages missing"):
                u.validate_discovery_image(payloads.__getitem__, root, overlay)
            payloads["cat /var/lib/dpkg/status"] = original
            payloads["cat /etc/libiio.ini"] = b"wrong model"
            with self.assertRaisesRegex(ValueError, "payload differs"):
                u.validate_discovery_image(payloads.__getitem__, root, overlay)


if __name__ == "__main__":
    unittest.main(verbosity=2)
