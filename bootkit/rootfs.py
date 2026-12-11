#!/usr/bin/env python3
"""Fetch a pinned public rootfs or inspect it read-only, without chroot/mount."""
import argparse
import hashlib
import io
import json
import os
import shutil
import struct
import tarfile
import urllib.request
from pathlib import Path

import discovery_bundle
from target import iio_discovery, rx_only, yuri

HERE = Path(__file__).resolve().parent
ARCHIVE = Path(os.environ.get("ROOTFS_ARCHIVE", str(HERE / "downloads/jammy.arm.3.0.1.tar.gz"))).expanduser().resolve()
REPORTS = HERE / "work/rootfs-inventory"
PACKAGES = {"cmake", "make", "gcc", "g++", "python3", "python3-dev", "python3-pip",
            "python3-venv", "python3-numpy", "libxml2-dev", "libaio-dev", "libusb-1.0-0-dev",
            "libavahi-client-dev", "libiio0", "python3-libiio", "libad9361-0",
            "systemd", "openssh-server"}
SERVICES = {"bootpy.service", "jupyter.service", "clear_pl_statefile.service", "resizefs.service"}
STARTUP = {"etc/environment", "etc/profile.d/boardname.sh", "etc/profile.d/pynq_venv.sh",
           "usr/local/share/pynq-venv/pyvenv.cfg",
           "usr/local/bin/bootpy.sh", "usr/local/bin/start_jupyter.sh",
           "usr/local/bin/clear_pl_statefile.sh", "usr/local/bin/resizefs.sh"}


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def fetch():
    source = json.loads((HERE / "sources.lock.json").read_text(encoding="utf-8"))["rootfs"]
    receipt_path = REPORTS / "verified-input.json"
    if ARCHIVE.exists() and receipt_path.exists():
        old = json.loads(receipt_path.read_text(encoding="utf-8"))
        stat = ARCHIVE.stat()
        if (old.get("sha256"), old.get("bytes"), old.get("mtime_ns")) == (
                source["sha256"], stat.st_size, stat.st_mtime_ns):
            return ARCHIVE
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    pending = ARCHIVE.with_suffix(".part")
    if not ARCHIVE.exists():
        if pending.exists():
            raise FileExistsError(f"partial download preserved: {pending}")
        if shutil.disk_usage(HERE).free < source["bytes"] + 1024**3:
            raise ValueError("not enough space for rootfs download plus 1 GiB reserve")
        request = urllib.request.Request(source["url"], headers={"User-Agent": "LibreSDR-bootkit"})
        print("Downloading", source["url"], flush=True)
        with urllib.request.urlopen(request, timeout=90) as response, pending.open("xb") as output:
            shutil.copyfileobj(response, output)
    candidate = ARCHIVE if ARCHIVE.exists() else pending
    # This is input-integrity enforcement against the pinned archive, not a
    # routine hash of ordinary source files. Unchanged verified inputs reuse it.
    with candidate.open("rb") as stream:
        checksum = hashlib.sha256()
        while block := stream.read(1024 * 1024):
            checksum.update(block)
        digest = checksum.hexdigest()
    if candidate.stat().st_size != source["bytes"] or digest != source["sha256"]:
        raise ValueError(f"official rootfs input does not match the pin; retained: {candidate}")
    if candidate == pending:
        pending.rename(ARCHIVE)
    save(receipt_path, dict(url=source["url"], sha256=digest, bytes=ARCHIVE.stat().st_size,
                           mtime_ns=ARCHIVE.stat().st_mtime_ns))
    return ARCHIVE


