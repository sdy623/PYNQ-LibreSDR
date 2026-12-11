#!/usr/bin/env python3
"""LibreSDR host build entry. No disk devices, mounts, vendor tools or board access."""
import argparse
import datetime as dt
import importlib.util
import gzip
import hashlib
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
import zlib
import vendor_sources
import release_info
import storage
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
WORK = HERE / "work"
LOCK = HERE / "sources.lock.json"
HOST_COMMANDS = ("make", "gcc", "g++", "perl", "tar", "gzip", "bzip2", "unzip",
                 "patch", "sed", "awk", "wget", "rsync", "file", "bc", "cpio")
HOST_TARGETS = ("host-dtc", "host-uboot-tools", "host-mtools", "host-dosfstools",
                "host-e2fsprogs", "host-genimage", "host-bootgen", "host-kmod")


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def evaluate_host(system, machine, free, commands):
    blockers = []
    if system != "Linux" or machine not in ("x86_64", "amd64"):
        blockers.append(dict(code="LINUX_X86_64_REQUIRED", detail=f"{system}/{machine}"))
    missing = [x for x in HOST_COMMANDS if not commands.get(x)]
    if missing:
        blockers.append(dict(code="HOST_TOOLS_MISSING", detail=missing))
    if free < 3 * 1024**3:
        blockers.append(dict(code="HOST_SPACE_LOW", detail="3 GiB required for the native-tool smoke build"))
    return dict(evidence="VERIFIED_HOST_ONLY", system=system, machine=machine,
                free_bytes=free, commands=commands, blockers=blockers,
                hardware_boot="PENDING")


def preflight():
    report = evaluate_host(platform.system(), platform.machine(),
                           shutil.disk_usage(HERE).free,
                           {x: shutil.which(x) for x in HOST_COMMANDS})
    report["image_inputs"] = {
        "approved_hardware_bundle": (HERE / "inputs/hardware/manifest.json").exists(),
        "pynq_rootfs": (HERE / "downloads/jammy.arm.3.0.1.tar.gz").exists(),
    }
    report["software_build_space_note"] = "Reserve at least 40 GiB on the actual backing volume before full kernel/rootfs/image builds."
    report["vendor_tools"] = "Not required by this software build entry; Vivado is a separate hardware producer."
    return report


def new_output(path):
    path = Path(path)
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"output already exists; preserved: {path}")
    path.mkdir(parents=True)
    return path


def extract_source(archive, target):
    """Export a GitHub archive, validating all members before creating the target."""
    target = Path(target)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getmembers()
        roots = {PurePosixPath(m.name).parts[0] for m in members if m.name}
        if len(roots) != 1:
            raise ValueError("unsafe archive: expected one top-level source directory")
        exports = []
        for m in members:
            p = PurePosixPath(m.name)
            if p.is_absolute() or ".." in p.parts or "\\" in m.name:
                raise ValueError(f"unsafe archive path: {m.name}")
            if len(p.parts) == 1:
                if not m.isdir():
                    raise ValueError("unsafe archive root")
                continue
            rel = PurePosixPath(*p.parts[1:])
            if not (m.isdir() or m.isfile() or m.issym()):
                raise ValueError(f"unsafe archive member type: {m.name}")
            # Buildroot ships rootfs overlay assets such as init -> /sbin/init.
            # Preserve leaf links, but never extract any member through one.
            exports.append((m, rel))
        # Files cannot be written through an archive-provided symlink.
        links = {str(rel) for m, rel in exports if m.issym()}
        for m, rel in exports:
            if any(str(p) in links for p in rel.parents):
                raise ValueError(f"unsafe archive symlink parent: {m.name}")
        target.mkdir(parents=True)
        for m, rel in exports:
            out = target / str(rel)
            out.parent.mkdir(parents=True, exist_ok=True)
            if m.isdir():
                out.mkdir(exist_ok=True)
            elif m.issym():
                out.symlink_to(m.linkname)
            else:
                with tf.extractfile(m) as src, out.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                out.chmod(m.mode & 0o777)


def fetch_buildroot():
    source = json.loads(LOCK.read_text(encoding="utf-8"))["buildroot"]
    if source.get("source_mode") == "submodule":
        return vendor_sources.checked("buildroot")
    folder = HERE / "sources" / ("buildroot-" + source["commit"][:12])
    receipt = folder / ".source.json"
    if folder.exists():
        if not receipt.exists() or json.loads(receipt.read_text()) != source:
            raise ValueError(f"unrecognized source directory; preserved: {folder}")
        return folder
    cache = HERE / "downloads"
    cache.mkdir(exist_ok=True)
    archive = cache / ("buildroot-" + source["commit"] + ".tar.gz")
    if not archive.exists():
        partial = archive.with_suffix(".part")
        if partial.exists():
            raise FileExistsError(f"incomplete download retained: {partial}")
        req = urllib.request.Request(source["url"], headers={"User-Agent": "LibreSDR-bootkit"})
        print("Downloading", source["url"], flush=True)
        with urllib.request.urlopen(req, timeout=60) as response, partial.open("xb") as f:
            shutil.copyfileobj(response, f)
        partial.rename(archive)
    extract_source(archive, folder)
    save_json(receipt, source)
    return folder


def run(command, *, cwd=HERE, env=None, log=None):
    command = [str(x) for x in command]
    print("+", " ".join(command), flush=True)
    if log:
        with Path(log).open("a", encoding="utf-8") as f:
            f.write("\n+ " + " ".join(command) + "\n")
            f.flush()
            p = subprocess.run(command, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT)
    else:
        p = subprocess.run(command, cwd=cwd, env=env)
    if p.returncode:
        raise RuntimeError(f"exit {p.returncode}: {' '.join(command)}; log={log}")


def build_environment(environment=None):
    env = dict(os.environ if environment is None else environment)
    # WSL appends Windows PATH entries. Buildroot explicitly rejects whitespace.
    # Isolate only the child build, without changing WSL or user configuration.
    env["PATH"] = ":".join(p for p in env.get("PATH", "").split(":")
                           if p and not any(c.isspace() for c in p))
    return env


def configure(jobs=2, output=None):
    source = fetch_buildroot()
    output = Path(output).resolve() if output is not None else WORK / "buildroot"
    if (output / "reused-components.json").exists():
        raise ValueError("this read-only component view is for compose/package, not compilation")
    output.mkdir(parents=True, exist_ok=True)
    pins = vendor_sources.entries()
    overrides = []
    for name, variable in (("linux", "LINUX"), ("uboot", "UBOOT"), ("xrt", "PYNQ_ZOCL")):
        if name in pins:
            path = vendor_sources.checked(name)
            if any(c.isspace() for c in str(path)):
                raise ValueError("submodule path contains whitespace: " + str(path))
            overrides.append(variable + "_OVERRIDE_SRCDIR = " + str(path))
    if overrides:
        override_file = output / "local.mk"
        content = "# Pinned source trees; Buildroot copies into its output before building.\n" + "\n".join(overrides) + "\n"
        if override_file.exists() and override_file.read_text() != content:
            raise ValueError("existing Buildroot source overrides differ; use a new BUILD_DIR")
        override_file.write_text(content)
    base = ["make", "-C", source, "O=" + str(output), "BR2_EXTERNAL=" + str(HERE / "br2-external"),
            "BR2_DL_DIR=" + str(HERE / "downloads/packages"), "BR2_JLEVEL=" + str(jobs), "-j" + str(jobs)]
    if not (output / ".config").exists():
        run(base + ["libresdr_defconfig"], env=build_environment(), log=output / "configure.log")
    return base, output


