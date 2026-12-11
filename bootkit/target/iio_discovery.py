#!/usr/bin/env python3
"""Offline IIO discovery repair for LibreSDR's Ubuntu 22.04 armhf base.

No address assignment, RF capture, FPGA access, package downloads or Jupyter stop.
The packages subcommand is also used inside a new offline PRoot build tree.
"""
import argparse
import base64
import contextlib
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile

HW_MODEL = "LibreSDR Rev.5 (Yuri)"
SERVICE_XML = '''<?xml version="1.0" standalone="no"?>
<!DOCTYPE service-group SYSTEM "avahi-service.dtd">
<service-group>
  <name replace-wildcards="yes">LibreSDR IIO on %h</name>
  <service>
    <type>_iio._tcp</type>
    <port>30431</port>
  </service>
</service-group>
'''
CONFIG_PATHS = ("/etc/libiio.ini", "/etc/avahi/services/libresdr-iio.service")
AVAHI_CONFFILES = ("/etc/avahi/avahi-daemon.conf", "/etc/avahi/hosts",
    "/etc/dbus-1/system.d/avahi-dbus.conf", "/etc/default/avahi-daemon", "/etc/init.d/avahi-daemon")
UNITS = ("iiod.service", "avahi-daemon.service", "avahi-daemon.socket")
STATE_ROOT = Path("/var/lib/libresdr/iio-discovery")
LOG = None


def command(args, check=True):
    args = list(map(str, args))
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, env=dict(os.environ, LC_ALL="C", DEBIAN_FRONTEND="noninteractive"))
    if LOG is not None:
        with LOG.open("a", encoding="utf-8") as log:
            log.write("$ " + " ".join(args) + "\n" + result.stdout + "\nexit=" + str(result.returncode) + "\n")
    if check and result.returncode:
        raise ValueError("command failed: " + " ".join(args) + "\n" + result.stdout.strip())
    return result.stdout.strip()


def parse_control(text):
    result = {}
    for line in text.splitlines():
        if line and not line[0].isspace() and ": " in line:
            key, value = line.split(": ", 1)
            result[key] = value
    return result


def installed_packages():
    return {x["Package"]: x for x in
            (parse_control(p) for p in Path("/var/lib/dpkg/status").read_text().split("\n\n"))
            if "Package" in x}


def package_plan(pins, installed):
    missing = []
    for pin in pins:
        old = installed.get(pin["name"])
        if old is None or old.get("Status", "").endswith(" not-installed"):
            missing.append(pin)
        elif old.get("Status") != "install ok installed":
            raise ValueError("partial/removed package state must be resolved first: " + pin["name"])
        elif (old.get("Version"), old.get("Architecture")) != (pin["version"], pin["architecture"]):
            raise ValueError("different version/architecture; no upgrades or downgrades: " + pin["name"])
    return missing


