#!/usr/bin/env python3
"""Prepare project-local tools on Ubuntu 24.04 amd64; never apt-install or sudo."""
import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import kit
import vendor_sources


def matches_deb(fields, name, version):
    return (fields.get("Package"), fields.get("Version"), fields.get("Architecture")) == (name, version, "amd64")


def deb_fields(path):
    text = subprocess.check_output(["dpkg-deb", "--field", str(path), "Package", "Version", "Architecture"], text=True)
    return dict(line.split(": ", 1) for line in text.splitlines())


def prepare(work):
    release = platform.freedesktop_os_release()
    if platform.machine() != "x86_64" or (release.get("ID"), release.get("VERSION_ID")) != ("ubuntu", "24.04"):
        raise ValueError("this local package bootstrap is pinned to Ubuntu 24.04 amd64; no system changes made")
    pins = json.loads(kit.LOCK.read_text())["host_userspace_tools"]
    deps = kit.WORK / "host-deps"
    debs, local = deps / "debs", deps / "local"
    debs.mkdir(parents=True, exist_ok=True)
    for name, version in pins["ubuntu_noble_amd64"].items():
        found = [p for p in debs.glob(name + "_*.deb") if matches_deb(deb_fields(p), name, version)]
        if not found:
            kit.run(["apt-get", "download", name + "=" + version], cwd=debs, log=deps / "bootstrap.log")
            found = [p for p in debs.glob(name + "_*.deb") if matches_deb(deb_fields(p), name, version)]
        if len(found) != 1:
            raise ValueError(f"expected one matching amd64 package: {name}={version}")
        kit.run(["dpkg-deb", "--extract", found[0], local], log=deps / "bootstrap.log")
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
    env = kit.build_environment()
    env["PKG_CONFIG_PATH"] = str(local / "usr/lib/x86_64-linux-gnu/pkgconfig")
    env["PKG_CONFIG_SYSROOT_DIR"] = str(local)
    kit.run(["make", "-C", tree / "src", "-j2", "GIT_VERSION=v" + source["version"],
             "GIT_COMMIT=" + source["commit"][:8], "HAS_SWIG=", "HAS_PYTHON_CONFIG="],
            env=env, log=deps / "bootstrap.log")
    executable = local / "usr/bin/proot-5.3.1"
    shutil.copyfile(tree / "src/proot", executable)
    executable.chmod(0o755)
    env["LD_LIBRARY_PATH"] = str(local / "usr/lib/x86_64-linux-gnu")
    kit.run([executable, "--version"], env=env, log=deps / "bootstrap.log")
    kit.save_json(deps / "bootstrap-result.json", dict(evidence="VERIFIED_LOCAL_HOST_TOOLS",
                  pins=pins, local=str(local), proot_source=str(tree), system_install=False))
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
