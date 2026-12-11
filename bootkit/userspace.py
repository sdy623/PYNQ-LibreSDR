#!/usr/bin/env python3
"""Build the ARM Ubuntu userspace in a new tree; no mounts or system installs."""
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

import kit
import rootfs as rootfs_input
import rootfs_metadata
import discovery_bundle
import vendor_sources
import release_info
import release_inventory
import storage
import hostdeps

HERE = Path(__file__).resolve().parent
LOCAL = Path(os.environ.get("BOOTKIT_HOST_TOOLS", str(hostdeps.deps_root() / "local")))


def host_environment():
    return dict(PATH=":".join(hostdeps.tool_paths(LOCAL) + ["/usr/bin", "/bin"]),
                LD_LIBRARY_PATH=str(LOCAL / "usr/lib/x86_64-linux-gnu"),
                LANG="C.UTF-8", HOME=str(Path.home()))


def fakeroot_command(work, command, database=None):
    work = Path(work)
    database = Path(database) if database is not None else work / "ownership.db"
    args = [LOCAL / "usr/bin/fakeroot-sysv", "--lib",
            LOCAL / "usr/lib/x86_64-linux-gnu/libfakeroot/libfakeroot-sysv.so",
            "--faked", LOCAL / "usr/bin/faked-sysv"]
    if database.is_file():
        args += ["-i", database]
    args += ["-s", database, "--"] + list(command)
    return [str(x) for x in args]


def guest_command(root, command, build):
    args = [LOCAL / "usr/bin/proot-5.3.1", "-0", "-r", root,
            "-q", LOCAL / "usr/bin/qemu-arm-static", "-w", "/build",
            "-b", str(build) + ":/build", "-b", "/proc:/proc"]
    for node in ("null", "zero", "random", "urandom"):
        args += ["-b", f"/dev/{node}:/dev/{node}"]
    # Do not use -R/-S (implicit home/host identity binds). PRoot -q does expose
    # /host-rootfs to support native QEMU; it is not a security sandbox.
    args += ["/usr/bin/env", "-i", "HOME=/root", "USER=root", "LOGNAME=root",
             "PATH=/usr/local/share/pynq-venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
             "LANG=C.UTF-8", "BOARD=libresdr", "PYTHONDONTWRITEBYTECODE=1",
             "SOURCE_DATE_EPOCH=" + str(release_info.epoch())] + list(command)
    return [str(x) for x in args]


def require_tools():
    for tool in ("proot-5.3.1", "qemu-arm-static", "fakeroot-sysv", "faked-sysv"):
        if not (LOCAL / "usr/bin" / tool).is_file():
            raise ValueError(f"local host tool missing: {tool}; see ROOTFS.md")


def prepare(work):
    work = Path(work).resolve()
    statefile = work / "state.json"
    source = json.loads((HERE / "sources.lock.json").read_text())["rootfs"]
    if work.exists():
        if not statefile.is_file():
            raise ValueError(f"unrecognized work directory; preserved: {work}")
        state = json.loads(statefile.read_text())
        if state.get("rootfs_pin") != source["sha256"]:
            raise ValueError("work directory belongs to another rootfs input")
        if state.get("phase") not in ("prepared", "iio-built", "composed"):
            raise ValueError(f"incomplete preparation retained at {work}; inspect prepare.log")
        return work / "rootfs"
    require_tools()
    archive = rootfs_input.fetch()
    work.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(work.parent).free < 12 * 1024**3:
        raise ValueError("userspace preparation needs at least 12 GiB free")
    kit.new_output(work)
    root = kit.new_output(work / "rootfs")
    kit.save_json(statefile, dict(rootfs_pin=source["sha256"], phase="extracting"))
    kit.run(fakeroot_command(work, ["tar", "--numeric-owner", "-xpf", archive, "-C", root]),
            env=host_environment(), log=work / "prepare.log")
    kit.save_json(statefile, dict(rootfs_pin=source["sha256"], phase="prepared"))
    return root


