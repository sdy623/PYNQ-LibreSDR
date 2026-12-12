#!/usr/bin/env python3
"""Build a versioned rootfs-only Yuri image from the accepted rc.1 gzip."""
import argparse
import gzip
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
TARGET = HERE.parents[1] / 'target'
NAME = "libresdr-pynq-yuri-0.1.0-rc.2.img.gz"
P2 = 526336 * 512
ROOT_BYTES = 16777216 * 512
CHUNK = 8 * 1024 * 1024
ROOT = "/usr/local/share/libresdr/"
DROPINS = "/etc/systemd/system/"


def exact_copy(source, target, length):
    while length:
        chunk = source.read(min(CHUNK, length))
        if not chunk:
            raise ValueError("source image truncated")
        target.write(chunk)
        length -= len(chunk)


class Ext4:
    def __init__(self, image, tmp, tool):
        self.image, self.tmp, self.tool = image, tmp, tool

    def run(self, action, write=False):
        p = subprocess.run([str(self.tool), *(["-w"] if write else []), "-R", action, str(self.image)],
                           capture_output=True, text=True, check=True)
        return p.stdout, p.stderr

    def inspect(self, path):
        out, err = self.run(f"stat {path}")
        if "File not found" in err:
            return None
        info = re.search(r"Type:\s+(\w+)\s+Mode:\s+([0-7]+)", out)
        owner = re.search(r"User:\s+(\d+)\s+Group:\s+(\d+)", out)
        if not info or not owner:
            raise ValueError(f"cannot inspect {path}: {err}")
        return info[1], info[2], int(owner[1]), int(owner[2])

    def read(self, path):
        dump = self.tmp / "debugfs-read"
        dump.unlink(missing_ok=True)
        self.run(f"dump {path} {dump}")
        return dump.read_bytes()

    def put(self, path, content, replace=False):
        expected = ("regular", "0644", 0, 0)
        info = self.inspect(path)
        if info != (expected if replace else None):
            raise ValueError(f"unexpected existing inode for {path}: {info!r}")
        parent = str(Path(path).parent)
        if self.inspect(parent) is None:
            self.run(f"mkdir {parent}", write=True)
            if self.inspect(parent) != ("directory", "0755", 0, 0):
                raise ValueError(f"failed to create root-owned directory {parent}")
        local = self.tmp / "debugfs-write"
        local.write_bytes(content)
        local.chmod(0o644)
        if replace:
            self.run(f"rm {path}", write=True)
        self.run(f"write {local} {path}", write=True)
        # debugfs 'write' carries the host file's UID/GID. Apply target owners.
        self.run(f"set_inode_field {path} uid 0", write=True)
        self.run(f"set_inode_field {path} gid 0", write=True)
        if self.inspect(path) != expected or self.read(path) != content:
            raise ValueError(f"image readback failed for {path}")


