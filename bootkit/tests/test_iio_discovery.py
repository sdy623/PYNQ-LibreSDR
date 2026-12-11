"""Offline discovery repair: no hardware, package-manager or service mutations."""
import importlib.util
import contextlib
import copy
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class DiscoveryTests(unittest.TestCase):
    def module(self):
        path = ROOT / "target/iio_discovery.py"
        self.assertTrue(path.is_file(), "offline repair implementation is missing")
        spec = importlib.util.spec_from_file_location("discovery_target", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def identity_fixture(self):
        return json.loads((ROOT / "tests/fixtures/pynq-r6-identity.json").read_text())

    def test_target_check_accepts_actual_delivered_pynqlinux_identity(self):
        d = self.module()
        fixture = self.identity_fixture()
        with patch.object(d.Path, "read_text", return_value=fixture["os_release_text"]), \
             patch.object(d, "command", side_effect=["armhf", ""]), \
             patch.object(d, "installed_packages", return_value=fixture["packages"]), \
             patch("platform.machine", return_value="armv7l"), \
             patch.object(d.ctypes, "sizeof", return_value=4):
            result = d.target_check()
        self.assertEqual(result["id"], "pynqlinux")
        self.assertEqual(result["ubuntu_codename"], "jammy")
        self.assertEqual(result["pointer_bits"], 32)
        self.assertEqual(result["libc6"]["Version"], "2.35-0ubuntu3")
        # The shipped lsb-release v2.7 is historical branding, not the ABI version.
        self.assertIn("DISTRIB_RELEASE=v2.7", fixture["lsb_release_text"])

    def test_target_identity_keeps_plain_jammy_armhf_supported(self):
        d = self.module()
        fixture = self.identity_fixture()
        release = d.parse_release('ID=ubuntu\nVERSION_ID="22.04"\nUBUNTU_CODENAME=jammy\n')
        result = d.validate_target_identity(release, "armhf", "armv7l", 32, fixture["packages"])
        self.assertEqual(result["id"], "ubuntu")

    def test_target_identity_rejects_host_wrong_abi_and_wrong_base_with_observations(self):
        d = self.module()
        fixture = self.identity_fixture()
        release = d.parse_release(fixture["os_release_text"])
        variants = [({}, "amd64", "x86_64", 64), ({}, "arm64", "aarch64", 64),
                    ({}, "armel", "armv7l", 32), ({}, "armhf", "x86_64", 64),
                    ({"VERSION_ID": "2.7"}, "armhf", "armv7l", 32),
                    ({"UBUNTU_CODENAME": "noble"}, "armhf", "armv7l", 32),
                    ({"ID": "other-derivative"}, "armhf", "armv7l", 32),
                    ({"ID": "ubuntu", "VERSION_ID": "24.04"}, "armhf", "armv7l", 32)]
        for changes, arch, machine, bits in variants:
            with self.subTest(changes=changes, arch=arch, machine=machine), self.assertRaisesRegex(ValueError, "observed=") as error:
                d.validate_target_identity(dict(release, **changes), arch, machine, bits, fixture["packages"])
            self.assertIn(arch, str(error.exception))
            self.assertIn(machine, str(error.exception))
        packages = copy.deepcopy(fixture["packages"])
        packages["libc6"]["Version"] = "2.39-0ubuntu8"
        with self.assertRaisesRegex(ValueError, "2.39-0ubuntu8"):
            d.validate_target_identity(release, "armhf", "armv7l", 32, packages)
        packages = copy.deepcopy(fixture["packages"])
        packages["base-files"]["Version"] = "13ubuntu10"
        with self.assertRaisesRegex(ValueError, "13ubuntu10"):
            d.validate_target_identity(release, "armhf", "armv7l", 32, packages)

    def test_context_merge_preserves_other_attributes_and_sections(self):
        d = self.module()
        before = "# keep\n[Context Attributes]\nhw_serial=real-existing-serial\nhw_model=old\n[Other]\nkeep=yes\n"
        after = d.context_config(before)
        self.assertIn("hw_model=" + d.HW_MODEL, after)
        self.assertIn("hw_serial=real-existing-serial", after)
        self.assertIn("[Other]\nkeep=yes", after)
        self.assertEqual(d.context_config(after), after)
        self.assertIn("hw_serial=\n", d.context_config(""))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            d.context_config("[Context Attributes]\n[Context Attributes]\n")

    def test_missing_serial_is_empty_with_newline_existing_serial_is_preserved(self):
        d = self.module()
        self.assertEqual(d.HW_MODEL, "LibreSDR Rev.5 (Yuri)")
        for before in ("", "[Context Attributes]", "[Context Attributes]\nhw_model=old",
                       "[Context Attributes]\nkeep=yes\n[Other]\nhw_serial=unrelated\n"):
            with self.subTest(before=before):
                after = d.context_config(before)
                self.assertIn("hw_serial=\n", after)
                self.assertEqual(d.context_config(after), after)
        for serial in ("", "REAL012345", "real-existing-serial"):
            for newline in ("\n", ""):
                before = "[Context Attributes]\nhw_serial=" + serial + newline
                after = d.context_config(before)
                self.assertIn("hw_serial=" + serial + "\n", after)
                self.assertEqual(after.count("hw_serial="), 1)
        with self.assertRaisesRegex(ValueError, "duplicate hw_serial"):
            d.context_config("[Context Attributes]\nhw_serial=one\nhw_serial=two\n")

    def test_sdrpp_dll_regex_recognizes_model_without_inventing_serial(self):
        d = self.module()
        # These expressions were read from the user's actual plutosdr_source.dll.
        model_re = re.compile(r"\(.+(?=\),)")
        serial_re = re.compile(r"serial=[0-9A-Za-z]+")
        old = "169.254.8.251 LibreSDR Rev.5 static IIO/PYNQ"
        self.assertIsNone(model_re.search(old))
        self.assertIsNone(serial_re.search(old))
        for serial in ("", "REAL012345"):
            description = "169.254.8.251 (" + d.HW_MODEL + "), serial=" + serial
            model_match, serial_match = model_re.search(description), serial_re.search(description)
            model = model_match.group()[1:] if model_match else "Unknown"
            label_serial = serial_match.group()[7:] if serial_match else "unknown"
            self.assertEqual(model, d.HW_MODEL)
            self.assertEqual(label_serial, serial or "unknown")

    def test_context_info_distinguishes_missing_serial_from_empty(self):
        d = self.module()
        for value in (None, b"", b"REAL012345"):
            with self.subTest(value=value), patch.object(d.ctypes, "CDLL") as load:
                lib = load.return_value
                lib.iio_create_context_from_uri.return_value = 123
                lib.iio_context_find_device.return_value = 456
                lib.iio_context_get_attr_value.side_effect = lambda _, key: d.HW_MODEL.encode() if key == b"hw_model" else value
                result = d.context_info("local:")
                self.assertEqual(result["hw_serial"], None if value is None else value.decode())
                lib.iio_context_destroy.assert_called_once_with(123)

    def test_dependency_plan_never_upgrades_and_does_not_ignore_partial_packages(self):
        d = self.module()
        pins = [{"name": "avahi-daemon", "version": "0.8-5ubuntu5", "architecture": "armhf"}]
        self.assertEqual(d.package_plan(pins, {}), pins)
        installed = {"avahi-daemon": {"Status": "install ok installed", "Version": "0.8-5ubuntu5", "Architecture": "armhf"}}
        self.assertEqual(d.package_plan(pins, installed), [])
        installed["avahi-daemon"]["Version"] += ".1"
        with self.assertRaisesRegex(ValueError, "different version"):
            d.package_plan(pins, installed)
        installed["avahi-daemon"]["Status"] = "install ok unpacked"
        with self.assertRaisesRegex(ValueError, "partial"):
            d.package_plan(pins, installed)

    def test_policy_restored_after_failure_and_absence_stays_absent(self):
        d = self.module()
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "policy-rc.d"
            for previous in (None, b"#!/bin/sh\nexit 0\n"):
                if previous is not None:
                    path.write_bytes(previous)
                    path.chmod(0o750)
                with self.assertRaisesRegex(RuntimeError, "fixture"):
                    with d.block_service_start(path):
                        self.assertIn(b"exit 101", path.read_bytes())
                        raise RuntimeError("fixture")
                self.assertEqual(path.read_bytes() if path.exists() else None, previous)
                if previous is not None and os.name != "nt":
                    self.assertEqual(path.stat().st_mode & 0o777, 0o750)

    @unittest.skipIf(os.name == "nt", "symlink restore exercised in Linux")
    def test_policy_restores_exact_symlink_without_changing_target(self):
        d = self.module()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            original = root / "original"
            original.write_bytes(b"original policy")
            path = root / "policy-rc.d"
            path.symlink_to("original")
            with d.block_service_start(path):
                self.assertFalse(path.is_symlink())
            self.assertEqual(os.readlink(path), "original")
            self.assertEqual(original.read_bytes(), b"original policy")

    def test_config_backup_restore_and_later_edit_conflict(self):
        d = self.module()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            file = root / "config"
            file.write_bytes(b"before")
            saved = d.file_record(file)
            d.write_file(file, b"after")
            after = d.file_record(file)
            d.restore_file(file, saved, expected=after)
            self.assertEqual(file.read_bytes(), b"before")
            file.write_bytes(b"user edit")
            with self.assertRaisesRegex(ValueError, "changed after"):
                d.restore_file(file, saved, expected=after)

    def test_manifest_has_full_offline_dependencies_not_just_three_avahi_packages(self):
        self.module()
        pins = json.loads((ROOT / "sources.lock.json").read_text())["rootfs_build_inputs"]
        names = {p["name"] for p in pins if p.get("group") == "iio-discovery"}
        self.assertEqual(names, {"avahi-daemon", "libavahi-core7", "libdaemon0", "bind9-host", "bind9-libs", "liblmdb0", "libmaxminddb0"})
        self.assertNotIn("avahi-autoipd", names)

    def test_active_iio_clients_block_restart_without_terminating_them(self):
        d = self.module()
        with patch.object(d, "command", return_value="ESTAB 0 0 board:30431 pc:5000\n") as run:
            with self.assertRaisesRegex(ValueError, "IIO client"):
                d.require_no_clients()
        self.assertEqual(run.call_count, 1)
        self.assertNotIn("kill", str(run.call_args))

    def test_root_health_rejects_readonly_or_ext4_io_errors(self):
        d = self.module()
        good = d.root_health("/dev/root / ext4 rw,relatime 0 0\n", "root=/dev/mmcblk0p2 ro", "")
        self.assertEqual(good["root_mode"], "rw")
        self.assertIn(" ro", good["cmdline"])
        for mounts, errors in (("/dev/root / ext4 ro 0 0\n", ""),
                               ("/dev/root / ext4 rw 0 0\n", "EXT4-fs error (device mmcblk0p2): checksum"),
                               ("/dev/root / ext4 rw 0 0\n", "I/O error, dev mmcblk0")):
            with self.assertRaises(ValueError):
                d.root_health(mounts, "", errors)

    def test_offline_dependencies_enforce_exact_avahi_match(self):
        d = self.module()
        pin = dict(name="avahi-daemon", version="0.8-5ubuntu5", depends="libavahi-common3 (= 0.8-5ubuntu5)")
        installed = {"libavahi-common3": {"Status": "install ok installed", "Version": "0.8-5ubuntu5.1"}}
        with patch.object(d.subprocess, "run") as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, "offline dependency"):
                d.check_dependencies([pin], installed)

    def test_input_tampering_is_rejected_before_package_manager(self):
        d = self.module()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "a.deb").write_bytes(b"damaged")
            manifest = dict(schema=1, target="libresdr-iio-discovery",
                            packages=[dict(filename="a.deb", bytes=10, sha256="0" * 64)])
            (root / "manifest.json").write_text(json.dumps(manifest))
            with patch.object(d, "command") as run:
                with self.assertRaisesRegex(ValueError, "integrity"):
                    d.input_packages(root / "manifest.json", root)
                run.assert_not_called()

    @unittest.skipIf(os.name == "nt", "complete simulated service lifecycle on Linux")
    def test_install_and_failure_both_have_executable_exact_rollback(self):
        import grp
        for fail_restart, upgrade in ((False, False), (True, False), (False, True)):
            with self.subTest(fail_restart=fail_restart, upgrade=upgrade), tempfile.TemporaryDirectory() as t:
                d = self.module()
                root = Path(t)
                configs = (str(root / "etc/libiio.ini"), str(root / "etc/avahi/services/libresdr-iio.service"))
                Path(configs[0]).parent.mkdir()
                original_ini = "# original\n[Context Attributes]\nkeep=yes\n"
                if upgrade:
                    original_ini += "hw_model=LibreSDR Rev.5 static IIO/PYNQ\nhw_serial=REAL012345\n"
                    Path(configs[1]).parent.mkdir(parents=True)
                    Path(configs[1]).write_text(d.SERVICE_XML)
                Path(configs[0]).write_text(original_ini)
                Path(configs[0]).chmod(0o640)
                before = {"iiod.service": dict(enabled="enabled", active="active"),
                          "avahi-daemon.service": dict(enabled="not-found", active="inactive"),
                          "avahi-daemon.socket": dict(enabled="not-found", active="inactive")}
                if upgrade:
                    before = {unit: dict(enabled="enabled", active="active") for unit in d.UNITS}
                services = copy.deepcopy(before)
                package = dict(name="avahi-daemon", version="0.8-5ubuntu5", architecture="armhf")
                installed = {package["name"]: dict(Status="install ok installed", Version=package["version"])} if upgrade else {}
                installed_before = copy.deepcopy(installed)
                original_record = d.file_record
                calls = []
                failure = [fail_restart]

                def record(path):
                    value = original_record(path)
                    if value["kind"] != "absent":
                        value.update(uid=0, gid=0)
                    return value

                def add_packages(missing, _):
                    if missing:
                        installed[package["name"]] = dict(Status="install ok installed", Version=package["version"])

                def run(args, check=True):
                    args = list(map(str, args))
                    calls.append(args)
                    if args[:2] == ["dpkg", "--purge"]:
                        installed.clear()
                        services["avahi-daemon.service"] = copy.deepcopy(before["avahi-daemon.service"])
                        services["avahi-daemon.socket"] = copy.deepcopy(before["avahi-daemon.socket"])
                    if args[:2] == ["systemctl", "restart"]:
                        if failure[0] and args[2] == "iiod.service":
                            failure[0] = False
                            raise ValueError("simulated iiod restart failure")
                        services[args[2]]["active"] = "active"
                    if args[:2] == ["systemctl", "stop"]:
                        for unit in args[2:]:
                            services[unit]["active"] = "inactive"
                    if args[:2] == ["systemctl", "enable"]:
                        for unit in args[2:]:
                            services[unit]["enabled"] = "enabled"
                    return ""

                def info(uri):
                    text = Path(configs[0]).read_text()
                    serial = re.search(r"^hw_serial=(.*)$", text, re.M)
                    return dict(uri=uri, hw_model=d.HW_MODEL if d.HW_MODEL in text else None,
                                hw_serial=serial.group(1) if serial else None, ad9361_phy=True)

                with contextlib.ExitStack() as stack:
                    for name, value in {"STATE_ROOT": root / "backups", "CONFIG_PATHS": configs, "AVAHI_CONFFILES": ()}.items():
                        stack.enter_context(patch.object(d, name, value))
                    for name, function in {"file_record": record, "command": run, "install_packages": add_packages,
                        "installed_packages": lambda: copy.deepcopy(installed), "service_states": lambda: copy.deepcopy(services),
                        "context_info": info, "require_no_clients": lambda: None, "block_service_start": contextlib.nullcontext}.items():
                        stack.enter_context(patch.object(d, name, side_effect=function))
                    stack.enter_context(patch.object(d, "board_preflight", return_value=([package], installed_before, [] if upgrade else [package], before, {"root_mode": "rw"})))
                    stack.enter_context(patch.object(d.os, "chown"))
                    stack.enter_context(patch.object(grp, "getgrnam", return_value=object()))
                    if fail_restart:
                        with self.assertRaisesRegex(ValueError, "restart failure"):
                            d.install(root / "manifest", root / "inputs")
                    else:
                        self.assertEqual(d.install(root / "manifest", root / "inputs")["contexts"][0]["hw_model"], d.HW_MODEL)
                    backup = next((root / "backups").iterdir())
                    state = json.loads((backup / "state.json").read_text())
                    self.assertEqual(state["phase"], "configured" if fail_restart else "verified")
                    if upgrade:
                        self.assertEqual(state["added_packages"], [])
                        self.assertIn("hw_serial=REAL012345\n", Path(configs[0]).read_text())
                        self.assertNotIn(["systemctl", "restart", "avahi-daemon.service"], calls)
                    result = d.rollback(backup)
                    self.assertEqual(result["rollback"], "COMPLETE")
                    self.assertEqual(Path(configs[0]).read_text(), original_ini)
                    self.assertEqual(Path(configs[0]).stat().st_mode & 0o777, 0o640)
                    if upgrade:
                        self.assertEqual(Path(configs[1]).read_text(), d.SERVICE_XML)
                        self.assertFalse(any(x[:2] == ["dpkg", "--purge"] for x in calls))
                    else:
                        self.assertFalse(Path(configs[1]).exists())
                    self.assertEqual(installed, installed_before)
                    self.assertEqual(d.rollback(backup)["rollback"], "ALREADY_COMPLETE")
                    self.assertNotIn("jupyter", str(calls))
                    self.assertNotIn("autoremove", str(calls))
                    self.assertFalse(any(x[0] in ("ip", "apt", "apt-get") for x in calls))


if __name__ == "__main__":
    unittest.main(verbosity=2)
