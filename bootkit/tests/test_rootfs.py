"""Read-only inspection of official rootfs inputs; never extract a target root."""
import importlib.util
import hashlib
import io
import json
import struct
import tarfile
import tempfile
import unittest
import sys
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class RootfsTests(unittest.TestCase):
    def module(self):
        self.assertTrue((ROOT / "rootfs.py").is_file(), "rootfs input entry is missing")
        spec = importlib.util.spec_from_file_location("rootfs_input", ROOT / "rootfs.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_inventory_tracks_actual_packages_scripts_and_arm_xrt(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as t:
            archive = Path(t) / "rootfs.gz"
            elf = bytearray(64)
            elf[:6] = b"\x7fELF\x01\x01"
            struct.pack_into("<H", elf, 18, 40)
            files = {
                "./var/lib/dpkg/status": b"Package: libiio0\nStatus: install ok installed\nVersion: 0.24\nArchitecture: armhf\n\nPackage: libad9361-0\nStatus: deinstall ok config-files\nVersion: 0.2\n\nPackage: python3-numpy\nStatus: install ok installed\nVersion: 1.21.5\nArchitecture: armhf\n",
                "./usr/local/share/pynq-venv/lib/python3.10/site-packages/pynq-3.0.1.dist-info/METADATA": b"Name: pynq\nVersion: 3.0.1\nRequires-Dist: numpy\n",
                "./usr/local/bin/bootpy.sh": b"#!/bin/sh\npython3 /boot/boot.py\n",
                "./usr/lib/libxrt_core.so.2.13.0": bytes(elf),
                # Sensitive paths are neither opened nor included in output.
                "./etc/shadow": b"must-not-appear",
            }
            with tarfile.open(archive, "w:gz") as tf:
                for name, content in files.items():
                    member = tarfile.TarInfo(name)
                    member.size = len(content)
                    tf.addfile(member, io.BytesIO(content))
                member = tarfile.TarInfo("./etc/systemd/system/basic.target.wants/bootpy.service")
                member.type, member.linkname = tarfile.SYMTYPE, "/lib/systemd/system/bootpy.service"
                tf.addfile(member)
            result = module.inventory(archive)
            self.assertEqual(result["packages"]["libiio0"]["version"], "0.24")
            self.assertNotIn("libad9361-0", result["packages"])
            self.assertEqual(result["packages"]["python3-numpy"]["version"], "1.21.5")
            self.assertEqual(result["python_packages"]["pynq"], "3.0.1")
            self.assertIn("/boot/boot.py", result["startup_text"]["usr/local/bin/bootpy.sh"])
            self.assertEqual(result["xrt_libraries"][0]["machine"], 40)
            self.assertEqual(result["startup_links"][0]["path"], "etc/systemd/system/basic.target.wants/bootpy.service")
            self.assertNotIn("must-not-appear", str(result))

    def test_fetch_checks_pinned_input_and_preserves_bad_download(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "official.gz").write_bytes(b"official archive fixture")
            source = dict(url=(root / "official.gz").as_uri(), bytes=24,
                          sha256=hashlib.sha256(b"official archive fixture").hexdigest())
            (root / "sources.lock.json").write_text(json.dumps({"rootfs": source}))
            archive = root / "downloads/input.gz"
            with patch.object(module, "HERE", root), patch.object(module, "ARCHIVE", archive), patch.object(module, "REPORTS", root / "reports"):
                self.assertEqual(module.fetch().read_bytes(), b"official archive fixture")
                # A changed existing input must not be trusted from its name or receipt.
                archive.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "does not match"):
                    module.fetch()
                self.assertEqual(archive.read_bytes(), b"changed")

    def test_static_overlay_masks_auto_execution_and_reuses_readonly_checks(self):
        module = self.module()
        self.assertTrue(callable(getattr(module, "write_overlay", None)))
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "overlay.tar"
            module.write_overlay(out)
            with tarfile.open(out) as tf:
                for unit in ("bootpy", "clear_pl_statefile", "resizefs"):
                    member = tf.getmember(f"etc/systemd/system/{unit}.service")
                    self.assertTrue(member.issym())
                    self.assertEqual(member.linkname, "/dev/null")
                for name in ("runtime", "audit"):
                    data = tf.extractfile(f"usr/local/share/libresdr/{name}.py").read()
                    self.assertEqual(data, (ROOT.parent / f"tools/pynq-lab/{name}.py").read_bytes())
                fstab = tf.extractfile("etc/fstab").read().decode()
                self.assertIn("/dev/mmcblk0p2 / ext4", fstab)
                self.assertIn("/dev/mmcblk0p1 /boot vfat ro", fstab)
                iiod = tf.getmember("etc/systemd/system/multi-user.target.wants/iiod.service")
                self.assertEqual(iiod.linkname, "/lib/systemd/system/iiod.service")
                self.assertEqual(tf.extractfile("etc/libiio.ini").read(),
                    b"[Context Attributes]\nhw_model=LibreSDR Rev.5 (Yuri)\nhw_serial=\n")
                service = tf.extractfile("etc/avahi/services/libresdr-iio.service").read()
                self.assertIn(b"<type>_iio._tcp</type>", service)
                self.assertIn(b"<port>30431</port>", service)
                avahi = tf.getmember("etc/systemd/system/multi-user.target.wants/avahi-daemon.service")
                self.assertEqual(avahi.linkname, "/lib/systemd/system/avahi-daemon.service")
                self.assertEqual(json.load(tf.extractfile("usr/local/share/libresdr/iio-discovery.json"))["schema"], 1)
                self.assertNotIn(b"iface eth0 inet dhcp", tf.extractfile("etc/network/interfaces.d/libresdr").read())
                self.assertIn(b"DHCP=ipv4", tf.extractfile("etc/systemd/network/10-libresdr.network").read())
                self.assertEqual(tf.extractfile("etc/machine-id").read(), b"")
                self.assertEqual(tf.getmember("var/lib/dbus/machine-id").linkname, "/etc/machine-id")
                self.assertIn(b"ssh-keygen -A", tf.extractfile("etc/systemd/system/ssh.service.d/host-keys.conf").read())
                notebook = tf.getmember("home/xilinx/jupyter_notebooks/LibreSDR.ipynb")
                self.assertEqual((notebook.uid, notebook.gid), (1000, 1000))
                data = json.load(tf.extractfile(notebook))
                code = "\n".join("".join(c["source"]) for c in data["cells"] if c["cell_type"] == "code")
                compile(code, "LibreSDR.ipynb", "exec")
                self.assertNotIn("Overlay", code)
                self.assertNotIn("push", code)
                self.assertNotIn("rx()", code)
            with self.assertRaises(FileExistsError):
                module.write_overlay(out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