def inventory(archive):
    report = dict(evidence="VERIFIED_ARCHIVE_CONTENTS", packages={}, python_packages={},
                  startup_text={}, startup_links=[], xrt_libraries=[], member_count=0,
                  logical_file_bytes=0, executed_target_code=False)
    with tarfile.open(archive, "r|gz") as tf:
        for member in tf:
            name = member.name.removeprefix("./")
            report["member_count"] += 1
            if member.isfile():
                report["logical_file_bytes"] += member.size
            basename = name.rsplit("/", 1)[-1]
            if member.issym() and name.startswith("etc/systemd/system/") and basename in SERVICES:
                report["startup_links"].append(dict(path=name, target=member.linkname))
            if not member.isfile():
                continue
            startup = (name in STARTUP or
                       (name.startswith(("usr/lib/systemd/system/", "lib/systemd/system/")) and basename in SERVICES))
            metadata = (name.startswith("usr/local/share/pynq-venv/") and
                        name.endswith((".dist-info/METADATA", ".egg-info/PKG-INFO")))
            xrt = name.startswith("usr/lib/libxrt_core.so.")
            if not (name == "var/lib/dpkg/status" or startup or metadata or xrt):
                continue
            with tf.extractfile(member) as stream:
                data = stream.read(64 if xrt else member.size)
            if xrt:
                report["xrt_libraries"].append(dict(path=name, bytes=member.size,
                    elf_class=data[4] if data[:4] == b"\x7fELF" else None,
                    machine=struct.unpack_from("<H", data, 18)[0] if data[:6] == b"\x7fELF\x01\x01" else None))
            elif startup:
                report["startup_text"][name] = data.decode("utf-8", errors="replace")
            elif metadata:
                fields = dict(line.split(": ", 1) for line in data.decode("utf-8", errors="replace").splitlines()
                              if line.startswith(("Name: ", "Version: ")))
                report["python_packages"][fields["Name"].lower()] = fields["Version"]
            else:
                for stanza in data.decode("utf-8", errors="replace").split("\n\n"):
                    fields = dict(line.split(": ", 1) for line in stanza.splitlines()
                                  if line.startswith(("Package: ", "Status: ", "Version: ", "Architecture: ")))
                    if fields.get("Package") in PACKAGES and fields.get("Status") == "install ok installed":
                        report["packages"][fields["Package"]] = dict(version=fields["Version"], architecture=fields["Architecture"])
    return report