def fetch_sources(work):
    pins = json.loads((HERE / "sources.lock.json").read_text())["iio_userspace"]
    result = {}
    for key in ("libiio", "libad9361", "pyadi_iio"):
        source = pins[key]
        target = Path(work) / "sources" / key
        receipt = target / ".source.json"
        if target.exists():
            if not receipt.is_file() or json.loads(receipt.read_text()) != source:
                raise ValueError(f"unrecognized source directory; preserved: {target}")
        else:
            if source.get("source_mode") == "submodule":
                vendor_sources.export(key, target)
                kit.save_json(receipt, source)
                result[key] = str(target)
                continue
            archive = HERE / "downloads" / (key + "-" + source["commit"] + ".tar.gz")
            if not archive.exists():
                partial = archive.with_suffix(".part")
                request = urllib.request.Request(source["url"], headers={"User-Agent": "LibreSDR-bootkit"})
                print("Downloading", source["url"], flush=True)
                with partial.open("xb") as output, urllib.request.urlopen(request, timeout=90) as response:
                    shutil.copyfileobj(response, output)
                partial.rename(archive)
            kit.extract_source(archive, target)
            kit.save_json(receipt, source)
        result[key] = str(target)
    return result


def fetch_inputs(work, pins=None):
    inputs = Path(work) / "inputs"
    inputs.mkdir(exist_ok=True)
    if pins is None:
        pins = json.loads((HERE / "sources.lock.json").read_text())["rootfs_build_inputs"]
    for pin in pins:
        archive = inputs / pin["filename"]
        receipt = inputs / (pin["filename"] + ".verified.json")
        if archive.exists() and receipt.exists():
            old = json.loads(receipt.read_text())
            stat = archive.stat()
            if old == dict(pin=pin, bytes=stat.st_size, mtime_ns=stat.st_mtime_ns):
                continue
        partial = archive.with_suffix(archive.suffix + ".part")
        if not archive.exists():
            request = urllib.request.Request(pin["url"], headers={"User-Agent": "LibreSDR-bootkit"})
            with partial.open("xb") as f, urllib.request.urlopen(request, timeout=90) as r:
                shutil.copyfileobj(r, f)
        candidate = archive if archive.exists() else partial
        if candidate.stat().st_size != pin["bytes"] or hashlib.sha256(candidate.read_bytes()).hexdigest() != pin["sha256"]:
            raise ValueError(f"rootfs build input differs from pin; retained: {candidate}")
        if candidate == partial:
            partial.rename(archive)
        kit.save_json(receipt, dict(pin=pin, bytes=archive.stat().st_size, mtime_ns=archive.stat().st_mtime_ns))
    return pins


def install_runtime_packages(work, root):
    """Install additional locked release packages with the existing offline helper."""
    pins = [p for p in json.loads((HERE / "sources.lock.json").read_text())["rootfs_build_inputs"]
            if p.get("group") == "yuri-network"]
    if not pins:
        return
    fetch_inputs(work, pins)
    manifest = Path(work) / "runtime-packages.json"
    kit.save_json(manifest, dict(schema=1, target="libresdr-iio-discovery", packages=pins))
    shutil.copyfile(HERE / "target/iio_discovery.py", Path(work) / "iio_discovery.py")
    kit.run(guest_command(root, ["/usr/bin/python3", "/build/iio_discovery.py", "packages",
            "--manifest", "/build/runtime-packages.json", "--inputs", "/build/inputs"], work),
            env=host_environment(), log=Path(work) / "runtime-packages.log")


def validate_runtime(result):
    if result.get("machine") != "armv7l" or result.get("pointer_bits") != 32:
        raise ValueError("runtime check did not execute 32-bit ARM code")
    if result.get("libiio_version") != [0, 24] or not result.get("libad9361_loaded"):
        raise ValueError("ARM IIO shared libraries do not match the selected stack")
    for name, version in {"pynq": "3.0.1", "notebook": "6.4.12", "numpy": "1.21.5",
                          "pylibiio": "0.24", "pyadi-iio": "0.0.15"}.items():
        if result.get("packages", {}).get(name) != version:
            raise ValueError(f"wrong ARM package version: {name}")
    if not {"pynq", "notebook", "numpy", "iio"}.issubset(result.get("imported", [])):
        raise ValueError("required ARM imports were not exercised")