def check_dependencies(pins, installed):
    versions = {n: p["Version"] for n, p in installed.items() if p.get("Status") == "install ok installed"}
    versions.update({p["name"]: p["version"] for p in pins})
    for pin in pins:
        for key in ("depends", "pre_depends"):
            for clause in pin.get(key, "").split(","):
                if not clause.strip():
                    continue
                satisfied = False
                for alternative in clause.split("|"):
                    match = re.fullmatch(r"([a-z0-9+.-]+)(?::any|:native)?(?: \((<<|<=|=|>=|>>) ([^)]+)\))?", alternative.strip())
                    if not match:
                        raise ValueError("unsupported dependency expression: " + clause)
                    name, op, wanted = match.groups()
                    if name in versions and (not op or subprocess.run(
                            ["dpkg", "--compare-versions", versions[name], op, wanted],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0):
                        satisfied = True
                        break
                if not satisfied:
                    raise ValueError("offline dependency not satisfied for " + pin["name"] + ": " + clause)


def context_config(text):
    lines = text.splitlines(keepends=True)
    sections = [i for i, line in enumerate(lines) if re.fullmatch(r"\s*\[Context Attributes\]\s*", line.rstrip("\r\n"))]
    if len(sections) > 1:
        raise ValueError("duplicate [Context Attributes] sections; preserve and resolve manually")
    value = "hw_model=" + HW_MODEL + "\n"
    if not sections:
        return text + ("\n" if text and not text.endswith("\n") else "") + "[Context Attributes]\n" + value + "hw_serial=\n"
    start = sections[0] + 1
    end = next((i for i in range(start, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    matches = [i for i in range(start, end) if re.match(r"\s*hw_model\s*=", lines[i])]
    if len(matches) > 1:
        raise ValueError("duplicate hw_model attributes; preserve and resolve manually")
    if matches:
        lines[matches[0]] = value
    else:
        if start and not lines[start - 1].endswith("\n"):
            lines[start - 1] += "\n"
        lines.insert(start, value)
        end += 1
    serials = [i for i in range(start, end) if re.match(r"\s*hw_serial\s*=", lines[i])]
    if len(serials) > 1:
        raise ValueError("duplicate hw_serial attributes; preserve and resolve manually")
    if serials:
        # Keep an existing serial verbatim. libini needs a terminating newline,
        # including when the existing value is empty.
        if not lines[serials[0]].endswith("\n"):
            lines[serials[0]] += "\n"
    else:
        if not lines[end - 1].endswith("\n"):
            lines[end - 1] += "\n"
        # libiio 0.24 formats a discoverable "(model), serial=" description only
        # when both keys exist. Empty means unknown; never invent an identity.
        lines.insert(end, "hw_serial=\n")
    return "".join(lines)


def file_record(path):
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return {"kind": "absent"}
    info = path.lstat()
    record = dict(mode=stat.S_IMODE(info.st_mode), uid=info.st_uid, gid=info.st_gid,
                  atime_ns=info.st_atime_ns, mtime_ns=info.st_mtime_ns)
    if path.is_symlink():
        record.update(kind="symlink", target=os.readlink(path))
    elif path.is_file():
        record.update(kind="file", data=base64.b64encode(path.read_bytes()).decode("ascii"))
    else:
        raise ValueError("expected regular file or symlink: " + str(path))
    return record


def same_file_record(left, right):
    # Access times change on inspection. Compare content/identity for rollback conflicts.
    fields = ("kind", "mode", "uid", "gid", "target", "data")
    return all(left.get(k) == right.get(k) for k in fields)


def write_file(path, data, mode=0o644):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".libresdr-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def restore_file(path, record, expected=None):
    path = Path(path)
    if expected is not None and not same_file_record(file_record(path), expected):
        raise ValueError("file changed after installation; not overwritten: " + str(path))
    if record["kind"] == "file":
        write_file(path, base64.b64decode(record["data"]), record["mode"])
    else:
        if path.exists() or path.is_symlink():
            path.unlink()
        if record["kind"] == "symlink":
            path.symlink_to(record["target"])
    if record["kind"] != "absent" and os.name != "nt":
        os.chown(path, record["uid"], record["gid"], follow_symlinks=False)
        os.utime(path, ns=(record["atime_ns"], record["mtime_ns"]), follow_symlinks=False)


@contextlib.contextmanager
def block_service_start(path=Path("/usr/sbin/policy-rc.d")):
    """Restore the original inode (including a symlink) even when dpkg fails."""
    path = Path(path)
    saved = path.with_name(path.name + ".libresdr-preserved")
    marker = path.with_name(path.name + ".libresdr-guard.json")
    if marker.exists() or saved.exists() or saved.is_symlink():
        raise ValueError("interrupted policy guard exists; restore it before retrying: " + str(saved))
    existed = path.exists() or path.is_symlink()
    with marker.open("x", encoding="utf-8") as stream:
        json.dump({"original_existed": existed, "saved": str(saved)}, stream)
    if existed:
        path.rename(saved)
    try:
        write_file(path, b"#!/bin/sh\n# LibreSDR offline package transaction\nexit 101\n", 0o755)
        yield
    finally:
        if path.exists() or path.is_symlink():
            path.unlink()
        if existed:
            saved.rename(path)
        marker.unlink()


def input_packages(manifest, inputs):
    data = json.loads(Path(manifest).read_text())
    if data.get("schema") != 1 or data.get("target") != "libresdr-iio-discovery":
        raise ValueError("unrecognized offline bundle")
    pins = data["packages"]
    for pin in pins:
        if Path(pin["filename"]).name != pin["filename"]:
            raise ValueError("unsafe package filename")
        archive = Path(inputs) / pin["filename"]
        blob = archive.read_bytes()
        if len(blob) != pin["bytes"] or hashlib.sha256(blob).hexdigest() != pin["sha256"]:
            raise ValueError("package integrity check failed: " + pin["filename"])
        fields = parse_control(command(["dpkg-deb", "-f", archive, "Package", "Version", "Architecture", "Depends", "Pre-Depends"]))
        for key, field in (("name", "Package"), ("version", "Version"), ("architecture", "Architecture"),
                           ("depends", "Depends"), ("pre_depends", "Pre-Depends")):
            if fields.get(field, "") != pin.get(key, ""):
                raise ValueError("package metadata differs from lock: " + pin["filename"] + " / " + field)
    return pins


def parse_release(text):
    result = {}
    for line in text.splitlines():
        if not re.match(r"^[A-Z_][A-Z0-9_]*=", line):
            continue
        key, value = line.split("=", 1)
        words = shlex.split(value, comments=True)
        if len(words) > 1 or key in result:
            raise ValueError("invalid or duplicate os-release field: " + key)
        result[key] = words[0] if words else ""
    return result


def validate_target_identity(release, architecture, machine, pointer_bits, packages):
    # PYNQ's VERSION_ID is its product version, not the underlying Ubuntu version.
    # Its shipped lsb-release still says v2.7; use os-release plus the actual ABI.
    observed = dict(id=release.get("ID"), version_id=release.get("VERSION_ID"),
        id_like=release.get("ID_LIKE"), ubuntu_codename=release.get("UBUNTU_CODENAME"),
        dpkg_architecture=architecture, machine=machine, pointer_bits=pointer_bits,
        **{name: packages.get(name, {}) for name in ("base-files", "libc6")})
    plain_jammy = (observed["id"], observed["version_id"]) == ("ubuntu", "22.04")
    pynq_jammy = ((observed["id"], observed["version_id"]) == ("pynqlinux", "3.0") and
                 "ubuntu" in (observed["id_like"] or "").split() and observed["ubuntu_codename"] == "jammy")
    reason = None
    if not (plain_jammy or pynq_jammy):
        reason = "requires Ubuntu 22.04 or PynqLinux 3.0 based on Jammy"
    elif (architecture, machine, pointer_bits) != ("armhf", "armv7l", 32):
        reason = "requires the ARMv7 32-bit armhf runtime; no x86/WSL host installation"
    else:
        for name, pattern in (("base-files", r"12ubuntu4(?:\.[0-9]+)?"),
                              ("libc6", r"2\.35-0ubuntu3(?:\.[0-9]+)?")):
            package = packages.get(name, {})
            if (package.get("Status"), package.get("Architecture")) != ("install ok installed", "armhf") or not re.fullmatch(pattern, package.get("Version", "")):
                reason = "installed " + name + " does not match the supported Jammy armhf base"
                break
    if reason:
        raise ValueError(reason + "; observed=" + json.dumps(observed, sort_keys=True))
    return observed


def target_check():
    identity = validate_target_identity(parse_release(Path("/etc/os-release").read_text()),
        command(["dpkg", "--print-architecture"]), platform.machine(), ctypes.sizeof(ctypes.c_void_p) * 8,
        installed_packages())
    audit = command(["dpkg", "--audit"])
    if audit:
        raise ValueError("existing dpkg transaction is incomplete; preserved:\n" + audit)
    return identity


def reject_existing_package_files(missing, inputs):
    # Installing a missing package must not overwrite unmanaged user files.
    for pin in missing:
        process = subprocess.Popen(["dpkg-deb", "--fsys-tarfile", str(Path(inputs) / pin["filename"])], stdout=subprocess.PIPE)
        conflicts = []
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            for member in archive:
                if member.isdir():
                    continue
                relative = member.name.removeprefix("./")
                if relative.startswith("/") or ".." in Path(relative).parts:
                    raise ValueError("unsafe path in official package")
                path = Path("/") / relative
                if path.exists() or path.is_symlink():
                    conflicts.append(str(path))
        process.stdout.close()
        if process.wait():
            raise ValueError("cannot list package: " + pin["filename"])
        if conflicts:
            raise ValueError("missing package would overwrite existing files: " + ", ".join(conflicts))


def package_preflight(manifest, inputs):
    target_check()
    pins = input_packages(manifest, inputs)
    installed = installed_packages()
    missing = package_plan(pins, installed)
    check_dependencies(pins, installed)
    reject_existing_package_files(missing, inputs)
    if missing:
        command(["dpkg", "--log=/dev/null", "--no-act", "--install"] + [Path(inputs) / p["filename"] for p in missing])
    return pins, installed, missing


def install_packages(missing, inputs):
    if missing:
        with block_service_start():
            command(["dpkg", "--install"] + [Path(inputs) / p["filename"] for p in missing])


def service_states():
    return {unit: {"enabled": command(["systemctl", "is-enabled", unit], check=False),
                   "active": command(["systemctl", "is-active", unit], check=False)} for unit in UNITS}


def require_no_clients():
    clients = command(["ss", "-Htn", "state", "established", "(", "sport", "=", ":30431", ")"])
    if clients:
        raise ValueError("an IIO client is connected; stop/close its receiver and retry (no client was terminated):\n" + clients)


def root_health(mounts, cmdline, kernel_errors):
    root = next((line.split() for line in mounts.splitlines() if len(line.split()) >= 4 and line.split()[1] == "/"), None)
    if not root or root[2] != "ext4" or "rw" not in root[3].split(","):
        raise ValueError("root filesystem is not writable ext4; no installation or online repair attempted")
    failures = [line for line in kernel_errors.splitlines()
                if re.search(r"EXT4-fs (?:error|warning)|I/O error|Buffer I/O|mmc.*(?:error|timeout)", line, re.I)]
    if failures:
        raise ValueError("current boot has filesystem/storage errors; stop and preserve logs, do not run online fsck:\n" + "\n".join(failures))
    return dict(root_device=root[0], root_mode="rw", cmdline=cmdline.strip(), current_boot_storage_errors=[])


def context_info(uri):
    lib = ctypes.CDLL("libiio.so.0")
    lib.iio_create_context_from_uri.argtypes = [ctypes.c_char_p]
    lib.iio_create_context_from_uri.restype = ctypes.c_void_p
    lib.iio_context_get_attr_value.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.iio_context_get_attr_value.restype = ctypes.c_char_p
    lib.iio_context_find_device.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.iio_context_find_device.restype = ctypes.c_void_p
    lib.iio_context_destroy.argtypes = [ctypes.c_void_p]
    ctx = lib.iio_create_context_from_uri(uri.encode())
    if not ctx:
        raise ValueError("cannot open IIO context: " + uri)
    try:
        model = lib.iio_context_get_attr_value(ctx, b"hw_model")
        serial = lib.iio_context_get_attr_value(ctx, b"hw_serial")
        return dict(uri=uri, hw_model=model.decode() if model is not None else None,
                    hw_serial=serial.decode() if serial is not None else None,
                    ad9361_phy=bool(lib.iio_context_find_device(ctx, b"ad9361-phy")))
    finally:
        lib.iio_context_destroy(ctx)


def board_preflight(manifest, inputs):
    health = root_health(Path("/proc/mounts").read_text(), Path("/proc/cmdline").read_text(),
                         command(["dmesg", "--level=err,crit,alert,emerg,warn"]))
    pins, installed, missing = package_preflight(manifest, inputs)
    if not Path("/run/systemd/system").is_dir() or not Path("/usr/local/sbin/iiod").is_file():
        raise ValueError("requires the running LibreSDR IIO system (use packages only in a build tree)")
    states = service_states()
    if states["iiod.service"]["active"] != "active":
        raise ValueError("iiod is not active; diagnose it before the discovery repair")
    for unit in UNITS[1:]:
        value = states[unit]["enabled"]
        if value not in ("enabled", "disabled", "not-found", "") and "No such file" not in value and "does not exist" not in value:
            raise ValueError("unsupported existing service state; preserved: " + unit + " " + value)
    if not context_info("local:")["ad9361_phy"]:
        raise ValueError("local ad9361-phy is missing; discovery is not the underlying fault")
    # Preserve unrelated INI sections, and refuse ambiguous custom configuration.
    ini = Path(CONFIG_PATHS[0])
    for name in CONFIG_PATHS:
        if Path(name).is_symlink():
            raise ValueError("custom configuration symlink preserved; review first: " + name)
        if any(p.is_symlink() for p in Path(name).parents):
            raise ValueError("custom configuration directory symlink preserved; review first: " + name)
    context_config(ini.read_text() if ini.exists() else "")
    if any(p["name"] == "avahi-daemon" for p in missing):
        import pwd
        try:
            pwd.getpwnam("avahi")
        except KeyError:
            pass
        else:
            raise ValueError("pre-existing avahi account without the package; preserve and review first")
        for name in ("/etc/network/if-up.d/avahi-daemon", "/etc/network/if-post-down.d/avahi-daemon", "/etc/resolvconf/update-libc.d/avahi-daemon"):
            if Path(name).exists() or Path(name).is_symlink():
                raise ValueError("old Avahi network hook preserved; review first: " + name)
    require_no_clients()
    return pins, installed, missing, states, health


def save_state(directory, state):
    write_file(Path(directory) / "state.json", (json.dumps(state, indent=2) + "\n").encode(), 0o600)


def reload_dbus_config():
    # Reload policy only. Never restart D-Bus or Jupyter.
    command(["dbus-send", "--system", "--type=method_call", "--print-reply",
             "--dest=org.freedesktop.DBus", "/", "org.freedesktop.DBus.ReloadConfig"])


def verify():
    states = service_states()
    for unit in UNITS[:2]:
        if states[unit]["active"] != "active":
            raise ValueError(unit + " is not active")
    if Path(CONFIG_PATHS[1]).read_text() != SERVICE_XML:
        raise ValueError("static _iio._tcp service differs")
    contexts = [context_info(uri) for uri in ("local:", "ip:127.0.0.1")]
    for ctx in contexts:
        if ctx["hw_model"] != HW_MODEL or ctx["hw_serial"] is None or not ctx["ad9361_phy"]:
            raise ValueError("IIO attributes/device check failed: " + json.dumps(ctx))
    return dict(evidence="VERIFIED_LOCAL_SERVICES_AND_IIO_CONTEXTS", services=states, contexts=contexts,
                mdns_port=5353, iio_port=30431, remote_discovery="PENDING_PC_SCAN", rf_capture="NOT_RUN",
                avahi_journal=command(["journalctl", "-u", "avahi-daemon.service", "-n", "20", "--no-pager"], check=False))


def install(manifest, inputs):
    global LOG
    pins, installed, missing, states, health = board_preflight(manifest, inputs)
    ini = Path(CONFIG_PATHS[0])
    contents = {CONFIG_PATHS[0]: context_config(ini.read_text() if ini.exists() else "").encode(),
                CONFIG_PATHS[1]: SERVICE_XML.encode()}
    changed = [name for name, data in contents.items() if not Path(name).exists() or Path(name).read_bytes() != data]
    iiod_needs_restart = CONFIG_PATHS[0] in changed
    if not iiod_needs_restart:
        loopback = context_info("ip:127.0.0.1")
        iiod_needs_restart = loopback["hw_model"] != HW_MODEL or loopback["hw_serial"] is None
    avahi_needs_restart = bool(missing) or CONFIG_PATHS[1] in changed or states["avahi-daemon.service"]["active"] != "active"
    if not changed and not missing and not iiod_needs_restart and not avahi_needs_restart and all(
            states[unit]["enabled"] == "enabled" for unit in UNITS[1:]):
        return dict(changes="ALREADY_CONFIGURED_NO_RESTART", **verify())
    import grp
    try:
        grp.getgrnam("netdev")
        netdev_existed = True
    except KeyError:
        netdev_existed = False
    directory = STATE_ROOT / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + str(os.getpid()))
    directory.mkdir(parents=True, mode=0o700, exist_ok=False)
    directory.chmod(0o700)
    LOG = directory / "commands.log"
    state = dict(schema=1, target="libresdr-iio-discovery", phase="preflight-complete", packages=pins,
        added_packages=[p["name"] for p in missing], services_before=states,
        files_before={name: file_record(name) for name in CONFIG_PATHS}, files_after={},
        netdev_existed=netdev_existed, root_health=health, rollback="NOT_REQUESTED")
    save_state(directory, state)
    print("Backup / rollback state: " + str(directory), flush=True)
    try:
        state["phase"] = "installing-packages"
        save_state(directory, state)
        install_packages(missing, inputs)
        state["package_conffiles"] = {name: file_record(name) for name in AVAHI_CONFFILES}
        state["phase"] = "packages-installed"
        save_state(directory, state)
        for name in changed:
            data = contents[name]
            before = state["files_before"][name]
            mode, uid, gid = (before.get("mode", 0o644), before.get("uid", 0), before.get("gid", 0))
            # Persist the intended file before writing, so interruption remains recoverable.
            state["files_after"][name] = dict(kind="file", mode=mode, uid=uid, gid=gid,
                                              data=base64.b64encode(data).decode("ascii"))
            save_state(directory, state)
            write_file(name, data, mode)
            os.chown(name, uid, gid)
        state["phase"] = "configured"
        save_state(directory, state)
        # A client may have connected during package installation; do not kill it.
        require_no_clients()
        if missing:
            reload_dbus_config()
        command(["systemctl", "daemon-reload"])
        command(["systemctl", "enable", "avahi-daemon.service", "avahi-daemon.socket"])
        if iiod_needs_restart:
            command(["systemctl", "restart", "iiod.service"])
        if avahi_needs_restart:
            command(["systemctl", "restart", "avahi-daemon.service"])
        result = verify()
        state.update(phase="verified", result=result)
        save_state(directory, state)
        return dict(backup=str(directory), **result)
    except BaseException as exc:
        state["error"] = str(exc)
        save_state(directory, state)
        print("Repair incomplete. Preserved state: " + str(directory) + "; use rollback --backup with this path.", file=sys.stderr)
        raise


def rollback(directory):
    global LOG
    directory = Path(directory).resolve()
    if directory.parent != STATE_ROOT.resolve() or directory.is_symlink():
        raise ValueError("rollback requires the exact /var/lib/libresdr/iio-discovery/<run> backup directory")
    state = json.loads((directory / "state.json").read_text())
    if state.get("target") != "libresdr-iio-discovery" or state.get("schema") != 1:
        raise ValueError("unrecognized rollback state")
    if state.get("rollback") == "COMPLETE":
        return {"rollback": "ALREADY_COMPLETE", "backup": str(directory)}
    LOG = directory / "rollback.log"
    installed = installed_packages()
    added = [name for name in state["added_packages"] if name in installed and not installed[name].get("Status", "").endswith(" not-installed")]
    versions = {p["name"]: p["version"] for p in state["packages"]}
    for name in added:
        if installed[name].get("Version") != versions[name]:
            raise ValueError("package changed after installation; not removed: " + name)
    # Check every conflict before changing services or deleting any package.
    for name, expected in state["files_after"].items():
        actual = file_record(name)
        if not same_file_record(actual, expected) and not same_file_record(actual, state["files_before"][name]):
            raise ValueError("file changed after installation; not overwritten: " + name)
    if "avahi-daemon" in added:
        for name, expected in state.get("package_conffiles", {}).items():
            if not same_file_record(file_record(name), expected):
                raise ValueError("package configuration changed after installation; not purged: " + name)
    if added:
        command(["dpkg", "--log=/dev/null", "--no-act", "--purge"] + added)
    require_no_clients()
    if "avahi-daemon" in added:
        command(["systemctl", "stop", "avahi-daemon.socket", "avahi-daemon.service"])
    for name in state["files_after"]:
        before = state["files_before"][name]
        restore_file(name, before)
    if added:
        with block_service_start():
            command(["dpkg", "--purge"] + added)
    reload_dbus_config()
    command(["systemctl", "daemon-reload"])
    for unit in UNITS:
        before = state["services_before"][unit]
        if unit.startswith("avahi") and "avahi-daemon" in state["added_packages"]:
            continue
        if before["enabled"] in ("enabled", "disabled") and unit != "iiod.service":
            command(["systemctl", "enable" if before["enabled"] == "enabled" else "disable", unit])
        if unit == "iiod.service" and CONFIG_PATHS[0] not in state["files_after"]:
            continue
        command(["systemctl", "restart" if before["active"] == "active" else "stop", unit])
    if not state["netdev_existed"]:
        import grp
        import pwd
        try:
            group = grp.getgrnam("netdev")
        except KeyError:
            pass
        else:
            if group.gr_mem or any(p.pw_gid == group.gr_gid for p in pwd.getpwall()):
                raise ValueError("new netdev group now has users; retained, finish this rollback manually")
            command(["delgroup", "--system", "netdev"])
    for name in state["files_after"]:
        before = state["files_before"][name]
        if not same_file_record(file_record(name), before):
            raise ValueError("rollback file readback failed: " + name)
    after_packages = installed_packages()
    for name in added:
        if name in after_packages and not after_packages[name].get("Status", "").endswith(" not-installed"):
            raise ValueError("rollback package purge did not complete: " + name)
    state["rollback"] = "COMPLETE"
    save_state(directory, state)
    return dict(rollback="COMPLETE", backup=str(directory), removed_packages=added, services=service_states())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "install", "verify", "rollback", "packages"))
    parser.add_argument("--manifest", type=Path, default=Path(__file__).resolve().parent / "manifest.json")
    parser.add_argument("--inputs", type=Path, default=Path(__file__).resolve().parent / "inputs")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    if os.name != "posix" or os.geteuid() != 0:
        parser.error("run inside the authorized ARM system as root (sudo python3 install.py ...)")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated; inspect the printed backup directory"))
    try:
        if args.command == "check":
            _, _, missing, states, health = board_preflight(args.manifest, args.inputs)
            result = dict(preflight="PASS", packages_to_add=[p["name"] for p in missing], services=states,
                          root_health=health, changes="none", needs_internet=False, changes_ip=False, changes_fpga=False)
        elif args.command == "packages":
            _, _, missing = package_preflight(args.manifest, args.inputs)
            install_packages(missing, args.inputs)
            result = dict(packages_installed=[p["name"] for p in missing], services_started=False)
        elif args.command == "install":
            result = install(args.manifest, args.inputs)
        elif args.command == "verify":
            result = verify()
        else:
            if args.backup is None:
                parser.error("rollback requires --backup from the installation output")
            result = rollback(args.backup)
        print(json.dumps(result, indent=2))
    except (ValueError, OSError) as exc:
        print("STOP: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