def write_overlay(output):
    """Package static-only configuration; do not mutate or execute a rootfs."""
    payloads = {
        "etc/fstab": b"/dev/mmcblk0p2 / ext4 defaults,noatime 0 1\n/dev/mmcblk0p1 /boot vfat ro,defaults 0 2\n",
        "etc/hostname": b"libresdr-pynq\n",
        "etc/machine-id": b"",
        "etc/network/interfaces.d/libresdr": (
            b"auto lo\niface lo inet loopback\n\nallow-hotplug eth0\niface eth0 inet dhcp\n"),
        "etc/systemd/system/ssh.service.d/host-keys.conf": (
            b"[Service]\nExecStartPre=\nExecStartPre=/usr/bin/ssh-keygen -A\n"
            b"ExecStartPre=/usr/sbin/sshd -t\n"),
        "etc/profile.d/boardname.sh": b"export BOARD=libresdr\n",
        "etc/modules-load.d/libresdr-pynq.conf": b"zocl\n",
        "usr/local/share/libresdr/sources.lock.json": (HERE / "sources.lock.json").read_bytes(),
        "etc/libiio.ini": iio_discovery.context_config("").encode(),
        "etc/avahi/services/libresdr-iio.service": iio_discovery.SERVICE_XML.encode(),
        "usr/local/share/libresdr/iio-discovery.json": (json.dumps(discovery_bundle.manifest(), indent=2) + "\n").encode(),
    }
    payloads.update(rx_only.payloads())
    payloads.update(yuri.payloads())
    for name in ("audit", "runtime"):
        payloads[f"usr/local/share/libresdr/{name}.py"] = (HERE.parent / f"tools/pynq-lab/{name}.py").read_bytes()
    payloads["usr/local/share/libresdr/README.txt"] = (
        "LibreSDR static ADI/IIO base\n"
        "FSBL loads the approved PL once. No automatic boot.py or PL reset.\n"
        "boot is mounted read-only; automatic card repartitioning is masked.\n"
        "Read-only state capture after an authorized board boot:\n"
        "  python3 /usr/local/share/libresdr/runtime.py collect --root / --out runtime.json\n"
        "Compare on the host with the actual design's HWH. Capture/PL identity remain separate checks.\n"
        "Use IIO for ADI DMAC; do not bind it to pynq.lib.dma.DMA.\n"
        "Ethernet eth0 tries DHCP, then networkd's IPv4LL keeps a direct PC link usable.\n"
        "Without DHCP, the additional 192.168.1.10/24 compatibility address is ARP-probed first.\n"
        "The compatibility address is removed when DHCP succeeds or the cable is disconnected.\n"
        "Find the current address with: ip -4 addr show eth0\n"
        "Notebook: http://<board-address>:9090 ; IIO: ip:<board-address>\n"
        "Avahi publishes _iio._tcp:30431; hw_model identifies LibreSDR to network clients.\n"
        "Direct cable: leave the PC on automatic IPv4, then refresh SDR++ PlutoSDR sources.\n"
        "Hostname: libresdr-yuri.local (where the PC supports mDNS).\n"
        "Keep the first boot on a trusted local network and change default passwords.\n"
        "PYNQ/Jupyter is optional; disabling its service does not stop Linux or iiod:\n"
        "  sudo systemctl disable --now jupyter.service\n"
        "  sudo systemctl enable --now jupyter.service\n"
        "FPGA overlays are not interchangeable with this static IIO design.\n"
        "Do not download a new overlay while its Linux IIO drivers are bound.\n"
    ).encode()
    payloads["home/xilinx/jupyter_notebooks/LibreSDR.ipynb"] = json.dumps({
        "nbformat": 4, "nbformat_minor": 5,
        "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
        "cells": [
            {"cell_type": "markdown", "id": "libresdr-start", "metadata": {}, "source": [
                "# LibreSDR static IIO base\n",
                "The FPGA is loaded by FSBL at boot. These cells inspect software and IIO devices; they do not load an overlay or start RF transmission.\n",
                "Use the terminal for `ip -4 addr show eth0`. Network clients use `ip:<board-address>`.\n",
                "Keep ADI DMA under Linux IIO ownership; do not bind it to `pynq.lib.dma.DMA`."]},
            {"cell_type": "code", "id": "software-versions", "metadata": {}, "execution_count": None, "outputs": [], "source": [
                "from importlib.metadata import version\n",
                "{name: version(name) for name in ('pynq', 'notebook', 'pylibiio', 'pyadi-iio')}"]},
            {"cell_type": "code", "id": "list-iio-devices", "metadata": {}, "execution_count": None, "outputs": [], "source": [
                "import iio\n", "context = iio.Context('local:')\n",
                "[(device.id, device.name, [channel.id for channel in device.channels]) for device in context.devices]"]}
        ]}, indent=2).encode() + b"\n"
    epoch = yuri.epoch()
    with tarfile.open(output, "x", format=tarfile.PAX_FORMAT) as tf:
        for name, content in sorted(payloads.items()):
            member = tarfile.TarInfo(name)
            member.size, member.mode, member.mtime = len(content), 0o644, epoch
            member.uid = member.gid = 0
            if name.startswith("home/xilinx/"):
                member.uid = member.gid = 1000
            tf.addfile(member, io.BytesIO(content))
        member = tarfile.TarInfo("var/lib/dbus/machine-id")
        member.type, member.linkname = tarfile.SYMTYPE, "/etc/machine-id"
        member.mode, member.mtime = 0o777, epoch
        tf.addfile(member)
        for service in ("bootpy", "clear_pl_statefile", "resizefs"):
            member = tarfile.TarInfo(f"etc/systemd/system/{service}.service")
            member.type, member.linkname = tarfile.SYMTYPE, "/dev/null"
            member.mode, member.mtime = 0o777, epoch
            tf.addfile(member)
        links = {"multi-user.target.wants/iiod.service": "iiod.service",
                 "multi-user.target.wants/avahi-daemon.service": "avahi-daemon.service",
                 "sockets.target.wants/avahi-daemon.socket": "avahi-daemon.socket",
                 "dbus-org.freedesktop.Avahi.service": "avahi-daemon.service"}
        for name, target in links.items():
            member = tarfile.TarInfo("etc/systemd/system/" + name)
            member.type, member.linkname = tarfile.SYMTYPE, "/lib/systemd/system/" + target
            member.mode, member.mtime = 0o777, epoch
            tf.addfile(member)
        for name, target in yuri.links().items():
            member = tarfile.TarInfo(name)
            member.type, member.linkname = tarfile.SYMTYPE, target
            member.mode, member.mtime = 0o777, epoch
            tf.addfile(member)
    return Path(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("fetch", "info", "overlay"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.command == "fetch":
        print(fetch())
    elif args.command == "overlay":
        if args.output is None:
            parser.error("overlay requires --output (a new .tar file)")
        print(write_overlay(args.output))
    else:
        result = inventory(ARCHIVE)
        save(REPORTS / "current.json", result)
        print(json.dumps({k: result[k] for k in ("evidence", "member_count", "logical_file_bytes", "xrt_libraries")}, indent=2))
        print("Inventory:", REPORTS / "current.json")


if __name__ == "__main__":
    main()