def cross_settings(root, host):
    root, host = Path(root), Path(host)
    cflags = f"-B{root}/usr/lib/arm-linux-gnueabihf -isystem {root}/usr/include/arm-linux-gnueabihf"
    ldflags = f"-L{root}/usr/lib/arm-linux-gnueabihf -Wl,-rpath-link,{root}/usr/lib/arm-linux-gnueabihf -Wl,-rpath-link,{root}/usr/local/lib"
    options = ["-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=arm",
               "-DCMAKE_SYSROOT=" + str(root), "-DCMAKE_C_COMPILER=" + str(host / "bin/arm-linux-gcc"),
               "-DCMAKE_FIND_ROOT_PATH=" + str(root), "-DCMAKE_FIND_ROOT_PATH_MODE_PROGRAM=NEVER",
               "-DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY", "-DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY",
               "-DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=ONLY", "-DCMAKE_C_FLAGS=" + cflags,
               "-DCMAKE_EXE_LINKER_FLAGS=" + ldflags, "-DCMAKE_SHARED_LINKER_FLAGS=" + ldflags,
               "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_INSTALL_PREFIX=/usr/local",
               "-DCMAKE_SKIP_RPATH=ON"]
    env = kit.build_environment()
    env["PATH"] = ":".join([str(host / "bin"), *hostdeps.tool_paths(LOCAL), env["PATH"]])
    env["PKG_CONFIG_SYSROOT_DIR"] = str(root)
    env["PKG_CONFIG_LIBDIR"] = ":".join(str(root / x) for x in
        ("usr/local/lib/pkgconfig", "usr/lib/arm-linux-gnueabihf/pkgconfig", "usr/share/pkgconfig"))
    return options, env


def build_iio(work, build_dir, jobs=2):
    work = Path(work).resolve()
    root = prepare(work)
    host = Path(build_dir).resolve() / "host"
    if not (host / "bin/arm-linux-gcc").is_file():
        raise ValueError("build the pinned toolchain first with kit.py kernel --build-dir")
    sources = fetch_sources(work)
    fetch_inputs(work)
    for name in ("prepare-iio.sh", "build-iio.sh", "arm-runtime-check.py", "iio_discovery.py"):
        shutil.copyfile(HERE / "target" / name, work / name)
    discovery_bundle.write_manifest(work / "iio-discovery.json")
    kit.run(guest_command(root, ["/bin/sh", "/build/prepare-iio.sh"], work),
            env=host_environment(), log=work / "iio-build.log")
    install_runtime_packages(work, root)
    options, env = cross_settings(root, host)
    packages = {
        "libiio": ["-DCMAKE_INSTALL_LIBDIR=lib", "-DPYTHON_BINDINGS=OFF",
                   "-DWITH_LOCAL_BACKEND=ON", "-DWITH_NETWORK_BACKEND=ON", "-DWITH_USB_BACKEND=ON",
                   "-DWITH_XML_BACKEND=ON", "-DWITH_IIOD=ON", "-DWITH_AIO=ON", "-DWITH_IIOD_USBD=OFF",
                   "-DWITH_IIOD_SERIAL=OFF", "-DHAVE_DNS_SD=OFF", "-DWITH_SYSTEMD=ON", "-DWITH_LOCAL_CONFIG=ON",
                   "-DWITH_TESTS=ON", "-DWITH_EXAMPLES=OFF", "-DWITH_DOC=OFF"],
        "libad9361": ["-DINSTALL_LIB_DIR=/usr/local/lib", "-DWITH_DOC=OFF", "-DENABLE_PACKAGING=OFF"],
    }
    for name, extra in packages.items():
        output = work / "build-cross" / name
        kit.run(["cmake", "-S", work / "sources" / name, "-B", output] + options + extra,
                env=env, log=work / "iio-cross-build.log")
        kit.run(["cmake", "--build", output, "--parallel", str(jobs)], env=env, log=work / "iio-cross-build.log")
        install_env = dict(env, DESTDIR=str(root))
        kit.run(["cmake", "--install", output], env=install_env, log=work / "iio-cross-build.log")
    kit.run(guest_command(root, ["/bin/sh", "/build/build-iio.sh"], work),
            env=host_environment(), log=work / "iio-build.log")
    return finish_userspace(work, sources)


