#!/usr/bin/env python3
"""Install one checked RF-compatibility FIT; never tune RF or reboot the board."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import zlib

import fdt_audit
import rx_only

PHY = "/axi/spi@e0006000/ad9361-phy@0"
BOOT = Path("/boot")
STATE = Path("/var/lib/libresdr/rf-boot")


def fit_parts(data):
    nodes = fdt_audit.read_fdt(data)
    if nodes["/configurations"]["default"] != b"conf-libresdr\0":
        raise ValueError("unknown FIT default configuration")
    conf = nodes["/configurations/conf-libresdr"]
    if conf.get("kernel") != b"kernel-1\0" or conf.get("fdt") != b"fdt-1\0":
        raise ValueError("unknown FIT payload selection")
    for name in ("kernel-1", "fdt-1"):
        image = nodes["/images/" + name]
        check = nodes["/images/" + name + "/hash-1"]
        if image.get("compression") != b"none\0" or check.get("algo") != b"sha256\0":
            raise ValueError("unsupported FIT payload or integrity algorithm")
        if hashlib.sha256(image["data"]).digest() != check["value"]:
            raise ValueError("FIT integrity failure: " + name)
    return nodes, nodes["/images/kernel-1"]["data"], nodes["/images/fdt-1"]["data"]


def comparable_fit(data):
    nodes, kernel, dtb = fit_parts(data)
    result = {path: dict(props) for path, props in nodes.items()}
    result["/"].pop("timestamp", None)
    result["/images/fdt-1"]["data"] = b"checked separately"
    result["/images/fdt-1/hash-1"].pop("value")
    return result, kernel, fdt_audit.read_fdt(dtb)


def require_same_fit(actual, expected):
    if comparable_fit(actual) != comparable_fit(expected):
        raise ValueError("unknown installed kernel/DT/FIT baseline; preserved")


def read_script(data):
    if len(data) < 72 or struct.unpack_from(">I", data)[0] != 0x27051956:
        raise ValueError("invalid boot.scr")
    header = bytearray(data[:64])
    crc, size, body_crc = (struct.unpack_from(">I", data, n)[0] for n in (4, 12, 24))
    header[4:8] = b"\0" * 4
    body = data[64:]
    if zlib.crc32(header) != crc or len(body) != size or zlib.crc32(body) != body_crc:
        raise ValueError("boot.scr CRC/size mismatch")
    length, terminator = struct.unpack_from(">II", body)
    if data[30:32] != b"\x06\x00" or terminator or length + 8 != len(body):
        raise ValueError("unsupported boot script format")
    return body[8:].decode()


def require_transition(before, after):
    old, _, old_dt = comparable_fit(before)
    new, _, new_dt = comparable_fit(after)
    expected = {path: dict(props) for path, props in old_dt.items()}
    if expected[PHY].get("compatible") != b"adi,ad9363a\0":
        raise ValueError("expected AD9363A baseline binding")
    expected[PHY]["compatible"] = b"adi,ad9361\0"
    if old != new or new_dt != expected:
        raise ValueError("update changed more than the RF driver binding")
    args = fdt_audit.string(new_dt["/chosen"]["bootargs"]).split()
    if args.count("ro") != 1 or "rw" in args or "root=/dev/mmcblk0p2" not in args:
        raise ValueError("root must retain the r6 readonly boot policy")
    return dict(kernel_unchanged=True, only_rf_binding_changed=True,
                binding_before="adi,ad9363a", binding_after="adi,ad9361")


def atomic_write(path, data):
    descriptor, temporary = tempfile.mkstemp(prefix=".libresdr-rf-", dir=path.parent)
    temporary = Path(temporary)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if temporary.read_bytes() != data:
            raise OSError("staged file readback differs")
        os.replace(temporary, path)
        if hasattr(os, "sync"):
            os.sync()
        if path.read_bytes() != data:
            raise OSError("installed file readback differs")
    finally:
        temporary.unlink(missing_ok=True)


def replace_fit(boot, state_root, new, original):
    target = Path(boot) / "image.ub"
    if target.is_symlink() or target.read_bytes() != original:
        raise ValueError("installed image.ub changed since validation")
    state_root = Path(state_root)
    state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup = Path(tempfile.mkdtemp(prefix=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-"), dir=state_root))
    atomic_write(backup / "image.ub", original)
    result = dict(status="BACKUP_VERIFIED", backup=str(backup), rebooted=False, rf_writes=False)
    rx_only.write_json(backup / "state.json", result)
    try:
        atomic_write(target, new)
    except BaseException:
        atomic_write(target, original)
        result["status"] = "FAILED_ORIGINAL_RESTORED"
        rx_only.write_json(backup / "state.json", result)
        raise
    result["status"] = "INSTALLED_REBOOT_PENDING"
    rx_only.write_json(backup / "state.json", result)
    return result


def checked_payload(bundle):
    names = {"image.ub", "baseline/image.ub", "baseline/BOOT.BIN", "baseline/boot.scr"}
    manifest = json.loads((bundle / "manifest.json").read_text())
    if set(manifest["files"]) != names:
        raise ValueError("unexpected boot payload inventory")
    payload = {}
    for name in names:
        data = (bundle / name).read_bytes()
        expected = manifest["files"][name]
        if len(data) != expected["bytes"] or hashlib.sha256(data).hexdigest() != expected["sha256"]:
            raise ValueError("transfer integrity failure: " + name)
        payload[name] = data
    require_transition(payload["baseline/image.ub"], payload["image.ub"])
    return payload


def apply(bundle, action, receiver_stopped=False, backup=None):
    rx_only.target_check()
    payload = checked_payload(bundle)
    mount = json.loads(rx_only.command(["/usr/bin/findmnt", "--json", "--target", "/boot", "-o", "TARGET,SOURCE,FSTYPE,OPTIONS"]))["filesystems"]
    if len(mount) != 1 or any(mount[0].get(k) != v for k, v in (("target", "/boot"), ("source", "/dev/mmcblk0p1"), ("fstype", "vfat"))):
        raise ValueError("/boot is not the expected SD FAT partition")
    boot = BOOT
    for name in ("BOOT.BIN", "boot.scr", "image.ub"):
        if (boot / name).is_symlink() or not (boot / name).is_file():
            raise ValueError("invalid boot file: " + name)
    if (boot / "BOOT.BIN").read_bytes() != payload["baseline/BOOT.BIN"]:
        raise ValueError("BOOT.BIN differs from the approved r5/r6 baseline")
    if read_script((boot / "boot.scr").read_bytes()) != read_script(payload["baseline/boot.scr"]):
        raise ValueError("boot.scr differs from the r6 root-ro baseline")
    original = (boot / "image.ub").read_bytes()
    if action == "verify":
        require_same_fit(original, payload["image.ub"])
        return dict(status="VERIFIED_INSTALLED_FIT", rebooted=False, running_binding=Path("/proc/device-tree" + PHY + "/compatible").read_bytes().decode().rstrip("\0"))
    if not receiver_stopped:
        raise ValueError("Stop receiving first and pass --receiver-stopped")
    rx_only.require_no_clients()
    if action == "install":
        try:
            require_same_fit(original, payload["image.ub"])
            return dict(status="ALREADY_INSTALLED", rebooted=False)
        except ValueError:
            require_same_fit(original, payload["baseline/image.ub"])
        desired = payload["image.ub"]
    else:
        if backup is None or backup.is_symlink() or backup.resolve().parent != STATE.resolve():
            raise ValueError("rollback requires an actual board backup directory")
        require_same_fit(original, payload["image.ub"])
        desired = (backup / "image.ub").read_bytes()
        require_same_fit(desired, payload["baseline/image.ub"])
    was_ro = "ro" in mount[0]["options"].split(",")
    try:
        if was_ro:
            rx_only.command(["/usr/bin/mount", "-o", "remount,rw", "/boot"])
        # Check again after permission changes, before the only boot-file replacement.
        rx_only.require_no_clients()
        result = replace_fit(boot, STATE, desired, original)
        if action == "rollback":
            result["status"] = "ROLLED_BACK_REBOOT_PENDING"
        return result
    finally:
        if was_ro:
            rx_only.command(["/usr/bin/mount", "-o", "remount,ro", "/boot"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "verify", "rollback"))
    parser.add_argument("--receiver-stopped", action="store_true")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        raise ValueError("run on the board with sudo")
    print(json.dumps(apply(Path(__file__).resolve().parent, args.action, args.receiver_stopped, args.backup), indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, RuntimeError) as exc:
        print(json.dumps(dict(status="STOP", error=str(exc))))
        raise SystemExit(1)
