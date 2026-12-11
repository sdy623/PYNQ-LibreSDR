#!/usr/bin/env python3
"""Build a small AD9361 compatibility update from accepted static PYNQ boot files."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tarfile

import kit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "target"))
sys.modules["fdt_audit"] = kit.audit_module()
import rf_boot_update as update


def make_fit(folder, host, epoch):
    (folder / "image.its").write_text(kit.fit_source())
    env = dict(os.environ, PATH=str(host / "bin") + ":" + os.environ.get("PATH", ""), SOURCE_DATE_EPOCH=str(epoch))
    kit.run([host / "bin/mkimage", "-f", "image.its", "image.ub"], cwd=folder, env=env, log=folder / "mkimage.log")
    return kit.verify_fit_payloads(folder)


def build(baseline_dir, host_dir, hwh, output, *, reconstruct_r6=False, rf_profile="ad9361"):
    if rf_profile != "ad9361":
        raise ValueError("rf-boot-fix requires explicit RF_PROFILE=ad9361")
    baseline_dir, host, hwh, output = map(lambda p: Path(p).resolve(), (baseline_dir, host_dir, hwh, output))
    if not baseline_dir.is_dir():
        raise ValueError("baseline boot directory is missing")
    original = {name: (baseline_dir / name).read_bytes() for name in ("image.ub", "BOOT.BIN", "boot.scr")}
    nodes, kernel, dtb = update.fit_parts(original["image.ub"])
    epoch = struct.unpack(">I", nodes["/"]["timestamp"])[0]
    source_dt = kit.audit_module().read_fdt(dtb)
    source_args = kit.audit_module().string(source_dt["/chosen"]["bootargs"])
    original_script = kit.read_boot_script(original["boot.scr"])
    wanted_script = kit.boot_script()
    if reconstruct_r6:
        if original_script.replace("/dev/mmcblk0p2 rw ", "/dev/mmcblk0p2 ro ") != wanted_script:
            raise ValueError("source boot script is not the accepted r5/r6 chain")
    else:
        kit.check_root_bootargs(source_args)
        if original_script != wanted_script:
            raise ValueError("source boot script differs from the accepted r6 chain")
    for executable in ("mkimage", "dtc", "fdtput"):
        if not (host / "bin" / executable).is_file():
            raise ValueError("existing host tool missing: " + executable)
    output = kit.new_output(output)
    base = output / "baseline"
    base.mkdir()
    (output / "source.dtb").write_bytes(dtb)
    kit.board_dtb_contract(output / "source.dtb", hwh)
    (base / "BOOT.BIN").write_bytes(original["BOOT.BIN"])
    if reconstruct_r6:
        root_policy = kit.stage_linux_dtb(output / "source.dtb", base / "system.dtb", host / "bin/fdtput")
        (base / "zImage").write_bytes(kernel)
        make_fit(base, host, epoch)
        (base / "boot.cmd").write_text(wanted_script)
        env = dict(os.environ, SOURCE_DATE_EPOCH=str(epoch))
        kit.run([host / "bin/mkimage", "-A", "arm", "-T", "script", "-C", "none", "-n", "LibreSDR SD boot", "-d", "boot.cmd", "boot.scr"], cwd=base, env=env, log=base / "mkimage.log")
        expected = {path: dict(props) for path, props in source_dt.items()}
        expected["/chosen"]["bootargs"] = kit.readonly_bootargs(source_args).encode() + b"\0"
        reconstructed, reconstructed_kernel, reconstructed_dt = update.comparable_fit((base / "image.ub").read_bytes())
        prior, _, _ = update.comparable_fit(original["image.ub"])
        if reconstructed != prior or reconstructed_kernel != kernel or reconstructed_dt != expected:
            raise ValueError("r6 reconstruction changed more than initial root mount policy")
        baseline_kind = "RECONSTRUCTED_R6_BASELINE"
    else:
        root_policy = {"initial_mount": "ro", "unchanged": True}
        (base / "image.ub").write_bytes(original["image.ub"])
        (base / "system.dtb").write_bytes(dtb)
        (base / "boot.scr").write_bytes(original["boot.scr"])
        baseline_kind = "SUPPLIED_R6_BASELINE"
    if kit.read_boot_script((base / "boot.scr").read_bytes()) != wanted_script:
        raise ValueError("r6 baseline script readback mismatch")
    staged = kit.stage_linux_dtb(base / "system.dtb", output / "system.dtb", host / "bin/fdtput", rf_profile="ad9361")
    contract = kit.board_dtb_contract(output / "system.dtb", hwh, rf_profile="ad9361")
    (output / "zImage").write_bytes(kernel)
    fit = make_fit(output, host, epoch)
    transition = update.require_transition((base / "image.ub").read_bytes(), (output / "image.ub").read_bytes())
    # The target reuses the same existing FDT reader and client-idle guards.
    for source, name in ((HERE / "target/rf_boot_update.py", "update-boot.py"),
                         (HERE / "target/rx_only.py", "rx_only.py"),
                         (HERE.parent / "tools/pynq-lab/audit.py", "fdt_audit.py"),
                         (HERE / "target/rx_only.py", "install-rx-only.py"),
                         (HERE / "target/RF_COMPAT.md", "README.md")):
        shutil.copyfile(source, output / name)
    files = {}
    for name in ("image.ub", "baseline/image.ub", "baseline/BOOT.BIN", "baseline/boot.scr"):
        data = (output / name).read_bytes()
        files[name] = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    kit.save_json(output / "manifest.json", dict(schema=1, purpose="boot payload transfer integrity", files=files))
    result = dict(evidence="VERIFIED_RF_BOOT_BUNDLE", rf_profile="ad9361", baseline_kind=baseline_kind,
                  baseline_directory=str(baseline_dir), source_hwh=str(hwh), host_directory=str(host),
                  r6_prior_acceptance="work/r6-fsck-20261211/acceptance.json",
                  root_policy=root_policy, staging=staged, transition=transition, board_contract=contract, fit=fit,
                  changed_boot_file="image.ub", unchanged_boot_files=["BOOT.BIN", "boot.scr"],
                  actual_board_backup="CREATED_BY_TARGET_INSTALLER_BEFORE_REPLACEMENT",
                  software_rx_range_hz=[70000000, 6000000000],
                  physical_chip_identity="UNCHANGED_NOT_INFERRED_FROM_BINDING", rf_performance="PENDING",
                  board_install="NOT_PERFORMED", reboot="NOT_PERFORMED")
    kit.save_json(output / "result.json", result)
    names = [*files, "update-boot.py", "rx_only.py", "fdt_audit.py", "install-rx-only.py", "README.md", "manifest.json", "result.json"]
    archive = output / "libresdr-ad9361-compat-boot.tar.gz"
    with tarfile.open(archive, "x:gz", compresslevel=3) as tar:
        for name in names:
            tar.add(output / name, arcname="libresdr-ad9361-compat/" + name, recursive=False)
    with tarfile.open(archive, "r:gz") as tar:
        for name in names:
            if tar.extractfile("libresdr-ad9361-compat/" + name).read() != (output / name).read_bytes():
                raise ValueError("boot bundle readback differs: " + name)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, required=True)
    parser.add_argument("--host-dir", type=Path, required=True)
    parser.add_argument("--hwh", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rf-profile", choices=("ad9361",), required=True)
    parser.add_argument("--reconstruct-r6", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build(args.baseline_dir, args.host_dir, args.hwh, args.output,
                           reconstruct_r6=args.reconstruct_r6, rf_profile=args.rf_profile), indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        print("STOP: " + str(exc), file=sys.stderr)
        raise SystemExit(1)