def finish_userspace(work, sources):
    """Record an already successful ARM build/check; do not rerun compilation."""
    work = Path(work)
    result = json.loads((work / "arm-runtime.json").read_text())
    validate_runtime(result)
    result["work_dir"] = str(work)
    result["sources"] = sources
    kit.save_json(HERE / "work/userspace-current.json", result)
    state = json.loads((work / "state.json").read_text())
    state["phase"] = "iio-built"
    kit.save_json(work / "state.json", state)
    print(json.dumps(result, indent=2))
    return result


def write_ext4(work, root, image, host, size_mib=8192, metadata=None):
    image, host = Path(image), Path(host)
    if size_mib < 64:
        raise ValueError("ext4 image must be at least 64 MiB")
    if image.exists() or image.is_symlink():
        raise FileExistsError(f"existing image preserved: {image}")
    database = None
    if metadata is not None:
        database = image.parent / "ownership-current.db"
        rootfs_metadata.write_fakeroot_database(root, metadata, database)
    with image.open("xb") as stream:
        stream.truncate(size_mib * 1024**2)
    # All writes target this newly created regular file. No device or mount API.
    kit.run(fakeroot_command(work, [host / "sbin/mke2fs", "-F", "-t", "ext4", "-b", "4096",
        "-L", "root", "-O", "^orphan_file", "-E", "lazy_itable_init=0,lazy_journal_init=0",
        "-d", root, image], database=database), env=host_environment(), log=image.parent / "ext4-build.log")
    kit.run([host / "sbin/e2fsck", "-fn", image], env=host_environment(), log=image.parent / "ext4-check.log")


def target_metadata(work, root, overlay):
    """Rebuild target metadata by path, independent of stale fakeroot keys."""
    source = json.loads((HERE / "sources.lock.json").read_text())["rootfs"]
    base = rootfs_metadata.cached_archive_metadata(work, source)
    if base is None:
        base = rootfs_metadata.archive_metadata(work, rootfs_input.fetch(), source["sha256"])
    return rootfs_metadata.staging_manifest(root, base, rootfs_metadata.tar_metadata(overlay))


def root_partition_scope(result):
    """Describe this artifact without implying that packaging is still blocked."""
    result["board_boot_files"] = "NOT_INCLUDED_ROOT_PARTITION_ONLY"
    result["kernel"]["board_dtb"] = "NOT_CHECKED_BY_ROOTFS_ENTRY"
    return result


