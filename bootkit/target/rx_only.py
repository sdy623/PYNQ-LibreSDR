#!/usr/bin/env python3
"""LibreSDR Rev.5 RX-only DDS startup and small offline configuration repair.

Only initialize writes radio state: four DDS scale attributes, always to zero.
Install/verify/rollback never write IIO attributes or restart an existing service.
"""
import argparse
import ctypes
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile

SCRIPT = "usr/local/share/libresdr/rx_only.py"
DROPIN = "etc/systemd/system/iiod.service.d/20-libresdr-rx-only.conf"
STATE = "var/lib/libresdr/rx-only"
DDS = "cf-ad9361-dds-core-lpc"
PHY = "ad9361-phy"
DROPIN_TEXT = ("# LibreSDR RX-only policy v1; retain the vendor iiod unit.\n"
               "[Service]\n"
               "ExecStartPre=/usr/bin/python3 -B /usr/local/share/libresdr/rx_only.py initialize\n")


def command(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=12,
                            env=dict(os.environ, LC_ALL="C"))
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed ({result.returncode}): "
                           f"{result.stderr.strip()} {result.stdout.strip()}")
    return result.stdout.strip()


def number(value, suffix=""):
    value = value.strip()
    if suffix and value.endswith(suffix):
        value = value[:-len(suffix)]
    if not re.fullmatch(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", value):
        raise ValueError("invalid IIO numeric value: " + repr(value))
    return Decimal(value)


def attribute(runner, device, channel, name, value=None):
    # libiio 0.24 prints just the value for a fully specified channel attribute.
    # Do not use -C or -q, whose output contract differs in that version.
    args = ["/usr/local/bin/iio_attr", "-u", "local:", "-o", "-c", device, channel, name]
    if value is not None:
        if device != DDS or channel not in {f"altvoltage{i}" for i in range(4)} or name != "scale" or value != "0":
            raise ValueError("only DDS scale=0 writes are allowed")
        args.append(value)
    return runner(args)


def snapshot(runner=command):
    return {
        "dds": {f"altvoltage{i}": {key: attribute(runner, DDS, f"altvoltage{i}", key)
                                  for key in ("scale", "raw", "frequency")} for i in range(4)},
        "tx_buffer_data_available": runner(["/usr/local/bin/iio_attr", "-u", "local:", "-B", DDS, "data_available"]),
        "tx_lo_powerdown": attribute(runner, PHY, "altvoltage1", "powerdown"),
        "tx_lo_frequency": attribute(runner, PHY, "altvoltage1", "frequency"),
        "tx_hardwaregain": attribute(runner, PHY, "voltage0", "hardwaregain"),
    }


def require_inhibited(state, zero_scales=False):
    if number(state["tx_lo_powerdown"]) != 1:
        raise ValueError("TX LO is not powered down; no radio change made")
    if number(state["tx_hardwaregain"], " dB") != Decimal("-89.75"):
        raise ValueError("TX attenuation differs from the approved -89.75 dB baseline")
    if number(state["tx_buffer_data_available"]) != 0:
        raise ValueError("TX buffer state is not idle; stop other IIO clients")
    number(state["tx_lo_frequency"])
    for channel, values in state["dds"].items():
        for key in ("raw", "frequency"):
            number(values[key])
        scale = number(values["scale"])
        if zero_scales and scale != 0:
            raise ValueError("DDS scale is not zero: " + channel)


def initialize(runner=command):
    before = snapshot(runner)
    require_inhibited(before)
    for channel, values in before["dds"].items():
        if number(values["scale"]) != 0:
            attribute(runner, DDS, channel, "scale", "0")
            if number(attribute(runner, DDS, channel, "scale")) != 0:
                raise ValueError("DDS zero readback failed: " + channel)
    after = snapshot(runner)
    require_inhibited(after, zero_scales=True)
    for key in ("tx_lo_powerdown", "tx_lo_frequency", "tx_hardwaregain", "tx_buffer_data_available"):
        if after[key] != before[key]:
            raise ValueError("TX baseline changed concurrently: " + key)
    for channel in before["dds"]:
        for key in ("raw", "frequency"):
            if after["dds"][channel][key] != before["dds"][channel][key]:
                raise ValueError("DDS baseline changed concurrently: " + channel + "/" + key)
    return dict(evidence="VERIFIED_LOCAL_DDS_ZERO_READBACK", before=before, after=after,
                rf_measurement="NOT_RUN")


def target_check():
    release = platform.freedesktop_os_release()
    if (release.get("ID"), release.get("VERSION_ID"), release.get("UBUNTU_CODENAME")) != ("pynqlinux", "3.0", "jammy"):
        raise ValueError("requires the PynqLinux 3.0 / Jammy board; no host installation")
    if (platform.machine(), ctypes.sizeof(ctypes.c_void_p) * 8,
            command(["/usr/bin/dpkg", "--print-architecture"])) != ("armv7l", 32, "armhf"):
        raise ValueError("requires the ARMv7 armhf board; no WSL host installation")
    if b"libresdr,rev5" not in Path("/proc/device-tree/compatible").read_bytes().split(b"\0"):
        raise ValueError("running device tree does not identify LibreSDR Rev.5")
    if not Path("/run/systemd/system").is_dir():
        raise ValueError("requires the running board systemd environment")


def require_no_clients(root=Path("/"), runner=command):
    if runner(["/usr/bin/ss", "-Htn", "state", "established", "(", "sport", "=", ":30431", ")"]):
        raise ValueError("Stop SDR++ / LibreYuriDTV and close other IIO clients before installation")
    expected = {DDS, "cf-ad9361-lpc"}
    found = set()
    for device in (Path(root) / "sys/bus/iio/devices").glob("iio:device*"):
        name_file = device / "name"
        if not name_file.is_file():
            continue  # the IIO sysfs trigger on this image is unnamed
        name = name_file.read_text().strip()
        if name in expected:
            if name in found:
                raise ValueError("ambiguous IIO device: " + name)
            found.add(name)
            if number((device / "buffer/enable").read_text()) != 0:
                raise ValueError("Stop the active IIO buffer before installation: " + name)
    if found != expected:
        raise ValueError("cannot verify both local IIO buffers are inactive")


def payloads():
    return {SCRIPT: Path(__file__).read_bytes(), DROPIN: DROPIN_TEXT.encode()}


def checked_path(root, name):
    root, relative = Path(root), Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("invalid managed path")
    current = root
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise ValueError("managed path contains a symlink: " + str(current))
    return current


def write_json(path, value):
    with Path(path).open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def write_new(path, content):
    """Install a complete new file atomically, without replacing any existing path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".rx-only-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o644)
        os.link(temporary, path)
    finally:
        temporary.unlink()


def install_files(root, contents, radio_state):
    if set(contents) != {SCRIPT, DROPIN}:
        raise ValueError("unexpected managed files")
    files = {}
    for name, content in contents.items():
        path = checked_path(root, name)
        if path.exists() and (not path.is_file() or path.read_bytes() != content):
            raise ValueError("existing unmanaged file preserved: " + str(path))
        files[name] = dict(before=path.read_text(encoding="utf-8") if path.exists() else None,
                           installed=content.decode("utf-8"))
    if all(record["before"] is not None for record in files.values()):
        return dict(changes="ALREADY_INSTALLED", radio_writes=False, service_restarted=False)
    state_root = checked_path(root, STATE)
    state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup = Path(tempfile.mkdtemp(prefix=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-"), dir=state_root))
    record = dict(schema=1, files=files, radio_state=radio_state, status="PREPARED",
                  radio_writes=False, service_restarted=False)
    write_json(backup / "state.json", record)
    # Script precedes its hook. Existing identical files need no replacement.
    for name in (SCRIPT, DROPIN):
        if files[name]["before"] is None:
            write_new(checked_path(root, name), contents[name])
    record["status"] = "FILES_INSTALLED"
    write_json(backup / "state.json", record)
    return dict(changes="FILES_INSTALLED", backup=str(backup), radio_writes=False, service_restarted=False)


def rollback_files(root, backup):
    state_root = checked_path(root, STATE).resolve()
    backup = Path(backup)
    if backup.is_symlink() or backup.resolve().parent != state_root:
        raise ValueError("rollback requires a direct RX-only backup directory")
    state = checked_path(backup, "state.json")
    record = json.loads(state.read_text(encoding="utf-8"))
    if record.get("schema") != 1 or set(record.get("files", {})) != {SCRIPT, DROPIN}:
        raise ValueError("unsupported backup record")
    for name, item in record["files"].items():
        path = checked_path(root, name)
        if not path.exists() and item["before"] is None:
            continue  # a transaction may have stopped before creating this file
        if not path.is_file() or path.read_text(encoding="utf-8") != item["installed"]:
            raise ValueError("installed file changed; rollback preserved it: " + str(path))
        if item["before"] is not None and item["before"] != item["installed"]:
            raise ValueError("backup would overwrite a different configuration")
    # No RF values are restored. In particular, never re-enable nonzero DDS.
    for name in (DROPIN, SCRIPT):
        if record["files"][name]["before"] is None:
            checked_path(root, name).unlink(missing_ok=True)
    record["status"] = "ROLLED_BACK_FILES_ONLY"
    write_json(state, record)
    return dict(changes=record["status"], backup=str(backup), radio_writes=False, service_restarted=False)


def bundle(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    (output / "install-rx-only.py").write_bytes(Path(__file__).read_bytes())
    (output / "README.md").write_bytes(Path(__file__).with_name("RX_ONLY.md").read_bytes())
    return dict(directory=str(output), installer=str(output / "install-rx-only.py"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("initialize", "verify", "install", "rollback", "bundle"))
    parser.add_argument("--receiver-stopped", action="store_true", help="confirm all receiving clients are stopped")
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.command == "bundle":
        if not args.output:
            parser.error("bundle requires a new --output directory")
        result = bundle(args.output)
    else:
        if not hasattr(os, "geteuid") or os.geteuid() != 0:
            raise ValueError("run board operations with sudo")
        if args.command == "rollback":
            if not args.backup:
                parser.error("rollback requires --backup")
            result = rollback_files(Path("/"), args.backup)
            command(["/usr/bin/systemctl", "daemon-reload"])
        else:
            target_check()
            if args.command == "initialize":
                require_no_clients()
                result = initialize()
            else:
                if args.command == "install":
                    if not args.receiver_stopped:
                        parser.error("Stop receiver first, then confirm with --receiver-stopped")
                    require_no_clients()
                observed = snapshot()
                require_inhibited(observed, zero_scales=True)
                result = dict(evidence="VERIFIED_LOCAL_DDS_ZERO_READBACK", state=observed, radio_writes=False)
                if args.command == "install":
                    result.update(install_files(Path("/"), payloads(), observed))
                    command(["/usr/bin/systemctl", "daemon-reload"])
                    result["cold_boot"] = "PENDING"
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(json.dumps(dict(status="STOP", error=str(error))))
        raise SystemExit(1)