def host_tools(jobs=2, output=None):
    report = preflight()
    save_json(WORK / "preflight.json", report)
    if report["blockers"]:
        raise ValueError("host preflight blocked: " + json.dumps(report["blockers"]))
    base, output = configure(jobs, output)
    run(base + list(HOST_TARGETS), env=build_environment(), log=output / "host-build.log")
    return output / "host"


def boot_script():
    return """# LibreSDR static PL: loaded once by FSBL, never here.
setenv bootargs 'console=ttyPS0,115200 earlycon root=/dev/mmcblk0p2 ro rootwait net.ifnames=0'
if fatload mmc 0:1 0x10000000 image.ub; then
    bootm 0x10000000#conf-libresdr
fi
echo 'LibreSDR SD boot failed; no QSPI fallback or saved environment changes'
"""


def fit_source():
    return '''/dts-v1/;
/ {
    description = "LibreSDR static ADI Linux";
    #address-cells = <1>;
    images {
        kernel-1 {
            description = "ARMv7 zImage";
            data = /incbin/("zImage");
            type = "kernel"; arch = "arm"; os = "linux"; compression = "none";
            load = <0x00008000>; entry = <0x00008000>;
            hash-1 { algo = "sha256"; };
        };
        fdt-1 {
            description = "LibreSDR Linux static device tree";
            data = /incbin/("system.dtb");
            type = "flat_dt"; arch = "arm"; compression = "none";
            hash-1 { algo = "sha256"; };
        };
    };
    configurations {
        default = "conf-libresdr";
        conf-libresdr { kernel = "kernel-1"; fdt = "fdt-1"; };
    };
};
'''


def smoke_image_config():
    return '''image boot.vfat {
  vfat {
    extraargs = "-F 32"
    files = { "image.ub", "boot.scr", "DO-NOT-FLASH.txt" }
  }
  size = 64M
}
image rootfs.ext4 {
  ext4 {
    label = "root"
    use-mke2fs = true
    features = "^orphan_file"
  }
  size = 64M
}
image layout-smoke.img {
  hdimage { partition-table-type = "mbr" }
  partition boot {
    partition-type = 0x0c
    bootable = true
    offset = 1M
    image = "boot.vfat"
  }
  partition root {
    partition-type = 0x83
    image = "rootfs.ext4"
  }
}
'''


def read_mbr(data):
    if len(data) < 512 or data[510:512] != b"\x55\xaa":
        raise ValueError("invalid MBR signature")
    result = []
    for n in range(4):
        active, _, typ, _, start, length = struct.unpack_from("<B3sB3sII", data, 446+16*n)
        if typ:
            if not start or not length:
                raise ValueError("invalid partition extent")
            result.append(dict(number=n+1, active=active, type=typ, start=start, sectors=length))
    ordered = sorted(result, key=lambda p: p["start"])
    if any(a["start"]+a["sectors"] > b["start"] for a, b in zip(ordered, ordered[1:])):
        raise ValueError("overlapping MBR partitions")
    return result


def verify_partition(image, payload, partition):
    """Compare the actual assembled extent, without mounting or hashing it."""
    start, capacity = partition["start"] * 512, partition["sectors"] * 512
    size = Path(payload).stat().st_size
    if Path(image).stat().st_size < start + capacity:
        raise ValueError("truncated combined image")
    if size > capacity:
        raise ValueError("partition payload exceeds extent")
    with Path(image).open("rb") as disk, Path(payload).open("rb") as part:
        disk.seek(start)
        while block := part.read(1024 * 1024):
            if disk.read(len(block)) != block:
                raise ValueError("combined image partition payload differs")