def compose(work, build_dir, output, size_mib=8192, tree_only=False):
    work, build_dir = Path(work).resolve(), Path(build_dir).resolve()
    root = prepare(work)
    if json.loads((work / "state.json").read_text())["phase"] not in ("iio-built", "composed"):
        raise ValueError("complete userspace.py build before composing the root partition")
    runtime = json.loads((work / "arm-runtime.json").read_text())
    validate_runtime(runtime)
    discovery_bundle.require_staged_packages(root)
    kernel = kit.kernel_result(build_dir)
    host = build_dir / "host"
    for tool in ("mke2fs", "debugfs", "e2fsck", "depmod"):
        if not (host / "sbin" / tool).is_file():
            raise ValueError(f"run kit.py host-tools --build-dir first; missing {tool}")
    if tree_only:
        storage.require_native(root)
        storage.require_disjoint(Path(output), root)
    output = kit.new_output(Path(output).resolve())
    if not tree_only and shutil.disk_usage(output).free < (size_mib + 2048) * 1024**2:
        raise ValueError("root partition image needs its requested size plus 2 GiB reserve")
    # This pinned Ubuntu archive uses the standard relative merged-/usr link.
    # Refuse a different layout instead of following an absolute link on the host.
    if not (root / "lib").is_symlink() or (root / "lib").readlink() != Path("usr/lib"):
        raise ValueError("unexpected rootfs /lib layout; no module copy performed")
    release = kernel["kernel_release"]
    destination = root / "usr/lib/modules" / release
    shutil.copytree(kernel["modules"], destination, symlinks=True, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("build", "source"))
    kit.run([host / "sbin/depmod", "-b", root, release], log=output / "compose.log")
    overlay = rootfs_input.write_overlay(output / "static-overlay.tar")
    kit.run(fakeroot_command(work, ["tar", "--numeric-owner", "-xpf", overlay, "-C", root]),
            env=host_environment(), log=output / "compose.log")
    remove_archive_host_keys(root)
    metadata = root / "usr/local/share/libresdr"
    kit.save_json(metadata / "kernel.json", kernel)
    kit.save_json(metadata / "arm-runtime.json", runtime)
    shutil.copyfile(build_dir / "images/zImage", output / "zImage")
    linux = next((build_dir / "build").glob("linux-*/include/config/kernel.release")).parents[2]
    shutil.copyfile(linux / ".config", output / "kernel.config")
    image = output / "rootfs.ext4"
    manifest = target_metadata(work, root, overlay)
    rootfs_metadata.save(output / "target-metadata.json", manifest)
    if tree_only:
        (output / "rootfs").symlink_to(root, target_is_directory=True)
        rootfs_metadata.save(output / "tree-state.json", storage.tree_state(root))
        result = dict(evidence="VERIFIED_ROOTFS_TREE_PREPARED", tree=str(root), work_dir=str(work),
                      size_mib=size_mib, kernel=kernel, userspace=runtime,
                      view="LIVE_TREE_REFERENCE_NOT_A_HISTORICAL_SNAPSHOT", cold_boot="PENDING",
                      ext4_validation="PENDING_IMAGE_PACKAGING")
        kit.save_json(output / "result.json", result)
        (output / "README.txt").write_text("This link references the maintained active rootfs. It is not a frozen historical rootfs.\n"
            "Saved metadata/configuration describe preparation; changed tree content requires a new RUN.\n"
            "Only the packaged image and its validation record freeze a release.\n")
        return result
    write_ext4(work, root, image, host, size_mib, metadata=manifest)
    return validate_rootfs(work, build_dir, output, manifest, filesystem_checked=True)


def check_tree_view(view):
    """A view can reference live data; stale versions never silently repackage it."""
    view = Path(view).resolve()
    report = json.loads((view / "result.json").read_text())
    if report.get("evidence") != "VERIFIED_ROOTFS_TREE_PREPARED":
        raise ValueError("not a successfully prepared rootfs tree view")
    work, root = Path(report["work_dir"]).resolve(), Path(report["tree"]).resolve()
    if root != work / "rootfs" or not (view / "rootfs").is_symlink() or (view / "rootfs").resolve() != root:
        raise ValueError("rootfs tree view was retargeted")
    storage.require_native(root)
    storage.check_tree_state(root, json.loads((view / "tree-state.json").read_text()))
    return work, root, report


