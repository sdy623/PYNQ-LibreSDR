#!/usr/bin/env python3
"""Prepare project-local tools on Ubuntu 22.04/24.04 amd64; never apt-install or sudo."""
import argparse
import json
import inspect
import tarfile
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import kit
import vendor_sources


def profile_key(release=None, machine=None):
    release = platform.freedesktop_os_release() if release is None else release
    machine = platform.machine() if machine is None else machine
    profiles = {"22.04": "ubuntu_jammy_amd64", "24.04": "ubuntu_noble_amd64"}
    if machine != "x86_64" or release.get("ID") != "ubuntu" or release.get("VERSION_ID") not in profiles:
        raise ValueError("local bootstrap requires Ubuntu 22.04 or 24.04 amd64; no system changes made")
    return profiles[release["VERSION_ID"]]


def deps_root(release=None):
    """Jammy never inherits a Noble prefix; retain the established 24.04 path."""
    if release is None:
        release = platform.freedesktop_os_release() if platform.system() == "Linux" else {}
    base = kit.WORK / "host-deps"
    if (release.get("ID"), release.get("VERSION_ID")) == ("ubuntu", "22.04"):
        return base / "ubuntu-jammy-amd64"
    return base


def selected_pins(pins, profile):
    return {"proot": pins["proot"], profile: pins[profile]}


def receipt_matches(receipt, pins, profile):
    """Accept matching legacy Noble receipts without re-extracting their tools."""
    recorded = receipt.get("pins", {})
    return (receipt.get("evidence") == "VERIFIED_LOCAL_HOST_TOOLS" and
            receipt.get("host_profile", profile) == profile and
            recorded.get("proot") == pins["proot"] and
            recorded.get(profile) == pins[profile])


def require_python():
    if sys.version_info < (3, 10) or "filter" not in inspect.signature(tarfile.TarFile.extractall).parameters:
        raise ValueError("Python 3.10+ with the security-updated tar extraction filters is required")


def package_identity(pin):
    if isinstance(pin, str):
        return pin, "amd64"
    return pin["version"], pin["architecture"]


def matches_deb(fields, name, version, architecture="amd64"):
    return (fields.get("Package"), fields.get("Version"), fields.get("Architecture")) == (name, version, architecture)


def tool_paths(local=None):
    local = Path(local) if local is not None else deps_root() / "local"
    return [str(p) for p in (local / "bin", local / "usr/bin") if p.is_dir()]


def write_cmake_wrapper(local):
    # Only this CMake invocation sees its privately unpacked shared libraries.
    # No global LD_LIBRARY_PATH, linker cache or package-maintainer script.
    content = '''#!/bin/sh
prefix=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
LD_LIBRARY_PATH="$prefix/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" exec "$prefix/usr/bin/cmake" "$@"
'''
    wrapper = Path(local) / "bin/cmake"
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    if wrapper.is_symlink() or (wrapper.exists() and wrapper.read_text() != content):
        raise ValueError("unrecognized CMake wrapper preserved: " + str(wrapper))
    if not wrapper.exists():
        wrapper.write_text(content)
        wrapper.chmod(0o755)
    return wrapper


def proot_build_environment(local):
    local = Path(local)
    env = kit.build_environment()
    env["PKG_CONFIG_PATH"] = str(local / "usr/lib/x86_64-linux-gnu/pkgconfig")
    env["PKG_CONFIG_SYSROOT_DIR"] = str(local)
    # GNU pkg-config on Jammy filters /usr/include and /usr/lib before
    # applying SYSROOT. Keep those flags so the private talloc prefix wins.
    env["PKG_CONFIG_ALLOW_SYSTEM_CFLAGS"] = "1"
    env["PKG_CONFIG_ALLOW_SYSTEM_LIBS"] = "1"
    return env


def deb_fields(path):
    text = subprocess.check_output(["dpkg-deb", "--field", str(path), "Package", "Version", "Architecture"], text=True)
    return dict(line.split(": ", 1) for line in text.splitlines())


def prepare(work):
    profile = profile_key()
    require_python()
    pins = selected_pins(json.loads(kit.LOCK.read_text())["host_userspace_tools"], profile)
    deps = deps_root()
    debs, local = deps / "debs", deps / "local"
    debs.mkdir(parents=True, exist_ok=True)
    for name, pin in pins[profile].items():
        version, architecture = package_identity(pin)
        found = [p for p in debs.glob(name + "_*.deb") if matches_deb(deb_fields(p), name, version, architecture)]
        if not found:
            kit.run(["apt-get", "download", name + "=" + version], cwd=debs, log=deps / "bootstrap.log")
            found = [p for p in debs.glob(name + "_*.deb") if matches_deb(deb_fields(p), name, version, architecture)]
        if len(found) != 1:
            raise ValueError(f"expected one matching {architecture} package: {name}={version}")
        kit.run(["dpkg-deb", "--extract", found[0], local], log=deps / "bootstrap.log")
    if "cmake" in pins[profile]:
        cmake = write_cmake_wrapper(local)
        kit.run([cmake, "--version"], log=deps / "bootstrap.log")
        probe = deps / "cmake-probe.cmake"
        probe.write_text('include(CMakeParseArguments)\nmessage(STATUS "Local CMake modules: ${CMAKE_ROOT}")\n')
        kit.run([cmake, "-P", probe], log=deps / "bootstrap.log")
    source = pins["proot"]
    archive = kit.HERE / "downloads" / ("proot-" + source["commit"] + ".tar.gz")
    if source.get("source_mode") != "submodule" and not archive.exists():
        archive.parent.mkdir(exist_ok=True)
        partial = archive.with_suffix(".part")
        req = urllib.request.Request(source["url"], headers={"User-Agent": "LibreSDR-bootkit"})
        with partial.open("xb") as f, urllib.request.urlopen(req, timeout=60) as r:
            shutil.copyfileobj(r, f)
        partial.rename(archive)
    work = Path(work).resolve()
    tree = work / ("proot-" + source["commit"][:12])
    receipt = tree / ".source.json"
    if tree.exists():
        if not receipt.is_file() or json.loads(receipt.read_text()) != source:
            raise ValueError(f"unrecognized source tree; preserved: {tree}")
    else:
        if source.get("source_mode") == "submodule":
            vendor_sources.export("proot", tree)
        else:
            kit.extract_source(archive, tree)
        kit.save_json(receipt, source)
    env = proot_build_environment(local)
    kit.run(["make", "-C", tree / "src", "-j2", "GIT_VERSION=v" + source["version"],
             "GIT_COMMIT=" + source["commit"][:8], "HAS_SWIG=", "HAS_PYTHON_CONFIG="],
            env=env, log=deps / "bootstrap.log")
    executable = local / "usr/bin/proot-5.3.1"
    shutil.copyfile(tree / "src/proot", executable)
    executable.chmod(0o755)
    env["LD_LIBRARY_PATH"] = str(local / "usr/lib/x86_64-linux-gnu")
    kit.run([executable, "--version"], env=env, log=deps / "bootstrap.log")
    kit.save_json(deps / "bootstrap-result.json", dict(evidence="VERIFIED_LOCAL_HOST_TOOLS",
                  pins=pins, host_profile=profile, local=str(local), proot_source=str(tree), system_install=False))
    print("Local tools ready:", local)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True, help="new/native Linux cache for the PRoot build")
    args = parser.parse_args()
    try:
        prepare(args.work_dir)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        sys.exit(2)