def payload(fs):
    guard = DROPINS + "iiod.service.d/20-libresdr-rx-only.conf"
    if f"ExecStartPre=/usr/bin/python3 -B {ROOT}rx_only.py initialize\n".encode() not in fs.read(guard):
        raise ValueError("not the accepted Yuri RX-only image")
    service = fs.read(DROPINS + "libresdr-network-fallback.service")
    if b"Type=oneshot" not in service or b"network_fallback.py" not in service:
        raise ValueError("unexpected Yuri fallback service")
    if not fs.read("/etc/avahi/hosts") or b"_iio._tcp" not in fs.read("/etc/avahi/services/libresdr-iio.service"):
        raise ValueError("accepted Avahi static service and hosts file required")
    if not fs.read("/usr/lib/python3/dist-packages/dbus/__init__.py"):
        raise ValueError("base image is missing its existing python3-dbus package")
    ini = fs.read("/etc/libiio.ini")
    if not re.search(rb"^hw_serial=[ \t]*$", ini, re.MULTILINE):
        raise ValueError("base image must not contain a per-board serial")
    metadata = runpy.run_path(str(TARGET / 'yuri.py'))
    add = {'/' + path: content for path, content in metadata['patch_runtime_payloads']().items()}
    replace = {}
    for path in ("/etc/os-release", "/etc/pynq-libresdr-release", "/etc/issue", "/etc/issue.net"):
        before = fs.read(path)
        if b"0.1.0-rc.1" not in before:
            raise ValueError(f"unrecognized release metadata in {path}")
        after = before.replace(b"0.1.0-rc.1", b"0.1.0-rc.2")
        if path == "/etc/pynq-libresdr-release":
            info = json.loads(after)
            info["release_date"] = "2026-12-12"
            after = (json.dumps(info, indent=2) + "\n").encode()
        replace[path] = after
    return add, replace


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path)
    p.add_argument("out", type=Path)
    opts = p.parse_args()
    source = opts.base.resolve(strict=True)
    out = opts.out.resolve()
    if out.exists():
        raise ValueError("use a new output directory")
    original = source.stat()
    if original.st_size != 2077501801:
        raise ValueError("expected the accepted Yuri rc.1 gzip")
    out.mkdir(parents=True)
    host = Path.home() / ".cache/pynq-libresdr/buildroot/host/sbin"
    debugfs = host / "debugfs" if (host / "debugfs").is_file() else Path("/usr/sbin/debugfs")
    e2fsck = host / "e2fsck" if (host / "e2fsck").is_file() else Path("/usr/sbin/e2fsck")
    with tempfile.TemporaryDirectory(prefix="yuri-rc2-") as scratch:
        scratch = Path(scratch)
        prefix = scratch / "unaltered-prefix.bin"
        root = scratch / "root.ext4"
        print("Reading accepted rc.1 and verifying layout", flush=True)
        with gzip.open(source, "rb") as src, prefix.open("wb") as head, root.open("wb") as part:
            exact_copy(src, head, P2)
            exact_copy(src, part, ROOT_BYTES)
            if src.read(1):
                raise ValueError("extra bytes beyond the accepted root partition")
        with prefix.open("rb") as f:
            head = f.read(512)
        if head[-2:] != b"\x55\xaa" or [(head[i+4], *struct.unpack_from("<II", head, i+8))
                                         for i in (446, 462)] != [(12, 2048, 524288), (131, 526336, 16777216)]:
            raise ValueError("unexpected image partition table")
        fs = Ext4(root, scratch, debugfs)
        add, replace = payload(fs)
        print("Applying and reading back the rootfs delta", flush=True)
        for path, data in list(add.items()) + list(replace.items()):
            fs.put(path, data, replace=path in replace)
        with (out / "e2fsck.log").open("w") as log:
            subprocess.run([str(e2fsck), "-fn", str(root)], stdout=log, stderr=log, check=True)
        if root.stat().st_size != ROOT_BYTES:
            raise ValueError("root partition changed size")
        partial = out / (NAME + ".part")
        print("Compressing the complete card image", flush=True)
        gzip_tool = shutil.which("pigz") or "/usr/bin/gzip"
        with partial.open("xb") as dst:
            with subprocess.Popen([gzip_tool, "-n", "-3", "-c"], stdin=subprocess.PIPE, stdout=dst) as compressor:
                assert compressor.stdin is not None
                with compressor.stdin as pipe:
                    for path in (prefix, root):
                        with path.open("rb") as f:
                            shutil.copyfileobj(f, pipe, CHUNK)
                if compressor.wait():
                    raise RuntimeError("gzip creation failed")
        print("Checking gzip against both raw regions", flush=True)
        with gzip.open(partial, "rb") as expanded:
            for path in (prefix, root):
                with path.open("rb") as f:
                    while chunk := f.read(CHUNK):
                        if expanded.read(len(chunk)) != chunk:
                            raise ValueError("expanded image differs from the assembled partition")
            if expanded.read(1):
                raise ValueError("unexpected extra bytes after the root partition")
        now = source.stat()
        if (now.st_size, now.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
            raise ValueError("source changed during packaging")
        image = out / NAME
        os.replace(partial, image)
        result = {
            "evidence": "VERIFIED_OFFLINE_PATCH_IMAGE",
            "image": image.name, "compressed_bytes": image.stat().st_size,
            "expanded_bytes": P2 + ROOT_BYTES, "source": str(source),
            "pre_root_region_including_mbr_and_boot_fat": "EXACT_REUSE",
            "rootfs_changed_paths": sorted(add.keys() | replace.keys()),
            "new_files_uid_gid_mode": "0:0 0644 verified",
            "e2fsck_readonly": "PASS", "expanded_byte_compare": "PASS",
            "serial": "INTENTIONALLY_UNASSIGNED",
            "card_write": "NOT_PERFORMED", "cold_boot_and_live_mdns": "PENDING"
        }
        (out / "acceptance.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