def materialize_tree(view, build_dir, output):
    """Make the one transient partition from a checked tree, without copying it."""
    view, build_dir = Path(view).resolve(), Path(build_dir).resolve()
    work, root, report = check_tree_view(view)
    for other in (work, view, build_dir):
        storage.require_disjoint(output, other)
    storage.require_native(output)
    output = kit.new_output(Path(output).resolve())
    if (view / "zImage").read_bytes() != (build_dir / "images/zImage").read_bytes():
        raise ValueError("kernel changed since tree preparation")
    # Saved path ownership is authoritative; bind it to current host device IDs.
    metadata = json.loads((view / "target-metadata.json").read_text())
    manifest = rootfs_metadata.staging_manifest(root, metadata, {})
    rootfs_metadata.save(output / "target-metadata.json", manifest)
    for name in ("static-overlay.tar", "zImage", "kernel.config"):
        shutil.copyfile(view / name, output / name)
    image = output / "rootfs.ext4"
    write_ext4(work, root, image, build_dir / "host", report["size_mib"], metadata=manifest)
    check_tree_view(view)
    result = validate_rootfs(work, build_dir, output, manifest, filesystem_checked=True, update_state=False)
    check_tree_view(view)
    return result


def validate_rootfs(work, build_dir, output, manifest, filesystem_checked=False, update_state=True):
    """Read the real image before publishing either success receipt."""
    work, build_dir, output = Path(work), Path(build_dir), Path(output)
    root, host = work / "rootfs", build_dir / "host"
    image = rootfs_metadata.require_regular_image(output / "rootfs.ext4")
    runtime = json.loads((work / "arm-runtime.json").read_text())
    validate_runtime(runtime)
    kernel = kit.kernel_result(build_dir)
    release = kernel["kernel_release"]
    if not filesystem_checked:
        kit.run([host / "sbin/e2fsck", "-fn", image], env=host_environment(), log=output / "ext4-check.log")
    metadata_result = rootfs_metadata.verify_image(host, image, manifest, output)
    def debug(command):
        return subprocess.check_output([host / "sbin/debugfs", "-R", command, image], stderr=subprocess.DEVNULL)
    for service in ("bootpy", "clear_pl_statefile", "resizefs"):
        stat = debug(f"stat /etc/systemd/system/{service}.service")
        if b'Type: symlink' not in stat or b'"/dev/null"' not in stat:
            raise ValueError("startup service mask missing from actual rootfs.ext4: " + service)
    for path in ("etc/fstab", f"usr/lib/modules/{release}/extra/zocl.ko", "usr/local/sbin/iiod",
                 "usr/local/share/libresdr/arm-runtime.json", "etc/network/interfaces.d/libresdr",
                 "etc/systemd/system/ssh.service.d/host-keys.conf", "home/xilinx/jupyter_notebooks/LibreSDR.ipynb"):
        if debug("cat /" + path) != (root / path).read_bytes():
            raise ValueError("rootfs.ext4 payload differs: " + path)
    link = debug("stat /etc/systemd/system/multi-user.target.wants/iiod.service")
    if b'"/lib/systemd/system/iiod.service"' not in link:
        raise ValueError("iiod enablement missing from rootfs.ext4")
    owner = debug("stat /home/xilinx").decode()
    import re
    if not re.search(r"User:\s+1000\s+Group:\s+1000", owner):
        raise ValueError("rootfs.ext4 lost the original xilinx account ownership")
    notebook_owner = debug("stat /home/xilinx/jupyter_notebooks/LibreSDR.ipynb").decode()
    if not re.search(r"User:\s+1000\s+Group:\s+1000", notebook_owner):
        raise ValueError("LibreSDR notebook must belong to xilinx")
    if debug("cat /etc/machine-id"):
        raise ValueError("image must generate a unique machine-id on first boot")
    ssh_listing = debug("ls -p /etc/ssh")
    if b"ssh_host_" in ssh_listing:
        raise ValueError("image still contains shared SSH host keys")
    discovery = validate_discovery_image(debug, root, output / "static-overlay.tar")
    rx_only_policy = validate_rx_only_image(debug, output / "static-overlay.tar")
    yuri_policy = validate_yuri_image(debug, output / "static-overlay.tar")
    licenses = release_inventory.export(debug, root, output)
    result = root_partition_scope(dict(evidence="VERIFIED_ROOTFS_IMAGE", image=str(image), bytes=image.stat().st_size,
                  kernel=kernel, userspace=runtime, standalone_bootable=False,
                  target_metadata=metadata_result, licenses=licenses,
                  checks=["READONLY_E2FSCK", "FULL_PATH_METADATA", "XILINX_OWNERSHIP", "STATIC_STARTUP_MASKS", "IIOD_ENABLED",
                          "FSTAB_READBACK", "ZOCL_BYTE_READBACK", "IIOD_BYTE_READBACK",
                          "DHCP_CONFIG", "FRESH_HOST_IDENTITY", "NOTEBOOK_READBACK_AND_OWNERSHIP"],
                  cold_boot="PENDING"))
    if discovery:
        result["checks"].append("IIO_DISCOVERY_CONFIG_PACKAGES_AND_ENABLEMENT")
    if rx_only_policy:
        result["checks"].append("RX_ONLY_PRESTART_PAYLOAD_READBACK")
    if yuri_policy:
        result["checks"].append("YURI_NETWORK_TIME_IDENTITY_READBACK")
        result["release"] = release_info.metadata()
    kit.save_json(output / "result.json", result)
    if update_state:
        kit.save_json(HERE / "work/rootfs-current.json", result)
        state = json.loads((work / "state.json").read_text())
        state["phase"] = "composed"
        kit.save_json(work / "state.json", state)
    print(json.dumps(result, indent=2))
    return result