def audit_module():
    spec = importlib.util.spec_from_file_location("pynq_static_audit", WORKSPACE / "tools/pynq-lab/audit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def audit_hardware(bundle, root):
    return audit_module().report(bundle, Path(root))


def board_dtb_contract(dtb, hwh, *, rf_profile="ad9363a"):
    spec = importlib.util.spec_from_file_location("libresdr_dtb_contract", HERE / "boards/libresdr/verify_dts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.check_linux(Path(dtb).read_bytes(), Path(hwh).read_bytes(), rf_profile=rf_profile)


def hardware_inputs(root):
    """A reviewed, self-contained handoff; never search old checkouts for substitutes."""
    root = Path(root).resolve()
    blockers = []
    manifest = root / "manifest.json"
    if not manifest.is_file():
        return dict(blockers=[dict(code="HARDWARE_HANDOFF_MISSING", detail=str(manifest))])
    bundle = json.loads(manifest.read_text(encoding="utf-8"))
    if bundle.get("target") != "libresdr":
        blockers.append(dict(code="NOT_LIBRESDR", detail=bundle.get("target")))
    approval = bundle.get("approval", {})
    if approval.get("status") != "APPROVED" or not approval.get("record"):
        blockers.append(dict(code="BOARD_REVIEW_PENDING", detail="PCB, PS7, FSBL lineage and rollback require a recorded user-approved review"))
    elif not ((root / approval["record"]).resolve().is_relative_to(root)
              and (root / approval["record"]).is_file()
              and (root / approval["record"]).stat().st_size):
        blockers.append(dict(code="BOARD_REVIEW_MISSING", detail="approval record must be a nonempty file inside the handoff"))
    files = bundle.get("files", {})
    required = ("xsa", "hwh", "bit", "dtb", "fsbl", "linux_dts", "uboot_dts")
    for key in required:
        value = files.get(key)
        if not value:
            blockers.append(dict(code="HANDOFF_FILE_MISSING", detail=key))
            continue
        path = (root / value).resolve()
        if not path.is_relative_to(root):
            blockers.append(dict(code="HANDOFF_FILE_OUTSIDE_BUNDLE", detail=key))
        elif not path.is_file() or path.stat().st_size == 0:
            blockers.append(dict(code="HANDOFF_FILE_MISSING", detail=value))
    if not blockers:
        selected = {k: files[k] for k in ("xsa", "hwh", "bit", "dtb")}
        result = audit_hardware(dict(id=bundle["id"], lineage=bundle["lineage"], files=selected), root)
        blockers.extend(result["findings"])
        if not result["xsa"]["part"].startswith("xc7z020"):
            blockers.append(dict(code="NOT_ZYNQ_7020", detail=result["xsa"]["part"]))
        elf = (root / files["fsbl"]).read_bytes()[:20]
        if len(elf) < 20 or elf[:6] != b"\x7fELF\x01\x01" or struct.unpack_from("<H", elf, 18)[0] != 40:
            blockers.append(dict(code="FSBL_NOT_ARM32_ELF", detail=files["fsbl"]))
        for key, name in (("linux_dts", "linux/libresdr.dts"), ("uboot_dts", "uboot/libresdr.dts")):
            if files[key] != name:
                blockers.append(dict(code="DTS_HANDOFF_PATH", detail=f"{key} must be {name}"))
    return dict(blockers=blockers, bundle=str(manifest), evidence="STATIC_INPUT_CHECK", cold_boot="PENDING")


def kernel_result(output, *, checked_board_dtb=None):
    """Inspect the built ARM payload and its matching module, not a board boot."""
    output = Path(output)
    images = output / "images"
    with (images / "zImage").open("rb") as stream:
        header = stream.read(64)
    if header[0x24:0x28] != bytes.fromhex("18286f01"):
        raise ValueError("built zImage lacks the ARM Linux header")
    releases = list((output / "build").glob("linux-*/include/config/kernel.release"))
    if len(releases) != 1:
        raise ValueError("expected exactly one built Linux kernel release")
    release = releases[0].read_text().strip()
    linux = releases[0].parents[2]
    modules = output / "target/lib/modules" / release
    zocl = list(modules.rglob("zocl.ko"))
    if len(zocl) != 1:
        raise ValueError("matching module tree must contain one zocl.ko")
    data = zocl[0].read_bytes()
    if data[:6] != b"\x7fELF\x01\x01" or struct.unpack_from("<H", data, 18)[0] != 40:
        raise ValueError("ZOCL must be an ELF32 ARM module")
    vermagic = data.split(b"vermagic=", 1)[-1].split(b"\0", 1)[0].decode("ascii", errors="replace")
    if not vermagic.startswith(release + " "):
        raise ValueError("ZOCL vermagic differs from the built kernel release")
    config = (linux / ".config").read_text()
    selected = ("CONFIG_ARCH_ZYNQ", "CONFIG_IIO", "CONFIG_AD9361", "CONFIG_AXI_DMAC",
                "CONFIG_DRM", "CONFIG_CMA", "CONFIG_FPGA_MGR_ZYNQ_FPGA")
    result = dict(evidence="VERIFIED_CROSS_BUILD", kernel_release=release,
                  zimage=str(images / "zImage"), zimage_bytes=(images / "zImage").stat().st_size,
                  modules=str(modules), zocl=str(zocl[0]), zocl_vermagic=vermagic,
                  config={key: next((line.split("=", 1)[1] for line in config.splitlines()
                                    if line.startswith(key + "=")), "not set") for key in selected},
                  board_dtb="VERIFIED_BUILT_STATIC" if checked_board_dtb is not None else "PENDING_HARDWARE_HANDOFF",
                  cold_boot="PENDING")
    if checked_board_dtb is not None:
        result["board_dtb_contract"] = checked_board_dtb
    save_json(output / "kernel-result.json", result)
    return result


def kernel_build(jobs=2, output=None):
    report = preflight()
    if report["blockers"]:
        raise ValueError("host preflight blocked: " + json.dumps(report["blockers"]))
    base, output = configure(jobs, output)
    if shutil.disk_usage(output).free < 12 * 1024**3:
        raise ValueError("kernel build needs at least 12 GiB free on its output filesystem")
    # The static kernel/driver build does not consume PS7, board DTS, or FSBL.
    # Clear the custom DTS path too: linux.mk copies it even with DTS disabled.
    run(base + ["BR2_LINUX_KERNEL_DTS_SUPPORT=", "BR2_LINUX_KERNEL_CUSTOM_DTS_PATH=",
                "BR2_LINUX_KERNEL_INTREE_DTS_NAME=", "linux", "pynq-zocl"],
        env=build_environment(), log=output / "kernel-build.log")
    result = kernel_result(output)
    save_json(WORK / "kernel-current.json", result)
    print(json.dumps(result, indent=2))
    return result


def software(jobs=2, output=None, hardware_dir=None):
    handoff = Path(hardware_dir).resolve() if hardware_dir is not None else HERE / "inputs/hardware"
    report = hardware_inputs(handoff)
    save_json(WORK / "hardware-input-check.json", report)
    if report["blockers"]:
        raise ValueError(json.dumps(report["blockers"], ensure_ascii=False))
    if shutil.disk_usage(HERE).free < 12 * 1024**3:
        raise ValueError("software build needs at least 12 GiB free; full rootfs/image needs additional space")
    host_tools(jobs, output)
    base, output = configure(jobs, output)
    base += ["BR2_LINUX_KERNEL_CUSTOM_DTS_PATH=" + str(handoff / "linux/libresdr.dts"),
             "BR2_TARGET_UBOOT_CUSTOM_DTS_PATH=" + str(handoff / "uboot/libresdr.dts")]
    # A preceding kernel-only or board build can carry stale DTS/config stamps.
    # Reconfigure both stages from their current fragments and handoff sources.
    run(base + ["linux-reconfigure"], env=build_environment(), log=output / "software-build.log")
    run(base + ["uboot-reconfigure", "pynq-zocl-rebuild", "host-bootgen"], env=build_environment(), log=output / "software-build.log")
    original = json.loads((handoff / "manifest.json").read_text(encoding="utf-8"))
    # Verify the actual newly compiled Linux DT, not just the handoff's reference DT.
    files = {k: str(handoff / original["files"][k]) for k in ("xsa", "hwh", "bit")}
    files["dtb"] = str(output / "images/libresdr.dtb")
    bundle = dict(id=original["id"] + "-built-linux", lineage=original["lineage"], files=files)
    result = audit_hardware(bundle, Path(os.path.commonpath([handoff, output])))
    save_json(output / "built-static-audit.json", result)
    if result["findings"]:
        raise ValueError("built DT failed the hardware contract; see built-static-audit.json")
    dt_contract = board_dtb_contract(files["dtb"], files["hwh"])
    save_json(output / "built-board-dtb-contract.json", dt_contract)
    save_json(WORK / "kernel-current.json", kernel_result(output, checked_board_dtb=dt_contract))
    print("Software components built and statically checked. Rootfs composition and cold boot are separate gates.")


def boot_bif():
    return "the_ROM_image:\n{\n  [bootloader] fsbl.elf\n  system.bit\n  u-boot.elf\n}\n"


def final_image_config(rootfs):
    return '''image boot.vfat {
  vfat {
    extraargs = "-F 32"
    files = { "BOOT.BIN", "image.ub", "boot.scr", "BOOT_KIT.txt" }
  }
  size = 256M
}
image libresdr-pynq.img {
  hdimage { partition-table-type = "mbr" }
  partition boot {
    partition-type = 0x0c
    bootable = true
    offset = 1M
    image = "boot.vfat"
  }
  partition root {
    partition-type = 0x83
    image = ''' + json.dumps(str(rootfs)) + '''
  }
}
'''


def check_built_uboot(build_dir, linux_audit):
    candidates = list((Path(build_dir) / "build").glob("uboot-*/.config"))
    if len(candidates) != 1:
        raise ValueError("expected one built U-Boot configuration")
    folder = candidates[0].parent
    config = candidates[0].read_text()
    for item in ("CONFIG_OF_EMBED=y", "CONFIG_ENV_IS_NOWHERE=y"):
        if item not in config.splitlines():
            raise ValueError("U-Boot contract missing: " + item)
    elf = (Path(build_dir) / "images/u-boot").read_bytes()
    if elf[:6] != b"\x7fELF\x01\x01" or struct.unpack_from("<H", elf, 18)[0] != 40:
        raise ValueError("built U-Boot is not ARM32 ELF")
    dtb = (folder / "arch/arm/dts/libresdr.dtb").read_bytes()
    if dtb not in elf:
        raise ValueError("reviewed U-Boot DT is not embedded in its actual ELF")
    dtb_info = audit_module().device_tree(dtb)
    expected = linux_audit["device_tree"]
    if dtb_info["memory_bytes"] != expected["memory_bytes"]:
        raise ValueError("U-Boot/Linux memory descriptions differ")
    if not dtb_info["stdout_exists"] or dtb_info["stdout_status"] not in ("", "ok", "okay"):
        raise ValueError("U-Boot stdout path is missing or disabled")
    if dtb_info["uart_base"] != expected["uart_base"]:
        raise ValueError("U-Boot/Linux selected console differs")
    def enabled_serial(dt):
        return sorted(s["ranges"][0][0] for s in dt["serial"] if s["status"] in ("", "ok", "okay"))
    if enabled_serial(dtb_info) != enabled_serial(expected):
        raise ValueError("U-Boot/Linux UART routing differs")
    return dict(evidence="VERIFIED_BUILT_UBOOT_STATIC", embedded_dtb=True, memory_bytes=dtb_info["memory_bytes"],
                uart_bases=enabled_serial(dtb_info), persistent_environment=False)


def boot_kit_notes():
    return """LibreSDR Rev.5 experimental static ADI/IIO + PYNQ 3.0.1

libresdr-pynq.img is the whole-card image (MBR, 256 MiB FAT32, ext4 root).
When supplied as libresdr-pynq.img.gz, select that file directly in balenaEtcher;
no manual decompression is needed. Its expanded partition capacity is unchanged.
Use a card larger than the image; the default 8 GiB root needs at least 16 GB.
Preserve the verified Tezuka whole-card backup before overwriting the sole card.
Preparing this file does not write a card. Board cold boot is still untested.

BOOT.BIN: matching FSBL, static FPGA bitstream, U-Boot.
image.ub: ARM Linux kernel and matching Linux device tree.
boot.scr: boots that FIT from SD partition 1 with root on partition 2.
Root is initially read-only so systemd-fsck-root can check it, then the
standard remount service applies the writable root entry in /etc/fstab.
This does not force repair=yes or make a corrupt/incompletely written card safe.
Complete image write/readback verification remains required.
The boot-files ZIP contains the FAT files only; it is not a whole-card image.
Do not mix these files with a different kernel/module root partition.

After an authorized board boot:
- UART0/MIO14-15: 115200 8N1. Record the complete cold-boot log.
- Ethernet uses DHCP; find its address with: ip -4 addr show eth0
- Jupyter: http://<board-address>:9090 ; open LibreSDR.ipynb.
- Official PYNQ default Linux account/password: xilinx / xilinx;
  Notebook default password: xilinx. Actual board login remains to be tested.
  Reference: https://pynq.readthedocs.io/en/v3.0.0/faqs.html
- Remote IIO URI: ip:<board-address> ; iiod is independent of Jupyter.
- First boot generates a unique machine ID and SSH host keys.
- Use a trusted local network and change the default account/Notebook passwords.

PYNQ Python/Jupyter is an optional upper layer:
  sudo systemctl disable --now jupyter.service
  sudo systemctl enable --now jupyter.service
Linux and iiod keep running when Jupyter is stopped.
Do not download an FPGA overlay while the static Linux IIO drivers are bound.
The ADI DMA belongs to Linux IIO, not pynq.lib.dma.DMA.
Automatic PL reset, boot.py execution and card repartitioning are disabled.

See result.json and the hardware approval record for static checks and open risks.
"""


def package_boot_files(output):
    output = Path(output)
    names = ("BOOT.BIN", "image.ub", "boot.scr", "BOOT_KIT.txt")
    archive = output / "libresdr-boot-files.zip"
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as z:
        for name in names:
            z.write(output / name, name)
    with zipfile.ZipFile(archive) as z:
        if tuple(z.namelist()) != names or any(z.read(n) != (output / n).read_bytes() for n in names):
            raise ValueError("boot file archive readback differs")
    return archive


def verify_fit_payloads(output):
    """Check the selected FIT configuration and embedded payloads after mkimage."""
    output = Path(output)
    audit = audit_module()
    nodes = audit.read_fdt((output / "image.ub").read_bytes())
    if audit.string(nodes["/configurations"]["default"]) != "conf-libresdr":
        raise ValueError("FIT default configuration differs from boot.scr")
    conf = nodes["/configurations/conf-libresdr"]
    for key, filename in (("kernel", "zImage"), ("fdt", "system.dtb")):
        entry = nodes["/images/" + audit.string(conf[key])]
        if entry["data"] != (output / filename).read_bytes():
            raise ValueError("FIT payload differs: " + filename)
    return dict(default="conf-libresdr", kernel_bytes_match=True, dtb_bytes_match=True)


def readonly_bootargs(text):
    """Change only the initial root mount mode, retaining other caller tokens."""
    tokens = text.split()
    modes = [i for i, token in enumerate(tokens) if token in ("ro", "rw")]
    position = modes[0] if modes else len(tokens)
    tokens = [token for token in tokens if token not in ("ro", "rw")]
    tokens.insert(position, "ro")
    return " ".join(tokens)


def stage_linux_dtb(source, destination, fdtput, *, rf_profile=None):
    """Stage root policy and an explicit RF profile; preserve the hardware handoff."""
    if rf_profile not in (None, "ad9363a", "ad9361"):
        raise ValueError("unsupported RF profile")
    source, destination = Path(source), Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    parser = audit_module()
    before = parser.read_fdt(source.read_bytes())
    old = parser.string(before["/chosen"]["bootargs"])
    new = readonly_bootargs(old)
    shutil.copyfile(source, destination)
    run([fdtput, "-t", "s", destination, "/chosen", "bootargs", new])
    after = parser.read_fdt(destination.read_bytes())
    expected = {path: dict(props) for path, props in before.items()}
    expected["/chosen"]["bootargs"] = new.encode() + b"\0"
    rf_change = None
    if rf_profile is not None:
        candidates = [path for path in before if path.endswith("/ad9361-phy@0")]
        if len(candidates) != 1 or before[candidates[0]].get("compatible") != b"adi,ad9363a\0":
            raise ValueError("RF profile staging requires the approved AD9363A baseline")
        phy = candidates[0]
        binding = "adi," + rf_profile
        if rf_profile != "ad9363a":
            run([fdtput, "-t", "s", destination, phy, "compatible", binding])
            rf_change = dict(node=phy, before="adi,ad9363a", after=binding)
        expected[phy]["compatible"] = binding.encode() + b"\0"
        after = parser.read_fdt(destination.read_bytes())
    if after != expected:
        raise ValueError("DT staging changed a property outside the selected root/RF policy")
    return dict(source=str(source), before=old, after=new,
                only_chosen_bootargs_changed=rf_change is None, rf_binding_change=rf_change)


def read_boot_script(data):
    """Read and validate the actual legacy mkimage script, including both CRCs."""
    if len(data) < 72 or struct.unpack_from(">I", data)[0] != 0x27051956:
        raise ValueError("invalid boot.scr header")
    header = bytearray(data[:64])
    hcrc, size, dcrc = (struct.unpack_from(">I", data, offset)[0] for offset in (4, 12, 24))
    header[4:8] = b"\0" * 4
    payload = data[64:]
    if zlib.crc32(header) != hcrc or len(payload) != size or zlib.crc32(payload) != dcrc:
        raise ValueError("boot.scr size/CRC mismatch")
    length, terminator = struct.unpack_from(">II", payload)
    if data[30:32] != bytes((6, 0)) or terminator or length + 8 != len(payload):
        raise ValueError("boot.scr is not a single uncompressed script")
    return payload[8:].decode()


def check_root_bootargs(text):
    tokens = text.split()
    if tokens.count("root=/dev/mmcblk0p2") != 1 or len([x for x in tokens if x.startswith("root=")]) != 1:
        raise ValueError("root must select SD partition 2")
    if tokens.count("ro") != 1 or "rw" in tokens:
        raise ValueError("root must initially mount ro for systemd-fsck-root")
    if "fsck.repair=yes" in tokens or "fsck.mode=skip" in tokens or "fastboot" in tokens:
        raise ValueError("boot policy must not skip fsck or force repair=yes")


def check_rootfs_units(fstab, fsck, remount):
    entries = [line.split() for line in fstab.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    root = [entry for entry in entries if len(entry) >= 2 and entry[1] == "/"]
    if len(root) != 1 or len(root[0]) != 6 or root[0][:3] != ["/dev/mmcblk0p2", "/", "ext4"] or root[0][5] != "1":
        raise ValueError("root fstab entry must request ext4 pass 1")
    options = root[0][3].split(",")
    if "ro" in options or not ("defaults" in options or "rw" in options):
        raise ValueError("fstab must remount the checked root read-write")
    def lines(text):
        return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    fsck_lines, remount_lines = lines(fsck), lines(remount)
    for required in ("ConditionPathIsReadWrite=!/", "ExecStart=/lib/systemd/systemd-fsck"):
        if required not in fsck_lines:
            raise ValueError("root fsck unit missing " + required)
    if not any(line.startswith("After=") and "systemd-fsck-root.service" in line.split("=", 1)[1].split() for line in remount_lines):
        raise ValueError("root remount must run after root fsck")
    if "ExecStart=/lib/systemd/systemd-remount-fs" not in remount_lines:
        raise ValueError("root remount service executable missing")
    return dict(root_fstab=root[0], initial_mount="ro", after_check_mount="rw",
                fsck_condition="ConditionPathIsReadWrite=!/", remount_after_fsck=True,
                board_execution="PENDING")


def verify_root_boot_policy(output, rootfs, debugfs):
    output = Path(output)
    text = read_boot_script((output / "boot.scr").read_bytes())
    if text != (output / "boot.cmd").read_text():
        raise ValueError("compiled boot.scr differs from boot.cmd")
    matches = re.findall(r"^setenv bootargs '([^']*)'$", text, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError("expected one explicit bootargs assignment in boot.scr")
    parser = audit_module()
    fit = parser.read_fdt((output / "image.ub").read_bytes())
    config = fit["/configurations/conf-libresdr"]
    selected = fit["/images/" + parser.string(config["fdt"])]["data"]
    dt_args = parser.string(parser.read_fdt(selected)["/chosen"]["bootargs"])
    for args in (matches[0], dt_args):
        check_root_bootargs(args)
    def read(path):
        return subprocess.check_output([debugfs, "-R", "cat " + path, rootfs], stderr=subprocess.DEVNULL).decode()
    units = []
    for name in ("systemd-fsck-root.service", "systemd-remount-fs.service"):
        # Refuse an override rather than mistakenly validate the inactive vendor unit.
        for override in ("/etc/systemd/system/", "/run/systemd/system/"):
            stat = subprocess.check_output([debugfs, "-R", "stat " + override + name, rootfs], stderr=subprocess.DEVNULL)
            dropin = subprocess.check_output([debugfs, "-R", "stat " + override + name + ".d", rootfs], stderr=subprocess.DEVNULL)
            if b"Inode:" in stat or b"Inode:" in dropin:
                raise ValueError("root boot unit override requires review: " + override + name)
        units.append(read("/lib/systemd/system/" + name))
    report = check_rootfs_units(read("/etc/fstab"), *units)
    report.update(evidence="VERIFIED_STATIC_ROOT_BOOT_POLICY", boot_script_args=matches[0], selected_fit_dtb_args=dt_args)
    return report


def verify_gzip(source, archive):
    """Verify the complete decompressed payload before removing a raw copy."""
    with Path(source).open("rb") as raw, gzip.open(archive, "rb") as restored:
        while chunk := raw.read(1024 * 1024):
            if restored.read(len(chunk)) != chunk:
                raise ValueError("compressed image payload differs")
        if restored.read(1):
            raise ValueError("compressed image has trailing payload")


def compress_gzip(source, archive):
    source, archive = Path(source), Path(archive)
    before = source.stat()
    with source.open("rb") as raw, archive.open("xb") as compressed:
        with gzip.GzipFile(filename="", mode="wb", fileobj=compressed, compresslevel=3, mtime=0) as stream:
            shutil.copyfileobj(raw, stream, 1024 * 1024)
    verify_gzip(source, archive)
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("source changed during compression; both files retained")
    return dict(format="gzip", raw_bytes=before.st_size, compressed_bytes=archive.stat().st_size,
                decompressed_byte_compare=True)


def deliver_image(image, compression=None, keep_raw=False, archive=None):
    image = Path(image)
    if compression is None:
        return image, None
    if compression != "gzip":
        raise ValueError("unsupported image compression")
    archive = Path(archive) if archive is not None else image.with_suffix(image.suffix + ".gz")
    report = compress_gzip(image, archive)
    if not keep_raw:
        image.unlink()
    return archive, report


def write_distribution_records(output, result):
    """Hash each newly built delivery once, for transfer integrity (not caching)."""
    output = Path(output)
    for name in ("artifacts.json", "SHA256SUMS"):
        if (output / name).exists() or (output / name).is_symlink():
            raise FileExistsError(f"distribution record already exists; preserved: {output / name}")
    entries = []
    for name in (Path(result["image"]).name, "libresdr-boot-files.zip", "BOOT.BIN", "image.ub", "boot.scr"):
        path = output / name
        info = path.stat()
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                digest.update(block)
        entries.append(dict(name=name, bytes=info.st_size, mtime_ns=info.st_mtime_ns,
                            mtime_utc=dt.datetime.fromtimestamp(info.st_mtime, dt.timezone.utc).isoformat(),
                            sha256=digest.hexdigest()))
    record = dict(purpose="Transfer integrity and required key-artifact lineage", source="result.json",
                  hardware_manifest=result["hardware_manifest"], rootfs_result=result["rootfs_result"], files=entries)
    with (output / "artifacts.json").open("x", encoding="utf-8") as stream:
        json.dump(record, stream, indent=2)
        stream.write("\n")
    with (output / "SHA256SUMS").open("x", encoding="utf-8") as stream:
        stream.writelines(f'{item["sha256"]}  {item["name"]}\n' for item in entries)
    return record


def package_image(build_dir, rootfs_dir, output, compression=None, hardware_dir=None, keep_raw=False, rf_profile="ad9363a", scratch_dir=None):
    if rf_profile not in ("ad9363a", "ad9361"):
        raise ValueError("unsupported RF profile")
    handoff = Path(hardware_dir).resolve() if hardware_dir is not None else HERE / "inputs/hardware"
    check = hardware_inputs(handoff)
    if check["blockers"]:
        raise ValueError(json.dumps(check["blockers"]))
    build_dir, rootfs_dir = Path(build_dir).resolve(), Path(rootfs_dir).resolve()
    manifest = json.loads((handoff / "manifest.json").read_text())
    files = {k: str(handoff / manifest["files"][k]) for k in ("xsa", "hwh", "bit")}
    files["dtb"] = str(build_dir / "images/libresdr.dtb")
    audit = audit_hardware(dict(id=manifest["id"], lineage=manifest["lineage"], files=files),
                           Path(os.path.commonpath([handoff, build_dir])))
    if audit["findings"]:
        raise ValueError("actual built Linux DT failed the hardware contract")
    dt_contract = board_dtb_contract(files["dtb"], files["hwh"])
    uboot = check_built_uboot(build_dir, audit)
    rootfs_report = json.loads((rootfs_dir / "result.json").read_text())
    if rootfs_report.get("evidence") != "VERIFIED_ROOTFS_IMAGE":
        raise ValueError("root partition has no successful composition record")
    kernel = kernel_result(build_dir, checked_board_dtb=dt_contract)
    save_json(WORK / "kernel-current.json", kernel)
    if (rootfs_dir / "zImage").read_bytes() != (build_dir / "images/zImage").read_bytes():
        raise ValueError("kernel changed since rootfs composition; recompose it")
    rootfs = rootfs_dir / "rootfs.ext4"
    if rootfs.stat().st_size != rootfs_report["bytes"]:
        raise ValueError("root partition size changed since composition")
    host = build_dir / "host"
    env = build_environment()
    env["PATH"] = str(host / "bin") + ":" + str(host / "sbin") + ":" + env["PATH"]
    env["SOURCE_DATE_EPOCH"] = str(release_info.epoch())
    module_path = f'/usr/lib/modules/{kernel["kernel_release"]}/extra/zocl.ko'
    module = subprocess.check_output([host / "sbin/debugfs", "-R", "cat " + module_path, rootfs], stderr=subprocess.DEVNULL)
    if module != Path(kernel["zocl"]).read_bytes():
        raise ValueError("ZOCL changed since rootfs composition; recompose it")
    output = new_output(Path(output).resolve())
    packaging = new_output(Path(scratch_dir).resolve()) if scratch_dir is not None else output
    if shutil.disk_usage(packaging).free < rootfs.stat().st_size + 2 * 1024**3:
        raise ValueError("final image requires root partition size plus 2 GiB free")
    for source, name in ((handoff / manifest["files"]["fsbl"], "fsbl.elf"),
                         (handoff / manifest["files"]["bit"], "system.bit"),
                         (handoff / manifest["files"]["hwh"], "system.hwh"),
                         (build_dir / "images/u-boot", "u-boot.elf"),
                         (build_dir / "images/zImage", "zImage")):
        shutil.copyfile(source, output / name)
    dt_policy = stage_linux_dtb(build_dir / "images/libresdr.dtb", output / "system.dtb", host / "bin/fdtput", rf_profile=rf_profile)
    files["dtb"] = str(output / "system.dtb")
    audit = audit_hardware(dict(id=manifest["id"], lineage=manifest["lineage"], files=files),
                           Path(os.path.commonpath([handoff, output])))
    if audit["findings"]:
        raise ValueError("staged Linux DT failed the hardware contract")
    dt_contract = board_dtb_contract(files["dtb"], files["hwh"], rf_profile=rf_profile)
    for name, content in (("boot.bif", boot_bif()), ("boot.cmd", boot_script()), ("image.its", fit_source()),
                          ("genimage.cfg", final_image_config(rootfs))):
        (output / name).write_text(content)
    limitations = manifest.get("limitations", [])
    notes = boot_kit_notes()
    if limitations:
        notes += "\nCandidate limitations:\n" + "\n".join("- " + value for value in limitations) + "\n"
    (output / "BOOT_KIT.txt").write_text(notes)
    log = output / "image-build.log"
    run(["bootgen", "-arch", "zynq", "-image", "boot.bif", "-o", "BOOT.BIN"], cwd=output, env=env, log=log)
    run(["bootgen", "-arch", "zynq", "-read", "BOOT.BIN"], cwd=output, env=env, log=output / "bootgen-readback.log")
    run(["mkimage", "-f", "image.its", "image.ub"], cwd=output, env=env, log=log)
    fit = verify_fit_payloads(output)
    run(["mkimage", "-A", "arm", "-T", "script", "-C", "none", "-n", "LibreSDR SD boot", "-d", "boot.cmd", "boot.scr"], cwd=output, env=env, log=log)
    root_boot = verify_root_boot_policy(output, rootfs, host / "sbin/debugfs")
    empty = new_output(packaging / "empty-root")
    run(["genimage", "--rootpath", empty, "--tmppath", packaging / "genimage-tmp",
         "--inputpath", output, "--outputpath", packaging, "--config", output / "genimage.cfg"], env=env, log=log)
    image = packaging / "libresdr-pynq.img"
    with image.open("rb") as f:
        partitions = read_mbr(f.read(512))
    if [p["type"] for p in partitions] != [12, 131] or partitions[0]["active"] != 128:
        raise ValueError("unexpected final partition layout")
    with image.open("rb") as f:
        f.seek(partitions[0]["start"] * 512)
        if f.read(512)[82:90] != b"FAT32   ":
            raise ValueError("final boot partition is not FAT32")
    for p, payload in zip(partitions, (packaging / "boot.vfat", rootfs)):
        verify_partition(image, payload, p)
    for name in ("BOOT.BIN", "image.ub", "boot.scr"):
        data = subprocess.check_output(["mtype", "-i", str(image) + "@@" + str(partitions[0]["start"] * 512), "::" + name], env=env)
        if data != (output / name).read_bytes():
            raise ValueError("combined FAT readback differs: " + name)
    boot_archive = package_boot_files(output)
    raw_bytes = image.stat().st_size
    # Default remains compressed-only; KEEP_RAW is for explicit raw writes.
    # Scratch mode retains raw until all final records are durable. A failed
    # compression or record write must leave the diagnosed inputs available.
    image, compressed = deliver_image(image, compression, keep_raw or scratch_dir is not None,
                                      output / "libresdr-pynq.img.gz" if compression else None)
    if scratch_dir is not None and keep_raw:
        # Explicit raw delivery stays at the documented OUT path.
        raw = packaging / "libresdr-pynq.img"
        destination = output / raw.name
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f"existing raw output preserved: {destination}")
        shutil.move(raw, destination)
    result = dict(evidence="VERIFIED_IMAGE_ASSEMBLY", target="libresdr-rev5", release=release_info.metadata(), image=str(image),
                  bytes=image.stat().st_size, partitions=partitions, linux_audit=audit, uboot=uboot,
                  board_dtb_contract=dt_contract, rf_profile=rf_profile,
                  dt_boot_policy=dt_policy, root_boot_policy=root_boot,
                  boot_files=str(boot_archive), pynq_mode="OPTIONAL_JUPYTER_STATIC_IIO", fit=fit,
                  uncompressed_bytes=raw_bytes, compression=compressed,
                  raw_image=str(output / "libresdr-pynq.img") if keep_raw or compression is None else None,
                  rootfs_result=str(rootfs_dir / "result.json"), hardware_manifest=str(handoff / "manifest.json"),
                  limitations=limitations,
                  card_write="NOT_PERFORMED_BY_BUILD", cold_boot="PENDING")
    save_json(output / "result.json", result)
    write_distribution_records(output, result)
    if scratch_dir is not None:
        storage.remove_generated(packaging, ("boot.vfat",) + (() if keep_raw else ("libresdr-pynq.img",)))
    print(json.dumps(result, indent=2))
    return result


def package_tree(build_dir, view, output, scratch, hardware_dir=None, keep_raw=False, rf_profile="ad9363a"):
    """Transient native ext4/FAT/raw, preserving diagnostics on every failure."""
    import userspace
    build_dir, view, output, scratch = (Path(p).resolve() for p in (build_dir, view, output, scratch))
    work, root, tree = userspace.check_tree_view(view)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output already exists; preserved: {output}")
    for other in (work, view, output, build_dir):
        storage.require_disjoint(scratch, other)
    storage.require_native(scratch)
    capacity = storage.packaging_space(tree["size_mib"], scratch, output)
    scratch = new_output(scratch)
    save_json(scratch / "capacity.json", capacity)
    save_json(scratch / "scratch.json", dict(schema=1, owner="package_tree", view=str(view),
              output=str(output), state="STARTED", failure_policy="PRESERVE_ALL_REMAINING_FILES"))
    try:
        userspace.materialize_tree(view, build_dir, scratch / "rootfs")
        result = package_image(build_dir, scratch / "rootfs", output, "gzip", hardware_dir,
                               keep_raw, rf_profile, scratch_dir=scratch / "image")
        # package_image completed filesystem, FIT, partition and gzip checks,
        # then wrote the delivery records. Only now discard our ext4 copy.
        storage.remove_generated(scratch / "rootfs", ("rootfs.ext4",))
        partition_record = scratch / "rootfs/result.json"
        rootfs_record = json.loads(partition_record.read_text())
        rootfs_record["artifact_state"] = "TRANSIENT_PARTITION_REMOVED_AFTER_VERIFIED_FULL_IMAGE"
        save_json(partition_record, rootfs_record)
        result["storage"] = dict(mode="MAINTAINED_TREE_TRANSIENT_PARTITIONS", tree_view=str(view),
                                 scratch=str(scratch), transient_partitions_removed=True,
                                 active_tree_is_historical_snapshot=False)
        save_json(output / "result.json", result)
        save_json(scratch / "scratch.json", dict(schema=1, owner="package_tree", view=str(view),
                  output=str(output), state="COMPLETE", retained="DIAGNOSTICS_ONLY"))
        return result
    except BaseException as error:
        save_json(scratch / "failure.json", dict(evidence="PACKAGING_FAILED", error=str(error),
                  recovery="Preserve this attempt; use a new RUN/SCRATCH_DIR and OUT with the unchanged tree view."))
        raise


def smoke(jobs=2, output=None):
    """Compile a DT + FIT + boot script and real FAT/ext4 filesystems, not a boot image."""
    host = host_tools(jobs, output)
    out = new_output(WORK / ("smoke-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")))
    env = build_environment()
    env["PATH"] = str(host / "bin") + ":" + str(host / "sbin") + ":" + env["PATH"]
    env["SOURCE_DATE_EPOCH"] = str(release_info.epoch())
    rootfs = out / "rootfs"
    (rootfs / "etc").mkdir(parents=True)
    marker = "HOST LAYOUT TEST ONLY - NO FSBL, NO BITSTREAM, NO EXECUTABLE KERNEL\n"
    (rootfs / "etc/libresdr-smoke").write_text(marker)
    (out / "DO-NOT-FLASH.txt").write_text(marker)
    # A tiny valid DT is used only to exercise dtc/FIT selection. It is not a board DT.
    (out / "smoke.dts").write_text('/dts-v1/; / { model = "HOST TEST - NOT LIBRESDR"; #address-cells = <1>; #size-cells = <1>; };\n')
    (out / "zImage").write_bytes(b"NON-EXECUTABLE-HOST-SMOKE-KERNEL\n")
    (out / "boot.cmd").write_text(boot_script())
    (out / "image.its").write_text(fit_source())
    log = out / "build.log"
    run([sys.executable, "-B", HERE / "rootfs.py", "overlay", "--output", out / "static-overlay.tar"], env=env, log=log)
    run(["tar", "--no-same-owner", "-xf", out / "static-overlay.tar", "-C", rootfs], env=env, log=log)
    run(["dtc", "-I", "dts", "-O", "dtb", "-o", "system.dtb", "smoke.dts"], cwd=out, env=env, log=log)
    run(["mkimage", "-f", "image.its", "image.ub"], cwd=out, env=env, log=log)
    run(["mkimage", "-A", "arm", "-T", "script", "-C", "none", "-n", "LibreSDR SD boot", "-d", "boot.cmd", "boot.scr"], cwd=out, env=env, log=log)
    (out / "genimage.cfg").write_text(smoke_image_config())
    run(["genimage", "--rootpath", rootfs, "--tmppath", out / "genimage-tmp",
         "--inputpath", out, "--outputpath", out, "--config", out / "genimage.cfg"], env=env, log=log)
    with (out / "layout-smoke.img").open("rb") as f:
        partitions = read_mbr(f.read(512))
    if [p["type"] for p in partitions] != [12, 131] or partitions[0]["active"] != 128:
        raise ValueError("unexpected partition layout")
    with (out / "layout-smoke.img").open("rb") as f:
        f.seek(partitions[0]["start"] * 512)
        fat_boot = f.read(512)
    if fat_boot[82:90] != b"FAT32   " or fat_boot[510:512] != b"\x55\xaa":
        raise ValueError("partition type 0x0c must contain FAT32")
    for partition, payload in zip(partitions, ("boot.vfat", "rootfs.ext4")):
        verify_partition(out / "layout-smoke.img", out / payload, partition)
    fat_location = str(out / "layout-smoke.img") + "@@" + str(partitions[0]["start"] * 512)
    boot_bytes = subprocess.check_output(["mtype", "-i", fat_location, "::boot.scr"], env=env)
    if boot_bytes != (out / "boot.scr").read_bytes():
        raise ValueError("FAT payload differs")
    root_marker = subprocess.check_output(["debugfs", "-R", "cat /etc/libresdr-smoke", str(out / "rootfs.ext4")], stderr=subprocess.DEVNULL, env=env)
    if root_marker != marker.encode():
        raise ValueError("ext4 payload differs")
    for unit in ("bootpy", "clear_pl_statefile", "resizefs"):
        stat = subprocess.check_output(["debugfs", "-R", f"stat /etc/systemd/system/{unit}.service",
                                       str(out / "rootfs.ext4")], stderr=subprocess.DEVNULL, env=env)
        if b'Type: symlink' not in stat or b'"/dev/null"' not in stat:
            raise ValueError("static startup mask missing from ext4: " + unit)
    run(["dumpimage", "-l", "image.ub"], cwd=out, env=env, log=log)
    result = dict(evidence="VERIFIED_HOST_BUILD", bootable=False, partitions=partitions,
                  image_bytes=(out / "layout-smoke.img").stat().st_size,
                  checks=["DTC", "FIT", "U_BOOT_SCRIPT", "MBR", "FAT32_BOOT_SECTOR", "COMBINED_PARTITION_BYTES", "FAT_BYTE_READBACK", "EXT4_FILE_READBACK", "STATIC_STARTUP_MASKS"],
                  vendor_tools_used=[], output=str(out), hardware_boot="PENDING")
    save_json(out / "result.json", result)
    print(json.dumps(result, indent=2))
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("preflight", "fetch", "configure", "host-tools", "smoke", "rootfs-fetch", "rootfs-info", "check-inputs", "kernel", "software", "image"))
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--build-dir", type=Path, help="Buildroot O= output; a native Linux filesystem is recommended under WSL")
    ap.add_argument("--rootfs-dir", type=Path, help="successful userspace.py compose output")
    ap.add_argument("--output", type=Path, help="new final image output directory")
    ap.add_argument("--rootfs-tree", action="store_true", help="consume a compose-tree view; keep only the verified compressed image")
    ap.add_argument("--scratch-dir", type=Path, help="new native Linux scratch directory; failed work is preserved")
    ap.add_argument("--compress", choices=("gzip",), help="deliver Etcher-compatible .img.gz; verify it before removing this build's raw image")
    ap.add_argument("--keep-raw", action="store_true", help="also retain the verified raw .img when compressing")
    ap.add_argument("--hardware-dir", type=Path, help="reviewed hardware handoff; default inputs/hardware is never replaced")
    ap.add_argument("--rf-profile", choices=("ad9363a", "ad9361"), default="ad9363a", help="final Linux DT binding; ad9361 is an explicitly selected compatibility mode")
    args = ap.parse_args()
    if not 1 <= args.jobs <= 8:
        ap.error("--jobs must be between 1 and 8")
    # Small host dependencies may be unpacked locally; no system installation.
    if platform.system() == "Linux":
        import hostdeps
        local = hostdeps.deps_root() / "local"
        entries = hostdeps.tool_paths(local)
        if entries:
            os.environ["PATH"] = ":".join(entries + [os.environ.get("PATH", "")])
    if args.command == "preflight":
        result = preflight()
        save_json(WORK / ("preflight-" + platform.system().lower() + ".json"), result)
        print(json.dumps(result, indent=2))
        return 2 if result["blockers"] else 0
    if args.command == "check-inputs":
        result = hardware_inputs(args.hardware_dir or HERE / "inputs/hardware")
        save_json(WORK / "hardware-input-check.json", result)
        print(json.dumps(result, indent=2))
        return 2 if result["blockers"] else 0
    if args.command in ("rootfs-fetch", "rootfs-info"):
        run([sys.executable, "-B", HERE / "rootfs.py", args.command.removeprefix("rootfs-")])
    elif args.command == "fetch":
        print(fetch_buildroot())
    elif args.command == "configure":
        configure(args.jobs, args.build_dir)
    elif args.command == "host-tools":
        host_tools(args.jobs, args.build_dir)
    elif args.command == "kernel":
        kernel_build(args.jobs, args.build_dir)
    elif args.command == "software":
        software(args.jobs, args.build_dir, args.hardware_dir)
    elif args.command == "image":
        if args.rootfs_dir is None or args.output is None:
            ap.error("image requires --rootfs-dir and --output")
        if args.rootfs_tree:
            if args.scratch_dir is None or args.compress != "gzip":
                ap.error("--rootfs-tree requires --scratch-dir and --compress gzip")
            package_tree(args.build_dir or WORK / "buildroot", args.rootfs_dir, args.output,
                         args.scratch_dir, args.hardware_dir, args.keep_raw, args.rf_profile)
        else:
            if args.scratch_dir is not None:
                ap.error("--scratch-dir requires --rootfs-tree")
            package_image(args.build_dir or WORK / "buildroot", args.rootfs_dir, args.output, args.compress, args.hardware_dir, args.keep_raw, args.rf_profile)
    else:
        smoke(args.jobs, args.build_dir)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, tarfile.TarError) as e:
        print(f"BLOCKED: {e}", file=sys.stderr)
        sys.exit(2)