def validate_yuri_image(debug, overlay):
    """Read back this run's saved release policy, including service symlinks."""
    marker = "etc/pynq-libresdr-release"
    with tarfile.open(overlay) as archive:
        members = {member.name: member for member in archive.getmembers()}
        if marker not in members:
            return False
        from target import yuri
        for name in yuri.payloads():
            if name not in members or debug("cat /" + name) != archive.extractfile(name).read():
                raise ValueError("Yuri payload differs in rootfs.ext4: " + name)
        for name, expected in yuri.links().items():
            if name not in members or members[name].linkname != expected:
                raise ValueError("Yuri link missing from saved overlay: " + name)
            if ('"' + expected + '"').encode() not in debug("stat /" + name):
                raise ValueError("Yuri symlink differs in rootfs.ext4: " + name)
    pins = [p for p in json.loads((HERE / "sources.lock.json").read_text())["rootfs_build_inputs"] if p.get("group") == "yuri-network"]
    from target import iio_discovery
    installed = {p["Package"]: p for p in (iio_discovery.parse_control(block) for block in debug("cat /var/lib/dpkg/status").decode().split("\n\n")) if "Package" in p}
    if iio_discovery.package_plan(pins, installed):
        raise ValueError("Yuri network packages missing from rootfs.ext4")
    return True


def validate_rx_only_image(debug, overlay):
    """Gate new overlays only; compare with this run's saved policy, not live source."""
    from target import rx_only
    with tarfile.open(overlay) as archive:
        names = set(archive.getnames())
        required = {rx_only.SCRIPT, rx_only.DROPIN}
        if not names.intersection(required):
            return False
        if not required.issubset(names):
            raise ValueError("incomplete RX-only startup policy in saved overlay")
        for path in required:
            if debug("cat /" + path) != archive.extractfile(path).read():
                raise ValueError("RX-only payload differs in actual rootfs.ext4: " + path)
    return True


def validate_discovery_image(debug, root, overlay):
    """New overlay feature only; historic r5/r6 resume keeps its original contract."""
    marker = "usr/local/share/libresdr/iio-discovery.json"
    with tarfile.open(overlay) as archive:
        if marker not in archive.getnames():
            return False
    for path in (marker, "etc/libiio.ini", "etc/avahi/services/libresdr-iio.service", "usr/sbin/avahi-daemon"):
        if debug("cat /" + path) != (Path(root) / path).read_bytes():
            raise ValueError("discovery payload differs in actual rootfs.ext4: " + path)
    discovery_bundle.require_package_status(debug("cat /var/lib/dpkg/status").decode())
    for suffix, target in (("multi-user.target.wants/avahi-daemon.service", "avahi-daemon.service"),
                           ("sockets.target.wants/avahi-daemon.socket", "avahi-daemon.socket"),
                           ("dbus-org.freedesktop.Avahi.service", "avahi-daemon.service")):
        if ('"/lib/systemd/system/' + target + '"').encode() not in debug("stat /etc/systemd/system/" + suffix):
            raise ValueError("Avahi enablement missing from actual rootfs.ext4: " + suffix)
    return True


def resume_compose(work, build_dir, output):
    """Finish an unaccepted image after metadata-only repair; never rebuild data."""
    work, build_dir, output = Path(work).resolve(), Path(build_dir).resolve(), Path(output).resolve()
    root = prepare(work)
    if (output / "result.json").exists():
        raise ValueError("already accepted output preserved; resume is only for an incomplete compose")
    if json.loads((work / "state.json").read_text())["phase"] not in ("iio-built", "composed"):
        raise ValueError("complete userspace.py build before resuming a root partition")
    validate_runtime(json.loads((work / "arm-runtime.json").read_text()))
    for name in ("rootfs.ext4", "static-overlay.tar", "zImage", "kernel.config", "ext4-build.log"):
        rootfs_metadata.require_regular_image(output / name)
    # Require the saved kernel/config from this actual build, not just a path.
    if (output / "zImage").read_bytes() != (build_dir / "images/zImage").read_bytes():
        raise ValueError("incomplete output belongs to another kernel build")
    linux = next((build_dir / "build").glob("linux-*/include/config/kernel.release")).parents[2]
    if (output / "kernel.config").read_bytes() != (linux / ".config").read_bytes():
        raise ValueError("incomplete output kernel configuration changed")
    manifest = target_metadata(work, root, output / "static-overlay.tar")
    rootfs_metadata.save(output / "target-metadata.json", manifest)
    repair = rootfs_metadata.repair_image(build_dir / "host", output / "rootfs.ext4", manifest,
                                          output / "metadata-repair")
    kit.save_json(output / "metadata-repair/result.json", repair)
    return validate_rootfs(work, build_dir, output, manifest)


def remove_archive_host_keys(root):
    """Remove only the public rootfs archive's generic keys from its new staging tree."""
    root = Path(root).resolve()
    ssh = root / "etc/ssh"
    if not ssh.resolve().is_relative_to(root):
        raise ValueError("SSH staging directory escapes the new rootfs")
    for kind in ("rsa", "ecdsa", "ed25519"):
        for suffix in ("", ".pub"):
            key = ssh / f"ssh_host_{kind}_key{suffix}"
            if key.is_file() or key.is_symlink():
                key.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "fetch", "build", "compose", "compose-tree", "resume-compose"))
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--build-dir", type=Path, help="Buildroot output containing the pinned ARM cross compiler")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--output", type=Path, help="new compose output, or existing incomplete output for resume-compose")
    parser.add_argument("--size-mib", type=int, default=8192)
    args = parser.parse_args()
    if platform.system() != "Linux":
        parser.error("run this entry in Linux; a native ext4 work directory is recommended")
    if not 1 <= args.jobs <= 8:
        parser.error("--jobs must be between 1 and 8")
    if args.command == "prepare":
        print(prepare(args.work_dir))
    elif args.command == "fetch":
        print(json.dumps(fetch_sources(args.work_dir), indent=2))
    else:
        if args.build_dir is None:
            parser.error("build/compose/resume-compose requires --build-dir (the kit.py kernel output)")
        if args.command == "build":
            build_iio(args.work_dir, args.build_dir, args.jobs)
        else:
            if args.output is None:
                parser.error("compose/resume-compose requires --output")
            if args.command == "resume-compose":
                resume_compose(args.work_dir, args.build_dir, args.output)
            else:
                compose(args.work_dir, args.build_dir, args.output, args.size_mib, tree_only=args.command == "compose-tree")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        sys.exit(2)
